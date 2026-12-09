# Changelog

## [2.4.1] - 09 Dec 2026

### Neu
- **Ordner `patches/` mit einem llama.cpp-Patch für AMD-GPUs unter macOS:** Neue Modelle wie Qwen4-35B-A3B luden durch und stürzten danach mit `compute pipeline creation failed for top_k_mask_f32` ab. Ursache ist der Zusatz `coherent` im Vulkan-Shader `top_k_mask.comp`: MoltenVK macht daraus Metal `coherent device`, und daran scheitert Apples Metal-Compiler für AMD-GPUs. Der Patch entfernt ihn; Anleitung zum Einspielen und Prüfen in [`patches/README.md`](patches/README.md). Getestet auf der Vega 56: 38/38 Tests OK, Qwen4 läuft mit ~10 t/s
- Troubleshooting-Eintrag im README dazu

---

## [2.4.0] - 09 Dec 2026

### Neu
- **Rolle Host oder Helper:** Ein Schalter oben im Launcher. **Host** lädt ein Modell wie bisher. **Helper** stellt die Vega über `ggml-rpc-server` einem anderen Rechner zur Verfügung (z. B. einem Hauptrechner mit RTX-Karte): Build, Port, Erreichbarkeit (nur LAN-Adresse oder alle Netzwerke) und Cache einstellbar, die Adresse für den Host steht zum Kopieren oben. Modell-, Basis-, Sampling- und Chat-Bereiche sind im Helper-Modus ausgeblendet
- **GPU-Metriken im Helper-Modus:** Temperatur, Leistung mit Limit, GPU-Last, VRAM, Lüfter und Netzwerk-Durchsatz, dazu der verbundene Host und die RPC-Version – ohne geladenes Modell gibt es keinen Chat mit Token-Werten
- **RPC-Verbund (Host):** Helper als `host:port` eintragen, „Helper prüfen“ zeigt Erreichbarkeit und freien Speicher. Der Start setzt `--rpc` und `--device Vulkan0,RPC0,…`, die Speicher-Prognose rechnet die Helper mit ein. Warnung, wenn der gewählte Build kein RPC kann oder ein Helper nicht erreichbar ist
- **Verteilung „Vega zuerst“** (Standard im RPC-Verbund): Die Vega wird bis auf 1 GB Reserve gefüllt, nur der Rest geht an die Helper (`--tensor-split` wird beim Start berechnet). llama.cpp selbst verteilt nach freiem Speicher – ein M4 mit 12 GB bekam so mehr Schichten als die Vega, obwohl sie die rund dreifache Speicherbandbreite hat. Die Speicher-Prognose zeigt die Belegung pro Gerät
- **„Lädt Modell …“** in der Statuszeile, solange llama-server das Modell lädt (vorher stand dort schon „Läuft“, Anfragen bekamen aber 503). Hinweis im Log, wenn das Modell auf einem Netzlaufwerk liegt

### Geändert (nach dem Benchmark vom 01.12.2026)
- **CPU-MoE standardmäßig aus:** Im neuen Build ist `--n-cpu-moe 0` überall am schnellsten, jede Schicht mit Experten auf der CPU kostet 25–60 %. Ist es eingeschaltet, ist der Startwert 10 (im alten Build b11429 der beste Wert)
- **Neuester Build vorausgewählt,** solange keiner gespeichert ist (Prompt-Verarbeitung 3,8- bis 17,5-mal schneller als b11429)
- **Speicher-Prognose:** Mehr als der VRAM ist jetzt „⚠ Knapp“ statt „✕ Passt nicht“ – der Rest läuft über den Arbeitsspeicher weiter (Gemma-4-26B mit 9,3 GB auf 8 GB: ~10 t/s)
- Hinweis im Log bei altem Build + MoE-Modell ohne CPU-MoE (dort gemessen: 0,14 t/s)

### Behoben
- Speicher-Prognose fiel bei manchen Modellen (z. B. LFM2.5) aus: llama-fit-params gibt dort Zeichen aus, die kein gültiges UTF-8 sind

---

## [2.3.1] - 01 Dec 2026

### Geändert
- **Token Monitor eingeklappt:** Der Kopf zeigt jetzt nur Token/s und Kontext-Auslastung („16.8 t/s · 836 / 4096“) und wird in der Seitenleiste nicht mehr abgeschnitten
- **Neue Screenshots** in der README für das Layout aus 2.3.0 (Launcher-Gliederung, eGPU-Karte, Token Monitor, Sensoren)

---

## [2.3.0] - 01 Dec 2026

### Geändert
- **Gliederung aus der Apple-Silicon-Edition:** Jeder Bereich ist eine eigene Karte – eGPU, Modell-Verzeichnisse, Modell, **Basis** (Kontext, Build, GPU Layers, Cache K/V, Flash Attn, Max Tokens, Reasoning, Chat-Vorlage mit GGUF-Hinweis), **Erweitert** (Port, Threads, Batch/U-Batch, MCP, Jinja), **Speculative · MoE · Router**, Sampling, **Speicher-Prognose**, Befehl und Log. Eingeklappt zeigt jede Karte den aktuellen Stand, z. B. „4k Kontext · Cache q4_0/q4_0 · FA aus · Stabil · b11429“. Vega-Standards bleiben: Flash Attention aus, CPU-MoE 15
- **Chat-Seitenleiste im Stil der Apple-Silicon-Edition:** jeder Bereich mit Rahmen und Werten rechts in der Kopfzeile, Dev Notes ebenfalls einklappbar, Seitenleiste 339 px breit

### Neu
- **Prognose in der Aktionsleiste:** „✓ Passt · 3,9 GB / 8,0 GB“ in Grün/Gelb/Rot, ein Klick öffnet die Speicher-Prognose. Die Prognose nennt jetzt den Grund, wenn es knapp wird, und rechnet nach Start und Stopp des Servers neu
- **Verwaister llama-server:** Läuft auf dem Port ein llama-server, den ein früherer (hart beendeter) Launcher hinterlassen hat, zeigt der Status ihn als „(extern)“; Starten und Stoppen beenden ihn. Der Launcher beendet llama-server jetzt auch bei `kill` oder geschlossenem Terminal-Fenster
- Die Launcher-Seite übernimmt nach dem Neuladen einen laufenden Server (Stoppen/Chat/Llama sofort aktiv)
- Das Log klappt bei einem Fehler von selbst auf; die Köpfe zeigen Modellgröße und Anzahl der Modelle

### Behoben
- Die Statuszeile zeigte statt des Modells den Namen des Modellordners
- Inkling-Hinweis prüft die Build-Nummer statt des Ordners; doppelt gelistete macOS-Stimmen ausgeblendet; Warnung beim Start, wenn `llama-server` fehlt; Fehler beim Stoppen werden angezeigt

---

## [2.2.0] - 01 Dec 2026

### Neu
- **Launcher einklappbar:** Die Karten eGPU, Modell-Verzeichnisse, Modell wählen und Log lassen sich einklappen und zeigen eingeklappt das Wichtigste im Kopf (Power-Limit, Anzahl Ordner, gewähltes Modell, letzte Log-Zeile). eGPU und Verzeichnisse sind anfangs zu; ohne eingetragenen Ordner klappt die Verzeichnis-Karte von selbst auf
- **Optionen in Gruppen:** Immer sichtbar bleiben Kontext, Build, GPU Layers, Port, Max Tokens, MCP Proxy und die Speicher-Prognose. Leistung, Template & Reasoning, Speculative Decoding, Router, Sampling und Befehl sind eigene Gruppen; eingeklappt zeigen sie die Werte, die vom Standard abweichen (z. B. „FA an · Cache K q8_0“)
- **Felder nur bei Bedarf:** Draft-Tokens nur mit Speculative Decoding, das Draft-Modell nur bei `draft-mtp`/`draft-simple`, Models Max und Preset nur im Router-Modus, die Zahl für CPU-MoE nur bei gesetztem Haken
- **Aktionsleiste unten:** Status und Starten/Stoppen/Chat/Llama bleiben beim Scrollen am unteren Fensterrand stehen
- **Chat-Seitenleiste:** Sensoren stehen jetzt unter dem Token Monitor; Token Monitor, Sensoren, System Prompt und Continue.dev sind einklappbar und zeigen eingeklappt Live-Werte (Token/s, Tokens, Kontext-Auslastung · Temperatur, Watt, GPU-Last, freier RAM · Anfang des Prompts · API-Adresse). Die Seitenleiste ist 10 % breiter
- Ob ein Bereich offen oder zu ist, merkt sich der Browser

---

## [2.1.1] - 30 Nov 2026

### Geändert
- **VegaPPT ist ein eigenes Projekt:** [Vega-Power-Limit-macOS-Intel](https://github.com/bagueDev/Vega-Power-Limit-macOS-Intel) – Kext 2.0 (Umschalten ohne `sudo`, 80–200 W), Menüleisten-App mit Profilen und CLI `vegappt`. Der Ordner `vegappt/` (Kext 1.1.0) ist aus dem Launcher entfernt; README, Handbuch, BENCHMARKS.md und die Warnungen im Launcher verweisen auf das neue Repo. Installierte VegaPPT-Kexts (1.1.0 und 2.0.0) erkennt der Launcher weiterhin

---

## [2.1.0] - 30 Nov 2026

### Neu (übernommen aus JARVIS-Edition)
- **Speicher-Prognose vor dem Laden:** Der Launcher rechnet mit `llama-fit-params` aus dem gewählten llama.cpp-Build einen Trockenlauf (ohne die Gewichte zu laden) und zeigt, ob das Modell mit Kontext, KV-Cache, Flash Attention, Batch-Größen, GPU-Layern, CPU-MoE und Draft-Modell in VRAM und RAM passt – aufgeteilt in Modell, Kontext und Rechenpuffer, mit Ampel (passt / knapp / passt nicht). Passt es nicht, schlägt llama.cpp GPU-Layer und CPU-MoE vor („Übernehmen“). Gemessen: 0,6 s für Nemotron E4B, 5 s für Gemma 4 26B-A4B (Vorschlag: 31 GPU-Layer, Experten von 18 Layern im RAM → 6,9 GB VRAM). MoltenVK meldet als freien VRAM immer fast die Gesamtgröße; gerechnet wird gegen die Gesamtgröße, der laufende llama-server wird beim Start ohnehin beendet
- **Chat-Vorlage aus dem GGUF:** Beim Wählen eines Modells wird die passende Fix-Vorlage über `general.architecture` vorausgewählt (`gemma4` → Gemma, `qwen3*` → Qwen, `gpt-oss` → GPT-OSS, sonst die Vorlage aus dem GGUF) – auch bei Finetunes mit anderem Namen. Bleibt von Hand änderbar
- **Sampling-Empfehlung aus dem GGUF** wird angezeigt (`general.sampling.*`, z. B. Gemma 4: temp 1.0 · top_p 0.95 · top_k 64). llama-server übernimmt diese Werte bereits selbst, solange das Preset „Default“ gewählt ist
- `update-llama.sh` baut zusätzlich `llama-fit-params`

---

## [2.0.1] - 30 Nov 2026

### Behoben
- **Chat verbindet nicht mit neuen llama.cpp-Builds** („Kein Server auf Port 8080“, obwohl die llama-WebUI läuft): Ab etwa Build b12800 lehnt llama-server bei `--host 127.0.0.1` Anfragen fremder Webseiten mit 403 ab – auch die Chat-Seite des Launchers auf Port 9999. Der Launcher startet llama-server jetzt mit `--cors-origins http://localhost:<Launcher-Port>`; andere Seiten bleiben gesperrt. Wird der Chat über `127.0.0.1` geöffnet, leitet er auf `localhost` um (llama-server akzeptiert nur eine Origin – eine Liste schickt er unverändert als Header zurück, das lehnen Browser ab)

### Geändert
- **U-Batch standardmäßig 512** (vorher 64): verdoppelt die Prompt-Verarbeitung mit Build b12849 (300 → 675 Token/s)
- **BENCHMARKS.md:** Vergleich alter/neuer llama.cpp-Build mit Flash Attention und U-Batch
- **Flash Attention standardmäßig aus** (vorher `auto`). Gemessen mit Nemotron-3.5-Bolt-E4B auf der Vega 56: Mit Flash Attention sinkt die Generierung auf ~11 statt ~27 Token/s, die Prompt-Verarbeitung auf die Hälfte (neuer Build b12849, U-Batch 512: 365 statt 675 Token/s). Ein quantisierter Cache V wird bei „aus“ wie bisher auf f16 gesetzt

---

## [2.0.0] - 30 Nov 2026 – Community Launcher, macOS Intel Edition

Der neue Launcher `bagueDEV_Launcher.py` ersetzt `AMD-VegaLLM.py`. Neu ist **VegaPPT**, eine Kext, die unter macOS das Power-Limit der Vega setzt – damit stürzt die Vega unter LLM-Last nicht mehr ab.

### Stabilität: VegaPPT statt egpu-alive
- **VegaPPT** (`vegappt/`): Kext, die der SMU der Vega das Power-Limit schickt (`PPSMC_MSG_SetPptLimit`, wie Linux `amdgpu`/LACT). Setzt das Limit aus `Info.plist` (Standard 135 W) automatisch 5 s nach dem Erscheinen der Vega, Bedienung über `sysctl debug.vegappt.*`. Anleitung: `vegappt/README.md`, fertige Kext als Release-Asset
- **Ursache der Abstürze gefunden:** Unter LLM-Last fiel die Vega (ASUS ROG Strix Vega 56, VBIOS-Limit 220 W) nach 18–51 s vom PCIe-Bus – bei 54 °C, also durch Lastspitzen, nicht durch Hitze. Mit 135 W: 11,4 Min. Dauerlast ohne Ausfall, Ø 133 W, rund 7 % langsamer. Messprotokoll: `BENCHMARKS.md`
- **egpu-alive entfernt** (Binary, Quellcode, Launcher-Bereich, `config.json`-Eintrag): hält die Karte nur wach, verhinderte die Abstürze im Test nicht. Der eGPU-Bereich zeigt stattdessen, ob das Power-Limit aktiv ist, und warnt, wenn nicht; beim Start steht eine Warnung im Log
- **Alter Launcher `AMD-VegaLLM.py` entfernt** – letzte Version im Release 1.3.0
- **Echte Leistung in Watt** im Chat (Kachel „Power“, z. B. `134 / 135 W`) direkt von der SMU, wenn VegaPPT installiert ist. Der macOS-Wert „Total Power(W)“ ist unter Last um ein Vielfaches zu hoch (340–560 W) und wird ohne VegaPPT nur noch mit „≈“ angezeigt

### Behoben
- **VRAM-Anzeige zeigte zeitweise nur ~4 GB:** „belegt + frei“ aus den Treiberwerten schwankt, weil `vramFreeBytes` nicht „gesamt minus belegt“ ist. Die Gesamtgröße kommt jetzt aus `VRAM,totalMB` am PCI-Eintrag (Vega 56: 8176 MiB)

### Neu im Launcher
- **`bagueDEV_Launcher.py`** – Port des bagueDev Community Launchers 1.9.0 aus [V.I.N.CENT](https://github.com/bagueDev/V.I.N.CENT) für macOS Intel mit AMD-eGPU: Router-Modus, Speculative Decoding (MTP/Draft/N-Gram), CPU-MoE, Reasoning-Format, Sampling-Presets, Template-Fixes (Qwen/Gemma/GPT-OSS), Ordner-Browser, Chat mit Token-Monitor und optionalem Kokoro-TTS
- **GPU-Erkennung** über `ioreg` (Fallback `system_profiler`): mit Vega `--device Vulkan0`, ohne AMD-GPU automatisch `-ngl 0`
- **Sensoren** im Chat aus den AMD-Treiberwerten (`ioreg` PerformanceStatistics): GPU-Temperatur, Lüfter, Leistung, VRAM, GPU-Last; dazu CPU-Last
- **`config.example.json`** für den Mac; ohne `config.json` gelten Standardpfade (`~/llama.cpp`, `~/AI_Models`)

- **RAM-Anzeige** im Chat: System-RAM (belegt/gesamt) und RAM des Modells (llama-server)
- **Threads getrennt:** `--threads` (Generierung, Standard = logische Kerne) und `--threads-batch` (Prompt, Standard = physische Kerne). Gemessen auf i7-8700B: 12 Threads 3,6 tok/s statt 3,0 bei 6; Prompt mit 6 Threads 23,6 statt 21,4 tok/s
- **CPU-Modus explizit** mit `--device none`: Die Intel UHD 630 war in jeder Messung langsamer als die CPU (Prompt 5–11 statt 24 tok/s) und stürzt mit Flash Attention ab
- **Vega über den Namen wählen** (`llama-server --list-devices`) statt fest `Vulkan0` – ohne eGPU ist `Vulkan0` die Intel UHD 630

- **llama.cpp-Build wählbar:** Die Builds stehen in `config.json` unter `llama_builds` (Name → Pfad zu `llama-server`). Fehlt `config.json`, legt der Launcher sie beim ersten Start mit den gefundenen Builds (`~/llama.cpp`, `~/llama.cpp-new`) an. Die Auswahl im Launcher wird im Browser gespeichert. Für Inkling 2 wird ein Build ab b12849 benötigt
- **Draft-Modell per Ordner-Browser** wählen (Datei anklicken); MTP-Köpfe werden auch erkannt, wenn ihr Name nur der Anfang des Modellnamens ist

- **Stopp-Knopf im Chat:** Während die Antwort läuft, wird „Senden“ zu „■ Stopp“. Abbrechen trennt die Verbindung, llama-server hört sofort auf zu rechnen; der bisherige Text bleibt stehen und zählt zum Verlauf. Stoppt auch eine laufende Sprachausgabe
- **Sprachausgabe mit macOS-Stimmen** (`say`, offline, ohne Installation): deutsche und englische Systemstimmen, Enhanced-Stimmen zuerst, Auswahl wird gespeichert. Kokoro-Stimmen erscheinen zusätzlich, wenn ein Kokoro-Server auf Port 7865 läuft
- Der MCP-Server V.I.N.C.E.N.T. wird nicht portiert. Die Option „MCP Proxy“ bleibt: Damit verbindet sich die llama.cpp-WebUI mit einem MCP-Server, vorgesehen ist [V.I.N.C.E.N.T.](https://github.com/bagueDev/V.I.N.CENT)

### Unterschiede zu V.I.N.CENT
- llama-server lauscht standardmäßig auf `127.0.0.1` statt `0.0.0.0` (einstellbar über `server_host`)
- **Flash Attention als Auswahl auto / an / aus** statt Checkbox (Standard `auto`). Die alte Checkbox schickte bei „aus“ gar kein Flag, llama-server nahm dann `auto`. Bei „aus“ mit quantisiertem Cache V stellt der Launcher V auf `f16` und schreibt das ins Log – sonst bricht llama-server ab („quantized V cache requires flash_attn“). Auf der CPU gemessen: kaum Tempounterschied (Prompt +3 %, Antwort gleich)
- Gemma erzwingt KV-Cache `f16` – erkannt über `general.architecture` im GGUF, damit auch Finetunes wie `NVIDIA-Nemotron-3.5-Bolt-E4B` (intern `gemma4`) erfasst werden. Mit `q4_0` lieferten sie nur Zeichensalat.

### Behoben (gegenüber V.I.N.CENT 1.9.0)
- `GET /api/dirs` fehlte – die Verzeichnisliste im Launcher blieb leer; `/api/mtp-models` antwortete doppelt
- **Stopp-Knopf** schickte keinen JSON-Header und wurde vom Server mit 403 abgewiesen – der Server lief weiter
- **Server-Log:** stderr wird jetzt laufend von einem eigenen Thread gelesen. Vorher kam pro Abfrage nur eine Zeile an, und llama-server konnte bei vollem Puffer hängen bleiben
- Log-Zeilen gehen nicht mehr verloren, wenn der Server beim Start abstürzt
- **Speculative Decoding „Draft-Modell“ und „N-Gram“** übergaben `draft` bzw. `ngram` – llama-server kennt diese Namen nicht und startete gar nicht. Jetzt `draft-simple` und `ngram-simple`; die N-Gram-Mod-Parameter werden nur noch bei `ngram-mod` gesetzt
- Prozesse werden mit Timeout beendet (keine Zombies)

---

## [1.3.0] - 29 Nov 2026

### Added
- **Flash Attention** - `-fa on` Toggle für Flash Attention (default: deaktiviert, Vulkan-kompatibel)
- **GPU Auto-Detection** - Automatische Erkennung ob eine AMD/Radeon GPU vorhanden ist (macOS via `system_profiler`, Linux via PCI Vendor-ID `0x1002`). Ohne GPU: `-ngl 0`, kein `--device Vulkan0`

### Changed
- **llama.cpp b9010 → v0.6.0 (b11429)** - Remote von `ggerganov/llama.cpp` auf `ggml-org/llama.cpp` umgestellt, neu gebaut mit `GGML_VULKAN=ON` (ggml v0.26.0)
- **MoltenVK 1.4.0 → 1.4.2** - AMD subgroup Fix (64→32), reversed-depth viewport Emulation für AMD Mac GPUs
- **`--no-warmup` entfernt** - llama-server führt wieder den Standard-Warmup aus
- **Default Modell-Pfad** - `DEFAULT_MODELS` jetzt `~/AI_Models` statt fest verdrahtetem Volume
- **`AMD-VegaLLM.py` ist wieder die Hauptdatei** - `AMD-VegaLLM_v1_2.py` entfernt (Inhalt übernommen)
- **README** - Voraussetzungen und Build-Anleitung auf v0.6.0 (b11429) aktualisiert, `start_last.py` → `AMD-VegaLLM.py`

### Verified
- `llama-server --version` → `0.6.0-dev (build 11429)`
- `--list-devices` → `Vulkan0: AMD Radeon RX Vega 56 (8176 MiB)` sichtbar
- Launcher-Flags (`--jinja`, `--webui-mcp-proxy`, `--cache-type-k/v`) weiter gültig

---

## [1.2.0] - 11 Juli 2026

### Added
- **LICENSE** - MIT License file hinzugefügt (entspricht MIT Badge im README)
- **requirements.txt** - Dokumentation der Python-Abhängigkeiten (Python 3.10+, nur Standardbibliothek)
- **Circular Log Buffer** - `deque(maxlen=500)` für Logs implementiert (verhindert Speicherlecks)
- **Neuer API-Endpoint** - `/api/logs` gibt die letzten 500 Log-Zeilen zurück
- **KV Cache Option** - UI Dropdown für Cache-Quantisierung: `q4_0`, `q8_0`, `f16` (default), `f32`
- **Max Tokens** - Konfigurierbare Antwortlänge (256-32768), übergeben an `-n`
- **Extra Flags** - Freies Textfeld für beliebige zusätzliche llama-server Flags
- **Sampling Parameter** - Manuelle Eingabe für `Temperature`, `Top K`, `Repeat Penalty` im Launcher UI
- **Preset Templates** - 3 optimierte Vorlagen: `Code` (temp=0.2, top_k=30, rp=1.15), `Chat` (temp=0.7, top_k=40, rp=1.0), `Kreativ` (temp=1.1, top_k=60, rp=1.0)
- **Sampling im Chat** - Temperature, Top K, Repeat Penalty werden als URL-Params an Chat-Seite übergeben und im API-Request verwendet
- **UI Toggles** - `--jinja` und `--webui-mcp-proxy` sind jetzt als Checkbox-Toggles konfigurierbar (beide default: an)
- **Batch Size** - Konfigurierbare Batch-Größe (`-b`, default: 512, step: 64) und uBatch (`-ub`, default: 512, step: 64)
- **No KV Offload** - `--no-kv-offload` Toggle für CPU-only KV Cache (verhindert GPU-Auslagerung)

### Changed
- **Thread Safety** - `threading.Lock()` für alle globalen States hinzugefügt:
  - `server_process`
  - `egpu_process`
  - `models_dirs`
  - `SERVER_PORT`
- **Subprocess Timeout** - `.wait(timeout=5)` mit Fallback auf `.kill()` bei Timeout:
  - `server_process.terminate()` + `wait(timeout=5)`
  - `egpu_process.terminate()` + proper cleanup
- **Log Handling** - Log-Zeilen werden jetzt im `deque` Puffer gespeichert statt nur an das UI zu senden
- **Flags konfigurierbar** - `--jinja` und `--webui-mcp-proxy` sind jetzt ueber UI-Toggles steuerbar statt hardcoded
- **Kontext Default** - Standard-Kontextgroesse von 4096 auf 16384 erhoeht

### Fixed
- **Race Conditions** - Globale Variablen werden jetzt thread-sicher über `with server_lock:` abgefragt/gesetzt
- **Zombie-Prozesse** - Subprocess-Waits haben jetzt Timeout (5s) statt unendlich zu warten
- **Gemma 4 Cache** - Cache-Typen werden jetzt automatisch auf `f16` erzwungen wenn "gemma" im Modellname vorkommt (verhindert Abstürze bei q4_0/q8_0)
- **--predict Flag** - `max_tokens` wird jetzt korrekt als `-n` an llama-server übergeben

---

## [1.1.0] - 2026-03-09

### Added
- **MCP Support** - `--webui-mcp-proxy` Flag für Model Context Protocol
- **Tool Use** - `--jinja` Flag für Function Calling aktiviert
- **Llama-Button** - Öffnet nativen llama-server Chat in neuem Tab
- **Chat Export** - Markdown-Export für Chat-Verläufe
- **Token Monitor** - Korrekte Kontext-Anzeige aus Modell-Metadaten

### Fixed
- **Kontext-Anzeige** - Aktualisiert sich jetzt während des Streamings
- **Gemma 4 Support** - Cache-Typen automatisch auf `f16` gesetzt
