# VegaPPT – Power-Limit für die Vega 56/64 unter macOS

VegaPPT ist eine kleine Kernel-Erweiterung (Kext), die unter macOS das **Power-Limit** einer AMD Radeon RX Vega 56/64 setzt – dasselbe, was unter Linux `amdgpu` / [LACT](https://github.com/ilya-zlobintsev/LACT) macht. Damit läuft die Vega als eGPU auch unter langer LLM-Last stabil.

## Das Problem

Mit voller Leistung fällt die Vega bei LLM-Inferenz nach wenigen Sekunden bis Minuten **vom PCIe-Bus**: llama.cpp bricht mit `vk::DeviceLostError` ab, kurz danach hängt WindowServer und der Mac muss neu gestartet werden. Spiele und Videoschnitt laufen dagegen stabil, unter Windows tritt dasselbe bei Compute-Last auf.

Gemessen auf einem Mac mini 2018 mit Razer Core X und ASUS ROG Strix Vega 56:

| | ohne Limit (220 W) | mit VegaPPT (135 W) |
|---|---|---|
| Volllast bis zum Ausfall | 18–51 Sekunden | **kein Ausfall** (11,4 Min. Dauerlast) |
| Leistung | bis 220 W (VBIOS-Limit, geschätzt) | Ø 133 W, max. 140 W (gemessen) |
| GPU-Takt unter Last | ~1400 MHz | ~1270 MHz |
| GPU-Temperatur beim Ausfall | 54–55 °C | – (max. 71 °C nach 11 Min.) |
| Prompt-Verarbeitung¹ | 49,6 Token/s (pp512) | 46,0 Token/s (pp2048, −7 %) |
| Textgenerierung¹ | 29,0 Token/s | 26,8 Token/s (−7 %) |

¹ alter llama.cpp-Build b11429. Mit Build b12849, Flash Attention aus und U-Batch 512 kommt die Vega auch mit 135 W auf **675 Token/s** Prompt-Verarbeitung und 27 Token/s Generierung.

Ausführliches Messprotokoll mit Diagrammen und Rohdaten: [BENCHMARKS.md](../BENCHMARKS.md)

**Ursache sind Lastspitzen, nicht Hitze:** Die Karte fällt bei 54 °C schlagartig aus. Compute-Last hält die Vega dauerhaft am Power-Limit (bei der Strix 220 W statt 165 W der Referenzkarte), Spiele sind durch die Bildrate begrenzt. Unter Linux mit 135 W (LACT) lief dieselbe Karte stabil.

**Was nicht hilft:**
- **egpu-alive** – hält die Karte nur wach, begrenzt aber keine Leistung (ist deshalb seit Launcher 2.0 entfernt).
- **BIOS-Schalter** (OC/Quiet) – bei der Strix Vega 56 enthalten beide Stellungen dasselbe BIOS mit 220 W.
- **Soft-PowerPlay-Tabelle** (`PP_PhmSoftPowerPlayTable`, z. B. per VGTab-Kext) – unter macOS 15 startet die eGPU damit gar nicht mehr, auch mit unveränderter Tabelle.
- **Geändertes BIOS flashen** – Vega prüft die BIOS-Signatur.

## Wie VegaPPT funktioniert

Das Power-Limit verwaltet die **SMU**, ein kleiner Prozessor auf der Karte. Linux schickt ihr dafür eine einzige Nachricht (`PPSMC_MSG_SetPptLimit`, siehe `vega10_powertune.c` und `smu9_smumgr.c` im Linux-Kernel). VegaPPT schickt genau diese Nachricht über dieselben Postfach-Register:

| Register | Adresse (BAR5) | Zweck |
|---|---|---|
| `MP1_SMN_C2PMSG_66` | `0x58A08` | Nachricht (`0x08` = SetPptLimit, `0x61` = GetCurrPkgPwr) |
| `MP1_SMN_C2PMSG_82` | `0x58A48` | Parameter / Rückgabewert (Watt) |
| `MP1_SMN_C2PMSG_90` | `0x58A68` | Antwort (`1` = OK) |

- Apples AMD-Treiber bleibt der Besitzer der Karte; VegaPPT greift nur für die Dauer einer Nachricht auf die Register zu.
- Ist das Postfach gerade belegt, wartet VegaPPT statt dazwischenzuschreiben.
- Sobald die Vega erscheint (Boot oder Einstecken), setzt VegaPPT nach 5 Sekunden automatisch das Limit aus `Info.plist` (`PowerLimitWatts`, Standard 135). Die SMU vergisst das Limit bei jedem Neustart der Karte.
- Nebenbei liefert VegaPPT die **echte** Leistungsaufnahme. Der macOS-Wert „Total Power(W)“ ist unter Last um ein Vielfaches zu hoch (340–560 W).

## Voraussetzungen

- Intel-Mac mit AMD Radeon RX **Vega 56 oder 64** (PCI-ID `1002:687F`), getestet als eGPU
- **SIP so weit gelockert, dass Kexts ohne Apple-Signatur laden** (getestet mit deaktiviertem SIP: `csrutil disable` in der Recovery)
- Bei Macs mit T2-Chip: Startsicherheitsdienstprogramm → **Reduzierte Sicherheit** und „Benutzerverwaltung von Kernel-Erweiterungen … erlauben“
- Zum Selberbauen: **Xcode** (die Kernel-Header stecken im macOS-SDK)

Getestet: Mac mini 2018 (i7-8700B), macOS 15.8.3, Razer Core X, ASUS ROG Strix Vega 56.

> ⚠️ **Auf eigene Gefahr.** VegaPPT schreibt in Register der Grafikkarte, die auch Apples Treiber benutzt. Im Test lief das ohne Probleme, eine Garantie gibt es nicht. Ein Kext mit Fehlern kann eine Kernel-Panic auslösen.

## Installation

Alle `sudo`-Befehle in einem **normalen Terminal-Fenster** ausführen (sie fragen nach dem Passwort).

**1. Kext besorgen** – entweder die fertige `VegaPPT.kext.zip` aus dem [Release](https://github.com/bagueDev/Vega56-64-MacOs-LLAMA.CPP-Launcher/releases) entpacken oder selbst bauen:

```bash
cd vegappt
./build.sh            # erzeugt vegappt/VegaPPT.kext
```

**2. Installieren:**

```bash
sudo cp -R VegaPPT.kext /Library/Extensions/
sudo chown -R root:wheel /Library/Extensions/VegaPPT.kext
sudo kmutil load -p /Library/Extensions/VegaPPT.kext
```

**3. Freigeben:** macOS meldet eine blockierte Systemerweiterung → **Systemeinstellungen → Datenschutz & Sicherheit → Erlauben**. Danach `sudo kmutil load -p /Library/Extensions/VegaPPT.kext` noch einmal ausführen.

**4. Neu starten.** Danach die eGPU einstecken (oder angesteckt lassen).

> **Nicht** `kmutil install --update-all` benutzen: Das will auch die System-Kexts neu bauen und scheitert ohne Apples Kernel Development Kit („Missing Developer Kit“).

## Prüfen

```bash
sysctl debug.vegappt
#   debug.vegappt.limit: 135     ← von der SMU übernommenes Limit (0 = noch nicht gesetzt)
#   debug.vegappt.target: 135    ← wird bei jedem Einstecken automatisch gesetzt
#   debug.vegappt.lasterr: 0

sysctl debug.vegappt.power       # echte Leistung in Watt (nicht in der Liste oben sichtbar)
log show --last 10m --predicate 'eventMessage CONTAINS "VegaPPT:"'
#   VegaPPT: auto-applied power limit 135 W (attempt 1)
```

Im Launcher zeigt der eGPU-Bereich „Power-Limit 135 W aktiv (VegaPPT)“, die Kachel „Power“ im Chat die echte Leistung, z. B. `134 / 135 W`.

## Limit ändern

**Bis zum nächsten Neustart** (gilt sofort und bei jedem weiteren Einstecken):

```bash
sudo sysctl debug.vegappt.limit=150
```

**Dauerhaft:** In `vegappt/Info.plist` den Wert `PowerLimitWatts` ändern (80–220, `0` = kein automatisches Limit), neu bauen und wie oben installieren. Jede neu gebaute Kext muss unter Datenschutz & Sicherheit **erneut freigegeben** werden.

135 W ist der Wert, mit dem die Vega 56 unter Linux und macOS stabil lief. Für eine Vega 64 ist das ebenfalls ein sicherer Startwert; höhere Werte bitte schrittweise mit einem langen Lasttest prüfen.

## Deinstallieren

```bash
sudo rm -rf /Library/Extensions/VegaPPT.kext
```

Danach neu starten – macOS lädt eine gelöschte Kext nicht mehr. Startet die Vega mit VegaPPT nicht mehr, die eGPU abziehen – der Mac läuft dann normal über die interne Grafik – und die Kext löschen.

## Dateien

| Datei | Inhalt |
|---|---|
| `VegaPPT.cpp` | Kext: Postfach-Zugriff, `sysctl`-Schnittstelle, automatisches Setzen |
| `Info.plist` | Bundle-Infos, startet die Kext beim Booten, `PowerLimitWatts` |
| `kmod_info.c` | Modul-Header für den Kernel |
| `build.sh` | Baut `VegaPPT.kext` (x86_64) mit Xcode und signiert sie ad-hoc |
