#!/usr/bin/env python3
"""
Build proper KiCad libraries from the per-part folder layout.

Source layout (authoring, one folder per part, datasheets alongside):
    <category>/[<subcategory>/]<Part>/<Part>.kicad_sym
                                     <Part>*.kicad_mod
                                     <Part>*.step | .wrl

Output layout (what KiCad actually consumes):
    build/AA_<category>.kicad_sym     one symbol lib per top-level category
    build/AA_<category>.pretty/       footprint lib (dir name MUST end in .pretty)
    build/AA.3dshapes/                one shared 3D model dir
    build/sym-lib-table  fp-lib-table  ready-to-paste library tables

While merging it also repairs the two things that are broken repo-wide:
  * symbol "Footprint" properties -> "AA_<category>:<FootprintName>"
  * footprint (model ...) paths   -> "${AA_3DMODELS}/<file>"
and writes the ordering fields (Manufacturer, MPN, Farnell, Mouser) from
list_of_components.csv into every symbol as hidden properties.

Usage:
    python3 build_kicad_libs.py                 # build
    python3 build_kicad_libs.py --upgrade       # normalise formats via kicad-cli first
    python3 build_kicad_libs.py --check         # report only, write nothing
"""

from __future__ import annotations

import argparse
import csv
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# --------------------------------------------------------------------------
# configuration
# --------------------------------------------------------------------------

PREFIX = "AA"                      # library nickname prefix, sorts to top of the picker
ROOT = Path(__file__).resolve().parent
BUILD = ROOT / "build"
MODEL_VAR = f"${{{PREFIX}_3DMODELS}}"   # ${AA_3DMODELS}
LIB_VAR = f"{PREFIX}_LIB"               # env var pointing at build/

CATEGORIES = ["active", "passive", "cables", "connectors", "photoelectronics",
              "mechanics", "devices"]

# Symbol files that are verbatim copies of libraries shipped with KiCad.
# Keeping them shadows the stock libs and guarantees drift on the next release.
VENDORED_STOCK = {
    "C.kicad_sym",                 # 533 symbols == Device.kicad_sym capacitors
    "LED.kicad_sym",               # 63 symbols  == Device.kicad_sym LEDs
    "RaspberryPi_Pico.kicad_sym",  # 12 symbols  == MCU_Module.kicad_sym
}

MODEL_EXT = (".step", ".stp", ".wrl", ".igs")

# Ordering data. list_of_components.csv is the single source of truth; its
# columns of these names become hidden symbol properties of the same name.
PARTS_CSV = ROOT / "list_of_components.csv"
ORDER_FIELDS = ["Manufacturer", "MPN", "Farnell", "Mouser"]
# Names vendor exports (SamacSys, SnapEDA, Ultra Librarian) use for the same
# data. load_list_of_components.py seeds the CSV from them; the build then
# drops them, so each symbol carries exactly one consistent set of fields.
FIELD_ALIASES = {
    "Manufacturer": ["Manufacturer", "Manufacturer_Name", "MANUFACTURER", "MF", "MFR_NAME"],
    "MPN":          ["MPN", "Manufacturer_Part_Number", "MANUFACTURER_PART_NUMBER", "MP", "MFR_PN"],
    "Farnell":      ["Farnell", "Farnell Part Number"],
    "Mouser":       ["Mouser", "Mouser Part Number"],
}
DROP_FIELDS = ({a for names in FIELD_ALIASES.values() for a in names} - set(ORDER_FIELDS)) | {
    "Mouser Price/Stock", "Mouser Testing Part Number", "Mouser Testing Price/Stock",
    "Arrow Part Number", "Arrow Price/Stock", "Farnell Price/Stock"}
SYM_HEADER = '(kicad_symbol_lib (version 20241209) (generator "build_kicad_libs")'


# --------------------------------------------------------------------------
# minimal s-expression handling
# --------------------------------------------------------------------------

def top_level_blocks(text: str) -> list[str]:
    """Return the direct children of the outermost s-expression."""
    return [text[a:b] for a, b in child_spans(text)]


def child_spans(text: str) -> list[tuple[int, int]]:
    """(start, end) of the direct children of the outermost s-expression."""
    try:
        start_root = text.index("(")
    except ValueError:
        return []
    depth, in_str, esc, start = 0, False, False, None
    out: list[tuple[int, int]] = []
    for j in range(start_root, len(text)):
        c = text[j]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
            continue
        if c == '"':
            in_str = True
        elif c == "(":
            depth += 1
            if depth == 2:
                start = j
        elif c == ")":
            if depth == 2 and start is not None:
                out.append((start, j + 1))
                start = None
            depth -= 1
            if depth == 0:
                break
    return out


SYM_NAME_RE = re.compile(r'\(\s*symbol\s+"((?:[^"\\]|\\.)*)"')
FP_PROP_RE = re.compile(r'(\(\s*property\s+"Footprint"\s+)"(?:[^"\\]|\\.)*"')
# path may be quoted ("...") or bare (old SamacSys exports: (model 74LVC595AD,118.stp ...))
MODEL_RE = re.compile(r'(\(\s*model\s+)("(?:[^"\\]|\\.)*"|[^\s()]+)')
FP_VAL_RE = re.compile(r'\(\s*property\s+"Footprint"\s+"((?:[^"\\]|\\.)*)"')


def current_footprint(block: str) -> str:
    """The Footprint property already stored in the symbol, if any."""
    m = FP_VAL_RE.search(block)
    return m.group(1) if m else ""


PROP_RE = re.compile(r'\(\s*property\s+"((?:[^"\\]|\\.)*)"\s+"((?:[^"\\]|\\.)*)"')


def symbol_name(block: str) -> str | None:
    m = SYM_NAME_RE.match(block.strip())
    return m.group(1) if m else None


def set_footprint(block: str, value: str) -> tuple[str, bool]:
    """Set the Footprint property; returns (block, changed)."""
    if FP_PROP_RE.search(block):
        new = FP_PROP_RE.sub(lambda m: f'{m.group(1)}"{value}"', block, count=1)
        return new, new != block
    # no Footprint property at all -> insert one after the Value property
    ins = block.find('(property "Value"')
    if ins == -1:
        return block, False
    close = _match_paren(block, block.index("(", ins))
    prop = (f'\n    (property "Footprint" "{value}" (at 0 0 0)\n'
            f'      (effects (font (size 1.27 1.27)) (hide yes))\n    )')
    return block[:close + 1] + prop + block[close + 1:], True


def _q(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def load_parts_csv() -> dict[str, dict[str, str]]:
    """symbol name -> CSV row; empty if the CSV does not exist yet."""
    if not PARTS_CSV.exists():
        return {}
    with PARTS_CSV.open(newline="", encoding="utf-8") as f:
        return {r["symbol"].strip(): r for r in csv.DictReader(f)
                if (r.get("symbol") or "").strip()}


def apply_order_fields(block: str, row: dict[str, str]) -> tuple[str, bool]:
    """Write ORDER_FIELDS from a CSV row into a symbol block, drop vendor
    duplicates. Existing fields keep their position/style, only the value
    changes; missing ones are appended hidden after the last property.
    An empty CSV cell leaves the symbol untouched for that field."""
    props: dict[str, re.Match] = {}
    last = None
    for a, b in child_spans(block):
        m = PROP_RE.match(block, a)
        if m:
            props[m.group(1)] = (a, b, m)
            last = b
    if last is None:
        return block, False
    edits: list[tuple[int, int, str]] = []
    for name in DROP_FIELDS & props.keys():
        a, b, _ = props[name]
        ws = len(block[:a]) - len(block[:a].rstrip())
        edits.append((a - ws, b, ""))
    inserts = []
    for name in ORDER_FIELDS:
        val = _q((row.get(name) or "").strip())
        if not val:
            continue
        if name in props:
            m = props[name][2]
            if m.group(2) != val:
                edits.append((m.start(2), m.end(2), val))
        else:
            inserts.append(f'\n    (property "{name}" "{val}" (at 0 0 0)\n'
                           f'      (effects (font (size 1.27 1.27)) (hide yes))\n    )')
    if inserts:
        edits.append((last, last, "".join(inserts)))
    for a, b, new in sorted(edits, key=lambda e: e[0], reverse=True):
        block = block[:a] + new + block[b:]
    return block, bool(edits)


def _match_paren(text: str, i: int) -> int:
    depth, in_str, esc = 0, False, False
    for j in range(i, len(text)):
        c = text[j]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
            continue
        if c == '"':
            in_str = True
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return j
    return len(text) - 1


# --------------------------------------------------------------------------
# discovery
# --------------------------------------------------------------------------

class Part:
    def __init__(self, folder: Path, category: str):
        self.folder = folder
        self.category = category
        self.syms = sorted(folder.glob("*.kicad_sym"))
        self.fps = sorted(folder.glob("*.kicad_mod"))
        self.models = sorted(p for p in folder.iterdir()
                             if p.suffix.lower() in MODEL_EXT)

    @property
    def rel(self) -> str:
        return str(self.folder.relative_to(ROOT))


def discover() -> list[Part]:
    parts: list[Part] = []
    for cat in CATEGORIES:
        cdir = ROOT / cat
        if not cdir.is_dir():
            continue
        for folder in sorted(p for p in cdir.rglob("*") if p.is_dir()):
            if "tests" in folder.parts or folder.name.startswith("."):
                continue
            part = Part(folder, cat)
            if part.syms or part.fps or part.models:
                parts.append(part)
    return parts


def pick_footprint(sym: str, fps: list[Path]) -> Path | None:
    """Choose the footprint a given symbol should link to."""
    if not fps:
        return None
    if len(fps) == 1:
        return fps[0]
    stems = {p.stem: p for p in fps}
    if sym in stems:
        return stems[sym]
    cands = [p for p in fps if p.stem.startswith(sym)]
    if len(cands) == 1:
        return cands[0]
    return None  # genuinely ambiguous -> report, do not guess


# --------------------------------------------------------------------------
# kicad-cli format normalisation (optional)
# --------------------------------------------------------------------------

def upgrade(path: Path, kind: str) -> Path:
    """Run `kicad-cli {sym,fp} upgrade` on a temp copy; return the copy."""
    tmp = Path(tempfile.mkdtemp()) / path.name
    if kind == "sym":
        shutil.copy2(path, tmp)
    else:
        shutil.copytree(path, tmp)
    try:
        subprocess.run(["kicad-cli", kind, "upgrade", str(tmp)],
                       check=True, capture_output=True)
    except (subprocess.CalledProcessError, FileNotFoundError):
        return path
    return tmp


# --------------------------------------------------------------------------
# build
# --------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# 3D models: every footprint uses the model file that sits next to it
# ---------------------------------------------------------------------------
# Rule, applied on every build so nobody edits (model ...) paths by hand:
#   1. <footprint stem>.step|.stp|.wrl|.igs in the same part folder, else
#   2. the folder's only model file (variants such as ESD9B5-0ST5G-L/-M), else
#   3. leave an existing ${KICAD...} stock reference alone, else warn.
# An existing model block keeps its offset/scale/rotate - only the path is
# rewritten - so a vendor model that needed a rotation stays aligned.

def _model_spans(text: str) -> list[tuple[int, int]]:
    """(start, end) of every top-level '(model ...)' block, quote-aware."""
    spans, i = [], 0
    while True:
        i = text.find("(model", i)
        if i < 0:
            return spans
        depth, j, in_str = 0, i, False
        while j < len(text):
            c = text[j]
            if in_str:
                if c == "\\":
                    j += 1
                elif c == '"':
                    in_str = False
            elif c == '"':
                in_str = True
            elif c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        spans.append((i, j + 1))
        i = j + 1


# The name inside a .kicad_mod must match its file name: KiCad looks footprints
# up by file name, but the Footprint Editor, "Update Footprints from Library"
# and the footprint checker go by the internal one. Vendor exports carry their
# IPC name there (BAT54.kicad_mod -> "SOT95P240X110-3N"), so the build renames it.
FPNAME_RE = re.compile(r'^(\s*\((?:footprint|module)\s+)(?:"(?:[^"\\]|\\.)*"|[^\s()]+)')

def link_model(fp: Path, part, text: str, warn: list[str]) -> str:
    own = next((m for m in part.models if m.stem == fp.stem), None)
    if own is None and len(part.models) == 1:
        own = part.models[0]
    blocks = []                                   # (start, end, path, is_stock)
    for a, b in _model_spans(text):
        m = MODEL_RE.search(text[a:b])
        path = m.group(2).strip('"') if m else ""
        blocks.append((a, b, path, path.startswith("${KICAD")))
    local = [x for x in blocks if not x[3]]       # vendor / own references
    stock = [x for x in blocks if x[3]]           # ${KICAD...}: always kept
    if own is not None and any(p == f"{MODEL_VAR}/{own.name}" for _, _, p, _ in blocks):
        return text                               # already linked: keep it exactly as edited

    if own is None:
        if local:
            warn.append(f"{fp.stem}: unresolved 3D model path {local[0][2]}")
        elif not stock:
            warn.append(f"{fp.stem}: no 3D model in {part.folder.name}"
                        + (" - several model files, none named after the footprint" if part.models else ""))
        return text

    target = f'"{MODEL_VAR}/{own.name}"'
    if not local:
        if len(stock) > 1:
            return text                           # several stock models (Pico + headers): leave alone
        if stock:                                 # one stock model, but the folder has our own: use it
            a, b, _, _ = stock[0]
            block = MODEL_RE.sub(lambda m: f"{m.group(1)}{target}", text[a:b], count=1)
            return text[:a] + block + text[b:]
        add = (f'\n  (model {target}\n'
               f'    (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0))\n  )')
        close = text.rstrip().rfind(")")
        return text[:close] + add + "\n" + text[close:]

    # first vendor block -> own model (offset/scale/rotate kept); further
    # vendor blocks are duplicates of the same part (e.g. .wrl + .stp): drop
    first = local[0]
    out, pos = [], 0
    for a, b, path, is_stock in blocks:
        out.append(text[pos:a])
        if (a, b) == (first[0], first[1]):
            out.append(MODEL_RE.sub(lambda m: f"{m.group(1)}{target}", text[a:b], count=1))
        elif is_stock:
            out.append(text[a:b])
        else:
            out[-1] = out[-1].rstrip(" \t")
        pos = b
    out.append(text[pos:])
    return "".join(out)

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--upgrade", action="store_true",
                    help="normalise file formats with kicad-cli before merging")
    ap.add_argument("--fix-models", action="store_true",
                    help="also write missing/stale (model ...) references into the SOURCE "
                         ".kicad_mod files; footprints already pointing at their own model "
                         "are never touched")
    ap.add_argument("--check", action="store_true",
                    help="report problems, write nothing")
    args = ap.parse_args()

    if args.upgrade and shutil.which("kicad-cli") is None:
        print("!! kicad-cli not on PATH, skipping format normalisation\n")
        args.upgrade = False

    parts = discover()
    warn: list[str] = []
    stats = {"sym": 0, "fp": 0, "model": 0, "linked": 0, "kept": 0, "fields": 0}
    order_rows = load_parts_csv()
    all_syms: set[str] = set()
    no_mpn: list[str] = []

    if not args.check:
        if BUILD.exists():
            shutil.rmtree(BUILD)
        (BUILD / f"{PREFIX}.3dshapes").mkdir(parents=True)

    # ---- 3D models: flat shared dir, first-wins on name collision -------
    model_names: dict[str, Path] = {}
    for part in parts:
        for m in part.models:
            if m.name in model_names and model_names[m.name] != m:
                warn.append(f"duplicate 3D model name {m.name} "
                            f"({model_names[m.name].parent.name} vs {part.folder.name})")
                continue
            model_names[m.name] = m
            if not args.check:
                shutil.copy2(m, BUILD / f"{PREFIX}.3dshapes" / m.name)
            stats["model"] += 1

    # ---- footprints: one .pretty per category ---------------------------
    fp_index: dict[str, str] = {}      # footprint stem -> library nickname
    for cat in CATEGORIES:
        nick = f"{PREFIX}_{cat}"
        pretty = BUILD / f"{nick}.pretty"
        cat_parts = [p for p in parts if p.category == cat and p.fps]
        if not cat_parts:
            continue
        if not args.check:
            pretty.mkdir(exist_ok=True)
        seen: dict[str, Path] = {}
        for part in cat_parts:
            for fp in part.fps:
                if fp.stem in seen:
                    warn.append(f"duplicate footprint name {fp.stem} in {nick} "
                                f"({seen[fp.stem].parent.name} vs {part.folder.name})")
                    continue
                seen[fp.stem] = fp
                fp_index[fp.stem] = nick
                text = fp.read_text(encoding="utf-8", errors="replace")

                linked = link_model(fp, part, text, warn)
                if linked != text:
                    stats["models_fixed"] = stats.get("models_fixed", 0) + 1
                    if args.fix_models and not args.check:
                        fp.write_text(linked, encoding="utf-8")
                text = linked
                text = FPNAME_RE.sub(lambda m: f'{m.group(1)}"{fp.stem}"', text, count=1)
                if FPNAME_RE.search(text) is None:
                    warn.append(f"{fp.stem}: could not read the footprint name")

                if not args.check:
                    (pretty / fp.name).write_text(text, encoding="utf-8")
                stats["fp"] += 1
        if args.upgrade and not args.check:
            up = upgrade(pretty, "fp")
            if up != pretty:
                shutil.rmtree(pretty)
                shutil.copytree(up, pretty)

    # ---- symbols: one merged .kicad_sym per category --------------------
    for cat in CATEGORIES:
        nick = f"{PREFIX}_{cat}"
        blocks: list[str] = []
        names: dict[str, str] = {}
        for part in (p for p in parts if p.category == cat and p.syms):
            for symfile in part.syms:
                if symfile.name in VENDORED_STOCK:
                    warn.append(f"skipped {part.rel}/{symfile.name} "
                                f"(verbatim copy of a stock KiCad library)")
                    continue
                src = upgrade(symfile, "sym") if args.upgrade else symfile
                text = src.read_text(encoding="utf-8", errors="replace")
                for blk in top_level_blocks(text):
                    if not blk.lstrip().startswith("(symbol"):
                        continue
                    name = symbol_name(blk)
                    if name is None:
                        continue
                    if name in names:
                        warn.append(f"duplicate symbol {name} in {nick} "
                                    f"({names[name]} vs {part.rel})")
                        continue
                    names[name] = part.rel
                    all_syms.add(name)

                    fp = pick_footprint(name, part.fps)
                    cur = current_footprint(blk)
                    cur_stem = cur.split(":", 1)[1] if ":" in cur else ""
                    if fp is not None:
                        blk, changed = set_footprint(
                            blk, f"{fp_index.get(fp.stem, nick)}:{fp.stem}")
                        if changed:
                            stats["linked"] += 1
                    elif cur_stem and cur_stem in fp_index:
                        # a default was chosen by hand for a multi-variant part
                        stats["kept"] += 1
                    elif part.fps:
                        warn.append(f"{name}: no default footprint, candidates "
                                    f"{[p.stem for p in part.fps]} - set one in "
                                    f"the source symbol to silence this")
                    else:
                        warn.append(f"{name}: no footprint in {part.rel}")

                    row = order_rows.get(name, {})
                    if row:
                        blk, changed = apply_order_fields(blk, row)
                        stats["fields"] += changed
                    if not (row.get("MPN") or "").strip():
                        no_mpn.append(name)
                    blocks.append(blk)
                    stats["sym"] += 1
        if blocks and not args.check:
            body = "\n".join("  " + b.replace("\n", "\n  ") for b in blocks)
            (BUILD / f"{nick}.kicad_sym").write_text(
                f"{SYM_HEADER}\n{body}\n)\n", encoding="utf-8")

    if no_mpn:
        warn.append(f"{len(no_mpn)} symbol(s) without MPN in {PARTS_CSV.name} "
                    f"(run load_list_of_components.py, then fill): {', '.join(sorted(no_mpn))}")
    for orphan in sorted(set(order_rows) - all_syms):
        warn.append(f"{PARTS_CSV.name}: row '{orphan}' matches no symbol (renamed?)")

    # ---- library tables --------------------------------------------------
    if not args.check:
        syms, fps = [], []
        for cat in CATEGORIES:
            nick = f"{PREFIX}_{cat}"
            if (BUILD / f"{nick}.kicad_sym").exists():
                syms.append(f'  (lib (name "{nick}")(type "KiCad")'
                            f'(uri "${{{LIB_VAR}}}/{nick}.kicad_sym")'
                            f'(options "")(descr "{cat} symbols"))')
            if (BUILD / f"{nick}.pretty").exists():
                fps.append(f'  (lib (name "{nick}")(type "KiCad")'
                           f'(uri "${{{LIB_VAR}}}/{nick}.pretty")'
                           f'(options "")(descr "{cat} footprints"))')
        (BUILD / "sym-lib-table").write_text(
            "(sym_lib_table\n  (version 7)\n" + "\n".join(syms) + "\n)\n")
        (BUILD / "fp-lib-table").write_text(
            "(fp_lib_table\n  (version 7)\n" + "\n".join(fps) + "\n)\n")

    # ---- report ----------------------------------------------------------
    print(f"{stats['sym']} symbols, {stats['fp']} footprints, "
          f"{stats['model']} 3D models -> {BUILD}")
    print(f"{stats['linked']} symbol->footprint links repaired, "
          f"{stats['kept']} hand-set defaults kept, "
          f"{stats['fields']} symbol(s) got ordering fields")
    n = stats.get("models_fixed", 0)
    if n:
        print(f"{n} footprint(s) needed a model reference - "
              + ("written to the source files" if args.fix_models and not args.check
                 else "fixed in build/ only; run with --fix-models to store them in the sources"))
    print()
    if warn:
        print(f"{len(warn)} item(s) need attention:")
        for w in warn:
            print(f"  - {w}")
    return 0


if __name__ == "__main__":
    sys.exit(main())