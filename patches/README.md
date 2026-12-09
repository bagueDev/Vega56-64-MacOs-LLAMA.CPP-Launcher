# llama.cpp-Patches für AMD-GPUs unter macOS

Korrekturen für llama.cpp, die (noch) nicht im offiziellen Code sind. Getestet auf einer
**RX Vega 56 (eGPU) unter macOS 15.8, MoltenVK 1.4.2**. Gedacht für AMD-Karten am Mac
(Vulkan über MoltenVK) – auf Apple Silicon und unter Linux/Windows nicht nötig.

## top_k_mask-moltenvk.patch

**Problem:** Neue Modelle wie **Qwen4-35B-A3B** laden durch und stürzen direkt danach ab:

```
ggml_vulkan: compute pipeline creation failed for top_k_mask_f32:
vk::Device::createComputePipeline: ErrorInitializationFailed
libc++abi: terminating due to uncaught exception of type vk::InitializationFailedError
```

**Ursache:** Der Vulkan-Shader `top_k_mask.comp` markiert seinen Ausgabepuffer als `coherent`.
MoltenVK übersetzt das in Metal `coherent device`, und daran stürzt Apples Metal-Compiler für
AMD-GPUs intern ab („Compiler encountered an internal error“). llama.cpp prüft das vorher nicht,
deshalb gibt es keinen Rückfall auf die CPU, sondern einen Absturz.

**Korrektur:** `coherent` entfernen. Die Reihenfolge der Schreibzugriffe regelt weiter die
vorhandene `controlBarrier` im Shader.

**Betroffen:** llama.cpp-Builds mit dem Shader `top_k_mask.comp` (eingeführt mit
„vulkan: add TOP_K_MASK“, z. B. b12849 und b13043).

### Einspielen

```bash
cd ~/llama.cpp            # dein llama.cpp-Verzeichnis
git apply /pfad/zu/patches/top_k_mask-moltenvk.patch
cmake --build build --config Release -j 12 --target ggml-vulkan
```

Prüfen (alle Tests müssen `OK` melden):

```bash
./build/bin/test-backend-ops -o TOP_K_MASK -b Vulkan0
```

Bei der Vega 56: 38/38 Tests OK, Qwen4-35B-A3B IQ2_XS antwortet korrekt mit ~10 t/s.

**Nach einem llama.cpp-Update** ist der Patch weg und muss erneut eingespielt werden.
Meldet `git apply` einen Fehler, wurde der Shader inzwischen geändert – dann ist der Fehler
vielleicht schon offiziell behoben.
