


# Vega56/64 LLAMA.CPP Launcher (eGPU Edition)

<div align="center">

![macOS Intel](https://img.shields.io/badge/macOS-Intel_2018--2020-silver?style=flat-square&logo=apple&logoColor=white)
![LLAMA.cpp](https://img.shields.io/badge/LLAMA.cpp-Vulkan-orange?style=flat-square)
![AMD Vega](https://img.shields.io/badge/AMD-RX_Vega_56/64-purple?style=flat-square)
![Python](https://img.shields.io/badge/Python-3.10+-blue?style=flat-square)
![License](https://img.shields.io/badge/License-MIT-green?style=flat-square)
![v2.4.1](https://img.shields.io/badge/Version-2.4.1-green?style=flat-square)

**Web-basierter Launcher für llama.cpp mit eGPU Support**

> 🍏 **Apple Silicon (M1–M6)?** Dafür gibt es eine eigene Version mit Metal:
> [AppleSilicon-MacOs-LLAMA.CPP-Launcher](https://github.com/bagueDev/AppleSilicon-MacOs-LLAMA.CPP-Launcher)

</div>

---

## Warum Vega 56/64 Launcher?

Wenn du eine AMD RX Vega 56 oder 64 hast und damit lokal große Sprachmodelle (LLMs) laufen lassen willst, bist du hier richtig. Dieser Launcher macht es dir leicht:

* Modelle per WebUI auswählen und starten
* Automatische Vulkan-Beschleunigung
* Stabile eGPU-Inference dank Power-Limit ([VegaPPT](https://github.com/bagueDev/Vega-Power-Limit-macOS-Intel))
* Integrierter Chat – oder nutze den nativen llama-server
* MCP Support für Model Context Protocol
* Jinja für Tool-Use / Function Calling

---

### Warum noch 2026? – Potenzial ausschöpfen statt wegwerfen

Der Launcher entstand mit einem klaren Ziel: **ältere Intel Macs und eGPU-Setups sinnvoll weiterzunutzen** – auch und gerade in 2026.

Apple hat Intel Macs längst abgeschrieben. Aber mit einer Vega 56/64 an einem Thunderbolt-eGPU-Gehäuse (z. B. Razer Core X) wird aus einem "veralteten" Mac mini oder MacBook Pro eine vollwertige, lokale LLM-Inference-Maschine. Kein Cloud-Abo, keine geteilten Ressourcen, volle Datenkontrolle.

---

### Warum ist die Vega so gut für LLM-Inferenz geeignet?

Die Vega 56/64 ist keine "Gaming-GPU" mehr – aber als Inference-Engine ist sie überraschend konkurrenzfähig. Der Grund liegt in der Architektur:

**Speicherbandbreite ist der Flaschenhals bei Inferenz, nicht Rechenleistung.**

Bei jedem generierten Token müssen die kompletten Modellgewichte durch den Speicherbus geladen werden. Das bedeutet: GB/s zählen direkt, TFLOPS kaum.

Hier glänzt die Vega mit ihrem **HBM2-Speicher** (High Bandwidth Memory):

| Merkmal | Vega 56 | Bedeutung für LLMs |
|---|---|---|
| Speichertyp | HBM2 | Extrem hohe Bandbreite |
| Bandbreite | **~410 GB/s** | Schnelle Token-Generierung |
| VRAM | **8 GB** | Qwen3.5-9B-Q5_K_M passt komplett rein |

Zum Vergleich: Eine RTX 3070 mit GDDR6 kommt auf ~448 GB/s – die Vega 56 ist also auf Augenhöhe mit einer deutlich neueren Gaming-GPU, wenn es um reine Inferenz-Geschwindigkeit geht.

**Kurz:** Die Vega 56/64 ist eine der wenigen älteren GPUs, bei der sich der Weiterbetrieb für lokale LLMs wirklich lohnt – und dieser Launcher macht genau das so einfach wie möglich.

---

## 🏁 Benchmarks

Gemessen am 30.11.2026 auf einem Mac mini 2018 mit ASUS ROG Strix Vega 56 im Razer Core X, Power-Limit 135 W ([VegaPPT](https://github.com/bagueDev/Vega-Power-Limit-macOS-Intel)), Modell **Nemotron-3.5-Bolt-E4B** (Gemma-4-E4B-Basis, UD-Q4_K_XL, 4,7 GB, komplett im VRAM):

| llama.cpp-Build | Einstellung | Prompt-Verarbeitung | Generierung |
|---|---|---|---|
| **b12849** | **Flash Attention aus, U-Batch 512** (Launcher-Standard) | **675 Token/s** | **27 Token/s** |
| b12849 | Flash Attention an, U-Batch 512 | 365 Token/s | 10,5 Token/s |
| b12849 | Flash Attention aus, U-Batch 64 | 300 Token/s | 27 Token/s |
| b11429 (alt) | Flash Attention aus, U-Batch 512 | 44 Token/s | 27 Token/s |

**Was am meisten bringt:** ein aktueller llama.cpp-Build (Prompt-Verarbeitung bis zu 15-mal schneller), **Flash Attention aus** (sonst bricht die Generierung auf ~11 Token/s ein) und **U-Batch 512**. Die Generierung liegt immer bei ~27 Token/s – sie hängt an der Speicherbandbreite des HBM2.

➜ **[BENCHMARKS.md](BENCHMARKS.md)** – vollständiges Messprotokoll: Stabilitätstest mit und ohne Power-Limit, Sensorverläufe, Diagramme, Kernel-Logs der Abstürze, Build-Vergleich und Rohdaten zum Nachmessen.

---

## Features

| Feature | Beschreibung |
|---------|--------------|
| 🚀 **Vulkan Acceleration** | Nutzt AMD Vega GPU für schnelle Inference |
| 🔥 **eGPU Support** | Vega wird automatisch erkannt; Power-Limit über die Kext [VegaPPT](https://github.com/bagueDev/Vega-Power-Limit-macOS-Intel) |
| 🔋 **Echte Leistungswerte** | Watt direkt von der Karte (SMU) statt des überhöhten macOS-Werts |
| 🌐 **Web UI** | Modell-Auswahl, Konfiguration, Server-Status – alles im Browser |
| 💬 **Integrierter Chat** | Chatte direkt im Browser mit deinem Modell |
| 🦙 **Native UI** | Alternativ: Öffne den original llama-server Chat |
| 📊 **Token Monitor** | Sieh Tokens/s, Kontext-Auslastung & mehr in Echtzeit |
| 💾 **Chat Export** | Exportiere deine Chats als Markdown |
| 🔧 **MCP Support** | Model Context Protocol via `--webui-mcp-proxy` |
| 🛠️ **Tool Use** | Jinja-Templates für Function Calling |
| 🔗 **RPC-Verbund** | Als Host weitere Rechner einbinden oder als Helper die Vega anderen zur Verfügung stellen, mit GPU-Metriken |

---

## GPU Layers – Was bedeutet das?

Die Anzahl der **GPU Layers** bestimmt, wie viel vom Modell auf der GPU läuft:

| Layers | Modus | Beschreibung |
|--------|-------|--------------|
| **0** | 🔵 CPU Only | Keine GPU-Beschleunigung, alles läuft auf der CPU |
| **1-20** | ⚡ Hybrid | Teile auf GPU, Rest auf CPU. Gut für kleine VRAM |
| **21-35** | 🚀 GPU Optimized | Viel auf GPU. Für 8GB VRAM (Vega 56/64 hat 8GB) |
| **99** | 🎯 Voll GPU | Alles auf der GPU, maximaler Speed |

> **Empfehlung**: Starte mit `20` und erhöhe schrittweise bis `35`. Wenn Out-of-Memory → reduzieren.

---

## ⚡ Stabilität: Abstürze unter LLM-Last – gelöst mit VegaPPT

Mit voller Leistung fällt die Vega bei LLM-Inferenz nach Sekunden bis Minuten **vom PCIe-Bus** (llama.cpp: `DeviceLost`, danach hängt macOS). Spiele und Videoschnitt laufen stabil – das Problem tritt nur bei Compute-Last auf, auch unter Windows.

**Ursache sind Lastspitzen, nicht Hitze:** Die Karte fiel bei nur 54 °C schlagartig aus. LLM-Last hält die Vega dauerhaft am Power-Limit (ASUS ROG Strix Vega 56: 220 W). Unter Linux lief dieselbe Karte mit einem Limit von 135 W (LACT) stabil – unter macOS gab es dafür bisher kein Werkzeug.

**[VegaPPT](https://github.com/bagueDev/Vega-Power-Limit-macOS-Intel)** ist eine kleine Kext, die unter macOS dasselbe tut wie Linux: Sie schickt der SMU der Karte das Power-Limit und setzt es automatisch bei jedem Einstecken. Inzwischen ist VegaPPT ein **eigenes Projekt** – mit Menüleisten-App, Profilen (LLM 135 W · Spiele 200 W · Leise 110 W) und Umschalten ohne `sudo`.

| Gemessen (Mac mini 2018, Razer Core X, Strix Vega 56) | ohne Limit | mit VegaPPT 135 W |
|---|---|---|
| Volllast bis zum Ausfall | 18–51 s | **kein Ausfall** (11,4 Min.) |
| Leistung | bis 220 W (VBIOS-Limit, geschätzt) | Ø 133 W, max. 140 W (gemessen) |
| Tempo | volle Leistung, bis zum Absturz | rund 7 % langsamer¹ |

¹ gemessen mit dem alten Build b11429 – die aktuellen Werte mit Limit stehen unter [Benchmarks](#-benchmarks).

Der Launcher zeigt an, ob das Limit aktiv ist, und warnt, wenn nicht:

<img src="assets/screenshots/egpu-power-limit.png" width="587" alt="eGPU-Bereich im Launcher: Power-Limit 135 W aktiv (VegaPPT), AMD-GPU erkannt → Vulkan0">

`egpu-alive` ist seit Version 2.0 entfernt: Es hält die Karte nur wach, begrenzt aber keine Leistung und hat die Abstürze im Test nicht verhindert.

➜ **[Anleitung: VegaPPT installieren](https://github.com/bagueDev/Vega-Power-Limit-macOS-Intel#installation)** · **[Alle Messwerte, Diagramme & Rohdaten](BENCHMARKS.md)**

---

## 🆕 Community Launcher – macOS Intel Edition

`bagueDEV_Launcher.py` ist der Mac-Port des **bagueDev Community Launchers** aus [V.I.N.CENT](https://github.com/bagueDev/V.I.N.CENT) – mit allen neuen Funktionen, angepasst an Intel-Macs mit AMD-eGPU:

| Funktion | |
|---|---|
| Router-Modus (`--models-dir`, `modelfile.ini`) | ✅ |
| Speculative Decoding (MTP, Draft, N-Gram) | ✅ |
| CPU-MoE, Reasoning-Format, Sampling-Presets | ✅ |
| Template-Fixes für Qwen, Gemma, GPT-OSS | ✅ |
| Ordner-Browser (mit `/Volumes` für externe SSDs) | ✅ |
| **Power-Limit-Status:** zeigt, ob VegaPPT das Limit gesetzt hat, und warnt, wenn nicht | ✅ Mac-spezifisch |
| **GPU-Erkennung:** Vega → `--device Vulkan0`, sonst CPU-Modus | ✅ Mac-spezifisch |
| **Speicher-Prognose** vor dem Laden: passt das Modell mit Kontext, Cache, GPU-Layern und CPU-MoE in VRAM und RAM? Mit Vorschlag von llama.cpp und „Übernehmen“-Knopf (`llama-fit-params`) | ✅ |
| **Werte aus dem GGUF:** Chat-Vorlage passend zur Architektur vorausgewählt (z. B. `gemma4` → Gemma-Fix, auch bei Finetunes), Sampling-Empfehlung des Modells angezeigt | ✅ |
| **Sensoren:** GPU-Temp, Lüfter, VRAM, Last der eGPU (über `ioreg`); echte Watt mit VegaPPT | ✅ Mac-spezifisch |
| **Sprachausgabe** mit macOS-Stimmen (offline), Antwort per **Stopp-Knopf** abbrechen | ✅ |
| **MCP Proxy** (`--webui-mcp-proxy`): die llama.cpp-WebUI (🦙 Llama) mit einem MCP-Server verbinden, z. B. [V.I.N.C.E.N.T.](https://github.com/bagueDev/V.I.N.CENT) | ✅ |

<img src="assets/screenshots/launcher-parameter.png" width="527" alt="Launcher mit aufklappbaren Karten: eGPU, Modell-Verzeichnisse, Modell, Basis (Kontext, Build, GPU-Layers, KV-Cache, Flash Attention, Max Tokens, Reasoning, Chat-Vorlage), Erweitert, Speculative · MoE · Router, Sampling, Speicher-Prognose, Befehl, Log und Aktionsleiste mit Prognose">

```bash
cp config.example.json config.json   # optional – ohne config.json gelten Standardpfade
python3 bagueDEV_Launcher.py         # → http://localhost:9999
```

Der llama-server lauscht standardmäßig nur auf `127.0.0.1`. Für Zugriff aus dem LAN `"server_host": "0.0.0.0"` in `config.json` setzen – llama-server hat dann aber **keinen Passwortschutz**.

**llama.cpp aktualisieren:** Die Builds stehen in `config.json` unter `llama_builds` und sind im Launcher unter „llama.cpp Build“ wählbar. Ein zweiter Build für neue Modelle (z. B. `~/llama.cpp-new`) lässt sich mit einem Befehl aktualisieren:

```bash
./update-llama.sh              # ~/llama.cpp-new auf das neueste Release
./update-llama.sh --list       # letzte Releases anzeigen
./update-llama.sh b12900       # bestimmtes Release
```

Das Skript sichert vorher die alten Programme und stellt bei einem fehlgeschlagenen Build den alten Stand wieder her.

Der alte Launcher `AMD-VegaLLM.py` ist seit Version 2.0 entfernt; die letzte Version steckt im [Release 1.3.0](https://github.com/bagueDev/Vega56-64-MacOs-LLAMA.CPP-Launcher/releases/tag/v1.3.0).

---

## Quick Start

### 1. Voraussetzungen

- **Mac OS Intel mit AMD Vega 56/64** (aktuell) **ODER** macOS mit AMD eGPU
- [llama.cpp](https://github.com/ggml-org/llama.cpp) **v0.6.0 (b11429)** (gebaut mit `cmake -DGGML_VULKAN=ON ..`)
- Python 3.10+ (keine zusätzlichen Pakete nötig)
- **Empfohlen für die Vega:** [VegaPPT](https://github.com/bagueDev/Vega-Power-Limit-macOS-Intel) für ein stabiles Power-Limit

### 2. Installation

```bash
# Repository klonen
git clone https://github.com/bagueDev/Vega56-64-MacOs-LLAMA.CPP-Launcher.git
cd Vega56-64-MacOs-LLAMA.CPP-Launcher

# Launcher starten
python3 bagueDEV_Launcher.py
```

### 3. llama.cpp herunterladen & kompilieren (Empfohlen: v0.6.0 / b11429)

```bash
# Repository klonen
git clone https://github.com/ggml-org/llama.cpp.git ~/llama.cpp
cd ~/llama.cpp

# Getestete Version (b11429) auswählen
git fetch --tags
git checkout b11429

# Kompilieren mit Vulkan-Support
mkdir -p build && cd build
cmake -DGGML_VULKAN=ON ..
make -j$(nproc)  # Linux: nproc, macOS: sysctl -n hw.ncpu
```

> **Ergebnis**: `~/llama.cpp/build/bin/llama-server` ist jetzt bereit.

### 4. VegaPPT installieren (empfohlen)

Ohne Power-Limit kann die Vega unter LLM-Last abstürzen. Die Kext **VegaPPT** setzt das Limit automatisch, sobald die Vega erkannt wird. Sie ist ein eigenes Projekt: **[Vega-Power-Limit-macOS-Intel](https://github.com/bagueDev/Vega-Power-Limit-macOS-Intel#installation)** – dort gibt es Anleitung, fertige Kext und Menüleisten-App. Der Launcher erkennt VegaPPT von selbst und zeigt Limit und echte Leistung an. Wer schon VegaPPT 1.1.0 aus einem älteren Launcher-Release installiert hat, muss nichts ändern.

### 5. Konfiguration

Beim ersten Start legt der Launcher `config.json` mit den gefundenen Pfaden an (Vorlage: `config.example.json`):

```json
{
  "llama_builds": {
    "Stabil": "~/llama.cpp/build/bin/llama-server",
    "Neu (llama.cpp-new)": "~/llama.cpp-new/build/bin/llama-server"
  },
  "models_dir": ["~/AI_Models", "/Volumes/DeineSSD/AI_Models"],
  "server_host": "127.0.0.1",
  "launcher_port": 9999,
  "server_port": 8080
}
```

### 6. Starten

```bash
python3 bagueDEV_Launcher.py
```

Der Browser öffnet sich automatisch auf `http://localhost:9999`.

---

## Modell-Verzeichnisse hinzufügen

1. Im Launcher: Pfad eingeben oder per 📁 auswählen (z. B. `/Volumes/DeineSSD/AI_Models`)
2. Auf **"+ Hinzufügen"** klicken
3. Modelle werden automatisch geladen

---

## Chat Template auswählen

Je nach Modell brauchst du unterschiedliche Chat-Templates:

| Template | Modelle |
|----------|---------|
| `auto` | Automatisch aus GGUF-Metadaten (empfohlen) |
| `chatml` | **Qwen3.5 9B** (empfohlen!) |
| `gemma4` | **Gemma 4 E4B** (empfohlen!) |
| `llama3` | Llama 3 / 3.1 / 3.2 |
| `mistral` | Mistral, Mixtral |
| `gemma` | Gemma 2 / 3 |
| `phi3` | Phi-3 / 3.5 |
| `zephyr` | Zephyr |

> **🎯 Empfohlene Modelle** (getestet & stabil auf Vega 56/64):
> - **Qwen3.5 9B** (z.B. `Qwen3.5-9B-Q5_K_M.gguf`) → Template: `chatml`
> - **Gemma 4 E4B** (z.B. `Gemma-4-E4B-Q5_K_M.gguf`) → Template: `gemma4`

---

## Weitere Funktionen

### 🔧 MCP Support (Model Context Protocol)
Aktiviert durch `--webui-mcp-proxy` Flag. Ermöglicht:
- MCP-Clients mit llama-server verbinden
- Tools und Ressourcen via MCP nutzen
- URL: `http://localhost:8080`

### 🛠️ Tool Use / Function Calling
Aktiviert durch `--jinja` Flag:
- Jinja-Templates für Tool-Calling
- Kompatibel mit Gemma 4, Llama 3, Mistral, etc.


### 🦙 Llama-Server & nativer Chat

Neben dem Chat-Button gibt es jetzt einen **"🦙 Llama"-Button**:

* Öffnet den nativen llama-server Chat in neuem Tab
- Direkter Zugriff auf `http://localhost:8080`

---

### 💾 Chat-Verlauf & Speicherung

Deine Gespräche gehen nicht verloren:

* Chats werden automatisch lokal gespeichert
* Verlauf bleibt auch nach Browser-Reload erhalten
* Kein Account, kein Cloud-Sync – alles bleibt auf deiner Maschine

---

### 🔌 MCP über die llama.cpp-WebUI

Mit der Option **„MCP Proxy“** (`--webui-mcp-proxy`) verbindet sich die llama.cpp-WebUI (🦙 Llama) mit einem MCP-Server – vorgesehen ist [V.I.N.C.E.N.T.](https://github.com/bagueDev/V.I.N.CENT), der separat läuft:

* Verbinde Tools, APIs oder lokale Dienste per MCP
* Ideal für Tool-Use und Function Calling in Kombination mit Jinja-Templates
* Erweitert den Chat um echte Werkzeuge – Dateizugriff, Websuche, eigene Scripts und mehr

### 📊 Token-Monitor & Sensoren

Neben dem Chat zeigt der Launcher live, was das Modell und die Hardware gerade tun:

<table>
<tr>
<td valign="top"><img src="assets/screenshots/token-monitor.png" width="300" alt="Token-Monitor: Tokens/s, Gesamt, Prompt, Antwort, Antwortzeit und Kontext-Auslastung"></td>
<td valign="top"><img src="assets/screenshots/sensoren.png" width="300" alt="Sensoren: GPU-Temperatur, VRAM, Lüfter, Power mit Limit, CPU-Last, GPU-Last, RAM"></td>
</tr>
</table>

- **Token-Monitor:** Tokens/s, Prompt- und Antwort-Tokens, Antwortzeit und Kontext-Auslastung – aktualisiert sich schon während des Streamings
- **Sensoren:** GPU-Temperatur, VRAM (belegt / gesamt), Lüfter, CPU- und GPU-Last, freier RAM und RAM des Modells
- **Power:** echte Leistung / aktives Limit von der Karte (hier `3 / 135 W` im Leerlauf), wenn [VegaPPT](https://github.com/bagueDev/Vega-Power-Limit-macOS-Intel) installiert ist

---

### 🔗 RPC: mehrere Rechner als ein Verbund

llama.cpp kann ein Modell über das Netzwerk auf mehrere Rechner verteilen (RPC). Der Launcher kennt dafür zwei Rollen, umschaltbar ganz oben:

- **Host:** lädt das Modell und startet `llama-server`. Unter **RPC-Verbund** trägst du die Helper als `host:port` ein; „Helper prüfen“ zeigt, ob sie erreichbar sind und wie viel Speicher sie haben. Die Speicher-Prognose rechnet die Helper mit ein.
- **Helper:** stellt die Vega über `ggml-rpc-server` einem anderen Rechner zur Verfügung. Statt Modell und Chat zeigt der Launcher dann die **GPU-Metriken** (Temperatur, Watt mit Limit, GPU-Last, VRAM, Lüfter, Netzwerk) und welcher Host gerade verbunden ist.

**Voraussetzungen:**
- Ein llama.cpp-Build mit RPC, auf **allen Rechnern dieselbe Version** (das RPC-Protokoll ändert sich zwischen Versionen). Auf Intel-Macs RDMA abschalten, die Bibliothek dafür gibt es nur für Apple Silicon:
  ```bash
  cmake -S . -B build -DGGML_VULKAN=ON -DGGML_BLAS=ON -DGGML_METAL=OFF -DGGML_RPC=ON -DGGML_RPC_RDMA=OFF -DBUILD_SHARED_LIBS=ON
  cmake --build build --config Release -j --target llama-server llama-fit-params ggml-rpc-server
  ```
  Den Build in `config.json` unter `llama_builds` eintragen, er erscheint dann mit „RPC“ in der Build-Auswahl.
- RPC hat **keine Anmeldung**. Den Helper nur im eigenen LAN betreiben (Standard: an die LAN-Adresse gebunden).
- Möglichst **Kabel statt WLAN** – pro Token gehen Zwischenergebnisse über das Netz.

**Gemessen** (Gemma-4-26B-A4B IQ2_M, 9,3 GB, b13043, Mac mini mit Vega 56 per WLAN + MacBook Air M4 16 GB als Helper):

| Geräte | Prompt (pp512) | Generierung (tg64) |
|---|---|---|
| Vega allein | 62 t/s | 0,14 t/s ⚠️ |
| Vega + M4 über RPC | **268 t/s** | **9,8 t/s** |

Mit dem Helper liegt das ganze Modell im GPU-Speicher. Ohne ihn läuft es in b13043 über den Arbeitsspeicher und bricht bei der Generierung ein (b12849 schafft dasselbe Modell auf der Vega allein mit ~10 t/s).

**RPC lohnt sich nur für Modelle, die nicht in den VRAM passen.** Nemotron E4B (4,7 GB) passt komplett auf die Vega und generiert dort ~26 t/s. Über WLAN auf Vega + M4 verteilt waren es nur 8,6 t/s.

---
### 🔗 API Integration

Du kannst den llama-server auch mit anderen Tools nutzen – er spricht die OpenAI-kompatible API:

```
http://localhost:8080/v1
```

---

### 💻 VS Code + Continue Plugin – lokales Agentic Coding

Ein besonders praktisches Beispiel: **Continue** (VS Code Extension) direkt mit deinem lokalen llama-server verbinden und damit agentenbasiert coden – komplett offline, komplett privat.

#### Empfohlene Modelle

Aus eigener Erfahrung funktionieren diese beiden besonders gut:

| Modell | Stärken |
|---|---|
| `Qwen3.5-9B-Q5_K_M.gguf` | Stark bei Code, Tool-Use, strukturierten Aufgaben |
| `Gemma-4-E4B-Q5_K_M.gguf` | Schnell, präzise, sehr gute Instruction-Following |

> 📺 Gemma 4 haben wir auf unserem YouTube-Kanal **[bague2010](https://www.youtube.com/@bague2010)** ausführlich getestet – schau rein:
> **[➜ Gemma 4 auf der Vega 56 – lokaler LLM Test](https://youtu.be/a9Rx96HdJog?si=I1m9zP_9Aj-GGkOa)**

#### Setup in Continue (`~/.continue/config.yaml`):

```yaml
models:
  - name: Vega56 Qwen3.5-9B
    provider: openai
    model: Qwen3.5-9B-Q5_K_M
    apiBase: http://localhost:8080/v1
    apiKey: none
    roles:
      - chat
      - edit
      - apply
    maxTokens: 8192

  - name: Vega56 Gemma-4-E4B
    provider: openai
    model: Gemma-4-E4B-Q5_K_M
    apiBase: http://localhost:8080/v1
    apiKey: none
    roles:
      - chat
      - edit
      - apply
    maxTokens: 8192
```

#### Was du damit machen kannst:

* **Tab-Completion** – Qwen3 vervollständigt deinen Code direkt im Editor
* **Chat im Editor** – Fragen stellen, Refactoring, Erklärungen – alles lokal
* **Agentic Mode** – Continue bearbeitet mehrere Dateien auf einmal, führt Änderungen durch, schlägt Fixes vor
* **Codebase-Kontext** – Continue indiziert dein Projekt und gibt dem Modell relevanten Kontext

---

### 🎯 Wie gut funktioniert das?

Ehrlich gesagt: **gut** – mit realistischen Erwartungen.

Für **kleinere Projekte** läuft es richtig flott und macht echten Spaß. Gemma-4-E4B-Q5_K_M versteht Kontext, schreibt sauberen Code und korrigiert Fehler zuverlässig. Mit etwas **Kreativität beim Prompten** und dem richtigen Workflow kann man aber auch bei größeren Projekten erstaunlich viel erreichen – man muss nur ein bisschen experimentieren.

Und das Beste: **Es ist alles lokal und privat.** Kein Code verlässt deine Maschine. Kein API-Abo, keine Rate Limits, kein Datenschutzproblem. Deine Projekte bleiben deine Projekte.

> 💡 **Tipp:** Für beste Ergebnisse in Continue die Modelle mit `--jinja` starten (ist im Launcher bereits als Option verfügbar) – das aktiviert korrektes Chat-Template-Handling und verbessert Tool-Use bei beiden Modellen spürbar.


---

## Troubleshooting

### ❌ "Keine .gguf Dateien gefunden"
→ Modell-Verzeichnis prüfen. Nur `.gguf` Dateien werden geladen.

### ❌ "eGPU getrennt während Inference" / `DeviceLost` / Mac hängt
→ Die Vega fällt bei voller Leistung vom Bus. **[VegaPPT](https://github.com/bagueDev/Vega-Power-Limit-macOS-Intel) installieren** (Power-Limit 135 W)
→ Im Launcher prüfen: eGPU-Bereich zeigt „Power-Limit 135 W aktiv (VegaPPT)“

### ❌ "Out of Memory"
→ **GPU Layers reduzieren** (z.B. von 35 auf 20)

### ❌ "Model too large"
→ Quantisiertes Modell nutzen (Q5_K_M, Q4_K_M, etc.)

### ❌ "Gemma 4 läuft nicht"
→ Cache-Typen auf `f16` stellen (macht der Launcher automatisch)
→ GPU Layers auf 0-20 reduzieren

### ❌ Absturz unter LLM-Last trotz niedriger Temperatur
→ Kein Hitzeproblem, sondern Lastspitzen am Power-Limit – siehe [Stabilität](#-stabilität-abstürze-unter-llm-last--gelöst-mit-vegappt)
→ Lösung: [VegaPPT](https://github.com/bagueDev/Vega-Power-Limit-macOS-Intel); egpu-alive, BIOS-Schalter und Soft-PowerPlay-Tabellen helfen nicht

### ❌ VRAM-Anzeige zeigt nur ~4 GB
→ Behoben in 2.0: Die Gesamtgröße kommt jetzt aus `VRAM,totalMB` (8176 MiB bei der Vega 56)

### ❌ Qwen4 & Co.: Absturz mit `top_k_mask` / `ErrorInitializationFailed`
→ Neue Modelle (z. B. Qwen4-35B-A3B) laden durch und stürzen beim ersten Lauf ab: `compute pipeline creation failed for top_k_mask_f32`
→ Ursache: ein llama.cpp-Shader, den Apples Metal-Compiler für AMD-GPUs nicht übersetzen kann
→ Lösung: kleiner Patch für llama.cpp, siehe [`patches/`](patches/README.md)

---
---

### 📖 Weiterführende Dokumentation

Für die vollständige Einrichtung – Vulkan-Kompilierung, llama.cpp Build-Optionen und Konfigurationsreferenz – bitte unbedingt auch das Handbuch lesen:

➜ **[Vega56 LLM – Handbuch & Konfigurationsreferenz](Vega56%20LLM%20%E2%80%93%20Handbuch%20%26%20Konfigurationsreferenz.md)**

> Enthält: Vulkan-Build auf macOS Intel, llama.cpp Flags, eGPU-Setup, empfohlene Startparameter und mehr.
> Für das Power-Limit der Vega: **[VegaPPT](https://github.com/bagueDev/Vega-Power-Limit-macOS-Intel)** · Messprotokoll: **[BENCHMARKS.md](BENCHMARKS.md)**

---

## Lizenz

MIT License – frei nutzbar und modifizierbar.

---

## Credits

- [llama.cpp](https://github.com/ggml-org/llama.cpp) – Das Herzstück
- [Linux amdgpu](https://github.com/torvalds/linux/tree/master/drivers/gpu/drm/amd/pm/powerplay) – Vorlage für das SMU-Power-Limit in VegaPPT
- [LACT](https://github.com/ilya-zlobintsev/LACT) – Power-Limit unter Linux, der Vergleichswert für VegaPPT
- Community für Testing & Feedback ❤️

---

<div align="center">

**Viel Spaß mit lokalen LLMs! 🤖**

---

*Entwickelt von [bagueDev](https://github.com/bagueDev/Vega56-64-MacOs-LLAMA.CPP-Launcher) · [YouTube](https://youtube.com/@bague2010) · [GitHub](https://github.com/bagueDev)*

</div>


---
