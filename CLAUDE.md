# electronicsComponents (component DB + KiCad libraries)

- Sources: one folder per part under `active/ passive/ connectors/ photoelectronics/ mechanics/
  devices/ cables/` (symbol, footprint, STEP, datasheet). Ordering data: `src/list_of_components.csv`;
  ready-made R/C: `src/default_parts.csv`. `readme.md` documents everything in detail.
- Entry point: `./parts <cmd>` (wraps `pipenv run python src/parts.py`, Pipfile in `src/`).
  `./parts update --no-lookup` = offline rebuild; `pipenv run python src/build_kicad_libs.py --check`
  (with `PIPENV_PIPFILE=src/Pipfile`) reports problems without writing.
- `build/` is generated (AA_* libs, `AA.3dshapes/`, lib tables): never edit it; edit the source folder.
  KiCad resolves it via the global path vars `AA_LIB` and `AA_3DMODELS`.
- 3D models: `<footprint name>.step` next to the footprint, referenced as `${AA_3DMODELS}/<file>`.
  In the `.kicad_mod` file the rotation sign is opposite to KiCad's dialog; verify placement with
  `kicad-cli pcb render` on a throwaway board in the scratchpad.
- API keys live in `.env` (gitignored): NEVER read or print it.
