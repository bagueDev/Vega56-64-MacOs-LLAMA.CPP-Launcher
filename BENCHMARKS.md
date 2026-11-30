# Benchmarks & Stabilitätstest – Vega 56 unter macOS

Messprotokoll vom **30. November 2026**: Warum die Vega 56 als eGPU unter LLM-Last abstürzt, was nicht hilft und wie viel Leistung das Power-Limit mit [VegaPPT](https://github.com/bagueDev/Vega-Power-Limit-macOS-Intel) kostet.

**Kurzfassung:** Ohne Limit fällt die Karte nach 18–51 Sekunden Volllast vom PCIe-Bus, bei nur 54–55 °C. Mit VegaPPT und 135 W lief sie 11,4 Minuten Dauerlast ohne Ausfall – bei rund 7 % weniger Tempo. Beim Tempo zählen außerdem der llama.cpp-Build und zwei Einstellungen: Mit Build b12849, **Flash Attention aus** und **U-Batch 512** verarbeitet die Vega Prompts mit **675 Token/s** statt 44 ([Build & Einstellungen](#llamacpp-build--einstellungen)).

---

## Testsystem

| | |
|---|---|
| **Rechner** | Mac mini 2018, Intel Core i7-8700B (6 Kerne / 12 Threads), 32 GB RAM |
| **macOS** | 15.8.3 (24H241), SIP deaktiviert |
| **eGPU-Gehäuse** | Razer Core X, Thunderbolt 3 (40 Gb/s) |
| **Grafikkarte** | ASUS ROG Strix Vega 56, 8 GB HBM2 (PCI-ID `1002:687F`) |
| **VBIOS** | `AS09S` / `115-D050PIL-100` (18.04.2018) – Power-Limit 220 W, Spielraum ±50 %, GPU-Takt P0–P7 852–1590 MHz, 800–1200 mV, HBM 800 MHz |
| **llama.cpp** | Stabilitätstest: b11429 (`d81235049`) · Einstellungsvergleich zusätzlich b12849 (`84250b88e`) · Vulkan über MoltenVK, Gerät `Vulkan0` |
| **Modell** | `NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL.gguf` – Gemma-4-E4B-Basis, 7,5 Mrd. Parameter, 4,7 GB, komplett im VRAM (`-ngl 99`) |

Beide Stellungen des BIOS-Schalters (OC / Quiet) enthalten bei dieser Karte **dasselbe** VBIOS – gleiche Version, gleiches Power-Limit, gleiche Takte, Spannungen und Lüftertabelle.

## Methode

**Last:** `llama-bench` mit Prompt-Verarbeitung (pp) als Dauerlast, danach Textgenerierung (tg):

```bash
llama-bench -m NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL.gguf -dev Vulkan0 -ngl 99 -p 2048 -n 512 -r 10
```

**Sensoren:** [`assets/benchmarks/vega-monitor.sh`](assets/benchmarks/vega-monitor.sh) schreibt jede Sekunde (in den ersten Läufen jede halbe Sekunde) eine Zeile in ein Log und synchronisiert sie sofort auf die Platte – so bleiben die Werte bis zum Absturz erhalten:

| Spalte | Quelle |
|---|---|
| macOS-Watt, Temperatur, GPU-/HBM-Takt, Lüfter %, GPU-Last | `ioreg`, `PerformanceStatistics` des AMD-Treibers |
| SMU-Watt (ab Lauf D) | `sysctl debug.vegappt.power` – echte Leistung direkt von der Karte |

**Abstürze:** Zeitpunkt und Art aus dem Kernel-Log (`log show`).

Rohdaten: [`assets/benchmarks/vega-monitor-2026-11-30.log`](assets/benchmarks/vega-monitor-2026-11-30.log), Build-Vergleich: [`b11429`](assets/benchmarks/llama-bench-b11429-fa-ub.txt) · [`b12849`](assets/benchmarks/llama-bench-b12849-fa-ub.txt), Diagramme: [`assets/benchmarks/charts.py`](assets/benchmarks/charts.py).

---

## Ergebnisse

### Übersicht der Läufe

| Lauf | Konfiguration | Test | Volllast | Ergebnis |
|---|---|---|---|---|
| **A** | ohne Limit | pp512 + tg128, 3 Wdh. | 56 s | durchgelaufen, aber 6 × `SDMA event timeout` im Kernel-Log |
| **B** | ohne Limit | pp2048 + tg512, 10 Wdh. | **18 s** | ❌ Absturz – Karte vom PCIe-Bus |
| **C** | ohne Limit + egpu-alive | pp2048 + tg512, 10 Wdh. | **51 s** | ❌ Absturz – Karte vom PCIe-Bus |
| **D** | VegaPPT 135 W (manuell gesetzt) | pp2048 + tg512, 10 Wdh. | **682 s** | ✅ alle 20 Durchgänge fertig |
| **E** | VegaPPT 135 W (automatisch gesetzt) | pp2048 + tg256, 2 Wdh. | 152 s | ✅ fertig |

### GPU-Takt unter Volllast

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/benchmarks/takt-dark.png">
  <img src="assets/benchmarks/takt-light.png" width="800" alt="Liniendiagramm GPU-Takt über die ersten 90 Sekunden Volllast: Ohne Limit (um 1400 MHz) Absturz nach 18 s, ohne Limit mit egpu-alive (um 1450 MHz) Absturz nach 51 s, mit VegaPPT 135 W konstant um 1290 MHz ohne Ausfall.">
</picture>

Ohne Limit taktet die Vega mit 1400–1540 MHz und sinkt langsam, obwohl die Temperatur niedrig bleibt – sie hängt am Power-Limit. Mit 135 W hält sie konstant knapp 1300 MHz.

### Sensorwerte unter Volllast

| | A ohne Limit | B ohne Limit | C + egpu-alive | D VegaPPT 135 W | E VegaPPT 135 W |
|---|---|---|---|---|---|
| GPU-Takt Ø (MHz) | 1363 | 1366 | 1434 | **1264** | 1281 |
| GPU-Takt max. (MHz) | 1500 | 1440 | 1544 | 1314 | 1312 |
| Temperatur (°C) | 42–56 | 45–54 | 37–55 | 32–71 | 33–57 |
| Lüfter (%) | 6–42 | 20–39 | 0–37 | 25–42 | 18–42 |
| HBM-Takt (MHz) | 800 | 800 | 800 | 800 | 800 |
| macOS-„Watt“ Ø / max. | 420 / 563 | 443 / 552 | 454 / 563 | 340 / 358 | 342 / 355 |
| **Echte Leistung (SMU) Ø / max.** | – | – | – | **133 / 140 W** | **134 / 139 W** |
| Leistung geschätzt¹ Ø / max. | ~165 / ~220 W | ~174 / ~216 W | ~178 / ~220 W | – | – |

¹ macOS-Wert geteilt durch 2,55 – siehe [macOS-Wattanzeige](#die-macos-wattanzeige-ist-255-mal-zu-hoch).

### Echte Leistung mit VegaPPT (Lauf D)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/benchmarks/leistung-dark.png">
  <img src="assets/benchmarks/leistung-light.png" width="800" alt="Liniendiagramm echte Leistung über 11,4 Minuten: während der Prompt-Verarbeitung konstant knapp unter dem Limit von 135 W, in der Generierungsphase ab etwa 7,4 Minuten schwankend zwischen 115 und 137 W, nie über 140 W.">
</picture>

Die SMU hält das Limit sehr genau ein: In der Prompt-Verarbeitung pendelt die Leistung eng um 135 W, in der Generierungsphase (speicherlastig) liegt sie zeitweise darunter. Der höchste Messwert in 11,4 Minuten war 140 W.

### Geschwindigkeit

Gemessen mit dem alten Build b11429 und den Standardwerten von `llama-bench` (Flash Attention `auto`, U-Batch 512) – zum Vergleich mit und ohne Limit. Mit dem neuen Build ist die Prompt-Verarbeitung ein Vielfaches schneller, siehe nächster Abschnitt.

| Test | ohne Limit (Lauf A) | VegaPPT 135 W (Lauf D) | VegaPPT 135 W (Lauf E) | Unterschied |
|---|---|---|---|---|
| Prompt-Verarbeitung | 49,64 ± 0,72 Token/s (pp512) | 46,00 ± 0,26 Token/s (pp2048) | 46,28 ± 0,05 Token/s (pp2048) | −7 % |
| Textgenerierung | 28,95 ± 0,15 Token/s (tg128) | 26,82 ± 0,13 Token/s (tg512) | 27,45 ± 0,05 Token/s (tg256) | −5 bis −7 % |

Die Läufe ohne Limit mit pp2048 (B, C) lieferten keinen gültigen Wert: B meldete 22 370 Token/s, weil die GPU kurz vor dem Ausfall nicht mehr rechnete. Der Vergleich nutzt deshalb Lauf A (kürzere Prompts) – die Größenordnung des Verlusts ist trotzdem klar: **rund 7 % weniger Tempo für einen stabilen Betrieb.**

### llama.cpp-Build & Einstellungen

Am laufenden llama-server (Build b12849, Flash Attention `auto`, U-Batch 64) zeigte der Launcher **~265 Token/s** Prompt-Verarbeitung – fast sechsmal so viel wie im Stabilitätstest. Deshalb wurden beide Builds mit allen Kombinationen aus Flash Attention und U-Batch gemessen (alle mit VegaPPT 135 W, ohne Fehler):

```bash
llama-bench -m NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL.gguf -dev Vulkan0 -ngl 99 -p 2048 -n 128 -r 2 -fa on,off -ub 64,512
```

**Prompt-Verarbeitung (pp2048):**

| U-Batch | Flash Attention | alter Build b11429 | neuer Build b12849 |
|---|---|---|---|
| 64 | an | 20,0 Token/s | 111,2 Token/s |
| 64 | aus | 21,8 Token/s | 299,5 Token/s |
| 512 | an | 42,4 Token/s | 364,5 Token/s |
| 512 | **aus** | 44,3 Token/s | **674,8 Token/s** |

**Textgenerierung (tg128):**

| Flash Attention | alter Build b11429 | neuer Build b12849 |
|---|---|---|
| an | 11,1 Token/s | 10,5–10,9 Token/s |
| **aus** | **27,0 Token/s** | **26,6–26,7 Token/s** |

**Am laufenden Server** (b12849, Flash Attention `auto`, U-Batch 64, Prompt ohne Cache):

| Prompt-Länge | Prompt-Verarbeitung | Generierung (64 Token) |
|---|---|---|
| 337 Token | 266 Token/s | 25,8 Token/s |
| 2 597 Token | 264 Token/s | 23,2 Token/s |
| 5 297 Token | 243 Token/s | 22,1 Token/s |

**Ergebnis:**
- **Neuer Build:** Prompt-Verarbeitung bis zu **15-mal** schneller (44 → 675 Token/s). Die Generierung bleibt bei ~27 Token/s – sie hängt an der Speicherbandbreite, nicht an den Shadern.
- **Flash Attention aus:** Mit Flash Attention bricht die Generierung in beiden Builds auf ~11 Token/s ein, die Prompt-Verarbeitung im neuen Build auf die Hälfte. `auto` wählte am Server „aus“ (Generierung ~25 Token/s). Ein quantisierter Cache V (`q8_0`, `q4_0`) erzwingt aber Flash Attention – auf der Vega deshalb Cache V `f16` verwenden.
- **U-Batch 512 statt 64:** verdoppelt die Prompt-Verarbeitung im neuen Build (300 → 675 Token/s).
- Der Launcher nutzt deshalb seit dieser Messung **Flash Attention aus** und **U-Batch 512** als Standard.
- Nicht gemessen: wie viel das 135-W-Limit im neuen Build kostet – ohne Limit stürzt die Karte ab.

---

## Analyse

### Was beim Absturz passiert

Kernel-Log von Lauf B (gekürzt):

```text
12:08:19.917 (AMDSupport) --> GPU register 58a68 read failed. Returning cached or generated value 1 instead!
12:08:19.917 (AMDSupport) FATAL ERROR : ATIController failed to access PCI device [72:0:0]!
             llama-bench: vk::DeviceLostError: vk::Queue::submit: ErrorDeviceLost
12:09:20     WindowServer userspace watchdog timeout → Mac hängt, Neustart nötig
```

Die Karte verschwindet **schlagartig** vom PCIe-Bus. Die letzten Sensorwerte davor sind unauffällig (54 °C, 1409 MHz, Lüfter 36 %). Lauf C endete genauso (`failed to access PCI device` um 12:36:03, danach `computeUQ2 event timeout`). Schon im kurzen Lauf A gab es Vorboten: 6 × `SDMA event timeout` (Datenübertragung zur Karte hängt) zwischen 12:03:00 und 12:03:29.

Das Register `58a68` aus dem Log ist übrigens genau das Antwort-Register des SMU-Postfachs, über das VegaPPT das Limit setzt – Apples Treiber fragte es gerade ab, als die Karte wegfiel.

### Ursache: Lastspitzen, nicht Hitze

- Der Ausfall kommt bei **54–55 °C** – weit unter jeder Temperaturgrenze (VBIOS: Abschaltung bei 89 °C, Hotspot-Limit 105 °C).
- Der Takt sinkt unter Last, obwohl die Temperatur niedrig ist → die Karte läuft dauerhaft **am Power-Limit** (geschätzt Spitzen um 220 W).
- Spiele und Videoschnitt laufen stabil (durch die Bildrate begrenzt), Compute-Last stürzt ab – unter macOS und **auch unter Windows 11**.
- Unter **Linux mit 135 W** (LACT) lief dieselbe Karte stabil, unter macOS mit VegaPPT und 135 W ebenfalls.

Wahrscheinlich bringen kurze Stromspitzen bei 220 W die Spannungsversorgung der Karte oder das Netzteil des Core X aus dem Tritt. Die Strix Vega 56 darf laut VBIOS 220 W ziehen – die Referenz-Vega-56 nur 165 W.

### Die macOS-Wattanzeige ist 2,55-mal zu hoch

In den Läufen D und E liegen beide Werte nebeneinander vor:

| | macOS „Total Power(W)“ Ø | echte Leistung (SMU) Ø | Faktor |
|---|---|---|---|
| Lauf D | 340 | 133,0 | 2,55 |
| Lauf E | 342 | 133,7 | 2,56 |
| Leerlauf | 7 | 3 | – |

Unter Last ist der macOS-Wert also ziemlich genau um den Faktor 2,55 überhöht. Rechnet man die Läufe ohne Limit damit zurück, kommen die Spitzen auf **~220 W** – genau das Power-Limit aus dem VBIOS. Das ist eine Schätzung unter der Annahme, dass der Faktor auch oberhalb von 135 W gilt.

---

## Was nicht geholfen hat

| Ansatz | Ergebnis |
|---|---|
| **egpu-alive** (hält die eGPU per 1-fps-Fenster wach) | Absturz nach 51 statt 18 s – kein grundsätzlicher Unterschied, die Karte bleibt sogar im Leerlauf bei 26 MHz. Seit Launcher 2.0 entfernt |
| **BIOS-Schalter** OC ↔ Quiet | beide Stellungen identisch (220 W) |
| **Soft-PowerPlay-Tabelle** (`PP_PhmSoftPowerPlayTable` per codeless Kext, wie VGTab) | 1. nur Socket-Limit 135 W: GPU startet nicht (`TTL::initialize() Failed`, `PPLIB: Failed initialization`) · 2. alle drei Limits 135 W: eGPU wird als „unsupported“ ausgeworfen · 3. **unveränderte** Originaltabelle: wieder `TTL::initialize() Failed` → der Treiber von macOS 15 nimmt bei der eGPU gar keine Soft-Tabelle an |
| **BIOS mit geänderter Tabelle flashen** | nicht möglich, Vega prüft die BIOS-Signatur |

**Was geholfen hat:** das Power-Limit direkt über das SMU-Postfach setzen, wie es Linux `amdgpu` tut – umgesetzt in [VegaPPT](https://github.com/bagueDev/Vega-Power-Limit-macOS-Intel).

---

## CPU-Werte zum Vergleich

Gemessen am 29. November 2026 auf demselben Mac mini, **ohne eGPU** (CPU-Modus, `--device none`):

| Modell | Generierung |
|---|---|
| Gemma 4 26B-A4B UD-Q4_K_M | ~5,5 Token/s |
| Inkling-2-Mini UD-Q4_K_M | ~3,9–4,4 Token/s (Cache K `q4_0`, V `f16` am schnellsten) |

| Einstellung | Ergebnis |
|---|---|
| Threads für die Generierung | 12 Threads: 3,6 Token/s statt 3,0 bei 6 |
| Threads für den Prompt | 6 Threads: 23,6 Token/s statt 21,4 |
| Intel UHD 630 statt CPU | Prompt 5–11 statt 24 Token/s, mit Flash Attention Absturz → wird bewusst nicht genutzt |

Die Vega ist bei Modellen, die ins VRAM passen, ein Vielfaches schneller – mit Power-Limit auch dauerhaft.

---

## Selbst nachmessen

```bash
# 1. Logger starten (schreibt nach ~/vega-monitor.log)
./assets/benchmarks/vega-monitor.sh &

# 2. Last erzeugen
~/llama.cpp/build/bin/llama-bench -m DEIN_MODELL.gguf -dev Vulkan0 -ngl 99 -p 2048 -n 512 -r 10

# 3. Logger beenden
pkill -f vega-monitor.sh
```

Ohne VegaPPT bleibt die Spalte SMU-Watt leer (`-`). **Achtung:** Ohne Power-Limit kann der Mac bei diesem Test hängen bleiben – die Werte bis zum Absturz stehen trotzdem im Log.
