#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export PATH="/Applications/KiCad/KiCad.app/Contents/MacOS:$PATH"

./fix_components.sh                   # dry run; --apply to write
python3 load_list_of_components.py    # sync CSV with the symbols, never overwrites values
# pipenv run python distributor_lookup.py   # fill Farnell/Mouser columns (needs API keys)
python3 build_kicad_libs.py --upgrade
