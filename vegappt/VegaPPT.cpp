// VegaPPT — set the package power limit (PPT) of an AMD Vega 10 GPU on macOS.
//
// Apple's AMD driver keeps owning the GPU. This kext only talks to the SMU
// mailbox the same way Linux amdgpu does (smu9_smumgr.c / vega10_powertune.c):
//   wait RESP != 0; RESP = 0; ARG = param; MSG = msg; wait RESP != 0; RESP == 1 -> OK
//
// Auto-apply: whenever Apple's Vega accelerator appears (boot or eGPU hot-plug) the kext
// waits a few seconds and sends SetPptLimit with the configured value. The default comes
// from the personality key "PowerLimitWatts" in Info.plist (0 disables auto-apply);
// writing debug.vegappt.limit changes it until the next reboot.
//
// sysctl interface (all values in watts):
//   debug.vegappt.resp    read: raw mailbox response register (no SMU message sent)
//   debug.vegappt.power   read: GetCurrPkgPwr (0x61) — real package power
//   debug.vegappt.limit   write: SetPptLimit (0x8) now and on every future plug-in;
//                         read: value last applied successfully (0 = not applied yet)
//   debug.vegappt.target  read: value applied automatically on plug-in (0 = off)
//   debug.vegappt.lasterr read: errno of the last mailbox transaction
// "resp" and "power" are hidden from `sysctl -a` so tools never trigger SMU traffic by accident.

#include <IOKit/IOService.h>
#include <IOKit/IOLib.h>
#include <IOKit/IOLocks.h>
#include <IOKit/pci/IOPCIDevice.h>
#include <libkern/OSByteOrder.h>
#include <sys/sysctl.h>
#include <sys/errno.h>
#include <kern/thread_call.h>

namespace {

constexpr uint16_t kVendorAMD   = 0x1002;
constexpr uint16_t kDeviceVega  = 0x687F;   // Vega 56/64
constexpr uint32_t kRegMsg      = 0x58A08;  // MP1_SMN_C2PMSG_66
constexpr uint32_t kRegArg      = 0x58A48;  // MP1_SMN_C2PMSG_82
constexpr uint32_t kRegResp     = 0x58A68;  // MP1_SMN_C2PMSG_90
constexpr uint32_t kBarSize     = 0x80000;  // BAR5 register aperture, 512 KB

constexpr uint16_t kMsgSetPptLimit   = 0x08;
constexpr uint16_t kMsgGetCurrPkgPwr = 0x61;

constexpr int kMinWatts = 80;
constexpr int kMaxWatts = 220;

constexpr char kAccelClass[] = "AMDRadeonX5000_AMDVega10GraphicsAccelerator";
constexpr uint32_t kApplyDelaySec = 5;
constexpr int kApplyRetries = 10;

IOLock       *gLock       = nullptr;
int           gLastLimit  = 0;   // last value the SMU accepted
int           gTarget     = 0;   // value to apply on plug-in, 0 = off
int           gLastErr    = 0;
thread_call_t gApplyCall  = nullptr;
volatile SInt32 gApplyRunning = 0;   // set while applyTarget() executes (unload waits for it)
IONotifier   *gNotifier   = nullptr;

IOPCIDevice *copyVega()
{
    OSDictionary *match = IOService::serviceMatching("IOPCIDevice");
    if (!match)
        return nullptr;
    IOPCIDevice *found = nullptr;
    OSIterator *it = IOService::getMatchingServices(match);
    match->release();
    if (!it)
        return nullptr;
    while (OSObject *obj = it->getNextObject()) {
        IOPCIDevice *dev = OSDynamicCast(IOPCIDevice, obj);
        if (dev && dev->configRead16(kIOPCIConfigVendorID) == kVendorAMD &&
            dev->configRead16(kIOPCIConfigDeviceID) == kDeviceVega) {
            dev->retain();
            found = dev;
            break;
        }
    }
    it->release();
    return found;
}

// Runs fn(base) with the GPU register BAR mapped. Returns errno.
template <typename F>
int withRegisters(F fn)
{
    IOPCIDevice *dev = copyVega();
    if (!dev)
        return ENODEV;
    int err = 0;
    IOMemoryMap *map = dev->mapDeviceMemoryWithRegister(kIOPCIConfigBaseAddress5, kIOMapInhibitCache);
    if (!map || map->getLength() < kBarSize) {
        err = ENXIO;
    } else {
        err = fn(reinterpret_cast<volatile void *>(map->getVirtualAddress()));
    }
    if (map)
        map->release();
    dev->release();
    return err;
}

inline uint32_t rd(volatile void *base, uint32_t off) { return OSReadLittleInt32(base, off); }
inline void wr(volatile void *base, uint32_t off, uint32_t v) { OSWriteLittleInt32(base, off, v); }

// Wait until the response register is non-zero. Returns its value, or 0 on timeout.
uint32_t waitResp(volatile void *base, uint32_t usTimeout)
{
    for (uint32_t t = 0; t < usTimeout; t += 10) {
        uint32_t r = rd(base, kRegResp);
        if (r != 0)
            return r;
        IODelay(10);
    }
    return 0;
}

int smuMessage(uint16_t msg, bool withParam, uint32_t param, uint32_t *result)
{
    return withRegisters([&](volatile void *base) -> int {
        // Mailbox must be idle (previous message answered) before we touch it.
        uint32_t r = waitResp(base, 20000);
        if (r == 0xFFFFFFFF)
            return ENXIO;   // device gone from the bus
        if (r == 0)
            return EBUSY;   // someone else's message is still in flight

        wr(base, kRegResp, 0);
        if (withParam)
            wr(base, kRegArg, param);
        wr(base, kRegMsg, msg);

        r = waitResp(base, 2000000);
        if (r == 0)
            return ETIMEDOUT;
        if (r != 1) {
            IOLog("VegaPPT: SMU msg 0x%x param %u failed, resp 0x%x\n", msg, param, r);
            return EIO;
        }
        if (result)
            *result = rd(base, kRegArg);
        return 0;
    });
}

int sysctlResp(struct sysctl_oid *oidp, void *, int, struct sysctl_req *req)
{
    uint32_t value = 0;
    IOLockLock(gLock);
    int err = withRegisters([&](volatile void *base) -> int {
        value = rd(base, kRegResp);
        return 0;
    });
    gLastErr = err;
    IOLockUnlock(gLock);
    if (err)
        return err;
    int out = static_cast<int>(value);
    return sysctl_handle_int(oidp, &out, 0, req);
}

int sysctlPower(struct sysctl_oid *oidp, void *, int, struct sysctl_req *req)
{
    uint32_t watts = 0;
    IOLockLock(gLock);
    int err = smuMessage(kMsgGetCurrPkgPwr, false, 0, &watts);
    gLastErr = err;
    IOLockUnlock(gLock);
    if (err)
        return err;
    int out = static_cast<int>(watts);
    return sysctl_handle_int(oidp, &out, 0, req);
}

int sysctlLimit(struct sysctl_oid *oidp, void *, int, struct sysctl_req *req)
{
    int value = gLastLimit;
    int err = sysctl_handle_int(oidp, &value, 0, req);
    if (err || !req->newptr)
        return err;
    if (value < kMinWatts || value > kMaxWatts)
        return EINVAL;
    IOLockLock(gLock);
    gTarget = value;
    err = smuMessage(kMsgSetPptLimit, true, static_cast<uint32_t>(value), nullptr);
    gLastErr = err;
    if (!err) {
        gLastLimit = value;
        IOLog("VegaPPT: power limit set to %d W\n", value);
    }
    IOLockUnlock(gLock);
    return err;
}

// Runs on a thread_call a few seconds after the accelerator showed up.
void applyTargetBody()
{
    for (int attempt = 1; attempt <= kApplyRetries; attempt++) {
        IOLockLock(gLock);
        int target = gTarget;
        int err = target ? smuMessage(kMsgSetPptLimit, true, static_cast<uint32_t>(target), nullptr) : 0;
        gLastErr = err;
        if (!err && target)
            gLastLimit = target;
        IOLockUnlock(gLock);
        if (!target)
            return;
        if (!err) {
            IOLog("VegaPPT: auto-applied power limit %d W (attempt %d)\n", target, attempt);
            return;
        }
        if (err == ENODEV || err == ENXIO) {
            IOLog("VegaPPT: auto-apply aborted, GPU not reachable (errno %d)\n", err);
            return;
        }
        IOSleep(500);
    }
    IOLog("VegaPPT: auto-apply failed after %d attempts (errno %d)\n", kApplyRetries, gLastErr);
}

void applyTarget(thread_call_param_t, thread_call_param_t)
{
    OSIncrementAtomic(&gApplyRunning);
    applyTargetBody();
    OSDecrementAtomic(&gApplyRunning);
}

bool acceleratorAppeared(void *, void *, IOService *, IONotifier *)
{
    IOLockLock(gLock);
    gLastLimit = 0;   // fresh GPU init: SMU is back at its VBIOS limit
    IOLockUnlock(gLock);
    if (gTarget && gApplyCall) {
        uint64_t deadline = 0;
        clock_interval_to_deadline(kApplyDelaySec, kSecondScale, &deadline);
        thread_call_enter_delayed(gApplyCall, deadline);
    }
    return true;
}

} // namespace

SYSCTL_NODE(_debug, OID_AUTO, vegappt, CTLFLAG_RW | CTLFLAG_LOCKED, nullptr, "Vega 10 power limit");
SYSCTL_PROC(_debug_vegappt, OID_AUTO, resp, CTLTYPE_INT | CTLFLAG_RD | CTLFLAG_MASKED | CTLFLAG_LOCKED,
            nullptr, 0, sysctlResp, "I", "raw SMU mailbox response register");
SYSCTL_PROC(_debug_vegappt, OID_AUTO, power, CTLTYPE_INT | CTLFLAG_RD | CTLFLAG_MASKED | CTLFLAG_LOCKED,
            nullptr, 0, sysctlPower, "I", "current package power (W)");
SYSCTL_PROC(_debug_vegappt, OID_AUTO, limit, CTLTYPE_INT | CTLFLAG_RW | CTLFLAG_LOCKED,
            nullptr, 0, sysctlLimit, "I", "package power limit (W)");
SYSCTL_INT(_debug_vegappt, OID_AUTO, target, CTLFLAG_RD | CTLFLAG_LOCKED, &gTarget, 0, "auto-apply limit (W)");
SYSCTL_INT(_debug_vegappt, OID_AUTO, lasterr, CTLFLAG_RD | CTLFLAG_LOCKED, &gLastErr, 0, "last errno");

class dev_bague_VegaPPT : public IOService {
    OSDeclareDefaultStructors(dev_bague_VegaPPT)
public:
    bool start(IOService *provider) override;
    void stop(IOService *provider) override;
};

OSDefineMetaClassAndStructors(dev_bague_VegaPPT, IOService)

bool dev_bague_VegaPPT::start(IOService *provider)
{
    if (!IOService::start(provider))
        return false;
    gLock = IOLockAlloc();
    gApplyCall = thread_call_allocate(applyTarget, nullptr);
    if (!gLock || !gApplyCall)
        return false;

    if (OSNumber *n = OSDynamicCast(OSNumber, getProperty("PowerLimitWatts"))) {
        int w = static_cast<int>(n->unsigned32BitValue());
        gTarget = (w >= kMinWatts && w <= kMaxWatts) ? w : 0;
    }
    sysctl_register_oid(&sysctl__debug_vegappt);
    sysctl_register_oid(&sysctl__debug_vegappt_resp);
    sysctl_register_oid(&sysctl__debug_vegappt_power);
    sysctl_register_oid(&sysctl__debug_vegappt_limit);
    sysctl_register_oid(&sysctl__debug_vegappt_target);
    sysctl_register_oid(&sysctl__debug_vegappt_lasterr);

    // Fires for an already present accelerator too, so boot and hot-plug are both covered.
    OSDictionary *match = IOService::serviceMatching(kAccelClass);
    if (match) {
        gNotifier = addMatchingNotification(gIOMatchedNotification, match, acceleratorAppeared, this);
        match->release();
    }
    registerService();
    IOLog("VegaPPT: loaded, auto-apply %d W\n", gTarget);
    return true;
}

void dev_bague_VegaPPT::stop(IOService *provider)
{
    if (gNotifier) {
        gNotifier->remove();
        gNotifier = nullptr;
    }
    if (gApplyCall) {
        // thread_call_cancel_wait is not exported to kexts: cancel a pending run,
        // then wait for one that is already executing before our code goes away.
        thread_call_cancel(gApplyCall);
        while (gApplyRunning)
            IOSleep(50);
        thread_call_free(gApplyCall);
        gApplyCall = nullptr;
    }
    sysctl_unregister_oid(&sysctl__debug_vegappt_lasterr);
    sysctl_unregister_oid(&sysctl__debug_vegappt_target);
    sysctl_unregister_oid(&sysctl__debug_vegappt_limit);
    sysctl_unregister_oid(&sysctl__debug_vegappt_power);
    sysctl_unregister_oid(&sysctl__debug_vegappt_resp);
    sysctl_unregister_oid(&sysctl__debug_vegappt);
    if (gLock) {
        IOLockLock(gLock);   // wait for an in-flight transaction
        IOLockUnlock(gLock);
        IOLockFree(gLock);
        gLock = nullptr;
    }
    IOService::stop(provider);
}
