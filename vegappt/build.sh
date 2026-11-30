#!/bin/bash
# Builds VegaPPT.kext (x86_64) next to this script.
set -euo pipefail
cd "$(dirname "$0")"
SDK=$(xcrun --sdk macosx --show-sdk-path)
KH="$SDK/System/Library/Frameworks/Kernel.framework/Headers"
CLANG_RT=$(dirname "$(xcrun -f clang)")/../lib/clang
CC_KEXT=$(find "$CLANG_RT" -name 'libclang_rt.cc_kext.a' | head -1)
FLAGS=(-target x86_64-apple-macos15.0 -isysroot "$SDK" -I"$KH" -nostdinc -mkernel
       -DKERNEL -DKERNEL_PRIVATE -DDRIVER_PRIVATE -DAPPLE -DNeXT
       -fno-builtin -fno-common -fno-stack-protector -O2 -Wall -Wno-inconsistent-missing-override)

rm -rf build VegaPPT.kext
mkdir -p build VegaPPT.kext/Contents/MacOS
xcrun clang   "${FLAGS[@]}" -c kmod_info.c -o build/kmod_info.o
xcrun clang++ "${FLAGS[@]}" -std=gnu++17 -fno-rtti -fno-exceptions -fapple-kext \
      -Wno-deprecated-declarations -c VegaPPT.cpp -o build/VegaPPT.o
xcrun clang++ -target x86_64-apple-macos15.0 -isysroot "$SDK" -nostdlib -Xlinker -kext \
      -Xlinker -export_dynamic build/kmod_info.o build/VegaPPT.o \
      -L"$SDK/usr/lib" -lkmodc++ -lkmod ${CC_KEXT:+"$CC_KEXT"} \
      -o VegaPPT.kext/Contents/MacOS/VegaPPT
cp Info.plist VegaPPT.kext/Contents/Info.plist
codesign -s - -f VegaPPT.kext
echo "built: $PWD/VegaPPT.kext"
