#!/usr/bin/env python3
"""
bagueDEV_Launcher — startet llama-server mit Web-UI + Chat
Nutzung: python3 bagueDEV_Launcher.py
Entwickelt bei bagueDev
  GitHub: https://github.com/bagueDev
  YouTube: https://youtube.com/@bagueDev
"""

import base64
import http.server
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from collections import deque
from pathlib import Path

# ── Konfiguration aus config.json ────────────────────────────
LAUNCHER_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(LAUNCHER_DIR, "config.json")

def _load_config():
    # macOS-Intel-Defaults: llama.cpp in ~/llama.cpp
    home = os.path.expanduser("~")
    defaults = {
        "llama_server": os.path.join(home, "llama.cpp", "build", "bin", "llama-server"),
        "llama_cpp_dir": os.path.join(home, "llama.cpp"),
        "models_dir": os.path.join(home, "AI_Models"),
        "server_host": "127.0.0.1",
        "launcher_port": 9999,
        "server_port": 8080,
    }
    try:
        with open(CONFIG_PATH) as f:
            cfg = json.load(f)
            defaults.update(cfg)
    except FileNotFoundError:
        defaults["_create_config"] = True
    except Exception as e:
        print(f"⚠️  config.json fehlerhaft, nutze Standardpfade: {e}")
    return defaults

_cfg = _load_config()
LLAMA_CPP_DIR = os.path.expanduser(_cfg["llama_cpp_dir"])
VERSION = "2.4.1"
LLAMA_SERVER = os.path.expanduser(_cfg["llama_server"])


def _find_builds():
    """llama.cpp-Builds: der aus config.json plus ~/llama.cpp-new, falls vorhanden.
    In config.json lässt sich die Liste mit "llama_builds": {"Name": "/pfad/llama-server"} ersetzen."""
    if isinstance(_cfg.get("llama_builds"), dict) and _cfg["llama_builds"]:
        items = [(k, os.path.expanduser(v)) for k, v in _cfg["llama_builds"].items()]
    else:
        items = [("Stabil", LLAMA_SERVER)]
        extra = os.path.expanduser("~/llama.cpp-new/build/bin/llama-server")
        if os.path.isfile(extra) and os.path.realpath(extra) != os.path.realpath(LLAMA_SERVER):
            items.append(("Neu (llama.cpp-new)", extra))
    builds = []
    for name, server in items:
        if not os.path.isfile(server):
            continue
        version = ""
        try:
            out = subprocess.run([server, "--version"], capture_output=True, text=True, errors="replace", timeout=15)
            m = re.search(r"\(build (\d+)", out.stdout + out.stderr)
            version = "b" + m.group(1) if m else ""
        except Exception:
            pass
        # Arbeitsordner = llama.cpp-Wurzel (…/build/bin/llama-server -> drei Ebenen hoch)
        root = os.path.dirname(os.path.dirname(os.path.dirname(server)))
        bindir = os.path.dirname(os.path.realpath(server))
        # RPC: als eigene Bibliothek (BUILD_SHARED_LIBS) oder am mitgebauten RPC-Server erkennbar
        rpc = any(n.startswith("libggml-rpc") or n in ("ggml-rpc-server", "rpc-server")
                  for n in (os.listdir(bindir) if os.path.isdir(bindir) else []))
        builds.append({"name": name, "server": server, "version": version, "root": root, "rpc": rpc})
    return builds


BUILDS = _find_builds()


def _tilde(path):
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path == home or path.startswith(home + os.sep) else path


def _write_initial_config():
    """Erster Start ohne config.json: Datei mit den gefundenen Builds anlegen, damit
    alle Pfade an einer sichtbaren Stelle stehen und dort angepasst werden können."""
    cfg = {
        "llama_builds": {b["name"]: _tilde(b["server"]) for b in BUILDS} or {"Stabil": _tilde(LLAMA_SERVER)},
        "models_dir": [_tilde(os.path.expanduser(d)) for d in
                       (_cfg["models_dir"] if isinstance(_cfg["models_dir"], list) else [_cfg["models_dir"]])],
        "server_host": _cfg["server_host"],
        "launcher_port": _cfg["launcher_port"],
        "server_port": _cfg["server_port"],
    }
    try:
        with open(CONFIG_PATH, "x") as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)
            f.write("\n")
        print(f"ℹ️  config.json angelegt: {CONFIG_PATH}")
        print("   Dort stehen llama.cpp-Builds, Modellordner und Ports – Änderungen gelten nach Neustart.")
    except OSError as e:
        print(f"⚠️  config.json konnte nicht angelegt werden: {e}")


if _cfg.get("_create_config"):
    _write_initial_config()


def _build_for(name):
    for b in BUILDS:
        if b["name"] == name:
            return b
    return BUILDS[0] if BUILDS else {"name": "", "server": LLAMA_SERVER, "version": "", "root": LLAMA_CPP_DIR}
_raw_models = _cfg["models_dir"]
DEFAULT_MODELS = [os.path.expanduser(d) for d in (_raw_models if isinstance(_raw_models, list) else [_raw_models])]
SERVER_HOST = _cfg["server_host"]
LAUNCHER_PORT = _cfg["launcher_port"]
SERVER_PORT = _cfg["server_port"]
ALLOWED_ORIGINS = {
    "http://localhost:%d" % LAUNCHER_PORT,
    "http://127.0.0.1:%d" % LAUNCHER_PORT,
}
# ──────────────────────────────────────────────────────────────

def _is_origin_allowed(handler):
    origin = handler.headers.get("Origin", "")
    if not origin:
        ref = handler.headers.get("Referer", "")
        if not ref:
            return True
        origin = ref.split("/", 3)[:3]
        origin = "/".join(origin) if len(origin) == 3 else ""
        if not origin:
            return True
    return origin in ALLOWED_ORIGINS

def _cors_headers(handler):
    origin = handler.headers.get("Origin", "")
    if origin in ALLOWED_ORIGINS:
        handler.send_header("Access-Control-Allow-Origin", origin)
        handler.send_header("Vary", "Origin")

server_process = None
_current_model = ""
proc_lock = threading.Lock()
# Helper-Rolle: ggml-rpc-server stellt die Vega einem anderen Rechner (Host) zur Verfügung
helper_process = None
_helper_info = {}
RPC_DEFAULT_PORT = 50052
# Server-Log: ein Reader-Thread leert stderr laufend (sonst blockiert llama-server,
# sobald der Pipe-Puffer voll ist); /api/status liefert die neuen Zeilen aus.
log_buffer = deque(maxlen=500)
log_pending = deque(maxlen=200)


def _note(msg):
    """Hinweis des Launchers: in die Live-Anzeige und ins gespeicherte Log (/api/logs)."""
    log_buffer.append(msg)
    log_pending.append(msg)


def _drain_stderr(proc):
    try:
        for raw in iter(proc.stderr.readline, b""):
            line = raw.decode(errors="replace").rstrip()
            if line:
                log_buffer.append(line)
                log_pending.append(line)
    except Exception:
        pass


def _stop_process(proc, timeout=5):
    """Beendet einen Prozess sauber, nach Timeout hart (keine Zombies)."""
    if proc and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def foreign_llama_server(port):
    """llama-server auf dem Port, der nicht von diesem Launcher gestartet wurde (z. B. verwaist, weil
    der Launcher hart beendet wurde): {'pid': …, 'model': 'datei.gguf'} oder None."""
    try:
        pids = subprocess.run(["lsof", "-tnP", f"-iTCP:{port}", "-sTCP:LISTEN"],
                              capture_output=True, text=True, timeout=3).stdout.split()
    except Exception:
        return None
    for pid in pids:
        try:
            cmd = subprocess.run(["ps", "-o", "command=", "-p", pid],
                                 capture_output=True, text=True, timeout=3).stdout.strip()
        except Exception:
            continue
        args = cmd.split()
        if not args or os.path.basename(args[0]) != "llama-server":
            continue
        model = ""
        m = re.search(r"(?:^|\s)(?:-m|--model)\s+(.+?\.gguf)(?=\s+-|$)", cmd)
        if m:
            model = os.path.basename(m.group(1))
        elif "--models-dir" in args:
            model = "Router-Modus"
        return {"pid": int(pid), "model": model}
    return None


def stop_foreign(pid, timeout=5):
    """Fremden llama-server beenden (nur nach Prüfung durch foreign_llama_server)."""
    try:
        os.kill(pid, signal.SIGTERM)
        for _ in range(timeout * 10):
            time.sleep(0.1)
            os.kill(pid, 0)
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except PermissionError:
        return False
    return True


# ── RPC: Helper (ggml-rpc-server) und Host (--rpc) ────────────
_RPC_ADDR_RE = re.compile(r"^[A-Za-z0-9.\-]+:\d{1,5}$")


def rpc_server_binary(build):
    """RPC-Server aus demselben Build (heißt seit ~b13000 ggml-rpc-server, vorher rpc-server)."""
    bindir = os.path.dirname(os.path.realpath(build["server"]))
    for name in ("ggml-rpc-server", "rpc-server"):
        cand = os.path.join(bindir, name)
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def rpc_addresses(raw):
    """Liste 'host:port' aus Text oder Liste; ohne Port gilt 50052. Ungültiges fällt weg."""
    items = raw if isinstance(raw, list) else re.split(r"[\s,;]+", str(raw or ""))
    out = []
    for it in items:
        it = str(it).strip()
        if not it:
            continue
        if ":" not in it:
            it += f":{RPC_DEFAULT_PORT}"
        if _RPC_ADDR_RE.match(it) and it not in out:
            out.append(it)
    return out


def tcp_reachable(addr, timeout=2.0):
    import socket
    host, port = addr.rsplit(":", 1)
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def rpc_check(servers, build):
    """Erreichbarkeit und Speicher jedes Helpers (über llama-server --list-devices)."""
    res = [{"addr": a, "ok": False, "total_mb": None, "free_mb": None, "error": ""} for a in servers]
    reachable = []
    for r in res:
        if tcp_reachable(r["addr"]):
            reachable.append(r["addr"])
        else:
            r["error"] = "nicht erreichbar"
    if reachable:
        try:
            p = subprocess.run([build["server"], "--rpc", ",".join(reachable), "--list-devices"],
                               capture_output=True, text=True, errors="replace", timeout=30)
            out = p.stdout + p.stderr
        except (subprocess.TimeoutExpired, OSError) as e:
            out = ""
            for r in res:
                if r["addr"] in reachable:
                    r["error"] = "keine Antwort (" + type(e).__name__ + ")"
        for r in res:
            if r["addr"] not in reachable or r["error"]:
                continue
            m = re.search(r"RPC\d+:\s*" + re.escape(r["addr"]) + r"\s*\((\d+) MiB,\s*(\d+) MiB free\)", out)
            if m:
                r.update(ok=True, total_mb=int(m.group(1)), free_mb=int(m.group(2)))
            elif re.search(r"handshake failed for " + re.escape(r["addr"]), out):
                # Port offen, aber keine Antwort: RPC-Server hängt oder ist noch mit einem anderen Host verbunden
                r["error"] = "Port offen, aber kein Handshake – ggml-rpc-server auf dem Helper neu starten"
            elif "version" in out.lower() and "mismatch" in out.lower():
                r["error"] = "andere llama.cpp-Version als der Host"
            else:
                r["error"] = "antwortet nicht als RPC-Server (andere llama.cpp-Version?)"
    return res


def _default_iface():
    try:
        out = subprocess.run(["route", "-n", "get", "default"], capture_output=True, text=True, timeout=3).stdout
        m = re.search(r"interface:\s*(\S+)", out)
        return m.group(1) if m else None
    except (subprocess.TimeoutExpired, OSError):
        return None


_wifi_devs = None


def _is_wifi(iface):
    global _wifi_devs
    if _wifi_devs is None:
        _wifi_devs = set()
        try:
            out = subprocess.run(["networksetup", "-listallhardwareports"],
                                 capture_output=True, text=True, timeout=5).stdout
            for block in out.split("\n\n"):
                if re.search(r"Hardware Port:\s*(Wi-Fi|WLAN|AirPort)", block):
                    m = re.search(r"Device:\s*(\S+)", block)
                    if m:
                        _wifi_devs.add(m.group(1))
        except (subprocess.TimeoutExpired, OSError):
            pass
    return iface in _wifi_devs


def lan_address():
    """(Interface, IPv4) der Standardroute, z. B. ('en1', '192.168.1.20')."""
    iface = _default_iface()
    if not iface:
        return None, None
    try:
        ip = subprocess.run(["ipconfig", "getifaddr", iface], capture_output=True, text=True,
                            timeout=3).stdout.strip() or None
    except (subprocess.TimeoutExpired, OSError):
        ip = None
    return iface, ip


_net_prev = {}


def net_rate(iface):
    """Empfangen/Senden in KB/s seit dem letzten Aufruf (netstat -ib)."""
    if not iface:
        return None
    try:
        out = subprocess.run(["netstat", "-ib", "-I", iface], capture_output=True, text=True, timeout=3).stdout
    except (subprocess.TimeoutExpired, OSError):
        return None
    lines = out.strip().splitlines()
    if len(lines) < 2:
        return None
    head, row = lines[0].split(), lines[1].split()
    try:
        rx, tx = int(row[head.index("Ibytes")]), int(row[head.index("Obytes")])
    except (ValueError, IndexError):
        return None
    now = time.time()
    prev = _net_prev.get(iface)
    _net_prev[iface] = (now, rx, tx)
    if not prev or now - prev[0] <= 0:
        return {"rx_kbs": 0, "tx_kbs": 0}
    dt = now - prev[0]
    return {"rx_kbs": round((rx - prev[1]) / 1024 / dt), "tx_kbs": round((tx - prev[2]) / 1024 / dt)}


def helper_peers(pid):
    """IP-Adressen der Hosts, die gerade mit dem RPC-Server verbunden sind."""
    try:
        out = subprocess.run(["lsof", "-nP", "-a", "-p", str(pid), "-iTCP", "-sTCP:ESTABLISHED", "-Fn"],
                             capture_output=True, text=True, timeout=3).stdout
    except (subprocess.TimeoutExpired, OSError):
        return []
    peers = []
    for line in out.splitlines():
        m = re.match(r"n.*->\[?([0-9a-fA-F.:]+?)\]?:\d+$", line)
        if m and m.group(1) not in peers:
            peers.append(m.group(1))
    return peers


def is_network_path(path):
    """Liegt die Datei auf einem Netzlaufwerk (SMB/AFP/NFS/WebDAV)? Laden dauert dann deutlich länger."""
    try:
        out = subprocess.run(["mount"], capture_output=True, text=True, timeout=3).stdout
    except (subprocess.TimeoutExpired, OSError):
        return False
    best, kind = "", ""
    for line in out.splitlines():
        m = re.match(r".+? on (.+) \((\w+)", line)
        if m and (path == m.group(1) or path.startswith(m.group(1).rstrip("/") + "/")) and len(m.group(1)) > len(best):
            best, kind = m.group(1), m.group(2)
    return kind in ("smbfs", "afpfs", "nfs", "webdav")


# ── macOS: AMD-eGPU erkennen und auslesen ─────────────────────
def _ioreg_accelerators():
    """IOAccelerator-Einträge (Klasse + PerformanceStatistics) aus ioreg."""
    try:
        out = subprocess.run(["ioreg", "-r", "-d", "1", "-c", "IOAccelerator"],
                             capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return []
    entries = []
    for block in out.split("+-o ")[1:]:
        cls = re.search(r'"IOClass" = "([^"]+)"', block)
        stats = {}
        m = re.search(r'"PerformanceStatistics" = \{(.*?)\}', block, re.S)
        if m:
            for k, v in re.findall(r'"([^"]+)"=(-?\d+)', m.group(1)):
                stats[k] = int(v)
        entries.append({"class": cls.group(1) if cls else "", "stats": stats})
    return entries


def _amd_accelerator():
    for e in _ioreg_accelerators():
        c = e["class"].lower()
        if "amd" in c or "radeon" in c or "vega" in c:
            return e
    return None


_gpu_cache = {"t": 0.0, "val": False}


def has_amd_gpu(max_age=15):
    """Wie _detect_amd_gpu, aber gecacht (system_profiler braucht mehrere Sekunden)."""
    now = time.monotonic()
    if now - _gpu_cache["t"] > max_age:
        _gpu_cache["val"] = _detect_amd_gpu()
        _gpu_cache["t"] = now
    return _gpu_cache["val"]


def _detect_amd_gpu():
    """True, wenn eine AMD/Radeon-GPU (z. B. Vega 56/64 als eGPU) erkannt wird."""
    if _amd_accelerator():
        return True
    try:
        out = subprocess.run(["system_profiler", "SPDisplaysDataType"],
                             capture_output=True, text=True, errors="replace", timeout=8).stdout
        return "AMD" in out or "Radeon" in out
    except Exception:
        return False


def _first(stats, *keys):
    for k in keys:
        if k in stats:
            return stats[k]
    return None


_vram_cache = {"t": 0.0, "val": None}


def amd_vram_total_mb(max_age=30):
    """Gesamt-VRAM der AMD-GPU in MiB aus "VRAM,totalMB" am PCI-Eintrag (Vega 56: 8176).
    "vramFreeBytes" des Treibers ist nicht gesamt minus belegt, sondern schwankt
    (z. B. 3,8 GB frei bei 0,1 GB belegt) – belegt + frei ergab mal 8, mal 4 GB."""
    now = time.monotonic()
    if now - _vram_cache["t"] < max_age:
        return _vram_cache["val"]
    import plistlib

    def walk(nodes):
        for node in nodes:
            yield node
            yield from walk(node.get("IORegistryEntryChildren", []))

    val = None
    try:
        raw = subprocess.run(["ioreg", "-r", "-c", "IOPCIDevice", "-l", "-a"],
                             capture_output=True, timeout=5).stdout
        for dev in walk(plistlib.loads(raw)):
            vid = dev.get("vendor-id")
            mb = dev.get("VRAM,totalMB")
            if isinstance(vid, bytes) and vid[:2] == b"\x02\x10" and mb is not None:
                val = int.from_bytes(mb[:8], "little") if isinstance(mb, bytes) else int(mb)
                break
    except Exception:
        pass
    _vram_cache.update(t=now, val=val)
    return val


def vegappt_status(with_power=True):
    """Werte der optionalen VegaPPT-Kext (sysctl debug.vegappt.*), None ohne Kext.
    power: echte Leistung von der SMU in W; limit: von der SMU übernommenes Limit
    (0 = noch nicht gesetzt); target: Limit, das die Kext beim Einstecken setzt (0 = aus)."""
    limit = _sysctl_int("debug.vegappt.limit")
    if limit is None:
        return None
    return {"power": _sysctl_int("debug.vegappt.power") if with_power else None, "limit": limit,
            "target": _sysctl_int("debug.vegappt.target") or 0}


def mac_sensors():
    """GPU-Werte der AMD-eGPU aus ioreg; welche Felder es gibt, hängt vom Treiber ab.
    Die Leistung kommt von VegaPPT, falls installiert: macOS' "Total Power(W)" ist unter
    Last um ein Vielfaches zu hoch und taugt nur als grober Anhaltspunkt."""
    data = {"ok": True, "gpu": None, "cpu_load": None}
    try:
        load1 = os.getloadavg()[0]
        data["cpu_load"] = round(load1 / CPU_LOGICAL * 100)
    except OSError:
        pass
    data.update(ram_usage())
    acc = _amd_accelerator()
    if not acc:
        return data
    s = acc["stats"]
    used = _first(s, "vramUsedBytes", "inUseVidMemoryBytes")
    free = _first(s, "vramFreeBytes")
    data["gpu"] = {
        "backend": "amd-mac",
        "name": acc["class"],
        "temp": _first(s, "Temperature(C)"),
        "fan": _first(s, "Fan Speed(RPM)"),
        "fan_pct": _first(s, "Fan Speed(%)"),
        "power": _first(s, "Total Power(W)"),
        "util": _first(s, "GPU Activity(%)", "Device Utilization %"),
        "vram_used": round(used / 1048576) if used is not None else None,
        "vram_total": amd_vram_total_mb() or (
            round((used + free) / 1048576) if used is not None and free is not None else None),
        "power_src": "macos",
    }
    ppt = vegappt_status()
    if ppt:
        data["gpu"].update(power=ppt["power"], power_src="smu",
                           power_limit=ppt["limit"], power_target=ppt["target"])
    return data


_GGUF_FIXED = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f", 7: "<?",
               10: "<Q", 11: "<q", 12: "<d"}
_gguf_cache = {}


def gguf_metadata(path):
    """Alle einfachen Werte aus dem GGUF-Kopf (Zahlen, Strings bis 64 KB); Arrays wie die
    Tokenizer-Listen werden übersprungen. Gelesen wird nur der Kopf, nicht die Gewichte.
    Ergebnis gecacht nach Pfad, Änderungszeit und Größe; {} bei Fehlern."""
    import struct
    try:
        st = os.stat(path)
    except OSError:
        return {}
    key = (path, st.st_mtime, st.st_size)
    if key in _gguf_cache:
        return _gguf_cache[key]

    def rd(f, fmt):
        size = struct.calcsize(fmt)
        data = f.read(size)
        if len(data) != size:
            raise ValueError("GGUF-Kopf unvollständig")
        return struct.unpack(fmt, data)[0]

    def value(f, vtype):
        if vtype in _GGUF_FIXED:
            return rd(f, _GGUF_FIXED[vtype])
        if vtype == 8:
            n = rd(f, "<Q")
            if n > 1 << 16:
                f.seek(n, 1)
                return None
            return f.read(n).decode("utf-8", errors="replace")
        if vtype == 9:
            etype, count = rd(f, "<I"), rd(f, "<Q")
            if etype in _GGUF_FIXED:
                f.seek(struct.calcsize(_GGUF_FIXED[etype]) * count, 1)
            elif etype == 8:
                for _ in range(count):
                    f.seek(rd(f, "<Q"), 1)
            else:
                for _ in range(count):
                    value(f, etype)
            return None
        raise ValueError(f"Unbekannter GGUF-Typ {vtype}")

    meta = {}
    try:
        with open(path, "rb", buffering=1 << 20) as f:
            if f.read(4) != b"GGUF" or rd(f, "<I") < 2:
                return {}
            rd(f, "<Q")                                     # Anzahl Tensoren
            for _ in range(min(rd(f, "<Q"), 4096)):
                n = rd(f, "<Q")
                if n > 1 << 16:
                    raise ValueError("Schlüssel zu lang")
                name = f.read(n).decode("utf-8", errors="replace")
                v = value(f, rd(f, "<I"))
                if v is not None:
                    meta[name] = v
    except (OSError, ValueError, struct.error):
        return {}
    _gguf_cache[key] = meta
    return meta


def gguf_architecture(path):
    """general.architecture aus dem GGUF-Kopf (z. B. 'gemma4'), None bei Fehlern.
    Nötig, weil Finetunes wie 'NVIDIA-Nemotron-…-E4B' intern Gemma sind."""
    arch = gguf_metadata(path).get("general.architecture") if path else None
    return arch.lower() if isinstance(arch, str) else None


# Empfohlene Sampling-Werte des Modellherstellers. llama-server übernimmt sie selbst, solange
# keine eigenen Werte übergeben werden (Preset "Default") – der Launcher zeigt sie nur an.
GGUF_SAMPLING = {
    "general.sampling.temp": "temp",
    "general.sampling.top_p": "top_p",
    "general.sampling.top_k": "top_k",
    "general.sampling.min_p": "min_p",
    "general.sampling.penalty_repeat": "repeat_penalty",
}


def template_for_arch(arch):
    """Passende Fix-Vorlage aus der Architektur im GGUF: '' = Vorlage aus dem GGUF (--jinja)."""
    arch = arch or ""
    if arch.startswith("gemma4"):
        return "gemma"
    if arch.startswith("qwen3"):          # qwen3, qwen3moe, qwen35, qwen3vl …
        return "qwen"
    if arch in ("gpt-oss", "gptoss"):
        return "gptoss"
    return ""


def model_info(path):
    """Kurzinfo für den Launcher: Architektur, vorgeschlagene Vorlage, Sampling-Empfehlung, MoE."""
    meta = gguf_metadata(path)
    arch = (meta.get("general.architecture") or "").lower()
    sampling = {}
    for key, name in GGUF_SAMPLING.items():
        v = meta.get(key)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            sampling[name] = int(v) if name == "top_k" else round(float(v), 3)
    experts = meta.get(f"{arch}.expert_count") if arch else None
    return {
        "ok": bool(meta),
        "arch": arch or None,
        "name": meta.get("general.name"),
        "template": template_for_arch(arch),
        "sampling": sampling,
        "layers": meta.get(f"{arch}.block_count") if arch else None,
        "ctx_train": meta.get(f"{arch}.context_length") if arch else None,
        "experts": experts if isinstance(experts, int) and experts > 0 else None,
        "experts_used": meta.get(f"{arch}.expert_used_count") if arch else None,
    }


# ── Speicher-Prognose vor dem Laden (llama-fit-params) ────────
# Idee aus JARVIS-Edition (fit_check.py): llama.cpp rechnet mit seiner eigenen Logik einen
# Trockenlauf ohne die Gewichte zu laden und berücksichtigt Kontext, KV-Cache-Typ, Flash Attention,
# Batch-Größen, -ngl und --n-cpu-moe. Auf der Vega gemessen: 0,8 s (E4B) bis 7 s (26B-MoE-Vorschlag).
FIT_TIMEOUT = 90
FIT_MARGIN_MB = 1024        # Reserve wie llama.cpp (--fit-target)
FIT_RAM_WARN = 0.85
_fit_lock = threading.Lock()
_FIT_DEVICE_RE = re.compile(
    r"\|\s+-\s+(?P<name>.+?)\s+\|\s*(?P<total>-?\d+)\s*=\s*(?P<free>-?\d+)\s*\+\s*\(\s*(?P<self>-?\d+)\s*="
    r"\s*(?P<model>-?\d+)\s*\+\s*(?P<context>-?\d+)\s*\+\s*(?P<compute>-?\d+)\s*\)")
_FIT_HOST_RE = re.compile(
    r"\|\s+-\s+Host\s+\|\s*(?P<self>-?\d+)\s*=\s*(?P<model>-?\d+)\s*\+\s*(?P<context>-?\d+)\s*\+"
    r"\s*(?P<compute>-?\d+)")


def fit_params_binary(build):
    """llama-fit-params aus demselben Build wie llama-server (Prognosen unterscheiden sich je Build)."""
    cand = os.path.join(os.path.dirname(os.path.realpath(build["server"])), "llama-fit-params")
    return cand if os.path.isfile(cand) and os.access(cand, os.X_OK) else None


def _fit_breakdown(text):
    """Erste "memory breakdown"-Tabelle aus der Ausgabe = Prognose für genau diese Einstellungen."""
    devices, host, started = [], None, False
    for line in text.splitlines():
        if "memory breakdown" in line:
            if started:
                break
            started = True
            continue
        if not started:
            continue
        m = _FIT_HOST_RE.search(line)
        if m:
            host = {k: int(v) for k, v in m.groupdict().items()}
            break
        m = _FIT_DEVICE_RE.search(line)
        if m:
            d = m.groupdict()
            devices.append({"name": d.pop("name"), **{k: int(v) for k, v in d.items()}})
    if not devices and host is None:
        return None
    return {"devices": devices, "host": host or {"self": 0, "model": 0, "context": 0, "compute": 0}}


def _fit_suggestion(stdout, stderr):
    """Vorschlag aus einem Lauf ohne -ngl: GPU-Layer und (MoE) Zahl der Layer mit Experten im RAM."""
    m = re.search(r"-ngl\s+(\d+)", stdout or "")
    if not m:
        return None
    sug = {"ngl": int(m.group(1)), "n_cpu_moe": None, "vram_mb": None}
    moe_layers = set(re.findall(r"blk\\\.(\d+)\\\.", stdout or ""))
    if moe_layers:
        sug["n_cpu_moe"] = len(moe_layers)
    last = re.findall(r"(\d+) layers(?: \(\s*(\d+) overflowing\))?,\s+(-?\d+) MiB used", stderr or "")
    if last:
        sug["vram_mb"] = int(last[-1][2])
    return sug


def _fit_base(binary, p, amd_dev):
    """Gemeinsame Argumente für llama-fit-params (Prognose und Verteilung): Modell, Kontext, Cache,
    Geräte (Vega + RPC-Helper)."""
    base = [binary, "-m", p["model"], "-c", str(p["ctx"]), "-ctk", p["cache_k"], "-ctv", p["cache_v"],
            "-fa", p["flash_attn"], "-b", str(p["batch"]), "-ub", str(p["ubatch"])]
    rpc = p.get("rpc") or []
    devs_list = ([amd_dev] if amd_dev else []) + [f"RPC{i}" for i in range(len(rpc))]
    if rpc:
        base += ["--rpc", ",".join(rpc)]          # vor -dev, sonst gibt es RPC0 noch nicht
    base += ["-dev", ",".join(devs_list)] if devs_list else ["-dev", "none"]
    return base, devs_list


def vega_first_split(binary, p, amd_dev):
    """--tensor-split, das die Vega zuerst füllt (bis auf FIT_MARGIN_MB Reserve) und nur den Rest
    nach freiem Speicher auf die Helper legt. llama.cpp selbst verteilt nach freiem Speicher – ein
    M4 mit 12 GB bekäme mehr als die Vega mit 8 GB, obwohl die Vega die dreifache Bandbreite hat.
    Rückgabe: Liste mit Anteilen in Prozent je Gerät (Vega zuerst) oder None."""
    if not (p.get("rpc") and amd_dev):
        return None
    base, _ = _fit_base(binary, p, amd_dev)
    args = base + ["-ngl", str(p["ngl"]), "-fit", "off", "-v"]
    if p.get("n_cpu_moe"):
        args += ["--n-cpu-moe", str(p["n_cpu_moe"])]
    try:
        r = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=FIT_TIMEOUT)
    except (subprocess.TimeoutExpired, OSError):
        return None
    bd = _fit_breakdown(r.stderr)
    if not bd or len(bd["devices"]) < 2:
        return None
    devs = bd["devices"]
    vega, helpers = devs[0], devs[1:]
    layered = sum(d["model"] + d["context"] for d in devs)        # wächst mit den Schichten
    if layered <= 0:
        return None
    cap = min(vega["total"], vega["free"]) - FIT_MARGIN_MB - vega["compute"]
    f = max(0.0, min(1.0, cap / layered))
    free = [max(d["free"], 1) for d in helpers]
    return [round(f * 100, 1)] + [round((1 - f) * 100 * x / sum(free), 1) for x in free]


def fit_check(p):
    """Passt das Modell mit diesen Einstellungen in VRAM und RAM? status: ok / warn / fail.
    p: build, model, ctx, cache_k, cache_v, flash_attn, batch, ubatch, ngl, n_cpu_moe, draft,
    rpc (Helper), dist ("vega" = Vega zuerst füllen, "mem" = llama.cpp nach freiem Speicher)."""
    binary = fit_params_binary(p["build"])
    if not binary:
        return {"available": False,
                "reason": "llama-fit-params fehlt in diesem Build – mit ./update-llama.sh neu bauen"}
    amd_dev = amd_vulkan_device() if has_amd_gpu() else None
    rpc = p.get("rpc") or []
    base, devs_list = _fit_base(binary, p, amd_dev)
    draft_mb = 0
    if p.get("draft") and os.path.isfile(p["draft"]):
        draft_mb = os.path.getsize(p["draft"]) // 1048576 if amd_dev else 0

    with _fit_lock:
        split = vega_first_split(binary, p, amd_dev) if p.get("dist", "vega") == "vega" else None
        if split:
            base += ["-ts", ",".join(str(x) for x in split)]
        args = base + ["-ngl", str(p["ngl"] if devs_list else 0)]
        if p["n_cpu_moe"]:
            args += ["--n-cpu-moe", str(p["n_cpu_moe"])]
        try:
            r = subprocess.run(args + ["-v"], capture_output=True, text=True, errors="replace", timeout=FIT_TIMEOUT)
        except subprocess.TimeoutExpired:
            return {"available": True, "status": "unknown", "error": "Prognose dauerte zu lange"}
        except OSError as e:
            return {"available": False, "reason": f"llama-fit-params nicht startbar: {e}"}
        bd = _fit_breakdown(r.stderr)
        if bd is None:
            tail = (r.stderr or "").strip().splitlines()[-1:] or [""]
            return {"available": True, "status": "unknown", "error": "Keine Prognose: " + tail[0][-200:]}

        status, vram = "ok", None
        devs = bd["devices"]
        if devs:
            need = sum(d["self"] for d in devs) + draft_mb
            # MoltenVK meldet als frei fast immer die Gesamtgröße, auch mit geladenem Modell. Der
            # laufende llama-server wird beim Start ohnehin beendet – gerechnet wird also mit "gesamt".
            total = sum(d["total"] for d in devs)
            free = min(sum(d["free"] for d in devs), total)
            vram = {"need_mb": need, "free_mb": free, "total_mb": total, "draft_mb": draft_mb,
                    "model_mb": sum(d["model"] for d in devs), "context_mb": sum(d["context"] for d in devs),
                    "compute_mb": sum(d["compute"] for d in devs)}
        notes = []
        if devs:
            if need > free:
                # läuft trotzdem: der Treiber lagert den Rest in den Arbeitsspeicher aus (gemessen:
                # Gemma-4-26B, 9,3 GB auf 8 GB, b12849 ~10 t/s) – langsamer, aber kein Abbruch
                status = "warn"
                notes.append(("Mehr als der GPU-Speicher aller Geräte" if rpc else "Mehr als der VRAM der Vega")
                             + " – der Rest läuft über den Arbeitsspeicher (langsamer)")
            elif free - need < FIT_MARGIN_MB:
                status = "warn"
                notes.append("Weniger als 1 GB VRAM-Reserve")
        ram_info = ram_usage()
        ram = None
        if ram_info.get("ram_free") is not None:
            free_ram = ram_info["ram_free"] + (ram_info.get("ram_llama") or 0)
            need_ram = bd["host"]["self"] + (0 if devs else draft_mb)
            ram = {"need_mb": need_ram, "free_mb": free_ram, "model_mb": bd["host"]["model"]}
            if need_ram > free_ram:
                status = "fail"
                notes.append("Mehr als der freie Arbeitsspeicher")
            elif need_ram > free_ram * FIT_RAM_WARN and status == "ok":
                status = "warn"
                notes.append("Wenig freier Arbeitsspeicher übrig")
        res = {"available": True, "status": status, "gpu": bool(devs), "vram": vram, "ram": ram,
               "notes": notes, "suggestion": None, "split": split,
               "devices": [{"name": d["name"], "self_mb": d["self"], "total_mb": d["total"]} for d in devs]
                          if len(devs) > 1 else []}
        if vram and status != "ok":
            # llama.cpp selbst verteilen lassen: ohne -ngl, Reserve inkl. Draft-Modell
            try:
                r2 = subprocess.run(base + ["--fit-target", str(FIT_MARGIN_MB + draft_mb), "-v"],
                                    capture_output=True, text=True, errors="replace", timeout=FIT_TIMEOUT)
                sug = _fit_suggestion(r2.stdout, r2.stderr)
                if sug and sug["vram_mb"] is not None:
                    sug["fits"] = sug["vram_mb"] + draft_mb <= vram["free_mb"]
                res["suggestion"] = sug
            except (subprocess.TimeoutExpired, OSError):
                pass
        return res


_dev_cache = {"t": 0.0, "val": None}


def amd_vulkan_device(max_age=15):
    """Name des Vulkan-Geräts der AMD-GPU laut llama-server (z. B. 'Vulkan1'), sonst None.
    Ohne eGPU ist Vulkan0 die Intel UHD 630 – daher nie blind Vulkan0 nehmen."""
    now = time.monotonic()
    if now - _dev_cache["t"] <= max_age:
        return _dev_cache["val"]
    val = None
    try:
        out = subprocess.run([LLAMA_SERVER, "--list-devices"], capture_output=True,
                             text=True, timeout=20).stdout
        for line in out.splitlines():
            m = re.match(r"\s*(Vulkan\d+):\s*(.*)", line)
            if m and re.search(r"AMD|Radeon|Vega", m.group(2), re.I):
                val = m.group(1)
                break
    except Exception:
        pass
    _dev_cache.update(t=now, val=val)
    return val


def _sysctl_int(name):
    try:
        return int(subprocess.run(["sysctl", "-n", name], capture_output=True, text=True, timeout=3).stdout)
    except Exception:
        return None


CPU_PHYSICAL = _sysctl_int("hw.physicalcpu") or os.cpu_count() or 4
CPU_LOGICAL = _sysctl_int("hw.logicalcpu") or os.cpu_count() or 4


def ram_usage():
    """System-RAM (belegt/gesamt in MiB) und RAM von llama-server, macOS über vm_stat/ps."""
    total = _sysctl_int("hw.memsize")
    res = {"ram_total": round(total / 1048576) if total else None, "ram_used": None,
           "ram_free": None, "ram_llama": None}
    try:
        out = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=3).stdout
        page = int(re.search(r"page size of (\d+)", out).group(1))
        pages = {k.strip(): int(v.strip().rstrip(".")) for k, v in re.findall(r"^([^:]+):\s+(\d+\.?)$", out, re.M)}
        # wie Aktivitätsanzeige: App-Speicher + gesperrt + komprimiert
        used = (pages.get("Anonymous pages", 0) - pages.get("Pages purgeable", 0)
                + pages.get("Pages wired down", 0) + pages.get("Pages occupied by compressor", 0))
        res["ram_used"] = round(used * page / 1048576)
        # verfügbar: frei + inaktiv + spekulativ + entfernbar (macOS gibt das bei Bedarf sofort her)
        avail = (pages.get("Pages free", 0) + pages.get("Pages inactive", 0)
                 + pages.get("Pages speculative", 0) + pages.get("Pages purgeable", 0))
        res["ram_free"] = round(avail * page / 1048576)
    except Exception:
        pass
    proc = server_process
    if proc is not None and proc.poll() is None:
        try:
            rss_kb = int(subprocess.run(["ps", "-o", "rss=", "-p", str(proc.pid)],
                                        capture_output=True, text=True, timeout=3).stdout)
            res["ram_llama"] = round(rss_kb / 1024)
        except Exception:
            pass
    return res



# Verzeichnisliste: Basis aus config.json (models_dir als String oder Liste),
# UI-Zugaben (/api/dirs/add) gelten nur für die laufende Sitzung
models_dirs = []
for _d in DEFAULT_MODELS:
    if Path(_d).exists():
        models_dirs.append(_d)
    else:
        print(f"⚠️  Modellverzeichnis nicht gefunden (übersprungen): {_d}")
if not models_dirs:
    models_dirs = [os.path.join(LAUNCHER_DIR, "models")]

# ── Kokoro-TTS (Gradio auf :7865, immer aktiv) ──────────────────
KOKORO_URL = "http://127.0.0.1:7865"
KOKORO_VOICES = {"am_liam", "af_heart", "af_bella", "bf_emma",
                 "DE Thorsten (m)", "DE Martin (m)", "DE Victoria (w)"}

def _gradio_post(path, payload, timeout=90):
    req = urllib.request.Request(
        KOKORO_URL + path, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())

def _gradio_get(path, timeout=90):
    with urllib.request.urlopen(KOKORO_URL + path, timeout=timeout) as r:
        return r.read()

# ── macOS-Sprachausgabe (say) – offline, ohne Zusatzinstallation ──
# Effekt-/Spaßstimmen von macOS ausblenden, nur normale Sprecher anbieten
_MAC_NOVELTY = {"Albert", "Bad News", "Bahh", "Bells", "Boing", "Bubbles", "Cellos", "Wobble",
                "Fred", "Good News", "Jester", "Organ", "Superstar", "Trinoids", "Whisper",
                "Zarvox", "Junior", "Ralph", "Kathy", "Hysterical", "Deranged", "Pipe Organ"}
_mac_voices_cache = None


def mac_voices():
    """[{'id': 'mac:Anna (Enhanced)', 'name': 'Anna (Enhanced)', 'lang': 'DE'}, …] für de/en-Stimmen."""
    global _mac_voices_cache
    if _mac_voices_cache is not None:
        return _mac_voices_cache
    voices = []
    try:
        out = subprocess.run(["say", "-v", "?"], capture_output=True, text=True, timeout=10).stdout
        for line in out.splitlines():
            m = re.match(r"^(.+?)\s+([a-z]{2}_[A-Z]{2})\s+#", line)
            if not m:
                continue
            name, loc = m.group(1).strip(), m.group(2)
            if loc[:2] not in ("de", "en") or name.split(" (")[0] in _MAC_NOVELTY:
                continue
            if any(v["name"] == name for v in voices):     # macOS listet manche Stimmen doppelt
                continue
            voices.append({"id": "mac:" + name, "name": name, "lang": loc[:2].upper()})
    except Exception:
        pass
    # deutsche Stimmen zuerst, "Enhanced"/"Premium" vor den einfachen
    voices.sort(key=lambda v: (v["lang"] != "DE", "Enhanced" not in v["name"] and "Premium" not in v["name"],
                               v["name"].lower()))
    _mac_voices_cache = voices
    return voices


def mac_tts(text, voice_id):
    """Text -> WAV-Bytes über macOS 'say'. Fehler als ValueError mit deutscher Meldung."""
    import tempfile
    text = (text or "").strip()
    if not text:
        raise ValueError("Kein Text zum Vorlesen.")
    if len(text) > 2000:
        raise ValueError("Text zu lang (max. 2000 Zeichen pro Aufruf).")
    names = {v["id"]: v["name"] for v in mac_voices()}
    if voice_id not in names:
        raise ValueError("Unbekannte Stimme.")
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "tts.wav")
        # Text über stdin, Stimme aus der geprüften Liste -> keine Shell, keine Argument-Injektion
        r = subprocess.run(["say", "-v", names[voice_id], "-o", out, "--file-format=WAVE",
                            "--data-format=LEI16@22050", "-f", "-"],
                           input=text.encode("utf-8"), capture_output=True, timeout=120)
        if r.returncode != 0 or not os.path.isfile(out):
            raise ValueError("macOS-Sprachausgabe fehlgeschlagen.")
        with open(out, "rb") as f:
            return f.read()


def kokoro_available():
    try:
        urllib.request.urlopen(KOKORO_URL + "/", timeout=1)
        return True
    except Exception:
        return False


def kokoro_tts(text, voice="am_liam"):
    """Text -> WAV-Bytes via Kokoro-Gradio. Fehler als deutsche Meldung (ValueError)."""
    text = (text or "").strip()
    if not text:
        raise ValueError("Kein Text zum Vorlesen.")
    if len(text) > 2000:
        raise ValueError("Text zu lang (max. 2000 Zeichen pro Aufruf).")
    if voice not in KOKORO_VOICES:
        raise ValueError("Unbekannte Stimme.")
    lang = "DE" if voice.startswith("DE ") else "EN"
    try:
        ev = _gradio_post("/gradio_api/call/generate",
                           {"data": [text, lang, voice, 1.0, False, "wav", ""]})
        event_id = ev.get("event_id", "")
        if not event_id:
            raise ValueError("Keine Event-ID vom Kokoro-Server.")
    except ValueError:
        raise
    except Exception:
        raise ValueError("Kokoro-Server läuft nicht (:7865).")
    def _audio_url(obj):
        if isinstance(obj, dict):
            if obj.get("url"):
                return obj["url"]
            if obj.get("path"):
                return "/gradio_api/file=" + str(obj["path"])
        if isinstance(obj, (list, tuple)):
            for item in obj:
                found = _audio_url(item)
                if found:
                    return found
        return None

    audio_url = None
    try:
        raw = _gradio_get("/gradio_api/call/generate/" + event_id)
    except Exception:
        raise ValueError("Kokoro-Server antwortet nicht (:7865).")
    for line in raw.decode(errors="replace").splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        try:
            msg = json.loads(line[5:].strip())
        except:
            continue
        if isinstance(msg, dict) and msg.get("msg") == "process_completed":
            audio_url = _audio_url(msg.get("output", {}).get("data", []))
        else:
            audio_url = _audio_url(msg)
        if audio_url:
            break
    if not audio_url:
        raise ValueError("Keine Audio-Datei vom Kokoro-Server erhalten.")
    try:
        if audio_url.startswith("http"):
            with urllib.request.urlopen(audio_url, timeout=30) as r:
                return r.read()
        if not audio_url.startswith("/"):
            audio_url = "/" + audio_url
        return _gradio_get(audio_url, timeout=30)
    except Exception:
        raise ValueError("Audio-Datei konnte nicht geladen werden.")

HTML_LAUNCHER = r"""<!DOCTYPE html>
<html lang="de">
<head>
<meta charset="UTF-8">
<title>bagueDev Community Launcher</title>
<link rel="icon" type="image/png" href="data:image/png;base64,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">

<style>
  :root {
    --bg:#0a0a0f;--surface:#111118;--border:#1e1e2e;
    --accent:#ff6b35;--accent2:#e040fb;--text:#e8e8f0;
    --muted:#555570;--green:#00e5a0;
    --mono: monospace;--sans: sans-serif;
  }
  *{margin:0;padding:0;box-sizing:border-box;}
  body{background:var(--bg);color:var(--text);font-family:var(--mono);
       min-height:100vh;display:flex;flex-direction:column;align-items:center;
       padding:40px 20px;}
  h1{font-family:var(--sans);font-size:1.6rem;font-weight:800;
     color:var(--accent);margin-bottom:4px;letter-spacing:-0.02em;}
  h1 span{color:var(--text);}
  .sub{font-size:0.7rem;color:var(--muted);margin-bottom:32px;letter-spacing:0.08em;text-transform:uppercase;}
  .card{background:var(--surface);border:1px solid var(--border);border-radius:10px;
        padding:24px;width:100%;max-width:640px;margin-bottom:16px;}
  .section-title{font-size:0.65rem;text-transform:uppercase;letter-spacing:0.12em;
                 color:var(--muted);margin-bottom:12px;}

  /* Verzeichnis-Manager */
  .dir-list{display:flex;flex-direction:column;gap:6px;margin-bottom:10px;}
  .dir-item{display:flex;align-items:center;gap:8px;padding:7px 10px;
            border-radius:5px;border:1px solid var(--border);background:var(--bg);}
  .dir-path{font-size:0.72rem;flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--muted);}
  .dir-remove{background:transparent;border:none;color:var(--muted);cursor:pointer;
              font-size:0.9rem;padding:0 4px;height:auto;min-width:0;
              transition:color .15s;}
  .dir-remove:hover{color:var(--accent);}
  .dir-add-row{display:flex;gap:6px;}
  .dir-input{flex:1;background:var(--bg);border:1px solid var(--border);border-radius:4px;
             color:var(--text);font-family:var(--mono);font-size:0.75rem;
             padding:7px 10px;outline:none;transition:border-color .2s;}
  .dir-input:focus{border-color:var(--accent);}
  .dir-input::placeholder{color:var(--muted);}
  .btn-add{background:var(--accent);color:#000;border:none;border-radius:4px;
           padding:7px 14px;font-family:var(--sans);font-weight:700;font-size:0.75rem;
           cursor:pointer;white-space:nowrap;height:auto;letter-spacing:.03em;}
  .btn-add:hover{opacity:.85;}
  .btn-browse{background:transparent;color:var(--text);border:1px solid var(--border);border-radius:4px;
              padding:7px 12px;font-family:var(--sans);font-weight:600;font-size:0.75rem;
              cursor:pointer;white-space:nowrap;height:auto;}
  .btn-browse:hover{border-color:var(--accent);color:var(--accent);}
  .browse-overlay{display:none;position:fixed;inset:0;z-index:1000;background:rgba(0,0,0,.65);
                  align-items:center;justify-content:center;padding:16px;}
  .browse-overlay.open{display:flex;}
  .browse-modal{background:var(--surface);border:1px solid var(--border);border-radius:8px;
                width:min(560px,100%);max-height:80vh;display:flex;flex-direction:column;overflow:hidden;}
  .browse-head{padding:12px 14px;border-bottom:1px solid var(--border);display:flex;align-items:center;gap:8px;}
  .browse-title{font-size:0.8rem;font-weight:700;flex:1;}
  .browse-close{background:transparent;border:none;color:var(--muted);cursor:pointer;font-size:1rem;padding:0 4px;height:auto;min-width:0;}
  .browse-close:hover{color:var(--accent);}
  .browse-roots{display:flex;gap:6px;flex-wrap:wrap;padding:8px 14px 0;}
  .browse-root{background:var(--bg);border:1px solid var(--border);border-radius:4px;color:var(--muted);
               font-size:0.68rem;padding:3px 8px;cursor:pointer;height:auto;}
  .browse-root:hover{border-color:var(--accent);color:var(--accent);}
  .browse-path{padding:8px 14px 2px;font-family:var(--mono);font-size:0.72rem;color:var(--text);word-break:break-all;}
  .browse-info{padding:0 14px 8px;font-size:0.65rem;color:var(--muted);}
  .browse-list{overflow-y:auto;border-top:1px solid var(--border);flex:1;min-height:120px;}
  .browse-item{display:flex;align-items:center;gap:8px;width:100%;text-align:left;background:transparent;
               border:none;border-bottom:1px solid var(--border);color:var(--text);font-size:0.75rem;
               padding:8px 14px;cursor:pointer;height:auto;border-radius:0;}
  .browse-item:hover{background:var(--bg);}
  .browse-item .cnt{margin-left:auto;font-size:0.65rem;color:var(--green);}
  .browse-item.file{color:var(--accent2);}
  .browse-item.file .cnt{color:var(--muted);}
  .browse-empty{padding:14px;font-size:0.72rem;color:var(--muted);}
  .browse-foot{padding:10px 14px;border-top:1px solid var(--border);display:flex;justify-content:flex-end;gap:8px;}

  .egpu-panel{display:flex;align-items:center;gap:10px;padding:10px 14px;background:var(--bg);
              border:1px solid var(--border);border-radius:7px;}
  .egpu-label{font-size:0.75rem;flex:1;color:var(--muted);}
  .egpu-label.running{color:var(--green);}
  .egpu-label.warn{color:var(--accent);}
  .fit-box{font-size:0.72rem;line-height:1.55;padding:10px 12px;border:1px solid var(--border);
           border-radius:6px;background:var(--bg);color:var(--text);}
  .fit-box .muted{color:var(--muted);}
  .fit-status{font-weight:700;margin-bottom:4px;}
  .fit-status.ok{color:var(--green);} .fit-status.warn{color:#f2b33d;} .fit-status.fail{color:#ff5c5c;}
  .fit-bar{height:6px;border-radius:3px;background:var(--border);overflow:hidden;margin:4px 0 2px;}
  .fit-bar div{height:100%;border-radius:3px;background:var(--green);}
  .fit-bar.warn div{background:#f2b33d;} .fit-bar.fail div{background:#ff5c5c;}
  .fit-sug{margin-top:6px;padding-top:6px;border-top:1px solid var(--border);}
  .fit-sug button{margin-left:8px;padding:3px 10px;font-size:0.7rem;border-radius:5px;cursor:pointer;
                  background:var(--accent);color:#000;border:none;font-family:var(--mono);}
  .gguf-hint{font-size:0.65rem;color:var(--muted);margin-top:4px;}
  .egpu-gpu{font-size:0.65rem;color:var(--muted);margin-top:8px;}
  .egpu-gpu.ok{color:var(--green);}
  .egpu-warn{font-size:0.68rem;color:var(--accent);margin-top:8px;display:none;}
  .model-list{display:flex;flex-direction:column;gap:6px;max-height:260px;overflow-y:auto;
              scrollbar-width:thin;scrollbar-color:var(--border) transparent;}
  .model-item{display:flex;align-items:center;gap:10px;padding:10px 12px;
              border-radius:6px;border:1px solid var(--border);cursor:pointer;
              transition:border-color .15s,background .15s;}
  .model-item:hover{background:var(--border);}
  .model-item.selected{border-color:var(--accent);background:rgba(255,107,53,.08);}
  .model-name{font-size:0.8rem;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
  .model-dir{font-size:0.6rem;color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
  .model-size{font-size:0.65rem;color:var(--muted);flex-shrink:0;}

  .options{display:grid;grid-template-columns:1fr 1fr 1fr;gap:10px;margin-top:12px;}
  .options>*{min-width:0;}
  .opt-group{display:flex;flex-direction:column;gap:4px;}
  .opt-label{font-size:0.65rem;color:var(--muted);text-transform:uppercase;letter-spacing:.06em;}
  .opt-input{background:var(--bg);border:1px solid var(--border);border-radius:4px;
             color:var(--text);font-family:var(--mono);font-size:0.8rem;
             padding:7px 10px;outline:none;transition:border-color .2s;width:100%;}
  .opt-input:focus{border-color:var(--accent);}
  .btn-row{display:flex;gap:8px;margin-top:16px;}
  button{border:none;border-radius:7px;padding:10px 20px;font-family:var(--sans);
         font-weight:700;font-size:0.8rem;cursor:pointer;
         transition:opacity .2s,transform .1s;letter-spacing:.03em;}
  button:active{transform:scale(.97);}
  button:disabled{opacity:.3;cursor:not-allowed;}
  .btn-start{background:var(--green);color:#000;flex:1;}
  .btn-stop{background:var(--accent);color:#000;}
  .btn-chat{background:var(--accent2);color:#000;}
  .btn-llama{background:#60a5fa;color:#000;}
  .btn-reload{background:transparent;color:var(--muted);border:1px solid var(--border);
              font-family:var(--mono);font-weight:400;font-size:0.75rem;}
  .status-bar{display:flex;align-items:center;gap:10px;padding:12px 16px;
              background:var(--bg);border:1px solid var(--border);border-radius:7px;
              margin-top:4px;}
  .dot{width:8px;height:8px;border-radius:50%;background:var(--muted);flex-shrink:0;transition:background .3s;}
  .dot.running{background:var(--green);box-shadow:0 0 8px var(--green);}
  .dot.error{background:var(--accent);box-shadow:0 0 8px var(--accent);}
  .status-txt{font-size:0.75rem;color:var(--muted);flex:1;}
  .status-txt.running{color:var(--green);}
  .status-txt.error{color:var(--accent);}
  .log{background:var(--bg);border:1px solid var(--border);border-radius:6px;
       padding:12px;font-size:0.7rem;line-height:1.7;color:var(--muted);
       max-height:160px;overflow-y:auto;white-space:pre-wrap;word-break:break-all;
       scrollbar-width:thin;scrollbar-color:var(--border) transparent;margin-top:8px;}
  .cmd-preview{font-size:0.68rem;color:var(--muted);background:var(--bg);
               border:1px solid var(--border);border-radius:6px;padding:10px 12px;
               margin-top:10px;white-space:pre-wrap;word-break:break-all;line-height:1.6;}
  .cmd-preview span{color:var(--accent2);}

  /* Aufklappbare Abschnitte */
  details.sec{padding:0;margin-bottom:10px;}
  details.sec>summary{list-style:none;cursor:pointer;display:flex;align-items:center;gap:10px;
                      padding:15px 22px;user-select:none;border-radius:10px;}
  details.sec>summary::-webkit-details-marker{display:none;}
  details.sec>summary::before{content:'▸';color:var(--muted);font-size:.75rem;transition:transform .15s;}
  details.sec[open]>summary::before{transform:rotate(90deg);}
  details.sec>summary:hover{background:rgba(255,255,255,.02);}
  details.sec>summary:hover .section-title{color:var(--text);}
  details.sec>summary .section-title{margin:0;flex-shrink:0;}
  .sec-sum{flex:1;min-width:0;text-align:right;font-size:.7rem;color:var(--text);opacity:.7;
           overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
  .sec-sum.ok{color:var(--green);opacity:1;} .sec-sum.warn{color:var(--accent);opacity:1;}
  details.sec[open] .sec-sum{opacity:.4;}
  .sec-body{padding:2px 22px 20px;}
  .sec-body>.options{margin-top:0;}
  .dep-hidden{display:none !important;}

  /* Aktionsleiste unten */
  .action-bar{position:sticky;bottom:12px;z-index:50;width:100%;max-width:640px;margin-top:6px;
              background:var(--surface);border:1px solid var(--border);border-radius:10px;
              padding:12px 16px;box-shadow:0 10px 30px rgba(0,0,0,.7);}
  .action-top{display:flex;align-items:center;gap:10px;min-width:0;}
  .action-top .status-txt{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0;}
  .action-bar .btn-row{margin-top:10px;}
  .fit-pill{font-size:.68rem;padding:3px 10px;border-radius:999px;border:1px solid var(--border);
            background:var(--bg);color:var(--muted);cursor:pointer;white-space:nowrap;flex-shrink:0;}
  .fit-pill.ok{color:var(--green);border-color:rgba(0,229,160,.35);}
  .fit-pill.warn{color:#f2b33d;border-color:rgba(242,179,61,.4);}
  .fit-pill.fail{color:#ff5c5c;border-color:rgba(255,92,92,.4);}
  /* Rolle Host/Helper */
  .role-bar{width:100%;max-width:640px;display:flex;align-items:center;gap:12px;margin:-14px 0 16px;flex-wrap:wrap;}
  .role-label{font-size:.65rem;text-transform:uppercase;letter-spacing:.12em;color:var(--muted);}
  .role-seg{display:inline-flex;border:1px solid var(--border);border-radius:8px;overflow:hidden;background:var(--surface);}
  .role-seg button{background:transparent;border:0;color:var(--muted);font-family:var(--mono);font-size:.75rem;
                   padding:7px 18px;cursor:pointer;transition:background .15s,color .15s;}
  .role-seg button+button{border-left:1px solid var(--border);}
  .role-seg button.on{background:var(--accent);color:#000;font-weight:600;}
  .role-hint{font-size:.68rem;color:var(--muted);}
  body.role-helper .host-only{display:none !important;}
  body:not(.role-helper) .helper-only{display:none !important;}
  .helper-addr{display:flex;align-items:center;gap:10px;flex-wrap:wrap;padding:10px 14px;background:var(--bg);
               border:1px solid var(--border);border-radius:8px;font-size:.72rem;color:var(--muted);margin-bottom:14px;}
  .helper-addr code{color:var(--green);font-size:.85rem;}
  .btn-mini{background:transparent;color:var(--muted);border:1px solid var(--border);border-radius:4px;
            font-family:var(--mono);font-size:.65rem;padding:3px 8px;cursor:pointer;}
  .btn-mini:hover{color:var(--text);border-color:var(--muted);}
  .helper-note,.rpc-hint{font-size:.68rem;color:var(--muted);margin-top:10px;line-height:1.6;}
  .helper-note.warn{color:#f2b33d;}
  .rpc-hint{margin:0 0 10px;}
  .rpc-row{display:flex;gap:8px;align-items:center;}
  .rpc-list{margin-top:10px;display:flex;flex-direction:column;gap:6px;font-size:.72rem;}
  .rpc-item{display:flex;justify-content:space-between;gap:10px;padding:7px 12px;background:var(--bg);
            border:1px solid var(--border);border-radius:6px;}
  .rpc-item.ok .rpc-state{color:var(--green);} .rpc-item.bad .rpc-state{color:#ff5c5c;}
  .rpc-warn{color:#f2b33d;font-size:.68rem;}
  .metric-grid{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;}
  .metric{background:var(--bg);border:1px solid var(--border);border-radius:8px;padding:10px 12px;min-width:0;}
  .metric.wide{grid-column:1 / -1;}
  .m-label{font-size:.6rem;color:var(--muted);text-transform:uppercase;letter-spacing:.08em;}
  .m-val{font-size:1.05rem;margin-top:4px;color:var(--text);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
  .m-sub{font-size:.62rem;color:var(--muted);margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
  .m-bar{height:4px;background:var(--border);border-radius:2px;margin-top:7px;overflow:hidden;}
  .m-bar>div{height:100%;width:0;background:var(--green);transition:width .4s;}
  .m-bar>div.warn{background:#f2b33d;} .m-bar>div.hot{background:#ff5c5c;}
  .action-bar .btn-row{margin-top:8px;}
  .no-models{text-align:center;padding:20px;color:var(--muted);font-size:0.8rem;}
  .dev-notes-bar{display:flex;align-items:center;justify-content:center;gap:8px;padding:16px 0 4px;font-size:0.7rem;color:var(--muted);}
  .dev-notes-bar a{display:inline-flex;align-items:center;gap:5px;color:var(--muted);text-decoration:none;transition:color .15s;}
  .dev-notes-bar a:hover{color:var(--accent2);}
  .dev-sep{color:var(--border);}
  .btn-about{background:transparent;color:var(--muted);border:1px solid var(--border);border-radius:6px;padding:4px 10px;font-family:var(--mono);font-size:.72rem;cursor:pointer;transition:color .2s,border-color .2s;flex-shrink:0;height:30px;}
  .btn-about:hover{color:var(--text);border-color:var(--muted);}
  .overlay{display:none;position:fixed;inset:0;z-index:1000;background:rgba(0,0,0,.6);backdrop-filter:blur(2px);align-items:center;justify-content:center;}
  .overlay.show{display:flex;}
  .modal{background:var(--surface);border:1px solid var(--border);border-radius:12px;padding:28px 32px;max-width:420px;width:90%;max-height:80vh;overflow-y:auto;position:relative;animation:fadeUp .2s ease;}
  .modal-close{position:absolute;top:12px;right:16px;background:none;border:none;color:var(--muted);font-size:1.2rem;cursor:pointer;padding:4px;line-height:1;}
  .modal-close:hover{color:var(--text);}
  .modal-title{font-family:var(--sans);font-weight:800;font-size:1.1rem;color:var(--accent);margin-bottom:4px;}
  .modal-sub{font-size:.65rem;color:var(--muted);text-transform:uppercase;letter-spacing:.12em;margin-bottom:16px;}
  .modal-section{font-size:.6rem;color:var(--muted);text-transform:uppercase;letter-spacing:.1em;margin-top:16px;margin-bottom:8px;}
  .modal-links{display:flex;gap:16px;margin-bottom:12px;}
  .modal-links a{color:var(--muted);text-decoration:none;font-size:.75rem;display:inline-flex;align-items:center;gap:5px;transition:color .15s;}
  .modal-links a:hover{color:var(--accent2);}
  .modal-grid{display:grid;grid-template-columns:auto 1fr;gap:4px 16px;font-size:.72rem;line-height:1.8;}
  .modal-grid .cat{color:var(--muted);white-space:nowrap;}
  .modal-grid .val{color:var(--text);}
</style>
</head>
<body>
<div style="display:flex;align-items:flex-start;gap:16px;width:100%;max-width:640px;">
  <div style="flex:1;">
    <h1>bagueDev Community Launcher</h1>
    <div class="sub">llama.cpp · Vulkan/MoltenVK · AMD Vega eGPU ·  macOS Intel Edition</div>
  </div>
  <button class="btn-about" onclick="showAbout()" title="About">ℹ</button>
</div>

<!-- ROLLE -->
<div class="role-bar">
  <span class="role-label">Rolle</span>
  <div class="role-seg">
    <button id="roleHost" onclick="setRole('host')" title="Lädt ein Modell und startet llama-server (optional mit Helpern über RPC)">Host</button>
    <button id="roleHelper" onclick="setRole('helper')" title="Stellt die Vega über ggml-rpc-server einem anderen Rechner zur Verfügung">Helper</button>
  </div>
  <span class="role-hint" id="roleHint"></span>
</div>

<!-- eGPU -->
<details class="card sec" id="foldEgpu">
  <summary><span class="section-title">eGPU · AMD Vega</span><span class="sec-sum" id="sumEgpu">Prüfe …</span></summary>
  <div class="sec-body">
  <div class="egpu-panel">
    <div class="dot" id="egpuDot"></div>
    <div class="egpu-label" id="egpuLabel">Prüfe...</div>
  </div>
  <div class="egpu-gpu" id="egpuGpu">GPU wird gesucht...</div>
  <div class="egpu-warn" id="egpuWarn">⚠ Kein Power-Limit aktiv – die Vega kann unter LLM-Last vom Bus fallen
    (Absturz). Abhilfe: <a href="https://github.com/bagueDev/Vega-Power-Limit-macOS-Intel" target="_blank" style="color:inherit;">VegaPPT</a> installieren.</div>
  </div>
</details>

<!-- HELPER (nur Rolle Helper) -->
<details class="card sec helper-only" id="foldHelper" open>
  <summary><span class="section-title">Helper · RPC-Server</span><span class="sec-sum" id="sumHelper">gestoppt</span></summary>
  <div class="sec-body">
  <div class="helper-addr">Auf dem Host eintragen: <code id="helperAddr">–</code>
    <button class="btn-mini" onclick="copyHelperAddr()">Kopieren</button></div>
  <div class="options">
    <div class="opt-group">
      <div class="opt-label" title="Muss dieselbe llama.cpp-Version sein wie auf dem Host">Build</div>
      <select class="opt-input" id="helperBuild" style="cursor:pointer;"></select>
    </div>
    <div class="opt-group">
      <div class="opt-label">Port</div>
      <input class="opt-input" id="helperPort" value="50052" type="number">
    </div>
    <div class="opt-group">
      <div class="opt-label" title="RPC hat keine Anmeldung: nur LAN-Adresse ist die sichere Wahl">Erreichbar über</div>
      <select class="opt-input" id="helperBind" style="cursor:pointer;">
        <option value="lan">nur LAN-Adresse</option>
        <option value="all">alle Netzwerke (0.0.0.0)</option>
      </select>
    </div>
    <div class="opt-group" style="flex-direction:row;align-items:center;gap:8px;padding-top:14px;"
         title="Modellteile auf diesem Mac zwischenspeichern – ab dem zweiten Start muss der Host sie nicht mehr übers Netz schicken">
      <input type="checkbox" id="helperCache" checked style="width:16px;height:16px;cursor:pointer;">
      <span style="font-size:0.7rem;color:var(--muted);">Cache</span>
    </div>
  </div>
  <div class="helper-note" id="helperNote"></div>
  </div>
</details>

<!-- GPU-METRIKEN (nur Rolle Helper: ohne Modell gibt es keinen Chat mit Token-Werten) -->
<details class="card sec helper-only" id="foldMetrics" open>
  <summary><span class="section-title">GPU-Metriken</span><span class="sec-sum" id="sumMetrics">–</span></summary>
  <div class="sec-body">
  <div class="metric-grid">
    <div class="metric"><div class="m-label">Temperatur</div><div class="m-val" id="mTemp">–</div>
      <div class="m-sub" id="mTempSub">&nbsp;</div><div class="m-bar"><div id="mTempBar"></div></div></div>
    <div class="metric"><div class="m-label">Leistung</div><div class="m-val" id="mPower">–</div>
      <div class="m-sub" id="mPowerSub">&nbsp;</div><div class="m-bar"><div id="mPowerBar"></div></div></div>
    <div class="metric"><div class="m-label">GPU-Last</div><div class="m-val" id="mUtil">–</div>
      <div class="m-sub" id="mUtilSub">&nbsp;</div><div class="m-bar"><div id="mUtilBar"></div></div></div>
    <div class="metric"><div class="m-label">VRAM</div><div class="m-val" id="mVram">–</div>
      <div class="m-sub" id="mVramSub">&nbsp;</div><div class="m-bar"><div id="mVramBar"></div></div></div>
    <div class="metric"><div class="m-label">Lüfter</div><div class="m-val" id="mFan">–</div>
      <div class="m-sub" id="mFanSub">&nbsp;</div></div>
    <div class="metric"><div class="m-label">Netzwerk</div><div class="m-val" id="mNet">–</div>
      <div class="m-sub" id="mNetSub">&nbsp;</div></div>
    <div class="metric wide"><div class="m-label">Host</div><div class="m-val" id="mPeers">–</div>
      <div class="m-sub" id="mPeersSub">&nbsp;</div></div>
  </div>
  </div>
</details>

<!-- MODELL-VERZEICHNISSE -->
<details class="card sec host-only" id="foldDirs">
  <summary><span class="section-title">Modell-Verzeichnisse</span><span class="sec-sum" id="sumDirs"></span></summary>
  <div class="sec-body">
  <div class="dir-list" id="dirList"></div>
  <div class="dir-add-row">
    <input class="dir-input" id="dirInput" placeholder="/Pfad/zu/gguf/Ordner" />
    <button class="btn-browse" onclick="openBrowse(document.getElementById('dirInput').value.trim())">&#128193; Durchsuchen</button>
    <button class="btn-add" onclick="addDir()">+ Hinzufügen</button>
  </div>
  </div>
</details>

<!-- ORDNER-BROWSER (Overlay) -->
<div class="browse-overlay" id="browseOverlay" onclick="if(event.target===this)closeBrowse()">
  <div class="browse-modal">
    <div class="browse-head">
      <div class="browse-title" id="browseTitle">Ordner auswählen</div>
      <button class="browse-close" onclick="closeBrowse()" title="Schließen">&#10005;</button>
    </div>
    <div class="browse-roots" id="browseRoots"></div>
    <div class="browse-path" id="browsePath"></div>
    <div class="browse-info" id="browseInfo"></div>
    <div class="browse-list" id="browseList"></div>
    <div class="browse-foot">
      <button class="btn-browse" onclick="closeBrowse()">Abbrechen</button>
      <button class="btn-add" id="browseSelectDir" onclick="selectBrowse()">Diesen Ordner übernehmen</button>
    </div>
  </div>
</div>

<!-- MODELL -->
<details class="card sec host-only" id="foldModel" open>
  <summary><span class="section-title">Modell</span><span class="sec-sum" id="sumModel">kein Modell gewählt</span></summary>
  <div class="sec-body">
  <div class="model-list" id="modelList">
    <div class="no-models">Lade Modelle...</div>
  </div>
  </div>
</details>

<!-- BASIS: was man oft ändert -->
<details class="card sec host-only" id="foldBasis" open>
  <summary><span class="section-title">Basis</span><span class="sec-sum" id="sumBasis"></span></summary>
  <div class="sec-body">
  <div class="options">
    <div class="opt-group">
      <div class="opt-label">Kontext</div>
      <input class="opt-input" id="ctxSize" value="4096" type="number" step="512">
    </div>
    <div class="opt-group">
      <div class="opt-label">llama.cpp Build</div>
      <select class="opt-input" id="buildSel" style="cursor:pointer;"></select>
    </div>
    <div class="opt-group">
      <div class="opt-label">GPU Layers</div>
      <input class="opt-input" id="ngl" value="99" type="number">
    </div>
    <div class="opt-group">
      <div class="opt-label">Cache K</div>
      <select class="opt-input" id="cacheTypeK" style="cursor:pointer;">
        <option value="q4_0">q4_0</option>
        <option value="q5_0">q5_0</option>
        <option value="q8_0">q8_0</option>
        <option value="f16">f16</option>
      </select>
    </div>
    <div class="opt-group">
      <div class="opt-label">Cache V</div>
      <select class="opt-input" id="cacheTypeV" style="cursor:pointer;">
        <option value="q4_0" selected>q4_0</option>
        <option value="q5_0">q5_0</option>
        <option value="q8_0">q8_0</option>
        <option value="f16">f16</option>
      </select>
    </div>
    <div class="opt-group">
      <div class="opt-label" title="Standard aus: Auf der Vega (MoltenVK) bremst Flash Attention – Generierung ~11 statt ~27 Token/s, Prompt-Verarbeitung halb so schnell. Bei aus setzt der Launcher einen quantisierten Cache V auf f16.">Flash Attn</div>
      <select class="opt-input" id="flashAttn" style="cursor:pointer;">
        <option value="off" selected>aus</option>
        <option value="auto">auto</option>
        <option value="on">an</option>
      </select>
    </div>
    <div class="opt-group">
      <div class="opt-label">Max Tokens</div>
      <input class="opt-input" id="maxTokens" value="2048" type="number" step="512">
    </div>
    <div class="opt-group">
      <div class="opt-label">Reasoning</div>
      <select class="opt-input" id="reasoning" style="cursor:pointer;">
        <option value="deepseek" selected>deepseek</option>
        <option value="auto">auto</option>
        <option value="deepseek-legacy">deepseek-legacy</option>
        <option value="none">none</option>
      </select>
    </div>
    <div class="opt-group" style="flex-direction:row;align-items:center;gap:8px;padding-top:14px;grid-column:1/-1;flex-wrap:wrap;">
      <input type="radio" name="chatTemplate" id="ctDefault" value="" checked style="width:16px;height:16px;cursor:pointer;">
      <span style="font-size:0.7rem;color:var(--muted);">Default</span>
      <input type="radio" name="chatTemplate" id="ctQwen" value="qwen" style="width:16px;height:16px;cursor:pointer;margin-left:4px;">
      <span style="font-size:0.7rem;color:var(--muted);">Qwen CLI FIX</span>
      <input type="radio" name="chatTemplate" id="ctGemma" value="gemma" style="width:16px;height:16px;cursor:pointer;margin-left:4px;">
      <span style="font-size:0.7rem;color:var(--muted);">Gemma CLI FIX</span>
      <input type="radio" name="chatTemplate" id="ctGptoss" value="gptoss" style="width:16px;height:16px;cursor:pointer;margin-left:4px;">
      <span style="font-size:0.7rem;color:var(--muted);">GPT-OSS FIX</span>
      <div class="gguf-hint" id="ctHint" style="flex-basis:100%;margin-top:0;"></div>
    </div>
  </div>
  </div>
</details>

<!-- ERWEITERT: einmal einstellen, selten ändern -->
<details class="card sec host-only" id="foldAdv">
  <summary><span class="section-title">Erweitert</span><span class="sec-sum" id="sumAdv"></span></summary>
  <div class="sec-body">
  <div class="options">
    <div class="opt-group">
      <div class="opt-label">Port</div>
      <input class="opt-input" id="port" value="8080" type="number">
    </div>
    <div class="opt-group">
      <div class="opt-label" title="Textgenerierung – profitiert von Hyperthreading">Threads</div>
      <input class="opt-input" id="threads" value="__THREADS__" type="number">
    </div>
    <div class="opt-group">
      <div class="opt-label" title="Prompt-Verarbeitung – am schnellsten mit physischen Kernen">Threads Batch</div>
      <input class="opt-input" id="threadsBatch" value="__THREADS_BATCH__" type="number">
    </div>
    <div class="opt-group">
      <div class="opt-label">Batch</div>
      <input class="opt-input" id="batchSize" value="512" type="number" step="32">
    </div>
    <div class="opt-group">
      <div class="opt-label" title="Standard 512: Prompt-Verarbeitung auf der Vega mit neuem llama.cpp-Build ~675 statt ~300 Token/s bei 64. Kleiner nur, wenn der VRAM knapp wird.">U-Batch</div>
      <input class="opt-input" id="ubatchSize" value="512" type="number" step="8">
    </div>
    <div class="opt-group" style="flex-direction:row;align-items:center;gap:8px;padding-top:14px;">
      <input type="checkbox" id="mcpProxy" style="width:16px;height:16px;cursor:pointer;">
      <span style="font-size:0.7rem;color:var(--muted);">MCP Proxy</span>
    </div>
    <div class="opt-group" style="flex-direction:row;align-items:center;gap:8px;padding-top:14px;">
      <input type="checkbox" id="useJinja" checked style="width:16px;height:16px;cursor:pointer;">
      <span style="font-size:0.7rem;color:var(--muted);">Jinja</span>
    </div>
  </div>
  </div>
</details>

<!-- RPC-VERBUND (Host) -->
<details class="card sec host-only" id="foldRpc">
  <summary><span class="section-title" title="llama-server --rpc: weitere Rechner steuern GPU-Speicher bei">RPC-Verbund</span><span class="sec-sum" id="sumRpc">aus</span></summary>
  <div class="sec-body">
  <div class="rpc-hint">Weitere Rechner steuern GPU-Speicher bei. Dort läuft <code>ggml-rpc-server</code>
    (in diesem Launcher: Rolle „Helper“). Alle Rechner brauchen dieselbe llama.cpp-Version.</div>
  <div class="rpc-row">
    <input class="opt-input" id="rpcServers" style="flex:1;" placeholder="192.168.1.30:50052, …"
           title="Helper als host:port, mehrere mit Komma. Leer = kein RPC.">
    <button class="btn-mini" style="padding:7px 12px;" onclick="checkRpc()">Helper prüfen</button>
  </div>
  <div class="rpc-row" style="margin-top:10px;">
    <span class="opt-label" style="white-space:nowrap;">Verteilung</span>
    <select class="opt-input" id="rpcDist" style="flex:1;cursor:pointer;"
            title="Vega zuerst: die Vega wird bis auf 1 GB Reserve gefüllt, nur der Rest geht an die Helper (Vega hat die höchste Speicherbandbreite). Nach Speicher: llama.cpp verteilt nach freiem Speicher jedes Geräts.">
      <option value="vega">Vega zuerst – Rest auf die Helper (schneller)</option>
      <option value="mem">nach freiem Speicher (llama.cpp-Standard)</option>
    </select>
  </div>
  <div class="rpc-list" id="rpcList"></div>
  </div>
</details>

<!-- SPECULATIVE · MOE · ROUTER -->
<details class="card sec host-only" id="foldSpec">
  <summary><span class="section-title">Speculative · MoE · Router</span><span class="sec-sum" id="sumSpec"></span></summary>
  <div class="sec-body">
  <div class="options">
    <div class="opt-group" style="flex-direction:row;align-items:center;gap:8px;padding-top:6px;flex-wrap:wrap;grid-column:1/-1;">
      <div class="opt-label" style="margin:0;">Speculative Decoding</div>
      <select class="opt-input" id="specType" style="width:210px;padding:4px 6px;">
        <option value="none">Aus (kein Spec)</option>
        <option value="draft-mtp">MTP (draft-mtp)</option>
        <option value="draft-simple">Draft-Modell (draft-simple)</option>
        <option value="ngram-simple">N-Gram (ngram-simple)</option>
        <option value="ngram-mod">N-Gram-Mod (ngram-mod)</option>
      </select>
      <input class="opt-input dep-spec" id="specDraftNMax" value="4" type="number" min="1" max="16" style="width:50px;padding:4px 6px;" title="Anzahl Draft-Tokens">
      <span class="dep-spec" style="font-size:0.7rem;color:var(--muted);">Draft-Tokens</span>
    </div>
    <div class="opt-group dep-draft" style="grid-column:1/-1;">
      <div class="opt-label">Draft Model</div>
      <select class="opt-input" id="modelDraftSelect" style="width:100%;padding:4px 6px;margin-bottom:4px;">
        <option value="">— kein MTP-Head —</option>
      </select>
      <div style="display:flex;gap:6px;">
        <input class="opt-input" id="modelDraft" placeholder="oder eigener Pfad..." style="flex:1;">
        <button class="btn-browse" type="button" onclick="openDraftBrowse()">&#128193; Durchsuchen</button>
        <button class="btn-browse" type="button" onclick="setDraft('')" title="Draft-Modell entfernen">&#10005;</button>
      </div>
      <div style="font-size:0.65rem;color:var(--muted);margin-top:4px;">MTP-Head (mtp-*.gguf) für draft-mtp · kleines LLM für draft-simple</div>
    </div>
    <div class="opt-group" style="flex-direction:row;align-items:center;gap:8px;padding-top:14px;flex-wrap:wrap;grid-column:1/-1;">
      <input type="checkbox" id="cpuMoe" style="width:16px;height:16px;cursor:pointer;">
      <span style="font-size:0.7rem;color:var(--muted);" title="Experten-Gewichte von N Layern im RAM rechnen – nötig, wenn ein MoE-Modell nicht in die 8 GB VRAM passt">CPU-MoE</span>
      <input class="opt-input" id="nCpuMoe" value="10" type="number" min="0" max="128" style="width:50px;padding:4px 6px;" title="Anzahl MoE-Schichten auf der CPU">
    </div>
    <div class="opt-group" style="flex-direction:row;align-items:center;gap:8px;padding-top:14px;grid-column:1/-1;flex-wrap:wrap;">
      <input type="checkbox" id="routerMode" style="width:16px;height:16px;cursor:pointer;">
      <span style="font-size:0.7rem;color:var(--muted);">Router-Modus</span>
      <input class="opt-input dep-router" id="modelsMax" value="1" type="number" min="0" max="10" style="width:50px;padding:4px 6px;" title="Max. gleichzeitig geladene Modelle (0=unbegrenzt)">
      <span class="dep-router" style="font-size:0.7rem;color:var(--muted);">Models Max</span>
    </div>
    <div class="opt-group dep-router" style="grid-column:1/-1;" id="routerPresetGroup">
      <div class="opt-label">Models-Preset (INI, optional)</div>
      <input class="opt-input" id="modelsPreset" placeholder="/pfad/zur/modelfile.ini – leer = auto-generiert">
    </div>
  </div>
  </div>
</details>

<!-- SAMPLING -->
<details class="card sec host-only" id="foldSampling">
  <summary><span class="section-title">Sampling</span><span class="sec-sum" id="sumSampling"></span></summary>
  <div class="sec-body">
  <div class="options">
    <div class="opt-group" style="grid-column:1/-1;">
      <select class="opt-input" id="samplingPreset" style="cursor:pointer;">
        <option value="default" id="samplingDefaultOpt">Default (llama.cpp-Standard)</option>
        <option value="chat">Chat/Agent</option>
        <option value="creative">Creative</option>
        <option value="code">Code/Precise</option>
        <option value="custom">Custom</option>
      </select>
      <div class="gguf-hint" id="samplingHint"></div>
    </div>
    <div id="samplingCustom" style="display:none;grid-column:1/-1;">
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;">
        <div class="opt-group">
          <div class="opt-label">Temperature</div>
          <input class="opt-input" id="samplingTemp" value="0.80" type="number" step="0.05" min="0" max="2">
        </div>
        <div class="opt-group">
          <div class="opt-label">Repeat Penalty</div>
          <input class="opt-input" id="samplingRepeat" value="1.00" type="number" step="0.05" min="0" max="2">
        </div>
        <div class="opt-group">
          <div class="opt-label">Top-K</div>
          <input class="opt-input" id="samplingTopK" value="40" type="number" step="1" min="0" max="200">
        </div>
        <div class="opt-group">
          <div class="opt-label">Top-P</div>
          <input class="opt-input" id="samplingTopP" value="0.95" type="number" step="0.05" min="0" max="1">
        </div>
      </div>
      <div class="opt-group" style="margin-top:8px;">
        <div class="opt-label">Extra Flags</div>
        <input class="opt-input" id="samplingExtra" placeholder="--mirostat 0 --seed -1 --presence-penalty 0.1 …">
      </div>
    </div>
  </div>
  </div>
</details>

<!-- SPEICHER-PROGNOSE -->
<details class="card sec host-only" id="foldFit" open>
  <summary><span class="section-title" title="Trockenlauf mit llama-fit-params aus dem gewählten Build: rechnet mit llama.cpp selbst, ohne das Modell zu laden">Speicher-Prognose</span><span class="sec-sum" id="sumFit">–</span></summary>
  <div class="sec-body">
  <div class="fit-box" id="fitBox"><span class="muted">Modell wählen …</span></div>
  </div>
</details>

<!-- BEFEHL -->
<details class="card sec host-only" id="foldCmd">
  <summary><span class="section-title">Befehl</span><span class="sec-sum">llama-server-Aufruf ansehen</span></summary>
  <div class="sec-body">
  <div class="cmd-preview" id="cmdPreview" style="margin-top:0;">← Modell wählen</div>
  </div>
</details>

<!-- LOG -->
<details class="card sec" id="foldLog">
  <summary><span class="section-title">Log</span><span class="sec-sum" id="sumLog">Bereit.</span></summary>
  <div class="sec-body">
  <div class="log" id="log" style="margin-top:0;max-height:260px;">Bereit.</div>
  </div>
</details>

<!-- AKTIONSLEISTE (bleibt unten sichtbar) -->
<div class="action-bar">
  <div class="action-top">
    <div class="dot" id="dot"></div>
    <div class="status-txt" id="statusTxt">Server gestoppt</div>
    <span class="fit-pill host-only" id="fitPill" onclick="showFit()" title="Speicher-Prognose anzeigen">Prognose –</span>
  </div>
  <div class="btn-row">
    <button class="btn-start" id="btnStart" onclick="startAction()" disabled>▶ Starten</button>
    <button class="btn-stop"  id="btnStop"  onclick="stopAction()"  disabled>■ Stoppen</button>
    <button class="btn-chat host-only"  id="btnChat"  onclick="openChat()"    disabled>Chat →</button>
    <button class="btn-llama host-only"  id="btnLlama" onclick="openLlama()"  disabled>🦙 Llama</button>
    <button class="btn-reload host-only" onclick="loadModels()" title="Modelle neu laden">⟳</button>
  </div>
</div>

<div class="dev-notes-bar">
  <a href="https://github.com/bagueDev" target="_blank" rel="noopener">
    <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor"><path d="M12 0C5.37 0 0 5.37 0 12c0 5.31 3.435 9.795 8.205 11.385.6.105.825-.255.825-.57 0-.285-.015-1.23-.015-2.235-3.015.555-3.795-.735-4.035-1.41-.135-.345-.72-1.41-1.23-1.695-.42-.225-1.02-.78-.015-.795.945-.015 1.62.87 1.845 1.23 1.08 1.815 2.805 1.305 3.495.99.105-.78.42-1.305.765-1.605-2.67-.3-5.46-1.335-5.46-5.925 0-1.305.465-2.385 1.23-3.225-.12-.3-.54-1.53.12-3.18 0 0 1.005-.315 3.3 1.23.96-.27 1.98-.405 3-.405s2.04.135 3 .405c2.295-1.56 3.3-1.23 3.3-1.23.66 1.65.24 2.88.12 3.18.765.84 1.23 1.905 1.23 3.225 0 4.605-2.805 5.625-5.475 5.925.435.375.81 1.095.81 2.22 0 1.605-.015 2.895-.015 3.3 0 .315.225.69.825.57A12.02 12.02 0 0024 12c0-6.63-5.37-12-12-12z"/></svg>
    bagueDev
  </a>
  <span class="dev-sep">·</span>
  <a href="https://youtube.com/@bagueDev" target="_blank" rel="noopener">
    <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor"><path d="M23.498 6.186a3.016 3.016 0 00-2.122-2.136C19.505 3.545 12 3.545 12 3.545s-7.505 0-9.377.505A3.017 3.017 0 00.502 6.186C0 8.07 0 12 0 12s0 3.93.502 5.814a3.016 3.016 0 002.122 2.136c1.871.505 9.376.505 9.376.505s7.505 0 9.377-.505a3.015 3.015 0 002.122-2.136C24 15.93 24 12 24 12s0-3.93-.502-5.814zM9.545 15.568V8.432L15.818 12l-6.273 3.568z"/></svg>
    @bagueDev
  </a>
</div>

<script>
let role = localStorage.getItem('role') === 'helper' ? 'helper' : 'host';
let helperRunning = false;
const rpcState = {};
let selectedModel = null;
let models_dirs = [];
let pollInterval = null;
let modelCount = 0;

// ── Verzeichnis-Manager ──────────────────────────────────────
let dirCount = 0;
function updateDirSum() {
  document.getElementById('sumDirs').textContent = dirCount
    ? dirCount + ' Ordner' + (modelCount ? ' · ' + modelCount + (modelCount === 1 ? ' Modell' : ' Modelle') : '')
    : 'noch kein Ordner';
}
function renderDirs(dirs) {
  const list = document.getElementById('dirList');
  list.innerHTML = '';
  dirs.forEach(d => {
    const el = document.createElement('div');
    el.className = 'dir-item';
    const pathEl = document.createElement('div');
    pathEl.className = 'dir-path';
    pathEl.textContent = d;
    const rm = document.createElement('button');
    rm.className = 'dir-remove';
    rm.title = 'Entfernen';
    rm.innerHTML = '&#10005;';
    rm.addEventListener('click', () => removeDir(d));
    el.appendChild(pathEl);
    el.appendChild(rm);
    list.appendChild(el);
  });
  dirCount = dirs.length;
  updateDirSum();
  // Ohne Ordner gibt es nichts zu wählen: Karte aufklappen, solange der Nutzer nichts anderes gewählt hat
  if (!dirs.length && localStorage.getItem('sec:foldDirs') === null) document.getElementById('foldDirs').open = true;
}

async function loadDirs() {
  const r = await fetch('/api/dirs');
  const dirs = await r.json();
  models_dirs = dirs;
  renderDirs(dirs);
}

async function addDir() {
  const input = document.getElementById('dirInput');
  const path = input.value.trim();
  if (!path) return;
  const r = await fetch('/api/dirs/add', {
    method: 'POST', headers: {'Content-Type':'application/json'},
    body: JSON.stringify({path})
  });
  const d = await r.json();
  if (d.ok) {
    input.value = '';
    renderDirs(d.dirs);
    loadModels();
    loadMtpModels();
  } else {
    addLog('Fehler: ' + d.error);
  }
}

async function removeDir(path) {
  const r = await fetch('/api/dirs/remove', {
    method: 'POST', headers: {'Content-Type':'application/json'},
    body: JSON.stringify({path})
  });
  const d = await r.json();
  renderDirs(d.dirs);
  loadModels();
  loadMtpModels();
}

// ── Ordner-Browser (Overlay) ─────────────────────────────────
let browsePath = '';

let browseMode = 'dir';  // 'dir' = Modellordner wählen, 'draft' = Draft-/MTP-Datei wählen

function openBrowse(startPath, mode) {
  browseMode = mode || 'dir';
  document.getElementById('browseTitle').textContent =
    browseMode === 'draft' ? 'Draft-Modell / MTP-Kopf wählen (.gguf anklicken)' : 'Ordner auswählen';
  document.getElementById('browseSelectDir').style.display = browseMode === 'draft' ? 'none' : '';
  document.getElementById('browseOverlay').classList.add('open');
  loadBrowse(startPath || '');
}

function openDraftBrowse() {
  const cur = document.getElementById('modelDraft').value.trim();
  const start = cur ? cur.replace(/\/[^\/]*$/, '') : (selectedModel ? selectedModel.dir : '');
  openBrowse(start, 'draft');
}

let draftAuto = false;  // true, wenn der Draft automatisch zum Modell gesetzt wurde
function setDraft(path, auto) {
  draftAuto = !!auto;
  document.getElementById('modelDraft').value = path;
  const sel = document.getElementById('modelDraftSelect');
  if (path && ![...sel.options].some(o => o.value === path)) {
    const opt = document.createElement('option');
    opt.value = path;
    opt.textContent = path.split('/').pop();
    sel.appendChild(opt);
  }
  sel.value = path;
  const spec = document.getElementById('specType');
  if (!path) { if (spec.value === 'draft-mtp' || spec.value === 'draft-simple') spec.value = 'none'; }
  else if (path.split('/').pop().toLowerCase().startsWith('mtp-')) spec.value = 'draft-mtp';
  else if (spec.value === 'none' || spec.value === 'draft-mtp') spec.value = 'draft-simple';
  updatePreview();
}

function closeBrowse() {
  document.getElementById('browseOverlay').classList.remove('open');
}

function selectBrowse() {
  if (!browsePath) return;
  document.getElementById('dirInput').value = browsePath;
  closeBrowse();
  addDir();
}

function _browseBtn(cls, label, path, count) {
  const b = document.createElement('button');
  b.className = cls;
  b.textContent = label;
  if (count) {
    const c = document.createElement('span');
    c.className = 'cnt';
    c.textContent = count + ' GGUF';
    b.appendChild(c);
  }
  b.addEventListener('click', () => loadBrowse(path));
  return b;
}

async function loadBrowse(path) {
  const list = document.getElementById('browseList');
  list.innerHTML = '<div class="browse-empty">Lade...</div>';
  try {
    const r = await fetch('/api/browse?path=' + encodeURIComponent(path) + (browseMode === 'draft' ? '&files=1' : ''));
    const d = await r.json();
    if (!d.ok) { list.innerHTML = ''; const e = document.createElement('div'); e.className = 'browse-empty'; e.textContent = d.error || 'Fehler'; list.appendChild(e); return; }
    browsePath = d.path;
    document.getElementById('browsePath').textContent = d.path;
    document.getElementById('browseInfo').textContent = d.gguf_here + ' GGUF-Datei(en) in diesem Ordner'
      + (browseMode === 'draft' ? ' – Datei anklicken zum Übernehmen' : '');
    const roots = document.getElementById('browseRoots');
    roots.innerHTML = '';
    d.roots.forEach(rp => roots.appendChild(_browseBtn('browse-root', rp, rp, 0)));
    list.innerHTML = '';
    if (d.parent) list.appendChild(_browseBtn('browse-item', '\u2B06  .. (nach oben)', d.parent, 0));
    d.dirs.forEach(x => list.appendChild(_browseBtn('browse-item', '\uD83D\uDCC1  ' + x.name, d.path.replace(/\/$/, '') + '/' + x.name, x.gguf)));
    if (browseMode === 'draft') {
      (d.files || []).forEach(f => {
        const full = d.path.replace(/\/$/, '') + '/' + f.name;
        const b = document.createElement('button');
        b.className = 'browse-item file';
        b.textContent = '\uD83E\uDDE0  ' + f.name;
        const c = document.createElement('span'); c.className = 'cnt'; c.textContent = f.size; b.appendChild(c);
        b.addEventListener('click', () => { setDraft(full); closeBrowse(); });
        list.appendChild(b);
      });
    }
    if (!d.dirs.length && !(browseMode === 'draft' && (d.files || []).length)) { const e = document.createElement('div'); e.className = 'browse-empty'; e.textContent = 'Keine Unterordner'; list.appendChild(e); }
  } catch (err) {
    list.innerHTML = '';
    const e = document.createElement('div'); e.className = 'browse-empty'; e.textContent = 'Verbindungsfehler: ' + err; list.appendChild(e);
  }
}

document.addEventListener('keydown', e => { if (e.key === 'Escape') closeBrowse(); });

document.addEventListener('DOMContentLoaded', () => {
  document.getElementById('dirInput').addEventListener('keydown', e => {
    if (e.key === 'Enter') addDir();
  });
  updateSamplingFields();
  loadMtpModels();
});

// ── Modelle ──────────────────────────────────────────────────
async function loadModels() {
  const list = document.getElementById('modelList');
  list.innerHTML = '<div class="no-models">Lade...</div>';
  try {
    const r = await fetch('/api/models');
    const models = await r.json();
    modelCount = models.length;
    updateDirSum();
    updateFoldUI();
    if (!models.length) {
      list.innerHTML = '<div class="no-models">Keine .gguf Dateien gefunden</div>';
      return;
    }
    list.innerHTML = '';
    models.forEach(m => {
      const el = document.createElement('div');
      el.className = 'model-item';
      el.innerHTML =
        '<div style="flex:1;min-width:0">' +
          '<div class="model-name">' + m.name + '</div>' +
          '<div class="model-dir">' + m.dir + '</div>' +
        '</div>' +
        '<div class="model-size">' + m.size + '</div>';
      el.onclick = () => selectModel(m, el);
      list.appendChild(el);
    });
  } catch(e) {
    list.innerHTML = '<div class="no-models">Fehler beim Laden</div>';
  }
}

function selectModel(m, el) {
  document.querySelectorAll('.model-item').forEach(i => i.classList.remove('selected'));
  el.classList.add('selected');
  selectedModel = m;
  document.getElementById('btnStart').disabled = false;
  // Passenden MTP-Kopf im Modellordner suchen (mtp-<Basisname>.gguf, Basisname = Anfang des Modellnamens)
  fetch('/api/mtp-for-model', {
    method: 'POST', headers: {'Content-Type':'application/json'},
    body: JSON.stringify({path: m.path})
  }).then(r => r.json()).then(d => {
    if (d.path) setDraft(d.path, true);
    else if (draftAuto) setDraft('');   // automatisch gesetzten Draft des vorigen Modells entfernen
    scheduleFitCheck(0);
  }).catch(() => {});
  loadModelInfo(m);
  updatePreview();
  scheduleFitCheck(300);
}

// ── Werte aus dem GGUF: Vorlage + Sampling-Empfehlung ─────────
const CT_LABELS = {'': 'Default (Vorlage aus dem GGUF)', qwen: 'Qwen CLI FIX', gemma: 'Gemma CLI FIX', gptoss: 'GPT-OSS FIX'};
async function loadModelInfo(m) {
  const ctHint = document.getElementById('ctHint');
  const sHint = document.getElementById('samplingHint');
  const defOpt = document.getElementById('samplingDefaultOpt');
  ctHint.textContent = ''; sHint.textContent = '';
  defOpt.textContent = 'Default (llama.cpp-Standard)';
  try {
    const r = await fetch('/api/model-info', {method:'POST', headers:{'Content-Type':'application/json'},
                                               body: JSON.stringify({path: m.path})});
    const d = await r.json();
    if (!d.ok || selectedModel !== m) return;
    // passende Fix-Vorlage anhand der Architektur vorauswählen (bleibt von Hand änderbar)
    const radio = document.querySelector('input[name="chatTemplate"][value="' + (d.template || '') + '"]');
    if (radio) radio.checked = true;
    let info = 'GGUF: ' + (d.arch || '?');
    if (d.experts) info += ' · MoE ' + d.experts + ' Experten (' + (d.experts_used || '?') + ' aktiv)';
    if (d.ctx_train) info += ' · trainiert bis ' + Math.round(d.ctx_train / 1024) + 'k Kontext';
    ctHint.textContent = info + ' → Vorlage: ' + CT_LABELS[d.template || ''];
    const s = d.sampling || {};
    const names = {temp: 'temp', top_p: 'top_p', top_k: 'top_k', min_p: 'min_p', repeat_penalty: 'repeat'};
    const parts = Object.keys(names).filter(k => k in s).map(k => names[k] + ' ' + s[k]);
    if (parts.length) {
      defOpt.textContent = 'Default (Empfehlung des Modells aus dem GGUF)';
      sHint.textContent = 'Modell empfiehlt: ' + parts.join(' · ') +
        ' – „Default“ nutzt genau diese Werte, die anderen Presets überschreiben sie.';
    }
    updatePreview();
  } catch {}
}

// ── Speicher-Prognose (llama-fit-params) ──────────────────────
let fitTimer = null, fitSeq = 0, fitSuggestion = null;
function scheduleFitCheck(delay = 700) {
  clearTimeout(fitTimer);
  fitTimer = setTimeout(runFitCheck, delay);
}
function fitEsc(t) { return String(t).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;'); }
function fitGb(mb) { return (mb / 1024).toFixed(1).replace('.', ',') + ' GB'; }
async function runFitCheck() {
  const box = document.getElementById('fitBox');
  if (document.getElementById('routerMode').checked) {
    box.innerHTML = '<span class="muted">Router-Modus: keine Prognose (mehrere Modelle)</span>';
    setFitPill('', 'Prognose –'); return;
  }
  if (!selectedModel) { box.innerHTML = '<span class="muted">Modell wählen …</span>'; setFitPill('', 'Prognose –'); return; }
  const seq = ++fitSeq;
  box.innerHTML = '<span class="muted">Berechne …</span>';
  setFitPill('', 'Prognose …');
  const v = id => document.getElementById(id).value;
  const body = {
    model: selectedModel.path, build: v('buildSel'), ctx_size: parseInt(v('ctxSize')),
    cache_type_k: v('cacheTypeK'), cache_type_v: v('cacheTypeV'), flash_attn: v('flashAttn'),
    batch_size: parseInt(v('batchSize')), ubatch_size: parseInt(v('ubatchSize')), ngl: parseInt(v('ngl')),
    cpu_moe: document.getElementById('cpuMoe').checked, n_cpu_moe: parseInt(v('nCpuMoe')),
    spec_type: v('specType'), model_draft: v('modelDraft').trim(), rpc_servers: rpcList(),
    rpc_dist: v('rpcDist'),
  };
  try {
    const r = await fetch('/api/fit-check', {method:'POST', headers:{'Content-Type':'application/json'},
                                             body: JSON.stringify(body)});
    const d = await r.json();
    if (seq === fitSeq) renderFit(d);
  } catch { if (seq === fitSeq) { box.innerHTML = '<span class="muted">Prognose nicht möglich</span>'; setFitPill('', 'Prognose ?'); } }
}
function setFitPill(status, text) {
  const p = document.getElementById('fitPill');
  p.className = 'fit-pill' + (status ? ' ' + status : '');
  p.textContent = text;
  const sf = document.getElementById('sumFit');
  sf.textContent = text; sf.title = text;
}
function showFit() {
  document.getElementById('foldFit').open = true;
  document.getElementById('foldFit').scrollIntoView({behavior: 'smooth', block: 'center'});
}
function renderFit(d) {
  const box = document.getElementById('fitBox');
  fitSuggestion = null;
  if (!d.available || d.status === 'unknown') setFitPill('', 'Prognose ?');
  else {
    const m = d.vram || d.ram;
    setFitPill(d.status, {ok: '✓ Passt', warn: '⚠ Knapp', fail: '✕ Passt nicht'}[d.status] +
               (m ? ' · ' + fitGb(m.need_mb) + ' / ' + fitGb(d.vram ? d.vram.total_mb : m.free_mb) : ''));
  }
  if (!d.available) { box.innerHTML = '<span class="muted">' + fitEsc(d.reason || 'nicht verfügbar') + '</span>'; return; }
  if (d.status === 'unknown') { box.innerHTML = '<span class="muted">' + fitEsc(d.error || 'unbekannt') + '</span>'; return; }
  const label = {ok: '✓ Passt', warn: '⚠ Knapp', fail: '✕ Passt nicht'}[d.status];
  let h = '<div class="fit-status ' + d.status + '">' + label +
          (d.notes && d.notes.length ? ' – ' + fitEsc(d.notes.join(' · ')) : '') + '</div>';
  const vr = d.vram;
  if (vr) {
    const pct = Math.min(100, Math.round(vr.need_mb / vr.total_mb * 100));
    const cls = vr.need_mb > vr.free_mb ? 'fail' : (vr.free_mb - vr.need_mb < 1024 ? 'warn' : '');
    h += 'VRAM: ' + fitGb(vr.need_mb) + ' von ' + fitGb(vr.total_mb) +
         '<div class="fit-bar ' + cls + '"><div style="width:' + pct + '%"></div></div>' +
         '<span class="muted">Modell ' + fitGb(vr.model_mb) + ' · Kontext ' + fitGb(vr.context_mb) +
         ' · Rechenpuffer ' + fitGb(vr.compute_mb) + (vr.draft_mb ? ' · Draft ' + fitGb(vr.draft_mb) : '') + '</span><br>';
  } else {
    h += '<span class="muted">CPU-Modus – keine AMD-GPU, alles im RAM</span><br>';
  }
  if (d.devices && d.devices.length > 1) {
    h += '<span class="muted">Pro Gerät: ' + d.devices.map((x, i) =>
      fitEsc(x.name.replace(/\s*\(.*\)$/, '')) + ' ' + fitGb(x.self_mb) + ' / ' + fitGb(x.total_mb) +
      (d.split ? ' (' + String(d.split[i]).replace('.', ',') + ' %)' : '')).join(' · ') +
      (d.split ? ' · Vega zuerst' : ' · nach Speicher') + '</span><br>';
  }
  if (d.ram) h += 'RAM: ' + fitGb(d.ram.need_mb) + ' · verfügbar ' + fitGb(d.ram.free_mb);
  const s = d.suggestion;
  if (s) {
    fitSuggestion = s;
    let t = 'Vorschlag von llama.cpp: GPU-Layer ' + s.ngl;
    if (s.n_cpu_moe) t += ', Experten von ' + s.n_cpu_moe + ' Layern in den RAM (CPU-MoE)';
    if (s.vram_mb != null) t += ' → ' + fitGb(s.vram_mb) + ' VRAM';
    h += '<div class="fit-sug">' + fitEsc(t) + (s.fits
         ? '<button type="button" onclick="applyFitSuggestion()">Übernehmen</button>'
         : '<br><span class="muted">Auch so wird es knapp – kleineren Kontext oder ein kleineres Modell wählen.</span>') + '</div>';
  }
  box.innerHTML = h;
}
function applyFitSuggestion() {
  const s = fitSuggestion;
  if (!s) return;
  document.getElementById('ngl').value = s.ngl;
  if (s.n_cpu_moe) {
    document.getElementById('cpuMoe').checked = true;
    document.getElementById('nCpuMoe').value = s.n_cpu_moe;
  }
  updatePreview();
  scheduleFitCheck(0);
}

const SAMPLING_PRESETS = {
  chat:     { t:0.70, r:1.10, k:40, p:0.90 },
  creative: { t:0.90, r:1.15, k:60, p:0.95 },
  code:     { t:0.50, r:1.15, k:30, p:0.85 },
};

function updateSamplingFields() {
  const sel = document.getElementById('samplingPreset');
  const cust = document.getElementById('samplingCustom');
  cust.style.display = sel.value === 'custom' ? 'block' : 'none';
}

document.getElementById('samplingPreset').addEventListener('change', () => {
  updateSamplingFields();
  updatePreview();
});

function getSamplingFlags() {
  const preset = document.getElementById('samplingPreset').value;
  if (preset === 'default') return '';
  if (preset === 'custom') {
    const t = document.getElementById('samplingTemp').value;
    const r = document.getElementById('samplingRepeat').value;
    const k = document.getElementById('samplingTopK').value;
    const p = document.getElementById('samplingTopP').value;
    const extra = document.getElementById('samplingExtra').value.trim();
    let f = ' --temp ' + t + ' --repeat-penalty ' + r + ' --top-k ' + k + ' --top-p ' + p;
    if (extra) f += ' ' + extra;
    return f;
  }
  const v = SAMPLING_PRESETS[preset];
  return ' --temp ' + v.t + ' --repeat-penalty ' + v.r + ' --top-k ' + v.k + ' --top-p ' + v.p;
}

function rpcList() {
  const el = document.getElementById('rpcServers');
  return el ? el.value.split(/[\s,;]+/).filter(Boolean).map(a => a.includes(':') ? a : a + ':50052') : [];
}
function devFlags(ngl) {
  const rpcs = rpcList();
  const devs = (gpuAvailable ? [gpuDevice] : []).concat(rpcs.map((_, i) => 'RPC' + i));
  if (!devs.length) return ' -ngl 0 --device none';
  const ts = rpcs.length && gpuAvailable && document.getElementById('rpcDist').value === 'vega'
    ? ' --tensor-split ‹Vega zuerst, wird beim Start berechnet›' : '';
  return ' -ngl ' + ngl + (rpcs.length ? ' --rpc ' + rpcs.join(',') : '') + ' --device ' + devs.join(',') + ts;
}
function updatePreview() {
  updateFoldUI();
  const routerMode = document.getElementById('routerMode').checked;
  if (!routerMode && !selectedModel) return;
  const ctx = document.getElementById('ctxSize').value;
  const ngl = document.getElementById('ngl').value;
  const port = document.getElementById('port').value;
  const threads = document.getElementById('threads').value;
  const cacheTypeK = document.getElementById('cacheTypeK').value;
  const cacheTypeV = document.getElementById('cacheTypeV').value;
  const batch = document.getElementById('batchSize').value;
  const ubatch = document.getElementById('ubatchSize').value;
  const mt = document.getElementById('maxTokens').value;
  const fa = ' --flash-attn ' + document.getElementById('flashAttn').value +
    ' --cors-origins http://localhost:' + (location.port || 80);
  const mcp = document.getElementById('mcpProxy').checked ? ' --webui-mcp-proxy' : '';
  const reasoning = ' --reasoning-format ' + document.getElementById('reasoning').value;
  const ct = document.querySelector('input[name="chatTemplate"]:checked');
  const ctFlag = ct && ct.value === 'qwen' ? ' --chat-template-file qwen_fixed.jinja' : ct && ct.value === 'gemma' ? ' --chat-template-file gemma_fixed.jinja' : ct && ct.value === 'gptoss' ? ' --chat-template-file gptoss_fixed.jinja' : '';
  if (ct && ct.value === 'gptoss') document.getElementById('reasoning').value = 'none';
  const specType = document.getElementById('specType').value;
  const specDraftNMax = document.getElementById('specDraftNMax').value;
  const modelDraft = document.getElementById('modelDraft').value.trim();
  let specFlags = '';
  if (specType !== 'none') {
    specFlags = ' --spec-type ' + specType + ' --spec-draft-n-max ' + specDraftNMax;
    if (modelDraft) specFlags += ' -md ' + modelDraft;
    if (specType === 'ngram-mod') specFlags += ' --spec-ngram-mod-n-match 24 --spec-ngram-mod-n-min 48 --spec-ngram-mod-n-max 64';
  }
  const cpuMoe = document.getElementById('cpuMoe').checked;
  const nCpuMoe = document.getElementById('nCpuMoe').value;
  let moeFlags = '';
  if (cpuMoe) moeFlags = ' --n-cpu-moe ' + nCpuMoe;
  const modelsMax = document.getElementById('modelsMax').value;
  const modelsPreset = document.getElementById('modelsPreset').value.trim();
  const modelsDir = (models_dirs.length ? models_dirs[0] : '');
  let cmdStr;
  if (routerMode) {
    cmdStr = '<span>llama-server</span> --models-dir ' + modelsDir +
      ' --models-max ' + modelsMax +
      (modelsPreset ? ' --models-preset ' + modelsPreset : '') +
      devFlags(ngl) +
      ' --ctx-size ' + ctx + ' --threads ' + threads + ' -tb ' + document.getElementById('threadsBatch').value + ' --port ' + port +
      ' --cache-type-k ' + cacheTypeK + ' --cache-type-v ' + cacheTypeV +
      ' --batch-size ' + batch + ' --ubatch-size ' + ubatch +
      ' --n-predict ' + mt + fa + mcp + moeFlags + getSamplingFlags() + reasoning;
  } else {
    cmdStr = '<span>llama-server</span> -m ' + selectedModel.name +
      devFlags(ngl) +
      ' --ctx-size ' + ctx + ' --threads ' + threads + ' -tb ' + document.getElementById('threadsBatch').value + ' --port ' + port +
      ' --cache-type-k ' + cacheTypeK + ' --cache-type-v ' + cacheTypeV +
      ' --batch-size ' + batch + ' --ubatch-size ' + ubatch +
      ' --n-predict ' + mt + fa + mcp + ctFlag + specFlags + moeFlags + getSamplingFlags() + reasoning;
  }
  document.getElementById('cmdPreview').innerHTML = cmdStr;
}

['ctxSize','ngl','port','threads','threadsBatch','batchSize','ubatchSize','maxTokens','specDraftNMax','nCpuMoe'].forEach(id =>
  document.getElementById(id).addEventListener('input', updatePreview)
);
['cacheTypeK','cacheTypeV'].forEach(id =>
  document.getElementById(id).addEventListener('change', updatePreview)
);
['mcpProxy','flashAttn','useJinja','cpuMoe','reasoning','routerMode'].forEach(id =>
  document.getElementById(id).addEventListener('change', () => {
    document.getElementById('btnStart').disabled = !(selectedModel || document.getElementById('routerMode').checked);
    updatePreview();
  })
);
document.getElementById('specType').addEventListener('change', updatePreview);
document.getElementById('modelsMax').addEventListener('input', updatePreview);
document.getElementById('modelsPreset').addEventListener('input', updatePreview);
document.querySelectorAll('input[name="chatTemplate"]').forEach(el =>
  el.addEventListener('change', updatePreview)
);
['ctxSize','ngl','batchSize','ubatchSize','nCpuMoe'].forEach(id =>
  document.getElementById(id).addEventListener('input', () => scheduleFitCheck(1000)));
['cacheTypeK','cacheTypeV','flashAttn','cpuMoe','buildSel','specType','routerMode','modelDraft','modelDraftSelect'].forEach(id =>
  document.getElementById(id).addEventListener('change', () => scheduleFitCheck()));
function suggestSpecType() {
  const draft = document.getElementById('modelDraft').value.trim().toLowerCase();
  if (!draft) return;
  const sel = document.getElementById('specType');
  if (draft.includes('mtp')) {
    if (sel.value !== 'draft-mtp') {
      // Nur vorschlagen, nicht überschreiben wenn User manuell gewählt hat
      // Aber wenn noch "none", dann setzen
      if (sel.value === 'none') sel.value = 'draft-mtp';
    }
  } else {
    if (sel.value === 'none') sel.value = 'draft-simple';
  }
  updatePreview();
}
function loadMtpModels() {
  const sel = document.getElementById('modelDraftSelect');
  fetch('/api/mtp-models').then(r => r.json()).then(models => {
    sel.innerHTML = '<option value="">— kein MTP-Head —</option>';
    models.forEach(m => {
      const opt = document.createElement('option');
      opt.value = m.path;
      opt.textContent = m.name;
      sel.appendChild(opt);
    });
  }).catch(() => {});
}

document.getElementById('modelDraftSelect').addEventListener('change', () => {
  const sel = document.getElementById('modelDraftSelect');
  if (sel.value) {
    document.getElementById('modelDraft').value = sel.value;
  } else {
    document.getElementById('modelDraft').value = '';
  }
  suggestSpecType();
  updatePreview();
});

document.getElementById('modelDraft').addEventListener('input', () => {
  const sel = document.getElementById('modelDraftSelect');
  // Wenn manuell getippt, Select auf "eigener Pfad" setzen
  const val = document.getElementById('modelDraft').value.trim();
  let found = false;
  for (const opt of sel.options) {
    if (opt.value === val) { sel.value = val; found = true; break; }
  }
  if (!found && val) sel.value = '';
  suggestSpecType();
  updatePreview();
});
['samplingTemp','samplingRepeat','samplingTopK','samplingTopP','samplingExtra'].forEach(id =>
  document.getElementById(id).addEventListener('input', updatePreview)
);

// ── Server ───────────────────────────────────────────────────
async function startServer() {
  const routerMode = document.getElementById('routerMode').checked;
  if (!routerMode && !selectedModel) return;
  document.getElementById('btnStart').disabled = true;
  setStatus('starting', 'Starte Server...');
  addLog('Starte: ' + (routerMode ? 'Router-Modus' : selectedModel.name));
  const body = {
    router_mode: routerMode,
    model: routerMode ? '' : selectedModel.path,
    models_dir: '',
    models_max: routerMode ? parseInt(document.getElementById('modelsMax').value) : 1,
    models_preset: routerMode ? document.getElementById('modelsPreset').value.trim() : '',

    ctx_size: parseInt(document.getElementById('ctxSize').value),
    ngl: parseInt(document.getElementById('ngl').value),
    port: parseInt(document.getElementById('port').value),
    threads: parseInt(document.getElementById('threads').value),
    threads_batch: parseInt(document.getElementById('threadsBatch').value),
    build: document.getElementById('buildSel').value,
    cache_type_k: document.getElementById('cacheTypeK').value,
    cache_type_v: document.getElementById('cacheTypeV').value,
    batch_size: parseInt(document.getElementById('batchSize').value),
    ubatch_size: parseInt(document.getElementById('ubatchSize').value),
    max_tokens: parseInt(document.getElementById('maxTokens').value),
    flash_attn: document.getElementById('flashAttn').value,
    mcp_proxy: document.getElementById('mcpProxy').checked,
    use_jinja: document.getElementById('useJinja').checked,
    chat_template: document.querySelector('input[name="chatTemplate"]:checked')?.value || '',
    reasoning: document.getElementById('reasoning').value,
    spec_type: document.getElementById('specType').value,
    spec_draft_n_max: parseInt(document.getElementById('specDraftNMax').value),
    model_draft: document.getElementById('modelDraft').value.trim(),
    cpu_moe: document.getElementById('cpuMoe').checked,
    n_cpu_moe: parseInt(document.getElementById('nCpuMoe').value),
    sampling_preset: document.getElementById('samplingPreset').value,
    sampling_temp: parseFloat(document.getElementById('samplingTemp').value),
    sampling_repeat: parseFloat(document.getElementById('samplingRepeat').value),
    sampling_top_k: parseInt(document.getElementById('samplingTopK').value),
    sampling_top_p: parseFloat(document.getElementById('samplingTopP').value),
    sampling_extra: document.getElementById('samplingExtra').value.trim(),
    rpc_servers: rpcList(),
    rpc_dist: document.getElementById('rpcDist').value,
  };
  try {
    const r = await fetch('/api/start', {
      method: 'POST', headers: {'Content-Type':'application/json'},
      body: JSON.stringify(body)
    });
    const d = await r.json();
    if (d.ok) {
      localStorage.setItem('ctxSize', body.ctx_size);
      localStorage.setItem('maxTokens', body.max_tokens);
      document.getElementById('btnStop').disabled = false;
      document.getElementById('btnChat').disabled = false;
      document.getElementById('btnLlama').disabled = false;
      pollStatus();
    } else {
      setStatus('error', 'Fehler: ' + d.error);
      document.getElementById('btnStart').disabled = false;
    }
  } catch(e) {
    setStatus('error', 'Fehler: ' + e.message);
    document.getElementById('btnStart').disabled = false;
  }
}

async function stopServer() {
  const r = await fetch('/api/stop', {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'});
  const d = await r.json().catch(() => ({ok: true}));
  if (!d.ok) { setStatus('error', 'Fehler: ' + d.error); return; }
  clearInterval(pollInterval);
  setStatus('stopped', 'Server gestoppt');
  addLog('Server gestoppt.');
  document.getElementById('btnStart').disabled = !(selectedModel || document.getElementById('routerMode').checked);
  document.getElementById('btnStop').disabled = true;
  document.getElementById('btnChat').disabled = true;
  document.getElementById('btnLlama').disabled = true;
}

function pollStatus() {
  clearInterval(pollInterval);
  pollInterval = setInterval(async () => {
    try {
      const r = await fetch('/api/status');
      const d = await r.json();
      if (d.log_line) addLog(d.log_line);
      if (d.running && d.loading) {
        setStatus('starting', 'Lädt Modell … · ' + d.model);
      } else if (d.running) {
        setStatus('running', 'Laeuft · Port ' + d.port + ' · ' + d.model);
      } else {
        setStatus('stopped', 'Server beendet – siehe Log');
        clearInterval(pollInterval);
        document.getElementById('btnStart').disabled = !(selectedModel || document.getElementById('routerMode').checked);
        document.getElementById('btnStop').disabled = true;
        document.getElementById('btnChat').disabled = true;
        document.getElementById('btnLlama').disabled = true;
      }
    } catch {}
  }, 1500);
}

let lastServerState = '';
function setStatus(state, text) {
  // Server gestartet/gestoppt -> Speicher hat sich geändert, Prognose neu rechnen
  // (beim Start etwas warten, bis das Modell geladen ist)
  if (role === 'host' && state !== lastServerState && (state === 'running' || state === 'stopped') && lastServerState)
    scheduleFitCheck(state === 'running' ? 8000 : 1500);
  lastServerState = state;
  if (state === 'error') document.getElementById('foldLog').open = true;
  const dot = document.getElementById('dot');
  const txt = document.getElementById('statusTxt');
  dot.className = 'dot' + (state === 'running' ? ' running' : state === 'error' ? ' error' : '');
  txt.className = 'status-txt' + (state === 'running' ? ' running' : state === 'error' ? ' error' : '');
  txt.textContent = text;
}

function addLog(line) {
  const log = document.getElementById('log');
  log.textContent += '\n' + line;
  log.scrollTop = log.scrollHeight;
  const last = String(line).trim().split('\n').pop();
  if (last) document.getElementById('sumLog').textContent = last;
}

// ── eGPU ─────────────────────────────────────────────────────
let gpuAvailable = false;
let gpuDevice = 'Vulkan0';
async function pollEgpu() {
  try {
    const r = await fetch('/api/egpu/status');
    const d = await r.json();
    const was = gpuAvailable;
    gpuAvailable = !!(d.amd_gpu && d.amd_device);
    if (d.amd_device) gpuDevice = d.amd_device;
    const ppt = d.ppt, limited = !!(ppt && ppt.limit);
    document.getElementById('egpuDot').className = 'dot' + (limited ? ' running' : '');
    const label = document.getElementById('egpuLabel');
    label.className = 'egpu-label' + (limited ? ' running' : (gpuAvailable ? ' warn' : ''));
    label.textContent = !gpuAvailable ? 'Power-Limit: keine Vega angeschlossen'
      : limited ? 'Power-Limit ' + ppt.limit + ' W aktiv (VegaPPT)'
      : ppt ? (ppt.target ? 'VegaPPT setzt gleich ' + ppt.target + ' W …' : 'VegaPPT installiert, Auto-Limit aus')
      : 'Kein Power-Limit – VegaPPT nicht installiert';
    const g = document.getElementById('egpuGpu');
    g.className = 'egpu-gpu' + (gpuAvailable ? ' ok' : '');
    g.textContent = gpuAvailable ? 'AMD-GPU erkannt → ' + gpuDevice + ' (MoltenVK)'
      : (d.amd_gpu ? 'AMD-GPU erkannt, aber nicht in llama-server --list-devices → CPU-Modus'
                   : 'Keine AMD-eGPU → CPU-Modus (' + 'Intel UHD 630 wird bewusst nicht genutzt)');
    document.getElementById('egpuWarn').style.display = (gpuAvailable && !limited) ? 'block' : 'none';
    const sum = document.getElementById('sumEgpu');
    sum.textContent = label.textContent;
    sum.className = 'sec-sum' + (limited ? ' ok' : (gpuAvailable ? ' warn' : ''));
    sum.title = sum.textContent;
    if (was !== gpuAvailable) updatePreview();
  } catch {}
}
pollEgpu();
setInterval(pollEgpu, 3000);

let buildsMeta = [];
const _bnum = b => parseInt(String(b.version || '').replace(/\D/g, '')) || 0;
async function loadBuilds() {
  try {
    const r = await fetch('/api/builds');
    const builds = await r.json();
    buildsMeta = builds;
    const sel = document.getElementById('buildSel');
    sel.innerHTML = '';
    builds.forEach(b => {
      const o = document.createElement('option');
      o.value = b.name;
      o.textContent = b.name + (b.version ? ' · ' + b.version : '') + (b.rpc && !/rpc/i.test(b.name) ? ' · RPC' : '');
      sel.appendChild(o);
    });
    const saved = localStorage.getItem('llamaBuild');
    if (saved && builds.some(b => b.name === saved)) sel.value = saved;
    else if (builds.length) {
      // ohne gespeicherte Wahl den neuesten Build (Prompt-Verarbeitung 4–17× schneller als b11429)
      sel.value = builds.reduce((a, b) => _bnum(b) > _bnum(a) ? b : a).name;
    }
    sel.addEventListener('change', () => { localStorage.setItem('llamaBuild', sel.value); renderRpcWarn(); });
    const hs = document.getElementById('helperBuild');
    hs.innerHTML = '';
    const rb = builds.filter(b => b.rpc);
    rb.forEach(b => {
      const o = document.createElement('option');
      o.value = b.name;
      o.textContent = b.name + (b.version ? ' · ' + b.version : '');
      hs.appendChild(o);
    });
    if (!rb.length) hs.innerHTML = '<option value="">kein Build mit RPC</option>';
    const hsaved = localStorage.getItem('helperBuild');
    if (hsaved && rb.some(b => b.name === hsaved)) hs.value = hsaved;
    hs.addEventListener('change', () => localStorage.setItem('helperBuild', hs.value));
    renderRpcWarn();
  } catch {}
}
loadBuilds().then(updateFoldUI);

function openChat() {
  const port = document.getElementById('port').value;
  window.open('/chat?port=' + port, '_blank');
}

function openLlama() {
  const port = document.getElementById('port').value;
  window.open('http://localhost:' + port, '_blank');
}

// ── Aufklappbare Abschnitte: Zustand merken, Zusammenfassung im Kopf, abhängige Felder ──
document.querySelectorAll('details.sec').forEach(d => {
  const saved = localStorage.getItem('sec:' + d.id);
  if (saved !== null) d.open = saved === '1';
  d.addEventListener('toggle', () => localStorage.setItem('sec:' + d.id, d.open ? '1' : '0'));
});
function setSum(id, text) { const el = document.getElementById(id); if (el) { el.textContent = text; el.title = text; } }
function _dep(sel, hide) {
  document.querySelectorAll(sel).forEach(e => e.classList.toggle('dep-hidden', hide));
}

function updateFoldUI() {
  const $ = id => document.getElementById(id);
  const v = id => $(id).value, c = id => $(id).checked;
  const opt = id => { const o = $(id).selectedOptions[0]; return o ? o.textContent : ''; };
  const spec = v('specType'), router = c('routerMode');

  // Felder nur zeigen, wenn sie gebraucht werden
  _dep('.dep-spec', spec === 'none');
  _dep('.dep-draft', !(spec === 'draft-mtp' || spec === 'draft-simple'));
  _dep('#nCpuMoe', !c('cpuMoe'));
  _dep('.dep-router', !router);

  setSum('sumModel', router ? 'Router-Modus (alle Modelle)'
    : selectedModel ? selectedModel.name + ' · ' + selectedModel.size
    : (modelCount ? modelCount + (modelCount === 1 ? ' Modell' : ' Modelle') + ' – keins gewählt' : 'kein Modell gewählt'));

  const ctx = parseInt(v('ctxSize')) || 0;
  const ctxTxt = ctx >= 1024 ? Math.round(ctx / 1024) + 'k' : String(ctx);
  const ct = document.querySelector('input[name="chatTemplate"]:checked');
  setSum('sumBasis', ctxTxt + ' Kontext · Cache ' + v('cacheTypeK') + '/' + v('cacheTypeV') +
    ' · FA ' + opt('flashAttn') + (ct && ct.value ? ' · ' + ct.nextElementSibling.textContent : '') +
    (opt('buildSel') ? ' · ' + opt('buildSel') : ''));

  setSum('sumAdv', v('threads') + '/' + v('threadsBatch') + ' Threads · Batch ' + v('batchSize') + '/' +
    v('ubatchSize') + ' · Port ' + v('port') + (c('mcpProxy') ? ' · MCP' : '') + (c('useJinja') ? '' : ' · Jinja aus'));

  const sp = [];
  if (spec !== 'none') sp.push(spec + ' (' + v('specDraftNMax') + ')');
  if (c('cpuMoe')) sp.push('CPU-MoE ' + v('nCpuMoe'));
  if (router) sp.push('Router · max ' + v('modelsMax'));
  setSum('sumSpec', sp.length ? sp.join(' · ') : 'aus');

  setSum('sumSampling', opt('samplingPreset'));

  const rpcs = rpcList();
  const okInfo = rpcs.map(a => rpcState[a]).filter(x => x && x.ok);
  const gb = okInfo.reduce((n, x) => n + x.free_mb, 0) / 1024;
  setSum('sumRpc', !rpcs.length ? 'aus'
    : rpcs.length + ' Helper' + (okInfo.length ? ' · ' + gb.toFixed(1).replace('.', ',') + ' GB frei' : ''));
}
document.addEventListener('input', updateFoldUI);
document.addEventListener('change', updateFoldUI);
updateFoldUI();

loadDirs();
loadModels();
fetch('/api/helper/status').then(r => r.json()).then(d => {
  if (d.running) { helperRunning = true; setRole('helper', true); }
}).catch(() => {});
fetch('/api/status').then(r => r.json()).then(d => {
  if (!d.running) return;
  if (role === 'helper') setRole('host', true);
  setStatus('running', 'Laeuft · Port ' + d.port + ' · ' + d.model);
  document.getElementById('btnStop').disabled = false;
  document.getElementById('btnChat').disabled = false;
  document.getElementById('btnLlama').disabled = false;
  if (d.log_line) addLog(d.log_line);
  pollStatus();
}).catch(() => {});

// ── Rolle: Host (llama-server) oder Helper (ggml-rpc-server) ──────────────
const $id = id => document.getElementById(id);
async function postJSON(url, body) {
  const r = await fetch(url, {method: 'POST', headers: {'Content-Type': 'application/json'},
                              body: JSON.stringify(body || {})});
  return r.json();
}
function setRole(r, force) {
  if (!force) {
    if (r === role) return;
    const busy = role === 'helper' ? helperRunning
      : (lastServerState === 'running' || lastServerState === 'starting');
    if (busy) { addLog('Erst stoppen, dann die Rolle wechseln.'); $id('foldLog').open = true; return; }
  }
  role = r;
  localStorage.setItem('role', r);
  document.body.classList.toggle('role-helper', r === 'helper');
  $id('roleHost').classList.toggle('on', r !== 'helper');
  $id('roleHelper').classList.toggle('on', r === 'helper');
  $id('roleHint').textContent = r === 'helper'
    ? 'stellt die Vega einem anderen Rechner zur Verfügung'
    : 'lädt ein Modell und startet llama-server';
  if (r === 'helper') {
    $id('btnStart').disabled = helperRunning;
    $id('btnStop').disabled = !helperRunning;
    if (!helperRunning) setStatus('stopped', 'Helper gestoppt');
    pollHelper(); pollMetrics();
  } else {
    $id('btnStart').disabled = !(selectedModel || $id('routerMode').checked);
    $id('btnStop').disabled = true;
    setStatus('stopped', 'Server gestoppt');
  }
}
function startAction() { return role === 'helper' ? startHelper() : startServer(); }
function stopAction() { return role === 'helper' ? stopHelper() : stopServer(); }

// Helper-Einstellungen merken
['helperPort', 'helperBind', 'helperCache'].forEach(id => {
  const el = $id(id), key = 'helper:' + id, saved = localStorage.getItem(key);
  if (saved !== null) { if (el.type === 'checkbox') el.checked = saved === '1'; else el.value = saved; }
  el.addEventListener('change', () => localStorage.setItem(key, el.type === 'checkbox' ? (el.checked ? '1' : '0') : el.value));
});

async function startHelper() {
  $id('btnStart').disabled = true;
  setStatus('starting', 'Starte Helper …');
  try {
    const d = await postJSON('/api/helper/start', {
      build: $id('helperBuild').value, port: parseInt($id('helperPort').value) || 50052,
      bind: $id('helperBind').value, cache: $id('helperCache').checked});
    if (!d.ok) { setStatus('error', 'Fehler: ' + d.error); $id('btnStart').disabled = false; return; }
    helperRunning = true;
    $id('btnStop').disabled = false;
    addLog('Helper gestartet → ' + d.address);
    pollHelper();
  } catch (e) { setStatus('error', 'Fehler: ' + e.message); $id('btnStart').disabled = false; }
}
async function stopHelper() {
  try { await postJSON('/api/helper/stop', {}); } catch {}
  helperRunning = false;
  setStatus('stopped', 'Helper gestoppt');
  $id('btnStart').disabled = false;
  $id('btnStop').disabled = true;
  pollHelper();
}
function copyHelperAddr() {
  const t = $id('helperAddr').textContent;
  if (navigator.clipboard) navigator.clipboard.writeText(t).then(() => addLog('Kopiert: ' + t)).catch(() => {});
}
const fmtRate = k => k == null ? '–' : (k >= 1024 ? (k / 1024).toFixed(1).replace('.', ',') + ' MB/s' : k + ' KB/s');
const fmtGB = mb => (mb / 1024).toFixed(1).replace('.', ',') + ' GB';
async function pollHelper() {
  try {
    const d = await (await fetch('/api/helper/status')).json();
    if (role !== 'helper') return;
    if (d.log_line) addLog(d.log_line);
    const was = helperRunning;
    helperRunning = !!d.running;
    const port = d.port || parseInt($id('helperPort').value) || 50052;
    if (d.running && d.port && document.activeElement !== $id('helperPort')) $id('helperPort').value = d.port;
    $id('helperAddr').textContent = d.ip ? d.ip + ':' + port : 'keine Netzwerkadresse';
    const notes = [];
    if (!d.rpc_builds || !d.rpc_builds.length)
      notes.push('Kein Build mit RPC-Server gefunden – llama.cpp mit -DGGML_RPC=ON bauen.');
    if (d.wifi) notes.push('Verbindung über WLAN (' + d.iface + ') – mit Kabel überträgt RPC deutlich schneller.');
    $id('helperNote').textContent = notes.join(' ');
    $id('helperNote').className = 'helper-note' + (notes.length ? ' warn' : '');
    const peers = d.peers || [];
    if (helperRunning) {
      setStatus('running', 'Helper läuft · ' + (d.ip || d.bind) + ':' + port + ' · ' +
        (peers.length ? 'verbunden mit ' + peers.join(', ') : 'wartet auf Host'));
      setSum('sumHelper', (peers.length ? peers.length + ' Host verbunden' : 'wartet auf Host') + ' · ' + d.device);
      $id('sumHelper').className = 'sec-sum ok';
    } else {
      if (was) setStatus(d.exit_code ? 'error' : 'stopped',
        d.exit_code ? 'Helper beendet (Code ' + d.exit_code + ') – siehe Log' : 'Helper gestoppt');
      setSum('sumHelper', 'gestoppt');
      $id('sumHelper').className = 'sec-sum';
    }
    $id('btnStart').disabled = helperRunning;
    $id('btnStop').disabled = !helperRunning;
    $id('mNet').textContent = d.net ? '↓ ' + fmtRate(d.net.rx_kbs) : '–';
    $id('mNetSub').textContent = (d.net ? '↑ ' + fmtRate(d.net.tx_kbs) + ' · ' : '') +
      (d.iface ? d.iface + (d.wifi ? ' · WLAN' : ' · Kabel') : '');
    $id('mPeers').textContent = !helperRunning ? 'Helper gestoppt' : (peers.length ? peers.join(', ') : 'noch keiner verbunden');
    $id('mPeersSub').textContent = helperRunning
      ? [d.protocol ? 'RPC ' + d.protocol : '', d.build + (d.version ? ' ' + d.version : ''), d.cache ? 'Cache an' : 'Cache aus']
          .filter(Boolean).join(' · ')
      : ' ';
  } catch {}
}
function _bar(id, frac, warnAt, hotAt) {
  const el = $id(id);
  const f = Math.max(0, Math.min(1, frac || 0));
  el.style.width = (f * 100).toFixed(0) + '%';
  el.className = f >= hotAt ? 'hot' : f >= warnAt ? 'warn' : '';
}
async function pollMetrics() {
  try {
    const d = await (await fetch('/api/sensors')).json();
    if (role !== 'helper') return;
    const g = d.gpu;
    if (!g) { setSum('sumMetrics', 'keine AMD-GPU'); return; }
    const has = x => x !== null && x !== undefined;
    $id('mTemp').textContent = has(g.temp) ? g.temp + ' °C' : '–';
    $id('mTempSub').textContent = 'Abschaltung bei 89 °C';
    _bar('mTempBar', has(g.temp) ? g.temp / 90 : 0, 0.8, 0.92);
    $id('mPower').textContent = has(g.power) ? Math.round(g.power) + ' W' : '–';
    $id('mPowerSub').textContent = g.power_limit ? 'Limit ' + g.power_limit + ' W (VegaPPT)'
      : (g.power_src === 'macos' ? 'macOS-Wert, ungenau · kein Limit' : ' ');
    _bar('mPowerBar', g.power_limit && has(g.power) ? g.power / g.power_limit : 0, 0.9, 1.0);
    $id('mUtil').textContent = has(g.util) ? g.util + ' %' : '–';
    $id('mUtilSub').textContent = has(d.cpu_load) ? 'CPU ' + d.cpu_load + ' %' : ' ';
    _bar('mUtilBar', has(g.util) ? g.util / 100 : 0, 2, 2);
    $id('mVram').textContent = has(g.vram_used) ? fmtGB(g.vram_used) : '–';
    $id('mVramSub').textContent = g.vram_total ? 'von ' + fmtGB(g.vram_total) : ' ';
    _bar('mVramBar', g.vram_total && has(g.vram_used) ? g.vram_used / g.vram_total : 0, 0.85, 0.97);
    $id('mFan').textContent = has(g.fan) ? g.fan + ' U/min' : '–';
    $id('mFanSub').textContent = has(g.fan_pct) ? g.fan_pct + ' %' : ' ';
    setSum('sumMetrics', [has(g.temp) ? g.temp + ' °C' : '', has(g.power) ? Math.round(g.power) + ' W' : '',
                          has(g.util) ? 'GPU ' + g.util + ' %' : ''].filter(Boolean).join(' · ') || '–');
  } catch {}
}
setInterval(() => { if (role === 'helper') { pollHelper(); pollMetrics(); } }, 2000);

// ── RPC-Verbund (Host) ──────────────────────────────────────
function renderRpcWarn() {
  const list = $id('rpcList');
  const old = list.querySelector('.rpc-warn');
  if (old) old.remove();
  const b = buildsMeta.find(x => x.name === $id('buildSel').value);
  if (rpcList().length && b && !b.rpc) {
    const rb = buildsMeta.find(x => x.rpc);
    const w = document.createElement('div');
    w.className = 'rpc-warn';
    w.textContent = '⚠ Der gewählte Build „' + b.name + '“ kann kein RPC' +
      (rb ? ' – unter Basis „' + rb.name + '“ wählen.' : ' – llama.cpp mit -DGGML_RPC=ON bauen.');
    list.prepend(w);
  }
}
function renderRpc() {
  const list = $id('rpcList');
  list.innerHTML = '';
  rpcList().forEach(a => {
    const x = rpcState[a];
    const row = document.createElement('div');
    row.className = 'rpc-item' + (x ? (x.ok ? ' ok' : ' bad') : '');
    const name = document.createElement('span');
    name.textContent = a;
    const st = document.createElement('span');
    st.className = 'rpc-state';
    st.textContent = !x ? 'nicht geprüft' : x.ok ? '✓ ' + fmtGB(x.free_mb) + ' frei von ' + fmtGB(x.total_mb) : '✕ ' + x.error;
    row.append(name, st);
    list.appendChild(row);
  });
  renderRpcWarn();
  updateFoldUI();
}
async function checkRpc() {
  const servers = rpcList();
  if (!servers.length) { $id('rpcList').innerHTML = '<span class="muted">Keine Helper eingetragen.</span>'; return; }
  $id('rpcList').innerHTML = '<span class="muted">Prüfe ' + servers.length + ' Helper …</span>';
  try {
    const d = await postJSON('/api/rpc/check', {servers, build: $id('buildSel').value});
    if (!d.ok) { $id('rpcList').innerHTML = ''; addLog('RPC: ' + d.error); return; }
    d.servers.forEach(x => { rpcState[x.addr] = x; });
  } catch (e) { addLog('RPC-Prüfung fehlgeschlagen: ' + e.message); }
  renderRpc();
}
(() => {
  const ds = $id('rpcDist');
  ds.value = localStorage.getItem('rpcDist') || 'vega';
  ds.addEventListener('change', () => { localStorage.setItem('rpcDist', ds.value); updatePreview(); scheduleFitCheck(0); });
})();
(() => {
  const el = $id('rpcServers');
  el.value = localStorage.getItem('rpcServers') || '';
  let t = null;
  el.addEventListener('input', () => {
    localStorage.setItem('rpcServers', el.value);
    updatePreview();
    renderRpc();
    clearTimeout(t);
    t = setTimeout(() => scheduleFitCheck(0), 900);
  });
  renderRpc();
})();
setRole(role, true);

function showAbout() { document.getElementById('aboutOverlay').classList.add('show'); }
function hideAbout() { document.getElementById('aboutOverlay').classList.remove('show'); }
document.addEventListener('keydown', e => { if (e.key === 'Escape') hideAbout(); });
</script>

<div class="overlay" id="aboutOverlay" onclick="if(event.target===this)hideAbout()">
  <div class="modal">
    <button class="modal-close" onclick="hideAbout()">✕</button>
    <div class="modal-title">bagueDev Community Launcher</div>
    <div class="modal-sub">Developed by bagueDev</div>
    <div class="modal-links">
      <a href="https://github.com/bagueDev" target="_blank" rel="noopener">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor"><path d="M12 0C5.37 0 0 5.37 0 12c0 5.31 3.435 9.795 8.205 11.385.6.105.825-.255.825-.57 0-.285-.015-1.23-.015-2.235-3.015.555-3.795-.735-4.035-1.41-.135-.345-.72-1.41-1.23-1.695-.42-.225-1.02-.78-.015-.795.945-.015 1.62.87 1.845 1.23 1.08 1.815 2.805 1.305 3.495.99.105-.78.42-1.305.765-1.605-2.67-.3-5.46-1.335-5.46-5.925 0-1.305.465-2.385 1.23-3.225-.12-.3-.54-1.53.12-3.18 0 0 1.005-.315 3.3 1.23.96-.27 1.98-.405 3-.405s2.04.135 3 .405c2.295-1.56 3.3-1.23 3.3-1.23.66 1.65.24 2.88.12 3.18.765.84 1.23 1.905 1.23 3.225 0 4.605-2.805 5.625-5.475 5.925.435.375.81 1.095.81 2.22 0 1.605-.015 2.895-.015 3.3 0 .315.225.69.825.57A12.02 12.02 0 0024 12c0-6.63-5.37-12-12-12z"/></svg>
        github.com/bagueDev
      </a>
      <a href="https://youtube.com/@bagueDev" target="_blank" rel="noopener">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor"><path d="M23.498 6.186a3.016 3.016 0 00-2.122-2.136C19.505 3.545 12 3.545 12 3.545s-7.505 0-9.377.505A3.017 3.017 0 00.502 6.186C0 8.07 0 12 0 12s0 3.93.502 5.814a3.016 3.016 0 002.122 2.136c1.871.505 9.376.505 9.376.505s7.505 0 9.377-.505a3.015 3.015 0 002.122-2.136C24 15.93 24 12 24 12s0-3.93-.502-5.814zM9.545 15.568V8.432L15.818 12l-6.273 3.568z"/></svg>
        youtube.com/@bagueDev
      </a>
    </div>
    <div class="modal-section">Frameworks</div>
    <div class="modal-grid">
      <span class="cat">Inference</span><span class="val">llama.cpp · Vulkan (MoltenVK)</span>
      <span class="cat">GPU</span><span class="val">AMD Vega 56/64 eGPU · VegaPPT</span>
      <span class="cat">Server</span><span class="val">Python http.server (nur Standardbibliothek)</span>
      <span class="cat">Sprache</span><span class="val">macOS say · optional Kokoro</span>
      <span class="cat">Basis</span><span class="val">bagueDev Community Launcher (V.I.N.CENT)</span>
    </div>
  </div>
</div>
</body>
</html>"""

HTML_CHAT = r"""<!DOCTYPE html>
<html lang="de">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>bagueDev Chat</title>
<link rel="icon" type="image/png" href="data:image/png;base64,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">

<style>
  :root {
    --bg: #0a0a0f;--surface: #111118;--border: #1e1e2e;--accent: #ff6b35;
    --accent2: #e040fb;--text: #e8e8f0;--muted: #555570;--green: #00e5a0;
    --mono: monospace;--sans: sans-serif;
  }
  * { margin: 0; padding: 0; box-sizing: border-box; }
  body {
    background: var(--bg);color: var(--text);font-family: var(--mono);
    height: 100vh;display: grid;
    grid-template-rows: auto 1fr auto;grid-template-columns: 1fr 339px;
    grid-template-areas: "header header" "chat sidebar" "input sidebar";
    overflow: hidden;
  }
  header {
    grid-area: header;padding: 14px 24px;border-bottom: 1px solid var(--border);
    display: flex;align-items: center;gap: 12px;background: var(--surface);
  }
  .back-btn {
    background: transparent;color: var(--muted);border: 1px solid var(--border);
    border-radius: 6px;padding: 6px 12px;font-family: var(--mono);font-size: 0.72rem;
    cursor: pointer;height: 30px;transition: color .2s,border-color .2s;
  }
  .back-btn:hover { color: var(--text); border-color: var(--muted); }
  .logo { font-family: var(--sans);font-weight: 800;font-size: 1.1rem;color: var(--accent);letter-spacing: -0.02em; }
  .logo span { color: var(--text); }
  .status-dot { width: 8px;height: 8px;border-radius: 50%;background: var(--muted);transition: background .3s;flex-shrink: 0; }
  .status-dot.online { background: var(--green);box-shadow: 0 0 8px var(--green); }
  .status-dot.error { background: var(--accent); }
  .status-text { font-size: 0.7rem;color: var(--muted);letter-spacing: .05em;text-transform: uppercase; }
  .model-badge { margin-left: auto;font-size: 0.65rem;color: var(--muted);background: var(--border);padding: 4px 10px;border-radius: 4px;max-width: 300px;overflow: hidden;text-overflow: ellipsis;white-space: nowrap; }
  #chat { grid-area: chat;overflow-y: auto;padding: 20px 24px;display: flex;flex-direction: column;gap: 16px;scrollbar-width: thin;scrollbar-color: var(--border) transparent; }
  .msg { display: flex;gap: 12px;animation: fadeUp 0.2s ease; }
  @keyframes fadeUp { from { opacity: 0;transform: translateY(6px); } to { opacity: 1;transform: translateY(0); } }
  .msg-role { font-size: 0.6rem;text-transform: uppercase;letter-spacing: .1em;padding-top: 3px;flex-shrink: 0;width: 40px; }
  .msg.user .msg-role { color: var(--accent); }
  .msg.assistant .msg-role { color: var(--accent2); }
  .msg.system .msg-role { color: var(--muted); }
  .msg-content { font-size: 0.85rem;line-height: 1.7;color: var(--text);flex: 1;white-space: pre-wrap;word-break: break-word; }
  .msg.user .msg-content { color: #c8c8e0; }
  .cursor { display: inline-block;width: 2px;height: 1em;background: var(--accent2);animation: blink .8s infinite;vertical-align: text-bottom;margin-left: 2px; }
  @keyframes blink { 0%,100% { opacity: 1; } 50% { opacity: 0; } }
  .input-area { grid-area: input;padding: 16px 24px 20px;border-top: 1px solid var(--border);background: var(--surface);display: flex;gap: 10px;align-items: flex-end; }
  textarea { flex: 1;background: var(--bg);border: 1px solid var(--border);border-radius: 8px;color: var(--text);font-family: var(--mono);font-size: 0.85rem;padding: 10px 14px;resize: none;min-height: 44px;max-height: 140px;outline: none;transition: border-color .2s;line-height: 1.5; }
  textarea:focus { border-color: var(--accent); }
  textarea::placeholder { color: var(--muted); }
  button { background: var(--accent);color: #000;border: none;border-radius: 8px;padding: 10px 18px;font-family: var(--sans);font-weight: 700;font-size: 0.8rem;cursor: pointer;transition: opacity .2s,transform .1s;white-space: nowrap;height: 44px;letter-spacing: .03em; }
  button:hover { opacity: .85; }
  button:active { transform: scale(.97); }
  button:disabled { opacity: .3;cursor: not-allowed; }
  #sendBtn.stop { background: #ef4444; color: #fff; }
  .btn-clear { background: transparent;color: var(--muted);border: 1px solid var(--border);font-family: var(--mono);font-weight: 400;font-size: .75rem; }
  aside { grid-area: sidebar;border-left: 1px solid var(--border);background: var(--surface);padding: 20px 16px;overflow-y: auto;display: flex;flex-direction: column;gap: 20px;scrollbar-width: thin;scrollbar-color: var(--border) transparent; }
  .section-title { font-family: var(--sans);font-size: .65rem;text-transform: uppercase;letter-spacing: .12em;color: var(--muted);margin-bottom: 10px; }
  .stat-grid { display: grid;grid-template-columns: 1fr 1fr;gap: 8px; }
  .stat-card { background: var(--bg);border: 1px solid var(--border);border-radius: 6px;padding: 10px 12px; }
  .stat-label { font-size: .6rem;color: var(--muted);text-transform: uppercase;letter-spacing: .08em;margin-bottom: 4px; }
  .stat-value { font-size: 1.1rem;font-weight: 600;color: var(--text); }
  .stat-value.green { color: var(--green); }
  .stat-value.orange { color: var(--accent); }
  .stat-value.purple { color: var(--accent2); }
  .stat-value.blue { color: #60a5fa; }
  .token-bar-wrap { background: var(--bg);border: 1px solid var(--border);border-radius: 6px;padding: 10px 12px; }
  .token-bar-label { display: flex;justify-content: space-between;font-size: .65rem;color: var(--muted);margin-bottom: 6px; }
  .token-bar { height: 4px;background: var(--border);border-radius: 2px;overflow: hidden; }
  .token-bar-fill { height: 100%;background: linear-gradient(90deg,var(--green),var(--accent2));border-radius: 2px;transition: width .3s;width: 0%; }
  .api-block { background: var(--bg);border: 1px solid var(--border);border-radius: 6px;padding: 10px 12px; }
  .api-url { font-size: .7rem;color: var(--green);word-break: break-all;margin-bottom: 8px; }
  .api-snippet { font-size: .62rem;color: var(--muted);line-height: 1.6;white-space: pre;overflow-x: auto; }
  .dev-links { display: flex;flex-direction: column;gap: 8px; }
  .dev-link { display: flex;align-items: center;gap: 8px;color: var(--muted);text-decoration: none;font-size: .7rem;padding: 6px 8px;border-radius: 6px;background: var(--bg);border: 1px solid var(--border);transition: color .15s,border-color .15s; }
  .dev-link:hover { color: var(--fg);border-color: var(--accent); }
  .dev-icon { width: 16px;height: 16px;flex-shrink: 0; }
  .empty-state { text-align: center;padding: 40px 20px;color: var(--muted);font-size: .8rem;line-height: 1.8; }
  .empty-state .big { font-size: 2rem;margin-bottom: 8px; }
  .sysprompt { width: 100%;height: 80px;background: var(--bg);border: 1px solid var(--border);border-radius: 6px;color: var(--text);font-family: var(--mono);font-size: .72rem;padding: 8px 10px;resize: vertical;outline:none;transition: border-color .2s; }
  .sysprompt:focus { border-color: var(--accent); }
  /* Aufklappbare Abschnitte in der Seitenleiste */
  aside { gap: 6px !important; }
  .side-sec { border: 1px solid var(--border);border-radius: 8px;background: var(--bg); }
  .side-sec > summary { list-style: none;cursor: pointer;display: flex;align-items: center;gap: 8px;padding: 10px 12px;user-select: none; }
  .side-sec > summary::-webkit-details-marker { display: none; }
  .side-sec > summary::before { content: '▸';color: var(--muted);font-size: .7rem;transition: transform .15s; }
  .side-sec[open] > summary::before { transform: rotate(90deg); }
  .side-sec > summary .section-title { margin: 0;flex-shrink: 0; }
  .side-sec > summary:hover .section-title { color: var(--text); }
  .side-sum { flex: 1;min-width: 0;text-align: right;font-size: .65rem;color: var(--text);opacity: .7;overflow: hidden;text-overflow: ellipsis;white-space: nowrap; }
  .side-sec[open] .side-sum { opacity: .35; }
  .side-sec > :not(summary) { margin: 0 12px 12px; }
  .sensor-grid { display: grid;grid-template-columns: 1fr 1fr;gap: 6px; }
  .sensor-card { background: var(--bg);border: 1px solid var(--border);border-radius: 6px;padding: 8px 10px; }
  .sensor-label { font-size: .55rem;color: var(--muted);text-transform: uppercase;letter-spacing: .08em;margin-bottom: 2px; }
  .sensor-value { font-size: .85rem;font-weight: 600;color: var(--text); }
  .sensor-value.hot { color: var(--accent); }
  .sensor-value.cool { color: var(--green); }
  .btn-about{background:transparent;color:var(--muted);border:1px solid var(--border);border-radius:6px;padding:4px 10px;font-family:var(--mono);font-size:.72rem;cursor:pointer;transition:color .2s,border-color .2s;flex-shrink:0;height:30px;}
  .btn-about:hover{color:var(--text);border-color:var(--muted);}
  .overlay{display:none;position:fixed;inset:0;z-index:1000;background:rgba(0,0,0,.6);backdrop-filter:blur(2px);align-items:center;justify-content:center;}
  .overlay.show{display:flex;}
  .modal{background:var(--surface);border:1px solid var(--border);border-radius:12px;padding:28px 32px;max-width:420px;width:90%;max-height:80vh;overflow-y:auto;position:relative;animation:fadeUp .2s ease;}
  .modal-close{position:absolute;top:12px;right:16px;background:none;border:none;color:var(--muted);font-size:1.2rem;cursor:pointer;padding:4px;line-height:1;}
  .modal-close:hover{color:var(--text);}
  .modal-title{font-family:var(--sans);font-weight:800;font-size:1.1rem;color:var(--accent);margin-bottom:4px;}
  .modal-sub{font-size:.65rem;color:var(--muted);text-transform:uppercase;letter-spacing:.12em;margin-bottom:16px;}
  .modal-section{font-size:.6rem;color:var(--muted);text-transform:uppercase;letter-spacing:.1em;margin-top:16px;margin-bottom:8px;}
  .modal-links{display:flex;gap:16px;margin-bottom:12px;}
  .modal-links a{color:var(--muted);text-decoration:none;font-size:.75rem;display:inline-flex;align-items:center;gap:5px;transition:color .15s;}
  .modal-links a:hover{color:var(--accent2);}
  .modal-grid{display:grid;grid-template-columns:auto 1fr;gap:4px 16px;font-size:.72rem;line-height:1.8;}
  .modal-grid .cat{color:var(--muted);white-space:nowrap;}
  .modal-grid .val{color:var(--text);}
</style>
</head>
<body>

<header>
  <button class="back-btn" onclick="window.location.href='/'">&#8592; Launcher</button>
  <div class="logo">bagueDev<span> Chat</span></div>
  <div class="status-dot" id="statusDot"></div>
  <div class="status-text" id="statusText">verbinde...</div>
  <div class="model-badge" id="modelBadge">&#8212;</div>
  <button class="btn-about" onclick="showAbout()" title="About">ℹ</button>
</header>

<div id="chat">
  <div class="empty-state"><div class="big">&#9889;</div>Verbinde mit llama-server...</div>
</div>

<div class="input-area">
  <textarea id="input" placeholder="Nachricht... (Enter = senden, Shift+Enter = Zeilenumbruch)" rows="1"></textarea>
  <button class="btn-clear" onclick="clearChat()">Leeren</button>
  <button class="btn-clear" onclick="exportChat()">Export MD</button>
  <label class="btn-clear" style="display:inline-flex;align-items:center;gap:6px;cursor:pointer;" title="Antwort vorlesen">
    <input type="checkbox" id="ttsSpeak" style="width:14px;height:14px;cursor:pointer;">&#128266;
  </label>
  <select id="ttsVoice" class="btn-clear" style="cursor:pointer;max-width:170px;" title="Stimme (macOS-Systemstimmen, offline)">
    <option value="">Stimmen laden…</option>
  </select>
  <button id="sendBtn" onclick="sendOrStop()" disabled>Senden</button>
</div>
<audio id="ttsAudio" style="display:none;" controls></audio>
<a id="ttsDl" class="btn-clear" style="display:none;" download="tts.wav">WAV</a>

<aside>
  <details class="side-sec" data-key="tokens" open>
    <summary><span class="section-title">Token Monitor</span><span class="side-sum" id="sumTokens"></span></summary>
    <div class="stat-grid">
      <div class="stat-card"><div class="stat-label">Tokens/s</div><div class="stat-value green" id="statTps">&#8212;</div></div>
      <div class="stat-card"><div class="stat-label">Gesamt</div><div class="stat-value orange" id="statTotal">0</div></div>
      <div class="stat-card"><div class="stat-label">Prompt</div><div class="stat-value" id="statPrompt">0</div></div>
      <div class="stat-card"><div class="stat-label">Antwort</div><div class="stat-value purple" id="statCompletion">0</div></div>
      <div class="stat-card"><div class="stat-label">Letzte Antwort</div><div class="stat-value blue" id="statTime">&#8212;</div></div>
      <div class="stat-card"><div class="stat-label">Gesamt Zeit</div><div class="stat-value" id="statTimeTotal">0s</div></div>
    </div>
    <div style="margin-top:8px">
      <div class="token-bar-wrap">
        <div class="token-bar-label"><span>Kontext</span><span id="ctxUsed">0 / 4096</span></div>
        <div class="token-bar"><div class="token-bar-fill" id="ctxBar"></div></div>
      </div>
    </div>
  </details>

  <details class="side-sec" data-key="sensors" open>
    <summary><span class="section-title">Sensoren</span><span class="side-sum" id="sumSensors"></span></summary>
    <div class="sensor-grid" id="sensors">
      <div class="sensor-card"><div class="sensor-label">GPU Temp</div><div class="sensor-value" id="senGpu">--</div></div>
      <div class="sensor-card"><div class="sensor-label">VRAM</div><div class="sensor-value" id="senJunc">--</div></div>
      <div class="sensor-card"><div class="sensor-label">Fan GPU</div><div class="sensor-value" id="senFan">--</div></div>
      <div class="sensor-card"><div class="sensor-label">Power</div><div class="sensor-value" id="senPpt">--</div></div>
      <div class="sensor-card"><div class="sensor-label">CPU Last</div><div class="sensor-value" id="senCpu">--</div></div>
      <div class="sensor-card"><div class="sensor-label">GPU Last</div><div class="sensor-value" id="senFanCpu">--</div></div>
      <div class="sensor-card"><div class="sensor-label" title="Noch verfügbarer Arbeitsspeicher">RAM frei</div><div class="sensor-value" id="senRam">--</div></div>
      <div class="sensor-card"><div class="sensor-label" title="Speicher von llama-server inkl. eingeblendeter Modelldatei">RAM Modell</div><div class="sensor-value" id="senRamLlama">--</div></div>
    </div>
  </details>

  <details class="side-sec" data-key="sysprompt">
    <summary><span class="section-title">System Prompt</span><span class="side-sum" id="sumSys"></span></summary>
    <textarea class="sysprompt" id="sysprompt" placeholder="Optional: Rolle / Anweisung..."></textarea>
  </details>

  <details class="side-sec" data-key="continue">
    <summary><span class="section-title">Continue.dev</span><span class="side-sum" id="sumApi"></span></summary>
    <div class="api-block">
      <div class="api-url" id="apiUrl">&#8212;</div>
      <div class="api-snippet" id="apiSnippet">Verbinde zuerst...</div>
    </div>
  </details>

  <details class="side-sec" data-key="devnotes">
    <summary><span class="section-title">Dev Notes</span><span class="side-sum" id="sumDev"></span></summary>
    <div class="dev-links">
      <a class="dev-link" href="https://github.com/bagueDev" target="_blank" rel="noopener">
        <svg class="dev-icon" viewBox="0 0 24 24" fill="currentColor"><path d="M12 0C5.37 0 0 5.37 0 12c0 5.31 3.435 9.795 8.205 11.385.6.105.825-.255.825-.57 0-.285-.015-1.23-.015-2.235-3.015.555-3.795-.735-4.035-1.41-.135-.345-.72-1.41-1.23-1.695-.42-.225-1.02-.78-.015-.795.945-.015 1.62.87 1.845 1.23 1.08 1.815 2.805 1.305 3.495.99.105-.78.42-1.305.765-1.605-2.67-.3-5.46-1.335-5.46-5.925 0-1.305.465-2.385 1.23-3.225-.12-.3-.54-1.53.12-3.18 0 0 1.005-.315 3.3 1.23.96-.27 1.98-.405 3-.405s2.04.135 3 .405c2.295-1.56 3.3-1.23 3.3-1.23.66 1.65.24 2.88.12 3.18.765.84 1.23 1.905 1.23 3.225 0 4.605-2.805 5.625-5.475 5.925.435.375.81 1.095.81 2.22 0 1.605-.015 2.895-.015 3.3 0 .315.225.69.825.57A12.02 12.02 0 0024 12c0-6.63-5.37-12-12-12z"/></svg>
        <span>github.com/bagueDev</span>
      </a>
      <a class="dev-link" href="https://youtube.com/@bagueDev" target="_blank" rel="noopener">
        <svg class="dev-icon" viewBox="0 0 24 24" fill="currentColor"><path d="M23.498 6.186a3.016 3.016 0 00-2.122-2.136C19.505 3.545 12 3.545 12 3.545s-7.505 0-9.377.505A3.017 3.017 0 00.502 6.186C0 8.07 0 12 0 12s0 3.93.502 5.814a3.016 3.016 0 002.122 2.136c1.871.505 9.376.505 9.376.505s7.505 0 9.377-.505a3.015 3.015 0 002.122-2.136C24 15.93 24 12 24 12s0-3.93-.502-5.814zM9.545 15.568V8.432L15.818 12l-6.273 3.568z"/></svg>
        <span>youtube.com/@bagueDev</span>
      </a>
    </div>
  </details>
</aside>

<script>
  // llama-server erlaubt per --cors-origins nur http://localhost:<Launcher-Port> – über 127.0.0.1 geöffnet umleiten
  if (location.hostname === '127.0.0.1') location.replace(location.href.replace('//127.0.0.1', '//localhost'));
  const params = new URLSearchParams(window.location.search);
  const SERVER_PORT = params.get('port') || 8080;
  const SERVER_URL  = 'http://localhost:' + SERVER_PORT;
  let messages = [], totalPromptTokens = 0, totalCompletionTokens = 0;
  let ctxLimit = parseInt(localStorage.getItem('ctxSize')) || 4096, isConnected = false;
  document.getElementById('ctxUsed').textContent = '0 / ' + ctxLimit;
  let totalElapsed = 0;
  let timerInterval = null;

  const chatEl  = document.getElementById('chat');
  const inputEl = document.getElementById('input');
  const sendBtn = document.getElementById('sendBtn');

  inputEl.addEventListener('input', () => {
    inputEl.style.height = 'auto';
    inputEl.style.height = Math.min(inputEl.scrollHeight, 140) + 'px';
  });
  inputEl.addEventListener('keydown', e => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); if (!sendBtn.disabled && !currentAbort) sendMessage(); }
  });

  // ── Seitenleiste: Auf/Zu merken, Zusammenfassung im Kopf ──
  document.querySelectorAll('details.side-sec[data-key]').forEach(d => {
    const saved = localStorage.getItem('side:' + d.dataset.key);
    if (saved !== null) d.open = saved === '1';
    d.addEventListener('toggle', () => localStorage.setItem('side:' + d.dataset.key, d.open ? '1' : '0'));
  });
  function sideSummaries() {
    const t = id => ((document.getElementById(id) || {}).textContent || '').trim();
    const ok = v => v && v !== '--' && v !== '\u2014';
    const set = (id, txt) => { const el = document.getElementById(id); if (el && el.textContent !== txt) { el.textContent = txt; el.title = txt; } };
    set('sumTokens', (ok(t('statTps')) ? t('statTps') + ' t/s · ' : '') + t('ctxUsed'));
    const sen = [];
    if (ok(t('senGpu'))) sen.push(t('senGpu'));
    if (ok(t('senPpt'))) sen.push(t('senPpt'));
    if (ok(t('senFanCpu'))) sen.push('GPU ' + t('senFanCpu'));
    set('sumSensors', sen.join(' · ') || '--');
    const sp = (document.getElementById('sysprompt') || {}).value || '';
    set('sumSys', sp.trim() ? sp.trim().replace(/\s+/g, ' ') : 'leer');
    const api = t('apiUrl');
    set('sumApi', ok(api) ? api.replace(/^https?:\/\//, '') : 'nicht verbunden');
    set('sumDev', 'GitHub · YouTube');
  }
  setInterval(sideSummaries, 1000);
  document.addEventListener('input', sideSummaries);
  sideSummaries();

  async function connect() {
    try {
      const r = await fetch(SERVER_URL + '/v1/models', {signal: AbortSignal.timeout(4000)});
      if (!r.ok) throw new Error();
      const data = await r.json();
      const modelName = data.data?.[0]?.id || 'local';
      document.getElementById('statusDot').className = 'status-dot online';
      document.getElementById('statusText').textContent = 'verbunden';
      document.getElementById('modelBadge').textContent = modelName;
      document.getElementById('apiUrl').textContent = SERVER_URL + '/v1';
      document.getElementById('apiSnippet').textContent =
        '- name: bagueDev\n  provider: openai\n  model: ' + modelName + '\n  apiBase: ' + SERVER_URL + '/v1\n  apiKey: none';
      isConnected = true;
      sendBtn.disabled = false;
      addSystemMsg('Verbunden: ' + modelName + ' auf Port ' + SERVER_PORT);
    } catch {
      document.getElementById('statusDot').className = 'status-dot error';
      document.getElementById('statusText').textContent = 'fehler';
      addSystemMsg('Kein Server auf Port ' + SERVER_PORT);
      setTimeout(connect, 4000);
    }
  }

  function addSystemMsg(text) {
    if (chatEl.querySelector('.empty-state')) chatEl.innerHTML = '';
    const el = document.createElement('div'); el.className = 'msg system';
    el.innerHTML = '<div class="msg-role">sys</div><div class="msg-content">' + text + '</div>';
    chatEl.appendChild(el); chatEl.scrollTop = chatEl.scrollHeight;
  }

  function escHtml(t) { return t.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;'); }

  let currentAbort = null;   // AbortController der laufenden Antwort

  function setSendMode(streaming) {
    sendBtn.textContent = streaming ? '■ Stopp' : 'Senden';
    sendBtn.classList.toggle('stop', streaming);
    sendBtn.title = streaming ? 'Antwort abbrechen' : '';
  }

  function sendOrStop() {
    if (currentAbort) { currentAbort.abort(); stopSpeaking(); return; }
    sendMessage();
  }

  async function sendMessage() {
    const text = inputEl.value.trim();
    if (!text || !isConnected || currentAbort) return;
    inputEl.value = ''; inputEl.style.height = 'auto';
    currentAbort = new AbortController();
    setSendMode(true);
    messages.push({role: 'user', content: text});

    const uel = document.createElement('div'); uel.className = 'msg user';
    uel.innerHTML = '<div class="msg-role">du</div><div class="msg-content">' + escHtml(text) + '</div>';
    chatEl.appendChild(uel);

    const ael = document.createElement('div'); ael.className = 'msg assistant';
    const cur = document.createElement('span'); cur.className = 'cursor';
    const ac  = document.createElement('div');  ac.className  = 'msg-content'; ac.appendChild(cur);
    ael.innerHTML = '<div class="msg-role">ki</div>'; ael.appendChild(ac);
    chatEl.appendChild(ael); chatEl.scrollTop = chatEl.scrollHeight;

  // Einfache Token-Zaehlung (approximativ)
  function countTokens(text) {
    if (!text) return 0;
    const words = text.split(/\s+/).filter(w => w.length > 0).length;
    const chars = text.replace(/\s/g, '').length;
    return Math.max(1, Math.round((words * 1.3 + chars) / 4));
  }

  let response = '', ct = 0, t0 = Date.now();
  const sp = document.getElementById('sysprompt').value.trim();
  
  // Qwen-Format Nachrichten mit <|im_start|> tokens
  // Qwen3 verwendet Standardmessages-Format, nur System wird eingebettet
  const modelBadge = document.getElementById('modelBadge').textContent.toLowerCase();
  const isQwen = modelBadge.includes('qwen');
  const isLlama = modelBadge.includes('llama') || modelBadge.includes('meta');
  
  let apiMsgs;
  if (isQwen) {
    apiMsgs = [];
    const sysContent = sp || 'You are Qwen, created by Alibaba Cloud. You are a helpful assistant.';
    apiMsgs.push({role: 'system', content: '<|im_start|>system\n' + sysContent + '<|im_end|>\n'});
    messages.forEach(m => {
      const role = m.role === 'user' ? 'user' : 'assistant';
      apiMsgs.push({role: role, content: '<|im_start|>' + role + '\n' + m.content + '<|im_end|>\n'});
    });
    // KEINE prefilled assistant message bei Qwen3 mit Thinking
  } else if (isLlama) {
    // Llama 3/4 Format mit special tokens
    apiMsgs = [];
    if (sp) {
      apiMsgs.push({role: 'system', content: sp});
    }
    messages.forEach(m => {
      apiMsgs.push(m);
    });
    apiMsgs.push({role: 'assistant', content: ''});
  } else {
    apiMsgs = [...(sp ? [{role:'system', content:sp}] : []), ...messages];
  }

  // Debug: log what's being sent
  console.log('Model:', modelBadge);
  console.log('Messages:', JSON.stringify(apiMsgs, null, 2));
  
  // Zähle Prompt-Token VOR dem Senden
  const promptText = apiMsgs.map(m => m.content).join('\n');
  totalPromptTokens = countTokens(promptText);
  document.getElementById('statPrompt').textContent = totalPromptTokens;

  // Hole Modelldetails fuer Kontextgroesse
  try {
    const mr = await fetch(SERVER_URL + '/v1/models', {signal: AbortSignal.timeout(4000)});
    if (mr.ok) {
      const mdata = await mr.json();
      const model = mdata.data?.[0];
      if (model?.permission?.[0]?.max_model_len) {
        ctxLimit = model.permission[0].max_model_len;
        document.getElementById('ctxUsed').textContent = '0 / ' + ctxLimit;
      }
    }
  } catch {}

  // Live-Timer
  clearInterval(timerInterval);
  timerInterval = setInterval(() => {
    const s = ((Date.now() - t0) / 1000).toFixed(1);
    document.getElementById('statTime').textContent = s + 's';
  }, 100);

    try {
      const r = await fetch(SERVER_URL + '/v1/chat/completions', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        signal: currentAbort.signal,
        body: JSON.stringify({
          model: 'local', 
          messages: apiMsgs, 
          stream: true, 
          max_tokens: parseInt(document.getElementById('maxTokens')?.value) || 2048
        })
      });
      if (!r.ok) {
        const errText = await r.text();
        throw new Error('Server responded with ' + r.status + ': ' + errText.slice(0, 200));
      }
      const reader = r.body.getReader(), decoder = new TextDecoder();
      let buffer = '';
      while (true) {
        const {done, value} = await reader.read(); 
        if (done) break;
        buffer += decoder.decode(value, {stream: true});
        const lines = buffer.split('\n');
        buffer = lines.pop() || '';
        for (const line of lines) {
          if (!line.startsWith('data: ')) continue;
          const d = line.slice(6).trim(); if (d === '[DONE]') continue;
          try {
            const j = JSON.parse(d);
            const delta = j.choices?.[0]?.delta?.content || '';
            response += delta; ct++;
            ac.textContent = response; ac.appendChild(cur); 
            if (chatEl.scrollHeight - chatEl.scrollTop - chatEl.clientHeight < 100) {
              chatEl.scrollTop = chatEl.scrollHeight;
            }
            const el = (Date.now() - t0) / 1000;
            document.getElementById('statTps').textContent = el > 0 ? (ct/el).toFixed(1) : '--';
            document.getElementById('statCompletion').textContent = ct;
            // Context-Bar immer aktualisieren
            const used = totalPromptTokens + ct;
            document.getElementById('ctxUsed').textContent = used + ' / ' + ctxLimit;
            document.getElementById('ctxBar').style.width = Math.min(used/ctxLimit*100, 100) + '%';
            document.getElementById('statTotal').textContent = totalPromptTokens + ct;
            if (j.usage) {
              totalPromptTokens = j.usage.prompt_tokens || totalPromptTokens;
              document.getElementById('statPrompt').textContent = totalPromptTokens;
            }
          } catch (e) {
            console.error('Parse error:', e, 'data:', d);
          }
        }
      }

      // Timer stoppen, Endergebnis
      clearInterval(timerInterval);
      const elapsed = (Date.now() - t0) / 1000;
      totalElapsed += elapsed;
      document.getElementById('statTime').textContent = elapsed.toFixed(1) + 's';
      document.getElementById('statTimeTotal').textContent = totalElapsed.toFixed(1) + 's';

      cur.remove(); messages.push({role: 'assistant', content: response});
      if (document.getElementById('ttsSpeak')?.checked && response.trim()) speakText(response);
      totalCompletionTokens += ct;
      document.getElementById('statTps').textContent = elapsed > 0 ? (ct/elapsed).toFixed(1) : '--';
      document.getElementById('statTotal').textContent = totalPromptTokens + totalCompletionTokens;
      document.getElementById('statPrompt').textContent = totalPromptTokens;
      document.getElementById('statCompletion').textContent = totalCompletionTokens;
    } catch(e) {
      clearInterval(timerInterval);
      cur.remove();
      if (e.name === 'AbortError') {
        // Abgebrochen: bisherigen Text behalten (llama-server stoppt, sobald die Verbindung zu ist)
        const elapsed = (Date.now() - t0) / 1000;
        totalElapsed += elapsed;
        totalCompletionTokens += ct;
        document.getElementById('statTime').textContent = elapsed.toFixed(1) + 's';
        document.getElementById('statTimeTotal').textContent = totalElapsed.toFixed(1) + 's';
        const note = document.createElement('div');
        note.style.cssText = 'font-size:.7rem;color:var(--muted);margin-top:4px;';
        note.textContent = '⏹ abgebrochen';
        ac.appendChild(note);
        if (response.trim()) messages.push({role: 'assistant', content: response});
      } else {
        ac.textContent = 'Fehler: ' + e.message;
      }
    }
    currentAbort = null;
    setSendMode(false);
    sendBtn.disabled = !isConnected; inputEl.focus();
  }

  function ttsClean(s) {
    return s.replace(/```[\s\S]*?```/g, ' ').replace(/`([^`]*)`/g, '$1')
      .replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1').replace(/\[([^\]]*)\]\([^)]*\)/g, '$1')
      .replace(/<[^>]+>/g, ' ').replace(/<\|[^|]*\|>/g, ' ')
      .replace(/[ \t]+/g, ' ').trim();
  }

  function ttsChunks(s) {
    const out = [];
    let cur = '';
    for (const part of s.split(/(?<=[.!?])\s+/)) {
      if ((cur + ' ' + part).trim().length > 2000) { if (cur) out.push(cur.trim()); cur = part; }
      else cur = (cur + ' ' + part).trim();
    }
    if (cur) out.push(cur.trim());
    return out.length ? out : [s.slice(0, 2000)];
  }

  let ttsRun = 0;   // erhöht sich bei Stopp/neuem Vorlesen, alte Läufe brechen ab
  function stopSpeaking() {
    ttsRun++;
    const audio = document.getElementById('ttsAudio');
    audio.onended = null; audio.pause();
  }

  async function loadVoices() {
    const sel = document.getElementById('ttsVoice');
    try {
      const voices = await (await fetch('/api/tts/voices')).json();
      sel.innerHTML = '';
      if (!voices.length) { sel.innerHTML = '<option value="">keine Stimmen</option>'; return; }
      let group = '';
      let og = null;
      voices.forEach(v => {
        if (v.lang !== group) { group = v.lang; og = document.createElement('optgroup'); og.label = v.lang === 'DE' ? 'Deutsch' : 'Englisch'; sel.appendChild(og); }
        const o = document.createElement('option'); o.value = v.id; o.textContent = v.name; og.appendChild(o);
      });
      const saved = localStorage.getItem('ttsVoice');
      if (saved && voices.some(v => v.id === saved)) sel.value = saved;
      sel.addEventListener('change', () => localStorage.setItem('ttsVoice', sel.value));
    } catch { sel.innerHTML = '<option value="">Stimmen nicht ladbar</option>'; }
  }
  loadVoices();

  async function speakText(text) {
    const audio = document.getElementById('ttsAudio');
    stopSpeaking();
    const run = ttsRun;
    try {
      const clean = ttsClean(text);
      if (!clean) return;
      const voice = document.getElementById('ttsVoice').value;
      const wavs = [];
      for (const chunk of ttsChunks(clean)) {
        const r = await fetch('/api/tts', {
          method: 'POST', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({text: chunk, voice})
        });
        const d = await r.json();
        if (run !== ttsRun) return;   // inzwischen gestoppt
        if (!d.ok) { console.error('TTS:', d.error); return; }
        wavs.push(d.audio);
      }
      if (run !== ttsRun) return;
      audio.style.display = 'block';
      let i = 0;
      audio.onended = () => {
        i++;
        if (i < wavs.length && run === ttsRun) { audio.src = wavs[i]; audio.play().catch(e => console.error('TTS play:', e)); }
      };
      audio.src = wavs[0];
      await audio.play().catch(e => console.error('TTS play:', e));
      const dl = document.getElementById('ttsDl');
      if (dl) { dl.href = wavs[0]; dl.style.display = ''; }
    } catch (e) { console.error('TTS:', e); }
  }

  function clearChat() {
    messages = []; totalPromptTokens = 0; totalCompletionTokens = 0; totalElapsed = 0;
    clearInterval(timerInterval);
    chatEl.innerHTML = '<div class="empty-state"><div class="big">&#9889;</div>Chat geleert.</div>';
    document.getElementById('statTps').textContent = '--';
    document.getElementById('statTotal').textContent = '0';
    document.getElementById('statPrompt').textContent = '0';
    document.getElementById('statCompletion').textContent = '0';
    document.getElementById('statTime').textContent = '--';
    document.getElementById('statTimeTotal').textContent = '0s';
    document.getElementById('ctxUsed').textContent = '0 / ' + ctxLimit;
    document.getElementById('ctxBar').style.width = '0%';
  }

  function exportChat() {
    if (!messages.length) { alert('Keine Nachrichten zum Exportieren.'); return; }
    let md = '# bagueDev Chat Export\n\n';
    md += '**Datum:** ' + new Date().toLocaleString('de-DE') + '\n\n';
    md += '## Token Statistik\n\n';
    md += '- **Prompt Tokens:** ' + totalPromptTokens + '\n';
    md += '- **Completion Tokens:** ' + totalCompletionTokens + '\n';
    md += '- **Gesamt:** ' + (totalPromptTokens + totalCompletionTokens) + '\n';
    md += '- **Zeit:** ' + totalElapsed.toFixed(1) + 's\n\n';
    md += '## Chatverlauf\n\n';
    const allMsgs = chatEl.querySelectorAll('.msg');
    allMsgs.forEach(m => {
      const role = m.classList.contains('user') ? 'du' : m.classList.contains('assistant') ? 'KI' : 'sys';
      const content = m.querySelector('.msg-content').textContent;
      md += '### ' + role + '\n\n' + content + '\n\n';
    });
    const blob = new Blob([md], {type: 'text/markdown'});
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = 'chat-' + Date.now() + '.md';
    a.click();
  }

  connect();
  setInterval(loadSensors, 4000);
  loadSensors();

  async function loadSensors() {
    try {
      const r = await fetch('/api/sensors', {signal: AbortSignal.timeout(5000)});
      const d = await r.json();
      if (!d.ok) return;
      const set = (id, txt, cls, title) => {
        const el = document.getElementById(id);
        el.textContent = txt;
        el.className = 'sensor-value' + (cls ? ' ' + cls : '');
        el.title = title || '';
      };
      const g = d.gpu;
      if (g) {
        set('senGpu', g.temp != null ? g.temp + '°C' : '--',
            g.temp != null && g.temp > 85 ? 'hot' : g.temp != null && g.temp < 50 ? 'cool' : '');
        if (g.vram_used != null && g.vram_total) {
          const pct = Math.round(g.vram_used / g.vram_total * 100);
          set('senJunc', g.vram_used + ' / ' + g.vram_total + ' MiB', pct > 90 ? 'hot' : pct < 30 ? 'cool' : '');
        } else {
          set('senJunc', g.vram_used != null ? g.vram_used + ' MiB' : '--');
        }
        // Vega meldet "Fan Speed(RPM)" immer als 0, nur der Prozentwert stimmt
        set('senFan', g.fan ? g.fan + ' RPM' : (g.fan_pct != null ? g.fan_pct + ' %' : '--'));
        if (g.power_src === 'smu') {
          const w = g.power != null ? g.power : '--';
          if (g.power_target > 0 && !g.power_limit)
            set('senPpt', w + ' W · kein Limit!', 'hot',
                'VegaPPT hat das Power-Limit (' + g.power_target + ' W) noch nicht gesetzt');
          else if (g.power_limit)
            set('senPpt', w + ' / ' + g.power_limit + ' W', '',
                'Echte Leistung von der SMU / aktives Power-Limit (VegaPPT)');
          else
            set('senPpt', w + ' W', '', 'Echte Leistung von der SMU (VegaPPT), kein Limit gesetzt');
        } else {
          set('senPpt', g.power != null ? '≈' + g.power + ' W' : '--', '',
              'Wert von macOS, unter Last stark überhöht. Echte Werte mit der VegaPPT-Kext.');
        }
        set('senFanCpu', g.util != null ? g.util + ' %' : '--', g.util != null && g.util > 90 ? 'hot' : '');
      } else {
        ['senGpu','senJunc','senFan','senPpt','senFanCpu'].forEach(id => set(id, '--'));
        set('senGpu', 'keine eGPU');
      }
      const gb = mb => (mb / 1024).toFixed(1);
      if (d.ram_free != null && d.ram_total) {
        const pct = Math.round(d.ram_free / d.ram_total * 100);
        set('senRam', gb(d.ram_free) + ' / ' + gb(d.ram_total) + ' GB', pct < 10 ? 'hot' : pct > 40 ? 'cool' : '');
      } else set('senRam', '--');
      set('senRamLlama', d.ram_llama != null ? gb(d.ram_llama) + ' GB' : '--');
      set('senCpu', d.cpu_load != null ? d.cpu_load + ' %' : '--',
          d.cpu_load != null && d.cpu_load > 90 ? 'hot' : d.cpu_load != null && d.cpu_load < 30 ? 'cool' : '');
    } catch {}
  }

function showAbout() { document.getElementById('aboutOverlay').classList.add('show'); }
function hideAbout() { document.getElementById('aboutOverlay').classList.remove('show'); }
document.addEventListener('keydown', e => { if (e.key === 'Escape') hideAbout(); });
</script>

<div class="overlay" id="aboutOverlay" onclick="if(event.target===this)hideAbout()">
  <div class="modal">
    <button class="modal-close" onclick="hideAbout()">✕</button>
    <div class="modal-title">bagueDev Chat</div>
    <div class="modal-sub">Developed by bagueDev</div>
    <div class="modal-links">
      <a href="https://github.com/bagueDev" target="_blank" rel="noopener">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor"><path d="M12 0C5.37 0 0 5.37 0 12c0 5.31 3.435 9.795 8.205 11.385.6.105.825-.255.825-.57 0-.285-.015-1.23-.015-2.235-3.015.555-3.795-.735-4.035-1.41-.135-.345-.72-1.41-1.23-1.695-.42-.225-1.02-.78-.015-.795.945-.015 1.62.87 1.845 1.23 1.08 1.815 2.805 1.305 3.495.99.105-.78.42-1.305.765-1.605-2.67-.3-5.46-1.335-5.46-5.925 0-1.305.465-2.385 1.23-3.225-.12-.3-.54-1.53.12-3.18 0 0 1.005-.315 3.3 1.23.96-.27 1.98-.405 3-.405s2.04.135 3 .405c2.295-1.56 3.3-1.23 3.3-1.23.66 1.65.24 2.88.12 3.18.765.84 1.23 1.905 1.23 3.225 0 4.605-2.805 5.625-5.475 5.925.435.375.81 1.095.81 2.22 0 1.605-.015 2.895-.015 3.3 0 .315.225.69.825.57A12.02 12.02 0 0024 12c0-6.63-5.37-12-12-12z"/></svg>
        github.com/bagueDev
      </a>
      <a href="https://youtube.com/@bagueDev" target="_blank" rel="noopener">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor"><path d="M23.498 6.186a3.016 3.016 0 00-2.122-2.136C19.505 3.545 12 3.545 12 3.545s-7.505 0-9.377.505A3.017 3.017 0 00.502 6.186C0 8.07 0 12 0 12s0 3.93.502 5.814a3.016 3.016 0 002.122 2.136c1.871.505 9.376.505 9.376.505s7.505 0 9.377-.505a3.015 3.015 0 002.122-2.136C24 15.93 24 12 24 12s0-3.93-.502-5.814zM9.545 15.568V8.432L15.818 12l-6.273 3.568z"/></svg>
        youtube.com/@bagueDev
      </a>
    </div>
    <div class="modal-section">Frameworks</div>
    <div class="modal-grid">
      <span class="cat">Inference</span><span class="val">llama.cpp · Vulkan (MoltenVK)</span>
      <span class="cat">GPU</span><span class="val">AMD Vega 56/64 eGPU · VegaPPT</span>
      <span class="cat">Server</span><span class="val">Python http.server (nur Standardbibliothek)</span>
      <span class="cat">Sprache</span><span class="val">macOS say · optional Kokoro</span>
      <span class="cat">Basis</span><span class="val">bagueDev Community Launcher (V.I.N.CENT)</span>
    </div>
  </div>
</div>
</body>
</html>"""


# Alte Launcher-Werte auf gültige llama.cpp-Namen abbilden ("draft"/"ngram" kennt llama-server nicht
# und bricht mit "unknown speculative type" ab).
SPEC_ALIASES = {"draft": "draft-simple", "ngram": "ngram-simple"}


def _generate_modelfile_ini(preset_path, models_dir, body):
    """Generiert eine modelfile.ini aus aktuellen Einstellungen für Router-Modus."""
    # Alle models_dirs rekursiv scannen (nicht nur das erste)
    gguf_files = []
    seen_names = set()
    for d in models_dirs:
        p = Path(d)
        if p.exists():
            for f in sorted(p.rglob("*.gguf")):
                if f.name.startswith("mtp-"):
                    continue
                if f.name not in seen_names:
                    seen_names.add(f.name)
                    gguf_files.append(f)
    gguf_files.sort(key=lambda f: f.name)
    
    ctx = body.get("ctx_size", 4096)
    cache_k = body.get("cache_type_k", "q4_0")
    cache_v = body.get("cache_type_v", "q4_0")
    batch = body.get("batch_size", 512)
    ubatch = body.get("ubatch_size", 512)
    mt = body.get("max_tokens", 2048)
    temp = body.get("sampling_temp", 0.80)
    top_p = body.get("sampling_top_p", 0.95)
    top_k = body.get("sampling_top_k", 40)
    repeat = body.get("sampling_repeat", 1.00)
    reasoning = body.get("reasoning", "deepseek")
    ngl = body.get("ngl", 99)
    cpu_moe = body.get("n_cpu_moe", 15) if body.get("cpu_moe", False) else None
    spec_type = SPEC_ALIASES.get(body.get("spec_type", "none"), body.get("spec_type", "none"))
    spec_n_max = body.get("spec_draft_n_max", 4)
    model_draft = body.get("model_draft", "")
    chat_template = body.get("chat_template", "")
    use_jinja = body.get("use_jinja", True)
    
    lines = []
    # Globale Defaults
    lines.append("[*]")
    lines.append(f"ngl = {ngl}")
    lines.append(f"ctx-size = {ctx}")
    lines.append(f"cache-type-k = {cache_k}")
    lines.append(f"cache-type-v = {cache_v}")
    lines.append(f"batch-size = {batch}")
    lines.append(f"ubatch-size = {ubatch}")
    lines.append(f"n-predict = {mt}")
    lines.append(f"temp = {temp}")
    lines.append(f"top-p = {top_p}")
    lines.append(f"top-k = {top_k}")
    lines.append(f"repeat-penalty = {repeat}")
    lines.append(f"reasoning-format = {reasoning}")
    if use_jinja:
        lines.append("jinja = true")
    if cpu_moe is not None:
        lines.append(f"n-cpu-moe = {cpu_moe}")
    if spec_type and spec_type != "none":
        lines.append(f"spec-type = {spec_type}")
        lines.append(f"spec-draft-n-max = {spec_n_max}")
        if model_draft:
            lines.append(f"model-draft = {model_draft}")
        if spec_type == "ngram-mod":
            lines.append("spec-ngram-mod-n-match = 24")
            lines.append("spec-ngram-mod-n-min = 48")
            lines.append("spec-ngram-mod-n-max = 64")
    lines.append("")
    
    # Per-Modell Sektionen
    for gguf in gguf_files:
        name = gguf.stem
        lines.append(f"[{name}]")
        lines.append(f"model = {gguf}")
        if chat_template == "qwen":
            lines.append(f"chat-template-file = {os.path.join(os.path.dirname(os.path.abspath(__file__)), 'qwen_fixed.jinja')}")
        elif chat_template == "gemma":
            lines.append(f"chat-template-file = {os.path.join(os.path.dirname(os.path.abspath(__file__)), 'gemma_fixed.jinja')}")
        elif chat_template == "gptoss":
            lines.append(f"chat-template-file = {os.path.join(os.path.dirname(os.path.abspath(__file__)), 'gptoss_fixed.jinja')}")
        lines.append("")
    
    with open(preset_path, 'w', encoding='utf-8') as f:
        f.write("\n".join(lines))
    print(f"✅ modelfile.ini generiert: {preset_path} ({len(gguf_files)} Modelle)")

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args): pass

    def send_json(self, data, code=200):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", len(body))
        _cors_headers(self)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        global models_dirs
        path = self.path.split("?")[0]

        if path == "/":
            body = (HTML_LAUNCHER.replace("__THREADS_BATCH__", str(CPU_PHYSICAL))
                    .replace("__THREADS__", str(CPU_LOGICAL)).encode())
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", len(body))
            self.end_headers()
            self.wfile.write(body)

        elif path == "/chat":
            body = HTML_CHAT.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", len(body))
            self.end_headers()
            self.wfile.write(body)

        elif path == "/api/browse":
            if not _is_origin_allowed(self):
                self.send_json({"ok": False, "error": "Fremde Origin blockiert"}, 403)
                return
            from urllib.parse import parse_qs, urlparse
            req = parse_qs(urlparse(self.path).query).get("path", [""])[0].strip()
            home = os.path.expanduser("~")
            start = req or (models_dirs[0] if models_dirs else "") or home
            try:
                p = Path(start).expanduser().resolve()
                while not p.is_dir() and p != p.parent:
                    p = p.parent
            except (OSError, RuntimeError):
                self.send_json({"ok": False, "error": "Ungültiger Pfad: " + start})
                return

            def _count_gguf(d):
                try:
                    with os.scandir(d) as it:
                        return sum(1 for e in it if e.name.lower().endswith(".gguf") and e.is_file())
                except OSError:
                    return 0

            dirs = []
            try:
                with os.scandir(p) as it:
                    for e in it:
                        if e.name.startswith("."):
                            continue
                        try:
                            if e.is_dir():
                                dirs.append(e.name)
                        except OSError:
                            continue
            except PermissionError:
                self.send_json({"ok": False, "error": "Keine Berechtigung für: " + str(p)})
                return
            except OSError as e:
                self.send_json({"ok": False, "error": "Ordner nicht lesbar: " + str(e)})
                return
            dirs.sort(key=str.lower)
            dirs = [{"name": n, "gguf": _count_gguf(p / n)} for n in dirs[:500]]
            files = []
            if parse_qs(urlparse(self.path).query).get("files", [""])[0] == "1":
                try:
                    with os.scandir(p) as it:
                        for e in it:
                            if (not e.name.startswith(".") and e.name.lower().endswith(".gguf")
                                    and e.is_file()):
                                mb = e.stat().st_size / 1048576
                                files.append({"name": e.name,
                                              "size": f"{mb/1024:.1f} GB" if mb >= 1024 else f"{mb:.0f} MB"})
                except OSError:
                    pass
                files.sort(key=lambda f: f["name"].lower())
            roots = [r for r in (home, "/Volumes", "/") if os.path.isdir(r)]
            self.send_json({
                "ok": True,
                "path": str(p),
                "parent": str(p.parent) if p.parent != p else None,
                "dirs": dirs,
                "gguf_here": _count_gguf(p),
                "files": files[:500],
                "roots": roots,
            })

        elif path == "/api/models":
            models = []
            seen = set()
            for d in models_dirs:
                p = Path(d)
                if p.exists():
                    for f in sorted(p.glob("*.gguf")):
                        if f.name.startswith("mtp-"):
                            continue
                        if f.name not in seen:
                            seen.add(f.name)
                            size_mb = f.stat().st_size / (1024 * 1024)
                            size_str = f"{size_mb/1024:.1f} GB" if size_mb >= 1024 else f"{size_mb:.0f} MB"
                            models.append({"name": f.name, "path": str(f), "size": size_str, "dir": d})
            self.send_json(models)

        elif path == "/api/mtp-models":
            mtp_models = []
            seen = set()
            for d in models_dirs:
                p = Path(d)
                if p.exists():
                    for f in sorted(p.glob("mtp-*.gguf")):
                        if f.name not in seen:
                            seen.add(f.name)
                            mtp_models.append({"name": f.name, "path": str(f)})
            self.send_json(mtp_models)

        elif path == "/api/dirs":
            self.send_json(models_dirs)

        elif path == "/api/status":
            global server_process
            running = server_process is not None and server_process.poll() is None
            lines = []
            while log_pending and len(lines) < 50:
                lines.append(log_pending.popleft())
            log_line = "\n".join(lines)
            model = ("Router-Modus" if running and globals().get("_router_mode", False)
                     else (_current_model if running else ""))
            foreign = None if running else foreign_llama_server(SERVER_PORT)
            if foreign:
                running, model = True, (foreign["model"] or "llama-server") + " (extern)"
            loading = False
            if running:
                try:
                    urllib.request.urlopen(f"http://127.0.0.1:{SERVER_PORT}/health", timeout=0.5)
                except urllib.error.HTTPError as e:
                    loading = e.code == 503
                except Exception:
                    pass
            self.send_json({
                "running": running,
                "loading": loading,
                "port": SERVER_PORT,
                "model": model,
                "external": bool(foreign),
                "log_line": log_line,
            })

        elif path == "/api/sensors":
            self.send_json(mac_sensors())

        elif path == "/api/egpu/status":
            self.send_json({
                "ppt": vegappt_status(with_power=False),
                "amd_gpu": has_amd_gpu(),
                "amd_device": amd_vulkan_device() if has_amd_gpu() else None,
            })

        elif path == "/api/tts/voices":
            voices = list(mac_voices())
            if kokoro_available():
                voices += [{"id": v, "name": v + " (Kokoro)", "lang": "DE" if v.startswith("DE ") else "EN"}
                           for v in sorted(KOKORO_VOICES)]
            self.send_json(voices)

        elif path == "/api/builds":
            self.send_json([{"name": b["name"], "version": b["version"], "rpc": b.get("rpc", False)}
                            for b in BUILDS])

        elif path == "/api/helper/status":
            running = helper_process is not None and helper_process.poll() is None
            iface, ip = lan_address()
            lines = []
            while log_pending and len(lines) < 50:
                lines.append(log_pending.popleft())
            info = dict(_helper_info) if running else {}
            proto = ""
            for line in log_buffer:
                m = re.search(r"Starting RPC server (v[\d.]+)", line)
                if m:
                    proto = m.group(1)
            self.send_json({
                "running": running, **info, "protocol": proto if running else "",
                "peers": helper_peers(helper_process.pid) if running else [],
                "iface": iface, "ip": ip, "wifi": bool(iface and _is_wifi(iface)),
                "net": net_rate(iface),
                "exit_code": helper_process.returncode if helper_process is not None and not running else None,
                "log_line": "\n".join(lines),
                "rpc_builds": [b["name"] for b in BUILDS if rpc_server_binary(b)],
            })

        elif path == "/api/logs":
            self.send_json({"lines": list(log_buffer)})

        elif self.path == "/api/config":
            self.send_json({"models_dirs": models_dirs})

        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        global server_process, SERVER_PORT, models_dirs, _current_model, helper_process, _helper_info

        if self.path.startswith("/api/"):
            if not _is_origin_allowed(self):
                self.send_json({"ok": False, "error": "Fremde Origin blockiert"}, 403)
                return
            ctype = self.headers.get("Content-Type", "")
            if "application/json" not in ctype and self.path in ("/api/start", "/api/stop", "/api/dirs/add", "/api/dirs/remove",
                                                                 "/api/helper/start", "/api/helper/stop"):
                self.send_json({"ok": False, "error": "Content-Type application/json erforderlich"}, 403)
                return

        length = int(self.headers.get("Content-Length", 0))
        try:
            body = json.loads(self.rfile.read(length)) if length else {}
        except:
            self.send_json({"ok": False, "error": "Ungültiges JSON"}, 400)
            return

        if self.path == "/api/start":
            build = _build_for(body.get("build", ""))
            server_bin = build["server"]
            rpc_servers = rpc_addresses(body.get("rpc_servers", []))
            if rpc_servers:
                if not build.get("rpc"):
                    self.send_json({"ok": False, "error": "Build „" + build["name"] + "“ kann kein RPC – "
                                    "unter Basis einen RPC-Build wählen"})
                    return
                bad = [r for r in rpc_check(rpc_servers, build) if not r["ok"]]
                if bad:
                    self.send_json({"ok": False, "error": "; ".join(r["addr"] + ": " + r["error"] for r in bad)})
                    return
            with proc_lock:
                _stop_process(server_process)
                _stop_process(helper_process)
            SERVER_PORT = body.get("port", 8080)
            # llama-server, den ein früherer (hart beendeter) Launcher hinterlassen hat, belegt sonst den Port
            foreign = foreign_llama_server(SERVER_PORT)
            if foreign:
                stop_foreign(foreign["pid"])
            cache_type_k = body.get("cache_type_k", "q4_0")
            cache_type_v = body.get("cache_type_v", "q4_0")
            # Gemma (auch Finetunes wie Nemotron-E4B) liefert mit quantisiertem KV-Cache
            # Unsinn oder stürzt ab -> f16 erzwingen. Architektur aus dem GGUF lesen, nicht aus dem Namen.
            model_path = body.get("model", "")
            arch = gguf_architecture(model_path) if model_path else None
            force_f16 = (arch or "").startswith("gemma") or "gemma" in Path(model_path).name.lower()
            if force_f16 and (cache_type_k != "f16" or cache_type_v != "f16"):
                cache_type_k = cache_type_v = "f16"
            # Flash Attention: "auto" | "on" | "off" (alte Clients schicken true/false)
            # Standard "off": auf der Vega (MoltenVK) bremst FA – tg ~11 statt ~27 t/s, pp halb so schnell
            flash_attn = body.get("flash_attn", "off")
            if flash_attn is True:
                flash_attn = "on"
            elif flash_attn is False or flash_attn not in ("auto", "on", "off"):
                flash_attn = "off"
            # Quantisierter V-Cache geht in llama.cpp nur mit Flash Attention
            # ("quantized V cache requires flash_attn") -> bei "aus" V auf f16 stellen statt Startabbruch
            fa_fixed_v = flash_attn == "off" and cache_type_v != "f16"
            if fa_fixed_v:
                cache_type_v = "f16"
            # GPU-Erkennung: mit AMD-eGPU auf Vulkan0 (MoltenVK) auslagern, sonst reiner CPU-Modus
            # Vega über ihren Namen in --list-devices wählen; ohne eGPU nur CPU (die Intel UHD 630
            # ist laut Messung in jeder Kombination langsamer als die CPU und kann kein Flash Attention).
            amd_dev = amd_vulkan_device(max_age=0) if has_amd_gpu(max_age=0) else None
            gpu_available = amd_dev is not None
            # Geräte: Vega plus je Helper ein RPC-Gerät (RPC0, RPC1 … in der Reihenfolge von --rpc)
            devices = ([amd_dev] if gpu_available else []) + [f"RPC{i}" for i in range(len(rpc_servers))]
            ngl = body.get("ngl", 99) if devices else 0
            # --rpc muss vor --device stehen: erst damit kennt llama-server die Geräte RPC0, RPC1 …
            device_flag = (["--rpc", ",".join(rpc_servers)] if rpc_servers else []) + \
                ["--device", ",".join(devices) if devices else "none"]
            threads = body.get("threads", CPU_LOGICAL)
            threads_batch = body.get("threads_batch", CPU_PHYSICAL)
            batch_size = body.get("batch_size", 512)
            ubatch_size = body.get("ubatch_size", 512)
            mcp_proxy = body.get("mcp_proxy", False)
            mcp_flag = ["--webui-mcp-proxy"] if mcp_proxy else []
            spec_type = SPEC_ALIASES.get(body.get("spec_type", "none"), body.get("spec_type", "none"))
            spec_flag = []
            if spec_type and spec_type != "none":
                spec_flag += ["--spec-type", spec_type, "--spec-draft-n-max", str(body.get("spec_draft_n_max", 4))]
                model_draft = body.get("model_draft", "")
                if model_draft:
                    spec_flag += ["-md", model_draft]
                if spec_type == "ngram-mod":
                    spec_flag += ["--spec-ngram-mod-n-match", "24", "--spec-ngram-mod-n-min", "48", "--spec-ngram-mod-n-max", "64"]
            
            # Validierungswarnung: MTP mit non-MTP-Draft
            model_draft = body.get("model_draft", "")
            if spec_type == "draft-mtp" and model_draft and "mtp" not in model_draft.lower():
                print(f"⚠️  MTP benötigt einen MTP-Head (mtp-*.gguf), kein reguläres Draft-Modell: {model_draft}")
            moe_flag = []
            if body.get("cpu_moe", False):
                try:
                    n_cpu_moe = max(0, int(body.get("n_cpu_moe", 15)))
                except:
                    n_cpu_moe = 15
                moe_flag += ["--n-cpu-moe", str(n_cpu_moe)]
            use_jinja = body.get("use_jinja", True)
            router_mode = body.get("router_mode", False)
            globals()["_router_mode"] = router_mode
            if router_mode:
                # Bestes Verzeichnis für Router-Modus: das mit den meisten .gguf-Dateien
                _best_dir = body.get("models_dir") or ""
                if not _best_dir:
                    _best_count = 0
                    for d in models_dirs:
                        p = Path(d)
                        if p.exists():
                            _c = len([f for f in p.rglob("*.gguf") if not f.name.startswith("mtp-")])
                            if _c > _best_count:
                                _best_count = _c
                                _best_dir = d
                if not _best_dir and models_dirs:
                    _best_dir = models_dirs[0]
                models_dir = _best_dir
                models_max = body.get("models_max", 1)
                models_preset = body.get("models_preset", "")
                cmd = [
                    server_bin,
                    "--models-dir",   models_dir,
                    "--models-max",   str(models_max),
                ]
                if models_preset:
                    cmd += ["--models-preset", models_preset]
                cmd += [
                    "-ngl",           str(ngl),
                    "--ctx-size",     str(body.get("ctx_size", 4096)),
                    "--threads",      str(threads),
                    "--threads-batch", str(threads_batch),
                    "--port",         str(SERVER_PORT),
                    "--host",         SERVER_HOST,
                    "--cache-type-k", cache_type_k,
                    "--cache-type-v", cache_type_v,
                    "--batch-size",   str(batch_size),
                    "--ubatch-size",  str(ubatch_size),
                    "--n-predict", str(body.get("max_tokens", 2048)),
                ] + device_flag + mcp_flag + moe_flag
                # spec_flag only if no per-model INI (global default)
                if not models_preset:
                    cmd += spec_flag
            else:
                cmd = [
                    server_bin,
                    "-m",             body["model"],
                    "-ngl",           str(ngl),
                    "--ctx-size",     str(body.get("ctx_size", 4096)),
                    "--threads",      str(threads),
                    "--threads-batch", str(threads_batch),
                    "--port",         str(SERVER_PORT),
                    "--host",         SERVER_HOST,
                    "--cache-type-k", cache_type_k,
                    "--cache-type-v", cache_type_v,
                    "--batch-size",   str(batch_size),
                    "--ubatch-size",  str(ubatch_size),
                    "--n-predict", str(body.get("max_tokens", 2048)),
                ] + device_flag + mcp_flag + spec_flag + moe_flag
            reasoning = body.get("reasoning", "deepseek")
            chat_template = body.get("chat_template", "")
            if chat_template == "gptoss":
                reasoning = "none"
            if reasoning in ("auto", "none", "deepseek", "deepseek-legacy"):
                cmd += ["--reasoning-format", reasoning]
            base = os.path.dirname(os.path.abspath(__file__))
            if chat_template == "gptoss":
                cmd += ["--chat-template-file", os.path.join(base, "gptoss_fixed.jinja")]
            elif chat_template == "qwen":
                cmd += ["--chat-template-file", os.path.join(base, "qwen_fixed.jinja")]
            elif chat_template == "gemma":
                cmd += ["--chat-template-file", os.path.join(base, "gemma_fixed.jinja")]
            elif use_jinja:
                cmd += ["--jinja"]
            sampling_preset = body.get("sampling_preset", "default")
            if sampling_preset == "custom":
                cmd += ["--temp", str(body.get("sampling_temp", 0.80)),
                        "--repeat-penalty", str(body.get("sampling_repeat", 1.00)),
                        "--top-k", str(body.get("sampling_top_k", 40)),
                        "--top-p", str(body.get("sampling_top_p", 0.95))]
                extra = body.get("sampling_extra", "").strip()
                if extra:
                    cmd += shlex.split(extra)
            elif sampling_preset != "default":
                _sp = {
                    "chat":     (0.70, 1.10, 40,  0.90),
                    "creative": (0.90, 1.15, 60,  0.95),
                    "code":     (0.50, 1.15, 30,  0.85),
                }
                if sampling_preset in _sp:
                    t, r, k, p = _sp[sampling_preset]
                    cmd += ["--temp", str(t), "--repeat-penalty", str(r), "--top-k", str(k), "--top-p", str(p)]
            cmd += ["--flash-attn", flash_attn]
            # Chat-Seite des Launchers (http://localhost:<Launcher-Port>) darf llama-server abfragen.
            # Neue Builds (ab ~b12800) lassen bei --host 127.0.0.1 sonst nur Anfragen von der eigenen
            # WebUI zu (403 für fremde Origins). Nur EINE Origin: eine Liste mit Komma schickt
            # llama-server unverändert als Access-Control-Allow-Origin zurück, das lehnen Browser ab.
            cmd += ["--cors-origins", f"http://localhost:{LAUNCHER_PORT}"]
            # Router-Modus: modelfile.ini generieren falls kein Preset angegeben
            if body.get("router_mode", False) and not body.get("models_preset", ""):
                # Bestes Verzeichnis für Router-Modus: das mit den meisten .gguf-Dateien
                _best_dir = body.get("models_dir") or ""
                if not _best_dir:
                    _best_count = 0
                    for d in models_dirs:
                        p = Path(d)
                        if p.exists():
                            _c = len([f for f in p.rglob("*.gguf") if not f.name.startswith("mtp-")])
                            if _c > _best_count:
                                _best_count = _c
                                _best_dir = d
                if not _best_dir and models_dirs:
                    _best_dir = models_dirs[0]
                models_dir = _best_dir
                preset_path = os.path.join(LAUNCHER_DIR, "modelfile.ini")
                _generate_modelfile_ini(preset_path, models_dir, body)
                cmd += ["--models-preset", preset_path]
            if not os.path.isfile(server_bin):
                self.send_json({"ok": False, "error": "llama-server nicht gefunden: " + server_bin}, 500)
                return
            log_pending.clear()
            log_buffer.clear()
            _note("llama.cpp: " + build["name"] + (" (" + build["version"] + ")" if build["version"] else ""))
            _bv = re.match(r"b(\d+)", build["version"] or "")
            if (arch or "").startswith("inkling") and _bv and int(_bv.group(1)) < 12849:
                _note("⚠ Inkling braucht einen neueren Build (≥ b12849) – unter 'llama.cpp Build' wählen.")
            if (_bv and int(_bv.group(1)) < 12000 and model_path and not body.get("cpu_moe")
                    and model_info(model_path).get("experts")):
                _note("⚠ Alter Build + MoE-Modell: ohne CPU-MoE (~10) kann die Generierung hier extrem langsam "
                      "sein (gemessen: Gemma-4-26B 0,14 statt 10 t/s). Neuer Build oder CPU-MoE einschalten.")
            _note("GPU: " + ("AMD erkannt → --device " + amd_dev if gpu_available
                                          else "keine AMD-eGPU → CPU-Modus (--device none, -ngl 0)"))
            if rpc_servers:
                _note("RPC: " + str(len(rpc_servers)) + " Helper → " + ", ".join(rpc_servers)
                      + " (Geräte " + ",".join(devices) + ")")
                if body.get("rpc_dist") != "mem" and gpu_available and not router_mode:
                    fb = fit_params_binary(build)
                    try:
                        _n = max(0, int(body.get("n_cpu_moe", 0))) if body.get("cpu_moe") else 0
                    except (TypeError, ValueError):
                        _n = 0
                    split = vega_first_split(fb, {
                        "model": body["model"], "ctx": body.get("ctx_size", 4096), "cache_k": cache_type_k,
                        "cache_v": cache_type_v, "flash_attn": flash_attn, "batch": batch_size,
                        "ubatch": ubatch_size, "ngl": ngl, "n_cpu_moe": _n, "rpc": rpc_servers}, amd_dev) if fb else None
                    if split:
                        cmd += ["--tensor-split", ",".join(str(x) for x in split)]
                        _note("Verteilung „Vega zuerst“: " + " · ".join(
                            f"{d} {x:g} %" for d, x in zip(devices, split)))
                    else:
                        _note("Verteilung: llama.cpp nach freiem Speicher (Vega-zuerst-Berechnung nicht möglich)")
            if model_path and is_network_path(model_path):
                _note("⚠ Das Modell liegt auf einem Netzlaufwerk – das Laden kann mehrere Minuten dauern. "
                      "Solange antwortet llama-server mit 503 „Loading model“.")
            if fa_fixed_v:
                _note("Flash Attention aus → Cache V auf f16 gesetzt "
                                   "(quantisierter V-Cache geht nur mit Flash Attention).")
            if force_f16:
                _note("Architektur " + (arch or "gemma") + " → KV-Cache auf f16 gesetzt "
                                   "(q4_0/q8_0 liefert bei Gemma unbrauchbare Antworten).")
            if gpu_available and not (vegappt_status(with_power=False) or {}).get("limit"):
                _note("⚠ Kein Power-Limit aktiv – die Vega kann unter Last vom Bus fallen. "
                      "Abhilfe: VegaPPT installieren – https://github.com/bagueDev/Vega-Power-Limit-macOS-Intel")
            try:
                with proc_lock:
                    server_process = subprocess.Popen(
                        cmd, stdout=subprocess.DEVNULL,
                        stderr=subprocess.PIPE,
                        cwd=build["root"] if os.path.isdir(build["root"]) else None,
                    )
                _current_model = Path(body.get("model", "")).name
                threading.Thread(target=_drain_stderr, args=(server_process,), daemon=True).start()
                self.send_json({"ok": True, "gpu": gpu_available})
            except Exception as e:
                self.send_json({"ok": False, "error": str(e)}, 500)

        elif self.path == "/api/stop":
            with proc_lock:
                _stop_process(server_process)
            globals()["_router_mode"] = False
            # llama-server, den ein früherer Launcher hinterlassen hat, ebenfalls beenden
            foreign = foreign_llama_server(SERVER_PORT)
            if foreign and not stop_foreign(foreign["pid"]):
                self.send_json({"ok": False, "error": "Fremder llama-server (PID %d) konnte nicht beendet werden"
                                                      % foreign["pid"]})
                return
            self.send_json({"ok": True})

        elif self.path == "/api/helper/start":
            build = _build_for(body.get("build", ""))
            binary = rpc_server_binary(build)
            if not binary:
                self.send_json({"ok": False, "error": "Build „" + build["name"] + "“ hat keinen RPC-Server "
                                "(ggml-rpc-server) – einen RPC-Build wählen"})
                return
            try:
                port = int(body.get("port", RPC_DEFAULT_PORT))
            except (TypeError, ValueError):
                port = RPC_DEFAULT_PORT
            iface, ip = lan_address()
            bind = "0.0.0.0" if body.get("bind") == "all" or not ip else ip
            amd_dev = amd_vulkan_device(max_age=0) if has_amd_gpu(max_age=0) else None
            device = amd_dev or "CPU"
            cmd = [binary, "-d", device, "-H", bind, "-p", str(port), "-t", str(CPU_PHYSICAL)]
            if body.get("cache", True):
                cmd += ["-c"]
            with proc_lock:
                # Host-Betrieb beenden: Vega gleichzeitig als Host und Helper teilt sich den VRAM
                _stop_process(server_process)
                _stop_process(helper_process)
                foreign = foreign_llama_server(SERVER_PORT)
                if foreign:
                    stop_foreign(foreign["pid"])
                log_pending.clear()
                log_buffer.clear()
                _note("Helper: " + build["name"] + (" (" + build["version"] + ")" if build["version"] else ""))
                _note("Gerät: " + (device + " (Vega)" if amd_dev else "CPU – keine AMD-eGPU erkannt"))
                if bind == "0.0.0.0":
                    _note("⚠ Offen für alle Netzwerke (0.0.0.0) – RPC hat keine Anmeldung, nur im eigenen LAN nutzen.")
                if amd_dev and not (vegappt_status(with_power=False) or {}).get("limit"):
                    _note("⚠ Kein Power-Limit aktiv – als Helper rechnet die Vega dauerhaft. VegaPPT installieren: "
                          "https://github.com/bagueDev/Vega-Power-Limit-macOS-Intel")
                if iface and _is_wifi(iface):
                    _note("Hinweis: Verbindung über WLAN (" + iface + ") – ein Kabel macht RPC deutlich schneller.")
                try:
                    helper_process = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                except OSError as e:
                    self.send_json({"ok": False, "error": str(e)}, 500)
                    return
            _helper_info = {"build": build["name"], "version": build["version"], "port": port, "bind": bind,
                            "device": device, "cache": bool(body.get("cache", True)), "started": time.time()}
            threading.Thread(target=_drain_stderr, args=(helper_process,), daemon=True).start()
            self.send_json({"ok": True, "address": (ip or bind) + ":" + str(port)})

        elif self.path == "/api/helper/stop":
            with proc_lock:
                _stop_process(helper_process)
            _note("Helper gestoppt.")
            self.send_json({"ok": True})

        elif self.path == "/api/rpc/check":
            servers = rpc_addresses(body.get("servers", []))
            build = _build_for(body.get("build", ""))
            if not build.get("rpc"):
                rpc_builds = [b for b in BUILDS if b.get("rpc")]
                if not rpc_builds:
                    self.send_json({"ok": False, "error": "Kein Build mit RPC gefunden"})
                    return
                build = rpc_builds[-1]
            self.send_json({"ok": True, "build": build["name"], "servers": rpc_check(servers, build)})

        elif self.path == "/api/model-info":
            path = body.get("path", "")
            if not path.endswith(".gguf") or not os.path.isfile(path):
                self.send_json({"ok": False, "error": "Keine GGUF-Datei"})
                return
            self.send_json(model_info(path))

        elif self.path == "/api/fit-check":
            model_path = body.get("model", "")
            if not model_path.endswith(".gguf") or not os.path.isfile(model_path):
                self.send_json({"available": False, "reason": "Kein Modell gewählt"})
                return
            # dieselben Anpassungen wie /api/start, damit die Prognose zum echten Start passt
            ck, cv = body.get("cache_type_k", "f16"), body.get("cache_type_v", "f16")
            arch = gguf_architecture(model_path)
            if (arch or "").startswith("gemma") or "gemma" in Path(model_path).name.lower():
                ck = cv = "f16"
            fa = body.get("flash_attn", "off")
            fa = fa if fa in ("auto", "on", "off") else "off"
            if fa == "off" and cv != "f16":
                cv = "f16"
            spec = SPEC_ALIASES.get(body.get("spec_type", "none"), body.get("spec_type", "none"))
            try:
                params = {
                    "rpc": rpc_addresses(body.get("rpc_servers", [])),
                    "dist": "mem" if body.get("rpc_dist") == "mem" else "vega",
                    "build": _build_for(body.get("build", "")), "model": model_path,
                    "ctx": int(body.get("ctx_size", 4096)), "cache_k": ck, "cache_v": cv,
                    "flash_attn": fa, "batch": int(body.get("batch_size", 512)),
                    "ubatch": int(body.get("ubatch_size", 512)), "ngl": int(body.get("ngl", 99)),
                    "n_cpu_moe": max(0, int(body.get("n_cpu_moe", 0))) if body.get("cpu_moe") else 0,
                    "draft": body.get("model_draft", "") if spec in ("draft-mtp", "draft-simple") else "",
                }
            except (TypeError, ValueError):
                self.send_json({"available": False, "reason": "Ungültige Werte"})
                return
            if params["rpc"]:
                if not params["build"].get("rpc"):
                    self.send_json({"available": True, "status": "unknown",
                                    "error": "Der gewählte Build kann kein RPC – einen RPC-Build wählen"})
                    return
                bad = [r for r in rpc_check(params["rpc"], params["build"]) if not r["ok"]]
                if bad:
                    self.send_json({"available": True, "status": "unknown",
                                    "error": "; ".join(r["addr"] + ": " + r["error"] for r in bad)})
                    return
            res = fit_check(params)
            res["moe"] = bool(model_info(model_path).get("experts"))
            self.send_json(res)

        elif self.path == "/api/mtp-for-model":
            # passenden MTP-Kopf im Modellordner finden: mtp-<Basisname>.gguf, wobei der
            # Modellname mit dem Basisnamen beginnt (gemma-4-26B-A4B-it-UD-Q4_K_M -> mtp-gemma-4-26B-A4B-it)
            model = Path(body.get("path", ""))
            best = ""
            stem = model.name.lower()[:-5] if model.name.lower().endswith(".gguf") else model.name.lower()
            try:
                for f in model.parent.glob("mtp-*.gguf"):
                    core = f.name.lower()[4:-5]
                    if core and stem.startswith(core) and len(core) > len(Path(best).name) - 9:
                        best = str(f)
            except OSError:
                pass
            self.send_json({"path": best})

        elif self.path == "/api/file-exists":
            p = body.get("path", "")
            self.send_json({"exists": os.path.isfile(p)})

        elif self.path == "/api/dirs/add":
            path = body.get("path", "").strip()
            if not path:
                self.send_json({"ok": False, "error": "Kein Pfad angegeben"})
                return
            p = Path(path)
            if not p.exists():
                self.send_json({"ok": False, "error": "Verzeichnis nicht gefunden: " + path})
                return
            if path not in models_dirs:
                models_dirs.append(path)
            self.send_json({"ok": True, "dirs": models_dirs})

        elif self.path == "/api/dirs/remove":
            path = body.get("path", "")
            if path in models_dirs and len(models_dirs) > 1:
                models_dirs.remove(path)
            self.send_json({"ok": True, "dirs": models_dirs})

        elif self.path == "/api/tts":
            try:
                voice = body.get("voice", "")
                if voice.startswith("mac:"):
                    wav = mac_tts(body.get("text", ""), voice)
                else:
                    wav = kokoro_tts(body.get("text", ""), voice or "am_liam")
                self.send_json({"ok": True,
                                "audio": "data:audio/wav;base64," + base64.b64encode(wav).decode()})
            except ValueError as e:
                self.send_json({"ok": False, "error": str(e)})
            except Exception:
                self.send_json({"ok": False, "error": "TTS fehlgeschlagen."}, 500)

        else:
            self.send_response(404)
            self.end_headers()

    def do_OPTIONS(self):
        origin = self.headers.get("Origin", "")
        self.send_response(200 if not origin or origin in ALLOWED_ORIGINS else 403)
        _cors_headers(self)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()


def main():
    if sys.platform != "darwin":
        sys.exit("Diese Version ist für macOS (Intel) mit AMD-eGPU. "
                 "Für Linux: https://github.com/bagueDev/V.I.N.CENT")
    print(f"bagueDev Community Launcher v{VERSION}  ->  http://localhost:{LAUNCHER_PORT}")
    print(f"Modelle:      {', '.join(models_dirs)}")
    if not BUILDS:
        print(f"⚠️  llama-server nicht gefunden: {LLAMA_SERVER} – Pfad in config.json prüfen")
    for b in BUILDS:
        print(f"llama.cpp:    {b['name']} {b['version']}  ({b['server']})")
    ppt = vegappt_status(with_power=False)
    print("VegaPPT:      " + (f"Power-Limit {ppt['limit'] or '–'} W (automatisch {ppt['target'] or 'aus'})"
                              if ppt else "nicht installiert – ohne Power-Limit kann die Vega unter Last abstürzen"))
    print("AMD-GPU:      " + ("erkannt" if has_amd_gpu() else "nicht erkannt → CPU-Modus"))
    print("Ctrl+C zum Beenden\n")

    def _on_signal(signum, frame):
        raise KeyboardInterrupt
    # kill / Terminal-Fenster schließen: wie Ctrl+C, damit llama-server nicht verwaist weiterläuft
    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGHUP, _on_signal)

    httpd = http.server.HTTPServer(("localhost", LAUNCHER_PORT), Handler)

    def open_browser():
        import time
        time.sleep(0.8)
        webbrowser.open(f"http://localhost:{LAUNCHER_PORT}")

    threading.Thread(target=open_browser, daemon=True).start()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nBeende...")
        _stop_process(server_process)
        _stop_process(helper_process)
        httpd.server_close()


if __name__ == "__main__":
    main()
