#!/usr/bin/env bash
#
# update_all.sh - full refresh of the component libraries
#
#   1. fix_components.sh            source tree check (dry run, --fix applies)
#   2. load_list_of_components.py   sync list_of_components.csv with the symbols
#   3. distributor_lookup.py        fill empty Mouser / Farnell / LCSC order codes
#   4. stock_report.py              stock, lead time, price, alternatives
#   5. build_kicad_libs.py --upgrade
#
# Usage:
#   ./parts update                        everything, stock checked for qty 1
#   ./parts update  --qty 50             stock checked for 50 pieces per part
#   ./parts update  --no-stock           skip the stock report
#   ./parts update  --no-lookup          offline: no API calls at all
#   ./parts update  --fix                apply fix_components.sh (needs clean git tree)
#   ./parts update  --overwrite          re-query order codes that are already filled
#
# Usually called as ./parts update.
# API keys: MOUSER_API_KEY / FARNELL_API_KEY in .env (keep it out of git).
# Without them only JLCPCB/LCSC is queried; the libraries are built anyway.
#
# Portable to macOS bash 3.2.

set -euo pipefail

SRC="$(cd "$(dirname "$0")" && pwd)"     # tooling lives in src/
ROOT="$(cd "$SRC/.." && pwd)"            # repo root: component folders, build/, .env
cd "$ROOT"
export PIPENV_PIPFILE="$SRC/Pipfile" PIPENV_DOTENV_LOCATION="$ROOT/.env" PIPENV_VERBOSITY=-1

QTY=1
DO_LOOKUP=1
DO_STOCK=1
FIX_ARG=""
OVERWRITE=""

while [ $# -gt 0 ]; do
    case "$1" in
        --qty)        QTY="${2:?--qty needs a number}"; shift ;;
        --no-stock)   DO_STOCK=0 ;;
        --no-lookup)  DO_LOOKUP=0; DO_STOCK=0 ;;
        --fix)        FIX_ARG="--apply" ;;
        --overwrite)  OVERWRITE="--overwrite" ;;
        -h|--help)    sed -n '2,24p' "$0"; exit 0 ;;
        *)            echo "unknown option: $1 (see --help)" >&2; exit 2 ;;
    esac
    shift
done

step() { printf '\n\033[1m== %s ==\033[0m\n' "$1"; }
warn() { printf '\033[33m!! %s\033[0m\n' "$1" >&2; }

# ---------------------------------------------------------------- environment
# kicad-cli for --upgrade
for d in /Applications/KiCad/KiCad.app/Contents/MacOS /usr/lib/kicad/bin /usr/bin; do
    [ -x "$d/kicad-cli" ] && { PATH="$d:$PATH"; break; }
done
command -v kicad-cli >/dev/null 2>&1 || warn "kicad-cli not found - formats are merged without upgrade"

command -v pipenv >/dev/null 2>&1 || { echo "pipenv not found" >&2; exit 1; }
PY="pipenv run python"

# API keys from .env, so this script can test for them too
if [ -f .env ]; then
    set -a; . ./.env; set +a
fi

if [ "$DO_LOOKUP" = 1 ] && [ -z "${MOUSER_API_KEY:-}${FARNELL_API_KEY:-}" ]; then
    warn "no MOUSER_API_KEY / FARNELL_API_KEY - only JLCPCB/LCSC is queried"
fi

FAILED=""

# ---------------------------------------------------------------------- steps
step "1/5 source tree (fix_components.sh ${FIX_ARG:-dry run})"
"$SRC/fix_components.sh" $FIX_ARG || FAILED="$FAILED fix_components"

step "2/5 sync list_of_components.csv"
$PY "$SRC/load_list_of_components.py"

if [ "$DO_LOOKUP" = 1 ]; then
    step "3/5 order codes (Mouser, Farnell, LCSC)"
    # a lookup problem must not stop the library build
    $PY "$SRC/distributor_lookup.py" $OVERWRITE || FAILED="$FAILED distributor_lookup"
else
    step "3/5 distributor order codes - skipped"
fi

if [ "$DO_STOCK" = 1 ]; then
    step "4/5 stock report (qty $QTY)"
    $PY "$SRC/stock_report.py" --qty "$QTY" || FAILED="$FAILED stock_report"
else
    step "4/5 stock report - skipped"
fi

step "5/5 build KiCad libraries"
$PY "$SRC/build_kicad_libs.py" --upgrade

# -------------------------------------------------------------------- summary
echo
if [ -n "$FAILED" ]; then
    warn "finished with problems in:$FAILED - libraries were built anyway"
else
    echo "All done."
fi
if command -v git >/dev/null 2>&1 && git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    git diff --quiet -- src/list_of_components.csv src/default_parts.csv 2>/dev/null \
        || echo "parts tables changed - review with: git diff src/*.csv"
fi
echo "Reload in KiCad: Preferences -> Manage Symbol Libraries -> OK (or restart)."
[ "$DO_STOCK" = 1 ] && echo "Stock report: build/stock_report.csv"
exit 0
