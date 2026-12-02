# Hardware Components

Symbols, footprints, 3D models, datasheets and ordering data for every
electronics component used in the group, kept in one place and turned into
KiCad libraries by a build script.

---

## How-to

All work goes through one command, `./parts`, run in the repo folder.
`./parts --help` lists everything.

**Once per computer**

```bash
git clone <repo-url> ~/Libs/electronicsComponents && cd ~/Libs/electronicsComponents
chmod +x parts && ./parts setup             # Python packages
./parts update --no-lookup                  # first build
```

Put your API keys into a file `.env` in the repo folder (it is gitignored):

```
MOUSER_API_KEY=your-mouser-key
FARNELL_API_KEY=your-farnell-key
```

`./parts check` tests every connection. Then register the libraries in KiCad once: see [First-time setup](#first-time-setup),
steps 2–3.

**Find a part**

```bash
./parts search 3.3V LDO SOT-23 --in-stock   # Mouser, Farnell and LCSC in one table
./parts list opamp                          # what the library already has
./parts info TL071H                         # one part in detail, with live stock
```

**Add a part**

```bash
./parts add OPA197IDGKR --to active/analog --name OPA197
```

Folder, symbol, footprint, 3D model (from LCSC when it has the part),
datasheet, order codes and the build in one step. If LCSC lacks the part, the
command prints download links: unzip the KiCad files into the new folder and
run the same command again. **Then compare pin numbers and pin 1 with the
datasheet.**

**Add a resistor or capacitor**

```bash
./parts default C 100n 0603                 # pick from the list, basic parts first
./parts default --starter                   # common R and C values in one go
```

They appear in KiCad in the `AA_defaults` library (`A`, type `100n`, place).

**Before ordering**

```bash
./parts stock --qty 50                      # who can ship 50 of each part today
./parts alt 74LVC595AD --qty 50             # in-stock alternatives, pick one by number
./parts swap 74LVC595AD 74LVC595APW,118     # or name the replacement yourself
```

A swap changes the MPN and order codes only (the old MPN is kept in
`previous_MPN`); symbol and footprint stay, so check package and pinout.

**Keep it current and share it**

```bash
./parts update                              # order codes, stock, rebuild
git add -A && git commit -m "add OPA197" && git push
```

In KiCad: **Preferences → Manage Symbol Libraries → OK** (or restart) to load
the rebuilt libraries. Schematics that already use a changed part pick it up
with **Tools → Update Symbols from Library**.

---

## Repository layout

```
parts                 the one command you use  (./parts --help)
readme.md
active/  passive/  connectors/  photoelectronics/  mechanics/  devices/  cables/
                      one folder per part: symbol, footprint, 3D model, datasheet
src/                  tooling and the parts tables
    list_of_components.csv   ordering data of every library part
    default_parts.csv        default parts (R_10k_0603, ...)
    parts.py, build_kicad_libs.py, ...   the scripts behind ./parts
    Pipfile, Pipfile.lock
build/                generated KiCad libraries (gitignored, never edit)
.env                  your API keys (gitignored, never commit)
```

`./parts edit` opens `src/list_of_components.csv` in your spreadsheet app,
`./parts edit defaults` opens `src/default_parts.csv`.

---

## The `parts` command in detail

`./parts --help` shows this list.

| You want to … | Run |
| --- | --- |
| find a part online (Mouser, Farnell, JLCPCB/LCSC in one table) | `./parts search opa197` |
| see what the library already has | `./parts list` or `./parts list opamp` |
| everything about one part, with live stock | `./parts info TL071H` |
| add a new part | `./parts add OPA197IDGKR --to active/analog --name OPA197` |
| add a ready-to-place resistor/capacitor | `./parts default R 10k 0603` |
| stock check for a production run | `./parts stock --qty 50` |
| replace a part that cannot be bought | `./parts alt <symbol>` · `./parts swap <symbol> <MPN>` |
| test the distributor connections | `./parts check` |
| refresh everything and rebuild the libraries | `./parts update` |
| edit the parts tables by hand | `./parts edit` · `./parts edit defaults` |

### Find a part

```bash
./parts search 3.3V LDO SOT-23 --in-stock
./parts search 100nF 0603 --only lcsc --basic     # JLCPCB basic/preferred parts
./parts search opa197 -n 3 --only mouser,farnell
```

One table per source with MPN, manufacturer, stock, price and order code.
Parts already in the library are marked `in library: <symbol>`. LCSC rows show
the JLCPCB tier: `basic` or `preferred` (no assembly setup fee).

Limitation: the LCSC text search only returns parts with known stock, and many
basic parts have none listed (shown as `?` elsewhere). For resistors and
capacitors use `./parts default`, which searches JLCPCB's R/C tables directly.

### Add a part

```bash
./parts add OPA197IDGKR --to active/analog --name OPA197
```

This does, in one go:

1. creates `active/analog/OPA197/`,
2. looks the MPN up at Mouser, Farnell and LCSC (manufacturer, description,
   order codes),
3. **if LCSC has the part**, downloads symbol, footprint and 3D model from
   LCSC/EasyEDA (via `easyeda2kicad`),
4. renames everything to the folder name (`OPA197.kicad_sym` with symbol
   `OPA197`, `OPA197.kicad_mod`, `OPA197.step`),
5. downloads the datasheet when the distributor allows it,
6. adds the row to `src/list_of_components.csv`,
7. builds the libraries.

If LCSC does not have the part, the command stops after step 2 and prints
links (SamacSys, SnapEDA, Ultra Librarian, the Mouser page). Download the
**KiCad** files, unzip them into the folder it created – file names do not
matter – and run the same command again.

Without `--to` it asks for the folder. `--no-ecad` skips the LCSC download if
you prefer the manufacturer's files.

**Check the part before you use it** – vendor and EasyEDA files are not always
right. Two parts in this library already had swapped pins (`BAT54`,
`BCP56-6`):

- every pin **number** in the symbol matches the datasheet,
- pin 1 of the footprint is where the datasheet says it is,
- diodes and transistors: anode/cathode and B/C/E are on the right numbers.

Then reload in KiCad (**Preferences → Manage Symbol Libraries → OK**, or
restart) and commit: `git add -A && git commit -m "add OPA197"`.

### Default parts (resistors, capacitors, …)

Default parts are complete, orderable variants of KiCad's stock symbols:
`R_10k_0603` is a `Device:R` with Value `10k`, footprint `AA_passive:R_0603`
and MPN, Mouser, Farnell and LCSC already filled in. They live in the
**`AA_defaults`** library – press `A` in the schematic, type `10k` and place it.

```bash
./parts default --starter          # once: common R (0603) and C (0603/0805) values
./parts default R 4k7 0603         # one more value
./parts default C 100n 0603        # shows LCSC candidates to pick from
./parts default C 10u 0805 --mpn GRM21BR61E106KA73L   # a specific part
```

Without `--mpn`, the command lists LCSC parts with exactly that value and
package – **JLCPCB basic parts first, then preferred, then by stock** – and you
pick one. Values are written the usual way: `4k7`, `10R`, `0R`, `1M`, `100p`,
`100n`, `10u`. Running it again for the same value replaces the earlier pick.

The starter set picks automatically: review it with `./parts edit defaults`,
especially voltage rating and dielectric of the capacitors.

Supported types: `R`, `C`, `L`, `LED`, `D`; anything else with
`--base Lib:Symbol --footprint Lib:Footprint`.

### Keep everything current

```bash
./parts update                # sync, order codes, stock, build
./parts update --qty 50       # stock checked for 50 pieces per part
./parts update --no-lookup    # offline: sync + build only
```

### API keys (once per computer)

Put them in a file `.env` in the repo folder – it is in `.gitignore`, never
commit it:

```
MOUSER_API_KEY=xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx
FARNELL_API_KEY=xxxxxxxxxxxxxxxxxxxxxxxx
```

Keys: [Mouser Search API](https://www.mouser.de/api-search/),
[element14 / Farnell](https://partner.element14.com).

LCSC works without a key through LCSC's public website endpoints (unofficial,
so they can change). With an approved [LCSC API](https://www.lcsc.com/agent/apply)
account, add its key and secret and the official API is used instead:

```
LCSC_API_KEY=your-lcsc-app-key
LCSC_API_SECRET=your-lcsc-secret
# LCSC_API_BASE=https://api.lcsc.com     only if LCSC gives you another host
```

JLCPCB basic/preferred tiers and the R/C tables for `./parts default` come
from the free [jlcsearch](https://jlcsearch.tscircuit.com) service.
`./parts check` shows which of these connections work.

`./parts` installs the Python packages by itself on the first run and after
the Pipfile changes; `./parts setup` does the same explicitly. If the shell
says `permission denied`, run `chmod +x parts` (downloads lose that flag).

---

## Where to edit what

| You want to change … | Edit … | Never edit … |
| --- | --- | --- |
| a symbol or footprint | the file in its **source folder** | anything in `build/` |
| a 3D model position | the `(model …)` block in the **source** `.kicad_mod` | the Footprint Editor copy |
| ordering data of a library part | `src/list_of_components.csv` (or `./parts add`) | the symbol fields |
| a default part (R, C, …) | `src/default_parts.csv` (or `./parts default`) | `build/AA_defaults.kicad_sym` |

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

./parts setup                   # Python packages incl. easyeda2kicad (once)
./parts update --no-lookup      # first build, no API calls needed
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

Restart KiCad and open the Symbol Editor. Seven libraries should appear at the
top of the list:

`AA_active` · `AA_passive` · `AA_connectors` · `AA_photoelectronics` ·
`AA_mechanics` · `AA_devices` · `AA_defaults`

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
- Name the symbol after the part, not the order code. `src/fix_components.sh` has a
  `RENAMES` table for the ones already in the repo; add an entry there when a
  vendor download brings in another.

Before drawing something from scratch, check whether KiCad already ships it —
`/Applications/KiCad/KiCad.app/Contents/SharedSupport/` on macOS,
`/usr/share/kicad/` or `/snap/kicad/current/usr/share/kicad/` on Linux.

---

## The scripts

You normally only use `./parts`; everything below lives in `src/` and is what it calls.

| Script | Purpose |
| --- | --- |
| `parts` / `parts.py` | the everyday command (search, list, info, add, default, stock, update) |
| `src/update_all.sh` | `./parts update`: runs everything below in order |
| `src/fix_components.sh` | repairs the source tree (dry run, `--apply` writes) |
| `src/load_list_of_components.py` | keeps `src/list_of_components.csv` in sync with the symbols |
| `src/distributor_lookup.py` | Mouser / Farnell / LCSC access; fills order codes from the MPN |
| `src/stock_report.py` | stock, lead time, price and alternatives → `build/stock_report.csv` |
| `src/build_kicad_libs.py` | generates `build/` – the libraries KiCad uses |
| `src/bom_fields.py` | ordering data for generic parts in a project (see [BOM](#bom-for-a-project)) |

### `src/fix_components.sh`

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

### `src/build_kicad_libs.py`

Generates `build/` — merged symbol libraries, `.pretty` footprint directories,
a shared `AA.3dshapes/`, and ready-to-paste library tables. On every run it
also repairs symbol→footprint links, renames footprints to their file names,
links every footprint to its 3D model and writes the ordering fields into the
symbols.

```bash
python3 src/build_kicad_libs.py --check                    # report only, writes nothing
python3 src/build_kicad_libs.py --upgrade                  # normalise formats, then build
python3 src/build_kicad_libs.py --upgrade --fix-models     # also store model references in the sources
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

## Ordering data (Manufacturer, MPN, Farnell, Mouser, LCSC)

Two tables hold every orderable part – edit them in Excel, Numbers or a text
editor, or let `./parts add` / `./parts default` fill them:

| File | One row per | Columns you maintain |
| --- | --- | --- |
| `src/list_of_components.csv` | symbol in the source folders | `MPN` (the rest is looked up) |
| `src/default_parts.csv` | default part (`R_10k_0603`, …) | `symbol`, `base`, `Value`, `Footprint`, `MPN` |

On every build the columns `Manufacturer`, `MPN`, `Farnell`, `Mouser` and
`LCSC` become hidden fields of the same names in the symbols. `LCSC` is the
field name the JLCPCB fabrication plugin and JLCPCB's BOM upload expect.
Vendor duplicates of the same data (`Manufacturer_Part_Number`,
`Mouser Part Number`, `LCSC Part`, …) are dropped from the build output.

The stock columns (`stock_checked`, `ships_now`, `Mouser_stock`,
`Farnell_EU_now`, `LCSC_stock`, …) are written by `./parts stock` and never
reach KiCad. `stock_checked` tells you how old they are.

- Lookups accept exact MPN matches only. Farnell: cut tape is preferred over
  re-reel (`…RL`). LCSC: JLCPCB basic parts first, then highest stock.
- "Ships now" = Mouser stock on hand, Farnell stock in Liège (EU warehouse)
  with lead time 0, or LCSC stock (ships from China). Express shipping is a
  checkout option and only helps if the part ships now.
- "not found at Farnell" often means Farnell stocks another packing or grade
  (e.g. `TPS70933DBVR` instead of `TPS70933QDBVRQ1`): `./parts search` the
  family name and enter the order code by hand.
- An `api.element14.com` timeout is a server problem – run it again later.
- An empty cell leaves that field of the symbol untouched.

---

## BOM for a project

Library parts bring their ordering fields along (after **Update Symbols from
Library**). Generic parts – `Device:R`, `Device:C`, stock connectors, test
points – have no library row. For those, `src/bom_fields.py` keeps the data in a
small per-project CSV:

```bash
python3 ~/Libs/electronicsComponents/src/bom_fields.py template path/to/board.kicad_sch --csv generic_parts.csv
#   -> fill MPN per (symbol, value, footprint) group;
#      in_bom=no for test points, mounting holes, solder jumpers
PIPENV_PIPFILE=~/Libs/electronicsComponents/src/Pipfile pipenv run python ~/Libs/electronicsComponents/src/bom_fields.py lookup --csv generic_parts.csv
python3 ~/Libs/electronicsComponents/src/bom_fields.py apply path/to/board.kicad_sch --csv generic_parts.csv   # KiCad closed
```

Then export the BOM in KiCad (**Tools → Generate Bill of Materials**, columns
Manufacturer, MPN, Farnell, Mouser, LCSC, grouped by Value + Footprint + MPN) or with
`kicad-cli sch export bom`.

---

## Known state

- **`R` has no default footprint, by design.** A generic resistor should be
  assigned per placement. Uncomment the last line of section 3 in
  `src/fix_components.sh` to default it to 0603.
- **`ESD9B5-0ST5G-L` and `-M` share the base variant's STEP.** No
  variant-specific model exists, so the 3D view is approximate — adequate for
  clearance checking, not for a mechanical fit-up against a housing.
- **`LMC555.kicad_sym` was a byte-copy of `LM555.kicad_sym`.** Both 555s share a
  pinout so the graphics are valid, but confirm the part before trusting it.
- **`STM32G473CBT6` keeps its MPN as the symbol name**, deliberately — it reads
  better on a schematic than the folder name `STM32G4-73CBT6-LQFP48`.
- **`LEMO_00_Socket` (EPK.00.250.NTN) uses KiCad's `LEMO-EPL.00.250.NTN.step`.**
  Same pin pattern and elbow body, but the EPK sits raised (clearance under
  the body), so the model's height is approximate. Rotated 90° about z in the
  source footprint so the barrel follows the courtyard (+y).
- **`BCP56-6` has no STEP in its folder.** A SOT-223 model (e.g. KiCad's
  `Package_TO_SOT_SMD.3dshapes/SOT-223-3_TabPin2.step`, copied in as
  `BCP56-6.step`) works; the footprint origin is at pad 1, so set the offset
  once in the source footprint.
- **`BAT54` and `BCP56-6` symbols were corrected** (BAT54: 1 = A, 2 = NC,
  3 = K; BCP56: 1 = B, 2 = C, 3 = E, 4 = C tab). Boards made with the old
  versions need **Update Symbols from Library** and a check of the routing.
- **The Pico footprints use KiCad's stock models** via `${KICAD9_3DMODEL_DIR}`
  (set in `src/fix_components.sh`). If they do not resolve under KiCad 10, change
  `KICAD_VAR` in `src/fix_components.sh` to `${KICAD10_3DMODEL_DIR}` and re-run it.

---

## Gotchas

**Renaming a symbol breaks existing schematics.** Schematics store
`LibNick:SymbolName`. Run `./parts update --fix` before placing parts from
these libraries, not after.

**`*.mod` also matches `*.kicad_mod`.** The cruft-deletion `find` in
`src/fix_components.sh` carries an explicit `-not -name '*.kicad_mod'`. Without it,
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
