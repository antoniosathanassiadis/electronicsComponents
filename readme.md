# Hardware Components

Symbols, footprints, 3D models, datasheets and ordering data for every
electronics component used in the group, kept in one place and turned into
KiCad libraries by a build script.

---

## Quick start: add a new component and use it in KiCad

You do not need to know how the scripts work to do this. Follow the steps in
order; each one says what you should see.

### Before the first time (once per computer)

Do the [first-time setup](#first-time-setup) below: clone the repo, run the
build once, set the two path variables in KiCad and register the libraries.
After that, KiCad shows six libraries starting with `AA_` at the top of its
symbol and footprint lists.

### Step 1 – Download the part

Most manufacturers and distributors offer free KiCad downloads (SamacSys /
Component Search Engine, Ultra Librarian, SnapEDA, or the "ECAD model" link on
Mouser / Farnell). Download the **KiCad** version. You need:

| File | What it is |
| --- | --- |
| `*.kicad_sym` | the symbol (what you place in the schematic) |
| `*.kicad_mod` | the footprint (the copper pads on the board) |
| `*.step` or `*.stp` | the 3D model (optional, but nice for the 3D view) |
| datasheet PDF | from the manufacturer's website |

Older downloads may contain `.lib`, `.dcm` or `.mod` files instead – those are
the old KiCad format; `fix_components.sh` deletes them, you only need the
`.kicad_*` ones.

### Step 2 – Put the files into a new folder

Pick the category the part belongs to and create a folder named after the part
(no spaces). Rename the files so they all carry the same name as the folder:

```
active/        ICs (op-amps, logic, regulators, microcontrollers, ...)
passive/       resistors, capacitors, diodes, transistors, protection
connectors/    connectors and headers
photoelectronics/  LEDs, SiPMs, photodiodes
mechanics/     switches, housings, fans
devices/       complete modules (Raspberry Pi, measurement devices)
```

Example for an op-amp `LMV321`:

```
active/analog/LMV321/
    LMV321.kicad_sym
    LMV321.kicad_mod
    LMV321.step
    LMV321.pdf
```

The one rule that matters: **the 3D model must have the same name as the
footprint file** (`LMV321.kicad_mod` ↔ `LMV321.step`). The names written
*inside* the files do not matter – the build fixes them.

### Step 3 – Check the pinout (important!)

Vendor downloads are not always right. Open the symbol file in KiCad's symbol
editor *or* just compare in the datasheet:

- every pin **number** in the symbol matches the datasheet pin number,
- pin 1 of the footprint is where the datasheet says it is,
- diodes and transistors: anode/cathode and B/C/E are on the right numbers.

Two parts in this library already had swapped pins (`BAT54`, `BCP56-6`), so
this check is worth the two minutes.

### Step 4 – Clean up and build

Open a terminal in the repo folder and run:

```bash
cd ~/Libs/electronicsComponents
export PATH="/Applications/KiCad/KiCad.app/Contents/MacOS:$PATH"   # macOS

git add -A && git commit -m "add LMV321"      # fix_components needs a clean tree

./fix_components.sh             # dry run – shows what it would change
./fix_components.sh --apply     # actually change it
python3 load_list_of_components.py          # adds the part to list_of_components.csv
python3 build_kicad_libs.py --upgrade --fix-models
```

Or simply run `./update_all.sh`, which does all of this plus the ordering-data
lookup (see [step 6](#step-6--add-ordering-data-optional-but-recommended)).

At the end the build prints a summary and a list of things that **need
attention**. Read it: it tells you, for example, if the 3D model could not be
matched or the part has no MPN yet. See [3D models](#3d-models) for what each
message means.

### Step 5 – Make it visible in KiCad

KiCad keeps the old libraries in memory. Either restart KiCad, or open
**Preferences → Manage Symbol Libraries → OK** (and the same for footprint
libraries).

Check it:

1. Open a schematic, press `A` (add symbol) and type the part name. It should
   appear in one of the `AA_…` libraries.
2. Place it and press `E`: the **Footprint** field should already say
   something like `AA_active:LMV321`.
3. In the PCB editor, after **Update PCB from Schematic** (F8), press `Alt+3`
   for the 3D view: the model should sit on the footprint.

If the 3D model is rotated or floats next to the pads, see
[Fixing a 3D model position](#fixing-a-3d-model-position).

### Step 6 – Add ordering data (optional, but recommended)

Open `list_of_components.csv` (Excel, Numbers or a text editor). Your new part
has a row. Fill in the **MPN** column with the full orderable part number from
the datasheet or distributor (including package and reel suffix, e.g.
`LMV321IDBVR`). Then:

```bash
export MOUSER_API_KEY=...  FARNELL_API_KEY=...
pipenv run python distributor_lookup.py LMV321       # fills Farnell / Mouser
python3 build_kicad_libs.py --upgrade
```

From now on every new placement of the part carries Manufacturer, MPN, Farnell
and Mouser fields, which end up in the BOM.

### Step 7 – Commit

```bash
git add -A && git commit -m "add LMV321" && git push
```

That's it. The rest of this file explains the details.

---

## Where to edit what

| You want to change … | Edit … | Never edit … |
| --- | --- | --- |
| a symbol or footprint | the file in its **source folder** | anything in `build/` |
| a 3D model position | the `(model …)` block in the **source** `.kicad_mod` | the Footprint Editor copy |
| ordering data | `list_of_components.csv` | the symbol fields |

KiCad's Symbol and Footprint Editors open the generated copies in `build/`.
Changes saved there are **overwritten by the next build**.

---

## First-time setup

### 1. Clone and build

```bash
git clone <repo-url> ~/Libs/electronicsComponents
cd ~/Libs/electronicsComponents

# kicad-cli normalises the file format before merging. Symbol files in this
# repo span several format versions and mixing them in one library can leave
# stale constructs behind.
export PATH="/Applications/KiCad/KiCad.app/Contents/MacOS:$PATH"   # macOS
# export PATH="/usr/lib/kicad/bin:$PATH"                           # Linux

python3 build_kicad_libs.py --upgrade
```

Put the `export PATH=…` line into `~/.zshrc` (macOS) or `~/.bashrc` (Linux)
so you never forget it. Without it the build prints
`!! kicad-cli not on PATH, skipping format normalisation`.

Expected output (numbers grow with the library):

```
49 symbols, 66 footprints, 63 3D models -> .../build
42 symbol->footprint links repaired, 2 hand-set defaults kept, 38 symbol(s) got ordering fields

n item(s) need attention:
  - LEMO_00_Socket: no 3D model in LEMO_00_Socket
  - 15 symbol(s) without MPN in list_of_components.csv ...
```

### 2. Define the two path variables

KiCad → **Settings → Configure Paths → Environment Variables**:

| Name | Value |
| --- | --- |
| `AA_LIB` | `/absolute/path/to/electronicsComponents/build` |
| `AA_3DMODELS` | `/absolute/path/to/electronicsComponents/build/AA.3dshapes` |

Absolute paths only — KiCad does not expand `~`.

### 3. Register the libraries

Either add the entries by hand in **Preferences → Manage Symbol Libraries →
Global** (and again under Manage Footprint Libraries), or paste the generated
tables, which is faster:

```bash
# macOS, KiCad 10:  ~/Library/Preferences/kicad/10.0
# Linux, KiCad 10:  ~/.config/kicad/10.0
cd ~/Library/Preferences/kicad/10.0
cp sym-lib-table sym-lib-table.orig
cp fp-lib-table  fp-lib-table.orig
```

**Quit KiCad first** — it rewrites these files on exit and will discard your
edits. Then copy the `(lib …)` lines from `build/sym-lib-table` and
`build/fp-lib-table` into the corresponding files, before the closing `)`. If
yours are otherwise empty, copy the generated files over wholesale.

### 4. Verify

Restart KiCad and open the Symbol Editor. Six libraries should appear at the
top of the list:

`AA_active` · `AA_passive` · `AA_connectors` · `AA_photoelectronics` ·
`AA_mechanics` · `AA_devices`

Place a `TL071H` in a schematic and check that its Footprint field is already
`AA_active:TL071H`. Open the 3D viewer on a board containing it to confirm the
STEP model resolves.

The `AA_` prefix exists so these sort above KiCad's stock libraries in the
chooser. Change `PREFIX` at the top of both scripts to rename them — it must
match in both.

---

## Updating existing projects after a library change

Boards and schematics keep their **own copy** of every symbol and footprint.
A rebuild alone does not change them.

- **Schematic:** **Tools → Update Symbols from Library**, with the field
  update options enabled (and "remove fields not in library symbol" to drop
  old vendor duplicates).
- **PCB:** **Tools → Update Footprints from Library**, and tick the option to
  update 3D models. F8 alone does not refresh footprints that are already
  placed. You can limit the update to one footprint, e.g.
  `AA_passive:PMBT2369`.

---

## Naming rules the scripts rely on

- The 3D model file is named after the **footprint** file, not the vendor part
  number: `LMV321_SOIC.kicad_mod` pairs with `LMV321_SOIC.step`.
- The name **inside** a `.kicad_mod` (vendor exports put the IPC name there,
  e.g. `SOT95P240X110-3N`) is replaced by the file name in the build, so the
  Footprint Editor and *Update Footprints from Library* see the same name as
  the schematic.
- If a folder holds exactly one footprint, symbols in it link to it
  automatically. With several, the symbol is linked only when a footprint's
  name matches the symbol's; otherwise set the Footprint property yourself and
  the build leaves it alone.
- Name the symbol after the part, not the order code. `fix_components.sh` has a
  `RENAMES` table for the ones already in the repo; add an entry there when a
  vendor download brings in another.

Before drawing something from scratch, check whether KiCad already ships it —
`/Applications/KiCad/KiCad.app/Contents/SharedSupport/` on macOS,
`/usr/share/kicad/` or `/snap/kicad/current/usr/share/kicad/` on Linux.

---

## The scripts

| Script | Purpose |
| --- | --- |
| `update_all.sh` | runs everything below in order (see `./update_all.sh --help`) |
| `fix_components.sh` | repairs the source tree (dry run, `--apply` writes) |
| `load_list_of_components.py` | keeps `list_of_components.csv` in sync with the symbols |
| `distributor_lookup.py` | fills Farnell / Mouser order codes from the MPN |
| `stock_report.py` | stock, lead time, price and alternatives → `build/stock_report.csv` |
| `build_kicad_libs.py` | generates `build/` – the libraries KiCad uses |
| `bom_fields.py` | ordering data for generic parts in a project (see [BOM](#bom-for-a-project)) |

### `fix_components.sh`

Repairs the source tree. Dry run by default, `--apply` to write; refuses to run
on a dirty git tree. Idempotent.

- normalises CRLF to LF (vendor exports are CRLF, KiCad's own files are LF)
- renames vendor order codes to readable symbol names, keeping the MPN in
  `Description` so the chooser still finds it by part number
- repoints stale `(model …)` paths at the sibling model file
- anchors the Raspberry Pi Pico footprints at `${KICAD9_3DMODEL_DIR}`
- sets a default footprint for multi-variant parts
- deletes legacy `.lib` / `.dcm` / `.mod` / `.bak` / `.DS_Store` and the symbol
  files that duplicate libraries shipped with KiCad

### `build_kicad_libs.py`

Generates `build/` — merged symbol libraries, `.pretty` footprint directories,
a shared `AA.3dshapes/`, and ready-to-paste library tables. On every run it
also repairs symbol→footprint links, renames footprints to their file names,
links every footprint to its 3D model and writes the ordering fields into the
symbols.

```bash
python3 build_kicad_libs.py --check                    # report only, writes nothing
python3 build_kicad_libs.py --upgrade                  # normalise formats, then build
python3 build_kicad_libs.py --upgrade --fix-models     # also store model references in the sources
```

Without `--fix-models` the script never writes outside `build/`. With it, the
model references it had to fix are also written into the **source**
`.kicad_mod` files – only for footprints that actually need it.

`load_components.sh` is the earlier copy-everything-into-one-folder approach
and is superseded by these.

---

## 3D models

Every footprint is linked to a model in the **same part folder**, by this rule:

1. If the footprint already points at `${AA_3DMODELS}/<its own model>`, it is
   **left exactly as it is** – offset and rotation you set by hand are never
   overwritten.
2. Otherwise `<footprint name>.step` (or `.stp`, `.wrl`, `.igs`) next to the
   footprint is used.
3. Otherwise the folder's **only** model file is used — this is how the
   `ESD9B5-0ST5G` variants share one STEP.
4. Footprints with **several** KiCad stock models (`${KICAD…}`, the Raspberry
   Pi Pico footprints) are left alone. A footprint with a **single** stock
   model is switched to the own model when the folder has one (e.g. `R_0603`).
5. Otherwise the footprint is reported and left without a model.

The model is referenced as `${AA_3DMODELS}/<file>` and copied into
`build/AA.3dshapes/`. Details:

- **Offset, scale and rotation are kept** when a path is rewritten.
- **Quoted and bare paths are both recognised.** Older SamacSys exports write
  `(model 74LVC595AD,118.stp …)` without quotes.
- **Several vendor model blocks** (typically a `.wrl` + `.stp` pair of the same
  part): the first is pointed at the own model, the others are dropped.
- **No model block at all:** one is inserted with zero offset and rotation.

Messages in the "need attention" list:

| Message | Meaning | Action |
| --- | --- | --- |
| `no 3D model in <folder>` | the folder has no model file | add `<footprint>.step` |
| `... several model files, none named after the footprint` | rules 2 and 3 both fail | rename the right file after the footprint |
| `unresolved 3D model path <path>` | the footprint points at a vendor file and the folder has no model | add the model file |
| `N footprint(s) needed a model reference - fixed in build/ only` | the sources still carry old references | run once with `--fix-models` |

To check a single part after a build:

```bash
grep "(model" build/AA_active.pretty/74LVC595AD.kicad_mod
# (model "${AA_3DMODELS}/74LVC595AD.step"
```

### Fixing a 3D model position

1. In the PCB editor, open the footprint properties (`E`) → **3D Models** tab
   and adjust rotation / offset until the model sits right. Note the values.
2. Write them into the `(model …)` block of the **source** `.kicad_mod`:

   ```
   (model "${AA_3DMODELS}/PMBT2369.step"
       (offset (xyz -2.13 -1.335 -1.16))
       (scale (xyz 1 1 1))
       (rotate (xyz -90 0 -90))
   )
   ```

   **The rotation in the file has the opposite sign of the dialog.** The
   dialog showed 90 / 0 / 90 → the file needs −90 / 0 / −90. The offset has the
   same sign in both.
3. Rebuild, then **Tools → Update Footprints from Library** for that footprint
   with 3D models ticked.

---

## Ordering data (Manufacturer, MPN, Farnell, Mouser)

`list_of_components.csv` holds one row per symbol and is the **only** place
ordering data is edited. On every build, `build_kicad_libs.py` writes its
`Manufacturer`, `MPN`, `Farnell` and `Mouser` columns into the matching symbol
as hidden fields of the same names. Vendor-export duplicates of the same data
(`Manufacturer_Name`, `Manufacturer_Part_Number`, `Mouser Part Number`,
`Mouser Price/Stock`, …) are dropped from the build output so every symbol
carries exactly one consistent set.

```bash
python3 load_list_of_components.py          # add new symbols, seed empty cells
#   -> edit the MPN column (full orderable MPN incl. package/reel suffix)
export MOUSER_API_KEY=...  FARNELL_API_KEY=...
pipenv run python distributor_lookup.py     # fill empty Farnell/Mouser cells
python3 build_kicad_libs.py --upgrade
```

- `load_list_of_components.py` never overwrites a value. It seeds empty cells
  from the fields vendor exports already carry and keeps rows of renamed
  symbols (reported as orphans) so their data can be moved over.
- `distributor_lookup.py` accepts only exact MPN matches. Several matches
  (usually cut tape vs. reel) are reported for a manual check. Pass symbol
  names to query only those, `--overwrite` to re-query filled cells. API keys:
  [Mouser Search API](https://www.mouser.de/api-search/),
  [element14 / Farnell](https://partner.element14.com).
- "not found at Farnell" often means Farnell stocks a different packing or
  grade variant (e.g. `TPS70933DBVR` instead of `TPS70933QDBVRQ1`). Search the
  family name on de.farnell.com and enter the order code by hand.
- A **timeout** from `api.element14.com` is a server problem, not a missing
  part – just run the lookup again later.
- An empty CSV cell leaves that field of the symbol untouched.
- API keys can live in a `.env` file (keep it in `.gitignore`);
  `update_all.sh` reads it.

---

## BOM for a project

Library parts bring their ordering fields along (after **Update Symbols from
Library**). Generic parts – `Device:R`, `Device:C`, stock connectors, test
points – have no library row. For those, `bom_fields.py` keeps the data in a
small per-project CSV:

```bash
python3 bom_fields.py template path/to/board.kicad_sch --csv generic_parts.csv
#   -> fill MPN per (symbol, value, footprint) group;
#      in_bom=no for test points, mounting holes, solder jumpers
pipenv run python bom_fields.py lookup --repo ~/Libs/electronicsComponents --csv generic_parts.csv
python3 bom_fields.py apply path/to/board.kicad_sch --csv generic_parts.csv   # KiCad closed
```

Then export the BOM in KiCad (**Tools → Generate Bill of Materials**, columns
Manufacturer, MPN, Farnell, Mouser, grouped by Value + Footprint + MPN) or with
`kicad-cli sch export bom`.

---

## Known state

- **`R` has no default footprint, by design.** A generic resistor should be
  assigned per placement. Uncomment the last line of section 3 in
  `fix_components.sh` to default it to 0603.
- **`ESD9B5-0ST5G-L` and `-M` share the base variant's STEP.** No
  variant-specific model exists, so the 3D view is approximate — adequate for
  clearance checking, not for a mechanical fit-up against a housing.
- **`LMC555.kicad_sym` was a byte-copy of `LM555.kicad_sym`.** Both 555s share a
  pinout so the graphics are valid, but confirm the part before trusting it.
- **`STM32G473CBT6` keeps its MPN as the symbol name**, deliberately — it reads
  better on a schematic than the folder name `STM32G4-73CBT6-LQFP48`.
- **`LEMO_00_Socket` has no 3D model yet.**
- **`BCP56-6` has no STEP in its folder.** A SOT-223 model (e.g. KiCad's
  `Package_TO_SOT_SMD.3dshapes/SOT-223-3_TabPin2.step`, copied in as
  `BCP56-6.step`) works; the footprint origin is at pad 1, so set the offset
  once in the source footprint.
- **`BAT54` and `BCP56-6` symbols were corrected** (BAT54: 1 = A, 2 = NC,
  3 = K; BCP56: 1 = B, 2 = C, 3 = E, 4 = C tab). Boards made with the old
  versions need **Update Symbols from Library** and a check of the routing.
- **The Pico footprints use KiCad's stock models** via `${KICAD9_3DMODEL_DIR}`
  (set in `fix_components.sh`). If they do not resolve under KiCad 10, change
  `KICAD_VAR` in `fix_components.sh` to `${KICAD10_3DMODEL_DIR}` and re-run it.

---

## Gotchas

**Renaming a symbol breaks existing schematics.** Schematics store
`LibNick:SymbolName`. Run `fix_components.sh --apply` before placing parts from
these libraries, not after.

**`*.mod` also matches `*.kicad_mod`.** The cruft-deletion `find` in
`fix_components.sh` carries an explicit `-not -name '*.kicad_mod'`. Without it,
every footprint in the repo would be deleted. Do not remove that guard.

**Large binaries belong in git-LFS.** Datasheets and STEP files dominate the
pack. Before adding more:

```bash
git lfs migrate import --include="*.pdf,*.step,*.stp,*.wrl,*.igs" --everything
```

A `.gitattributes` containing `*.kicad_* text eol=lf` keeps vendor downloads
from reintroducing CRLF churn.

**Do not vendor libraries that ship with KiCad.** Stock symbols shadow the real
ones and drift on the next release. Custom short-named *footprints* such as
`C_0603` and `R_0805` are fine to keep; use `Device:C` for the symbol and pair
it with `AA_passive:C_0603`.
