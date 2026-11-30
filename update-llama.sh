#!/bin/bash
# update-llama.sh – llama.cpp auf eine neue Version bringen und neu bauen (macOS Intel, Vulkan/MoltenVK)
#
#   ./update-llama.sh                    ~/llama.cpp-new auf das neueste Release
#   ./update-llama.sh b12900             ~/llama.cpp-new auf Release b12900
#   ./update-llama.sh --dir ~/llama.cpp  den "Stabil"-Build aktualisieren (fragt nach)
#   ./update-llama.sh --list             die letzten Releases anzeigen
#
# Vor dem Bauen werden die alten Programme gesichert. Schlägt der Build fehl,
# werden Quellcode und Programme auf den alten Stand zurückgesetzt.

set -u

DIR="$HOME/llama.cpp-new"
VERSION=""
LIST=0

while [ $# -gt 0 ]; do
    case "$1" in
        --dir)     DIR="${2/#\~/$HOME}"; shift 2 ;;
        --list)    LIST=1; shift ;;
        -h|--help) sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        b[0-9]*)   VERSION="$1"; shift ;;
        *)         echo "Unbekannte Option: $1 (Hilfe: $0 --help)"; exit 1 ;;
    esac
done

info() { printf '\033[1;36m▶ %s\033[0m\n' "$*"; }
ok()   { printf '\033[1;32m✓ %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m⚠ %s\033[0m\n' "$*"; }
fail() { printf '\033[1;31m✗ %s\033[0m\n' "$*"; exit 1; }

latest_tag() { git tag -l 'b[0-9]*' | sed 's/^b//' | sort -n | tail -1 | sed 's/^/b/'; }

[ -d "$DIR/.git" ] || [ -f "$DIR/.git" ] || fail "$DIR ist kein llama.cpp-Git-Ordner."
cd "$DIR" || fail "Kann nicht nach $DIR wechseln."

info "Hole neue Versionen von GitHub …"
git fetch --quiet --tags origin || fail "git fetch fehlgeschlagen (Internet?)."

if [ "$LIST" = 1 ]; then
    git tag -l 'b[0-9]*' | sed 's/^b//' | sort -n | tail -15 | while read -r n; do
        printf 'b%-8s %s\n' "$n" "$(git log -1 --format=%ad --date=short "b$n")"
    done
    exit 0
fi

[ -n "$VERSION" ] || VERSION="$(latest_tag)"
git rev-parse --verify --quiet "$VERSION^{commit}" >/dev/null || fail "Version $VERSION gibt es nicht (Liste: $0 --list)."

CURRENT="$(git describe --tags --exact-match 2>/dev/null || git rev-parse --short HEAD)"
OLD_COMMIT="$(git rev-parse HEAD)"
echo "  Ordner:  $DIR"
echo "  Aktuell: $CURRENT"
echo "  Neu:     $VERSION ($(git log -1 --format=%ad --date=short "$VERSION"))"

if [ "$(git rev-parse HEAD)" = "$(git rev-parse "$VERSION^{commit}")" ] && [ -x build/bin/llama-server ]; then
    ok "Schon auf $VERSION – nichts zu tun."
    exit 0
fi

if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
    fail "Im Ordner gibt es eigene Änderungen am Code. Erst sichern oder verwerfen (git status)."
fi

if [ "$DIR" = "$HOME/llama.cpp" ]; then
    warn "Das ist dein Stabil-Build (der mit der Vega getestet ist)."
    printf '  Wirklich aktualisieren? [j/N] '
    read -r answer
    case "$answer" in j|J|ja|Ja) ;; *) echo "Abgebrochen."; exit 0 ;; esac
fi

BACKUP="build/bin.backup-$CURRENT"
if [ -d build/bin ]; then
    info "Sichere alte Programme nach $BACKUP …"
    rm -rf "$BACKUP"
    cp -R build/bin "$BACKUP" || fail "Sicherung fehlgeschlagen."
fi

restore() {
    warn "Build fehlgeschlagen – stelle $CURRENT wieder her."
    git checkout --quiet --detach "$OLD_COMMIT"
    if [ -d "$BACKUP" ]; then
        rm -rf build/bin && cp -R "$BACKUP" build/bin
    fi
    fail "Alter Stand ist wiederhergestellt. Log: $LOG"
}

info "Wechsle auf $VERSION …"
git checkout --quiet --detach "$VERSION" || fail "git checkout fehlgeschlagen."

JOBS="$(/usr/sbin/sysctl -n hw.logicalcpu 2>/dev/null || echo 4)"
LOG="$DIR/build/update-$VERSION.log"
mkdir -p build

if [ ! -f build/CMakeCache.txt ]; then
    info "Konfiguriere Build (Vulkan + Accelerate + CPU-optimiert) …"
    cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DGGML_VULKAN=ON -DGGML_BLAS=ON \
          -DGGML_METAL=OFF -DGGML_NATIVE=ON -DBUILD_SHARED_LIBS=ON >"$LOG" 2>&1 || restore
fi

info "Baue llama-server, llama-bench und llama-fit-params mit $JOBS Threads (dauert 10–20 Minuten) …"
if ! cmake --build build --config Release -j "$JOBS" --target llama-server llama-bench llama-fit-params >>"$LOG" 2>&1; then
    tail -15 "$LOG"
    restore
fi

NEW="$(build/bin/llama-server --version 2>&1 | grep -m1 'version')"
[ -n "$NEW" ] || restore
ok "Fertig: $NEW"
echo
echo "Geräte:"
build/bin/llama-server --list-devices 2>&1 | grep -E 'Vulkan|BLAS|CPU' | sed 's/^/  /'
echo
echo "  Sicherung des alten Stands: $DIR/$BACKUP (kann gelöscht werden, wenn alles läuft)"
echo "  Launcher neu starten, dann erscheint die neue Version unter 'llama.cpp Build'."
