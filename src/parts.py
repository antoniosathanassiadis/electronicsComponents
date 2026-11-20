#!/usr/bin/env python3
"""
parts - one command for the component library.  Run it as ./parts <command>.

FIND
  ./parts search <text>              Mouser, Farnell and JLCPCB/LCSC in one table
          [--basic] [--in-stock] [-n 8] [--only mouser,farnell,lcsc]
  ./parts list [<filter>]            what the library already has, with order codes
  ./parts info <symbol|MPN>          everything about one part + live stock

ADD
  ./parts add <MPN> --to active/analog [--name LMV321]
                                     folder, datasheet, symbol/footprint/3D (from
                                     LCSC when available), order codes, build
  ./parts default R 10k 0603         a ready-to-place default part (value,
  ./parts default C 100n 0603           footprint, MPN, all order codes),
  ./parts default --starter             or a whole starter set of R and C

MAINTAIN
  ./parts stock [--qty 50]           stock / lead time / price for all parts
  ./parts alt <symbol> [--qty 50]    in-stock alternatives, pick one to use instead
  ./parts swap <symbol> <MPN>        use another MPN for a part (order codes re-looked up)
  ./parts check                      test the Mouser, Farnell and LCSC connections
  ./parts update [--qty 50] [--fix]  sync + order codes + stock + build (update_all.sh)
  ./parts edit [defaults]            open the parts table (or default_parts.csv)
  ./parts setup                      install the Python packages (once)

Keys: MOUSER_API_KEY / FARNELL_API_KEY in .env (never commit it).
JLCPCB/LCSC needs no key.
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from build_kicad_libs import (CATEGORIES, DEFAULT_COLUMNS, DEFAULTS_CSV, MODEL_EXT,
                              ORDER_FIELDS, PARTS_CSV, ROOT, SRC, discover, read_csv,
                              symbol_name, top_level_blocks, write_csv)
from distributor_lookup import (HEADERS, AuthError, _farnell_get, _int, api_keys, farnell,
                                farnell_parts, jlc_basic, jlc_code, jlc_parts, jlc_price,
                                jlc_rank, jlc_stock, jlc_tier, jlc_category, si_value,
                                jlc, lcsc_by_code, lcsc_by_mpn, lcsc_keyword, lcsc_official,
                                lcsc_source,
                                jlc_search, mouser, mouser_keyword, mouser_parts)

PART_COLUMNS = ["symbol", "category", "directory", *ORDER_FIELDS, "description"]
BOLD, DIM, YEL, GRN, OFF = (("\033[1m", "\033[2m", "\033[33m", "\033[32m", "\033[0m")
                            if sys.stdout.isatty() else ("",) * 5)

# default part types: letter -> (stock base symbol, own footprint prefix)
DEFAULT_TYPES = {"R": ("Device:R", "R"), "C": ("Device:C", "C"), "L": ("Device:L", "L"),
                 "LED": ("Device:LED", "LED"), "D": ("Device:D", "D")}
STARTER = ([("R", v, "0603") for v in ("0R", "10R", "22R", "47R", "100R", "220R", "330R",
                                        "470R", "1k", "2k2", "4k7", "10k", "22k", "47k",
                                        "100k", "1M")]
           + [("C", v, "0603") for v in ("100p", "1n", "10n", "100n", "1u")]
           + [("C", "10u", "0805")])


# ---------------------------------------------------------------- helpers
def warn(msg: str) -> None:
    print(f"{YEL}!! {msg}{OFF}")


def table(rows: list[list], header: list[str]) -> None:
    """Fixed-width table that fits the terminal; the last column gets the rest."""
    if not rows:
        return
    cols = [header] + [[str(c if c is not None else "") for c in r] for r in rows]
    w = [max(len(r[i]) for r in cols) for i in range(len(header))]
    total = shutil.get_terminal_size((140, 20)).columns
    fixed = sum(min(x, 30) + 2 for x in w[:-1])
    w = [min(x, 30) for x in w[:-1]] + [max(20, total - fixed)]
    for i, r in enumerate(cols):
        line = "  ".join(c[:w[j]].ljust(w[j]) for j, c in enumerate(r)).rstrip()
        print(f"{BOLD}{line}{OFF}" if i == 0 else line)


def all_rows() -> list[tuple[Path, dict]]:
    return [(p, r) for p in (PARTS_CSV, DEFAULTS_CSV) for r in read_csv(p)[1]]


def library_index() -> dict[str, str]:
    """MPN (upper) -> symbol name, for 'already in library' marks."""
    return {(r.get("MPN") or "").strip().upper(): r["symbol"]
            for _, r in all_rows() if (r.get("MPN") or "").strip()}


def upsert(path: Path, columns: list[str], row: dict, overwrite: bool = False) -> str:
    """Insert or update a row by symbol. Existing values are kept unless empty
    or overwrite. Returns 'added' or 'updated'."""
    fields, rows = read_csv(path)
    fields = fields or list(columns)
    fields += [c for c in columns if c not in fields]
    for r in rows:
        if r.get("symbol") == row["symbol"]:
            for k, v in row.items():
                if v and (overwrite or not (r.get(k) or "").strip()):
                    r[k] = v
            write_csv(path, fields, rows)
            return "updated"
    rows.append(row)
    rows.sort(key=lambda r: ((r.get("category") or ""), r["symbol"].lower()))
    write_csv(path, fields, rows)
    return "added"


def ensure_kicad_cli() -> None:
    for d in ("/Applications/KiCad/KiCad.app/Contents/MacOS", "/usr/lib/kicad/bin", "/usr/bin"):
        if (Path(d) / "kicad-cli").exists() and d not in os.environ.get("PATH", ""):
            os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")


def build() -> None:
    ensure_kicad_cli()
    print(f"\n{BOLD}== build =={OFF}")
    subprocess.run([sys.executable, str(SRC / "build_kicad_libs.py"), "--upgrade"], cwd=ROOT)
    print("Reload in KiCad: Preferences -> Manage Symbol Libraries -> OK (or restart).")


def safe_name(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._+-]+", "_", s).strip("_")


# ----------------------------------------------------------------- search
def cmd_search(a) -> int:
    keys, q, n = api_keys(), " ".join(a.query), a.n
    only = set(a.only.lower().split(",")) if a.only else {"mouser", "farnell", "lcsc"}
    known = library_index()
    out: list[list] = []

    def mark(mpn: str) -> str:
        s = known.get(mpn.upper())
        return f"in library: {s}" if s else ""

    if "mouser" in only:
        if keys["Mouser"]:
            try:
                for p in mouser_keyword(q, keys["Mouser"], n, a.in_stock):
                    pb = p.get("PriceBreaks") or [{}]
                    out.append(["Mouser", p.get("ManufacturerPartNumber"), p.get("Manufacturer"),
                                _int(p.get("AvailabilityInStock")), pb[0].get("Price", ""),
                                p.get("MouserPartNumber"),
                                mark(p.get("ManufacturerPartNumber", "")) or p.get("Description", "")])
            except Exception as e:
                warn(f"Mouser: {e}")
        else:
            warn("Mouser skipped (no MOUSER_API_KEY)")
    if "farnell" in only:
        if keys["Farnell"]:
            try:
                extra = {"resultsSettings.refinements.filters": "inStock"} if a.in_stock else None
                for p in _farnell_get(f"any:{q}", keys["Farnell"], n, "large", extra):
                    pr = p.get("prices") or [{}]
                    out.append(["Farnell", p.get("translatedManufacturerPartNumber"),
                                p.get("brandName"), _int((p.get("stock") or {}).get("level")),
                                pr[0].get("cost", ""), p.get("sku"),
                                mark(p.get("translatedManufacturerPartNumber", ""))
                                # "KEMET - C0603C104K3RACTU - Multilayer ..." -> the description
                                or (p.get("displayName", "").split(" - ", 2)[-1])])
            except Exception as e:
                warn(f"Farnell: {e}")
        else:
            warn("Farnell skipped (no FARNELL_API_KEY)")
    if "lcsc" in only and lcsc_official() and not a.basic:
        only.discard("lcsc")
        try:
            for p in lcsc_keyword(q, n):
                if a.in_stock and not p["stock"]:
                    continue
                out.append(["LCSC", p["mpn"], p["manufacturer"], p["stock"], p["price"],
                            p["code"], mark(p["mpn"]) or p["description"] or p["package"]])
        except Exception as e:
            warn(f"LCSC: {e}")
    if "lcsc" in only:
        try:
            if a.basic:              # basic + preferred (no setup fee), filtered by the server
                hits = jlc_search(q, n, is_basic="true") + jlc_search(q, n, is_preferred="true")
                hits = list({jlc_code(c): c for c in hits}.values())
            else:
                hits = jlc_search(q, max(n * 3, 20))
            if a.in_stock:                                # unknown stock (null) is kept
                hits = [c for c in hits if jlc_stock(c) is None or jlc_stock(c) > 0]
            hits.sort(key=jlc_rank)
            for c in hits[:n]:
                s = jlc_stock(c)
                out.append(["LCSC", c.get("mfr"), "", "?" if s is None else s, jlc_price(c),
                            f"{jlc_code(c)} {jlc_tier(c)}".strip(),
                            mark(str(c.get("mfr", ""))) or str(c.get("description") or "")
                            or str(c.get("package") or "")])
        except Exception as e:
            warn(f"LCSC: {e}")
    # Mouser/Farnell by stock; LCSC keeps its ranking (basic, preferred, then stock)
    out.sort(key=lambda r: (r[0], 0 if r[0] == "LCSC" else -(r[3] if isinstance(r[3], int) else 0)))
    table(out, ["source", "MPN", "manufacturer", "stock", "price@1", "order code", "description"])
    if out:
        print(f"\n{DIM}add one:  ./parts add <MPN> --to <category>/<sub>    "
              f"details:  ./parts info <MPN>{OFF}")
    return 0


# ------------------------------------------------------------------- list
def cmd_list(a) -> int:
    f = (a.filter or "").lower()
    out = []
    for path, r in all_rows():
        text = " ".join(str(v) for v in r.values()).lower()
        if f and f not in text:
            continue
        kind = "default" if path == DEFAULTS_CSV else (r.get("category") or "")
        out.append([r.get("symbol"), kind, r.get("MPN"), r.get("Mouser"), r.get("Farnell"),
                    r.get("LCSC"), r.get("ships_now", ""), r.get("stock_checked", ""),
                    r.get("description") or r.get("Value", "")])
    table(out, ["symbol", "kind", "MPN", "Mouser", "Farnell", "LCSC", "ships", "checked",
                "description"])
    missing = [r[0] for r in out if not r[2]]
    print(f"\n{len(out)} part(s)" + (f", {len(missing)} without MPN" if missing else ""))
    return 0


# ------------------------------------------------------------------- info
def find_rows(q: str) -> list[tuple[Path, dict]]:
    ql = q.lower()
    rows = all_rows()
    exact = [(p, r) for p, r in rows
             if ql in ((r.get("symbol") or "").lower(), (r.get("MPN") or "").lower())]
    return exact or [(p, r) for p, r in rows
                     if ql in (r.get("symbol") or "").lower() or ql in (r.get("MPN") or "").lower()]


def cmd_info(a) -> int:
    hits = find_rows(a.query)
    if not hits:
        print(f"'{a.query}' is not in the library.  Search online:  ./parts search {a.query}")
        return 1
    if len(hits) > 1:
        print("Several matches:  " + ", ".join(r["symbol"] for _, r in hits))
        return 1
    path, row = hits[0]
    print(f"{BOLD}{row['symbol']}{OFF}   ({path.name})")
    for k, v in row.items():
        if (v or "").strip() and k != "symbol":
            print(f"  {k:22s} {v}")
    d = (row.get("directory") or "").strip()
    if d and (ROOT / d).is_dir():
        print(f"  {'files':22s} " + ", ".join(sorted(f.name for f in (ROOT / d).iterdir())))
    if a.offline:
        return 0
    print(f"\n{BOLD}live stock (qty {a.qty}){OFF}")
    import stock_report
    problems: list[str] = []
    stock_report.check(row, argparse.Namespace(qty=a.qty, alternatives="auto"),
                       api_keys(), problems)
    for p in problems:
        print("  " + p)
    return 0


# -------------------------------------------------------------------- add
def gather(mpn: str, keys: dict) -> dict:
    """Everything the distributors know about one MPN."""
    g = {"MPN": mpn, "Manufacturer": "", "description": "", "datasheet": "",
         "Mouser": "", "Farnell": "", "LCSC": "", "lcsc_basic": False, "links": []}
    if keys["Mouser"]:
        try:
            hits = mouser_parts(mpn, keys["Mouser"])
            if hits:
                h = hits[0]
                g.update(Mouser=h.get("MouserPartNumber", ""), Manufacturer=h.get("Manufacturer", ""),
                         description=h.get("Description", ""), datasheet=h.get("DataSheetUrl", ""))
                if h.get("ProductDetailUrl"):
                    g["links"].append(("Mouser page (has 'ECAD Model' download)", h["ProductDetailUrl"]))
        except Exception as e:
            warn(f"Mouser: {e}")
    if keys["Farnell"]:
        try:
            hits = farnell_parts(mpn, keys["Farnell"], "large")
            if hits:
                h = hits[0]
                g["Farnell"] = h.get("sku", "")
                g["Manufacturer"] = g["Manufacturer"] or h.get("brandName", "")
                g["description"] = g["description"] or h.get("displayName", "")
                ds = h.get("datasheets") or []
                g["datasheet"] = g["datasheet"] or (ds[0].get("url", "") if ds else "")
        except Exception as e:
            warn(f"Farnell: {e}")
    try:
        hits = lcsc_by_mpn(mpn)
        if hits:
            h = hits[0]
            g["LCSC"] = h["code"]
            g["Manufacturer"] = g["Manufacturer"] or h["manufacturer"]
            g["description"] = g["description"] or h["description"]
            # LCSC's datasheet links are direct PDFs - try them first
            g["datasheet"] = h["datasheet"] or g["datasheet"]
    except Exception as e:
        warn(f"LCSC: {e}")
    try:
        jh = jlc_parts(mpn)
        if jh:
            g["LCSC"] = g["LCSC"] or jlc_code(jh[0])
            g["lcsc_basic"] = bool(jlc_tier(jh[0]))
            g["description"] = g["description"] or str(jh[0].get("description") or "")
    except Exception:
        pass
    g["links"] += [("SamacSys / Component Search Engine",
                    f"https://componentsearchengine.com/search?term={mpn}"),
                   ("SnapEDA", f"https://www.snapeda.com/search/?q={mpn}"),
                   ("Ultra Librarian", f"https://app.ultralibrarian.com/search?queryText={mpn}")]
    return g


def fetch_easyeda(code: str, folder: Path) -> bool:
    """Symbol, footprint and 3D model from LCSC/EasyEDA via easyeda2kicad."""
    if importlib.util.find_spec("easyeda2kicad") is None:
        warn("easyeda2kicad not installed (pipenv install easyeda2kicad) - no automatic CAD files")
        return False
    tmp = Path(tempfile.mkdtemp())
    out = tmp / "lib"
    r = subprocess.run([sys.executable, "-m", "easyeda2kicad", "--full", "--lcsc_id", code,
                        "--output", str(out)], capture_output=True, text=True, cwd=tmp)
    sym = tmp / "lib.kicad_sym"
    if r.returncode or not sym.exists():
        msg = (r.stderr or r.stdout).strip().splitlines()
        warn(f"easyeda2kicad could not convert {code}" + (f": {msg[-1]}" if msg else ""))
        return False
    shutil.copy2(sym, folder / sym.name)
    for sub, exts in (("lib.pretty", (".kicad_mod",)), ("lib.3dshapes", MODEL_EXT)):
        for f in (tmp / sub).glob("*") if (tmp / sub).is_dir() else []:
            if f.suffix.lower() in exts:
                shutil.copy2(f, folder / f.name)
    shutil.rmtree(tmp, ignore_errors=True)
    return True


def normalize_folder(folder: Path, name: str) -> list[str]:
    """Name a freshly downloaded part after its folder: the symbol file and the
    symbol inside it, the footprint, and the 3D model (renamed after the
    footprint so the build links it). Only acts where there is exactly one."""
    notes = []
    syms = sorted(folder.glob("*.kicad_sym"))
    if len(syms) == 1:
        text = syms[0].read_text(encoding="utf-8", errors="replace")
        names = [symbol_name(b) for b in top_level_blocks(text) if b.lstrip().startswith("(symbol")]
        if len(names) == 1 and names[0] and names[0] != name:
            old = re.escape(names[0])
            text = re.sub(r'(\(\s*symbol\s+)"' + old + r'((?:_\d+_\d+)?)"',
                          lambda m: f'{m.group(1)}"{name}{m.group(2)}"', text)
            notes.append(f"symbol {names[0]} -> {name}")
        syms[0].write_text(text, encoding="utf-8")
        if syms[0].name != f"{name}.kicad_sym":
            syms[0].rename(folder / f"{name}.kicad_sym")
    elif len(syms) > 1:
        notes.append(f"{len(syms)} symbol files - left as they are")
    fps = sorted(folder.glob("*.kicad_mod"))
    models = sorted(f for f in folder.iterdir() if f.suffix.lower() in MODEL_EXT)
    if len(fps) == 1 and fps[0].stem != name:
        old = fps[0].stem
        fps[0].rename(folder / f"{name}.kicad_mod")
        notes.append(f"footprint {old} -> {name}")
        stems = {m.stem for m in models}
        for m in models:                      # same stem as the footprint, or the only model
            if m.stem == old or len(stems) == 1:
                target = folder / f"{name}{m.suffix.lower()}"
                if not target.exists():
                    m.rename(target)
    for junk in list(folder.glob("*.lib")) + list(folder.glob("*.dcm")) + \
            [f for f in folder.glob("*.mod") if f.suffix == ".mod"]:
        junk.unlink()
        notes.append(f"removed legacy {junk.name}")
    return notes


def download_pdf(url: str, dest: Path) -> bool:
    import requests
    if not url:
        return False
    if url.startswith("//"):
        url = "https:" + url
    try:
        r = requests.get(url, headers={**HEADERS, "User-Agent": "Mozilla/5.0"},
                         timeout=30, allow_redirects=True)
        if r.ok and r.content[:4] == b"%PDF":
            dest.write_bytes(r.content)
            return True
    except Exception:
        pass
    return False


def containers() -> list[str]:
    found = {str(Path(p.rel).parent) for p in discover()}
    return sorted(found | set(CATEGORIES))


def ask_container() -> str:
    opts = containers()
    if not sys.stdin.isatty():
        sys.exit("give the target folder with --to, one of: " + ", ".join(opts))
    for i, o in enumerate(opts, 1):
        print(f"  {i:2d}  {o}")
    while True:
        s = input("folder for the new part (number or path): ").strip()
        if s.isdigit() and 1 <= int(s) <= len(opts):
            return opts[int(s) - 1]
        if s and s.split("/")[0] in CATEGORIES:
            return s.strip("/")
        print("   must start with one of: " + ", ".join(CATEGORIES))


def cmd_add(a) -> int:
    keys = api_keys()
    mpn = a.mpn.strip()
    hit = next((r for _, r in all_rows() if (r.get("MPN") or "").upper() == mpn.upper()), None)
    if hit and not a.name and not a.to:
        print(f"{mpn} is already in the library as {hit['symbol']}  ->  ./parts info {hit['symbol']}")
        return 0
    name = safe_name(a.name or (hit or {}).get("symbol") or mpn)
    to = (a.to or ((hit or {}).get("directory") or "").rsplit("/", 1)[0] or ask_container()).strip("/")
    if to.split("/")[0] not in CATEGORIES:
        sys.exit(f"--to must start with one of: {', '.join(CATEGORIES)}")
    folder = ROOT / to / name
    folder.mkdir(parents=True, exist_ok=True)

    print(f"{BOLD}{mpn}{OFF} -> {folder.relative_to(ROOT)}/\n")
    g = gather(mpn, keys)
    for k in ("Manufacturer", "description", "Mouser", "Farnell", "LCSC"):
        v = g[k] + (" (no JLCPCB setup fee)" if k == "LCSC" and g["lcsc_basic"] else "")
        print(f"  {k:13s} {v or DIM + '-' + OFF}")

    has_cad = any(folder.glob("*.kicad_sym")) or any(folder.glob("*.kicad_mod"))
    if not has_cad and g["LCSC"] and not a.no_ecad:
        print(f"\nfetching symbol / footprint / 3D model for {g['LCSC']} from LCSC ...")
        if fetch_easyeda(g["LCSC"], folder):
            has_cad = True
            print(f"  {GRN}ok{OFF} - EasyEDA conversions are good but not perfect: check below")
    for n in normalize_folder(folder, name):
        print(f"  {n}")

    pdf = folder / f"{name}.pdf"
    if not any(folder.glob("*.pdf")):
        if download_pdf(g["datasheet"], pdf):
            print(f"  datasheet -> {pdf.name}")
        elif g["datasheet"]:
            warn(f"datasheet not downloadable automatically: {g['datasheet']}")

    row = {"symbol": name, "category": to.split("/")[0], "directory": f"{to}/{name}",
           **{k: g[k] for k in ("Manufacturer", "MPN", "Mouser", "Farnell", "LCSC", "description")}}
    print(f"\n  list_of_components.csv: {upsert(PARTS_CSV, PART_COLUMNS, row)} {name}")

    have_sym, have_fp = any(folder.glob("*.kicad_sym")), any(folder.glob("*.kicad_mod"))
    if not (have_sym and have_fp):
        print(f"\n{YEL}Still missing:{OFF} " + ", ".join(
            x for x, ok in (("symbol (.kicad_sym)", have_sym), ("footprint (.kicad_mod)", have_fp)) if not ok))
        print("Download the KiCad files from one of these, unzip them into the folder above,")
        print(f"then run the same command again - it renames everything to '{name}':\n")
        for label, url in g["links"]:
            print(f"  {label:40s} {url}")
        print(f"\n  ./parts add {mpn} --to {to} --name {name}")
        return 0

    print(f"\n{BOLD}Check before you use it{OFF} (2 minutes, vendor files are not always right):")
    print("  - pin numbers in the symbol match the datasheet")
    print("  - pin 1 of the footprint sits where the datasheet says")
    print("  - diodes/transistors: anode/cathode, B/C/E on the right numbers")
    if not a.no_build:
        build()
    print(f"\nThen:  git add -A && git commit -m 'add {name}'")
    return 0


# ---------------------------------------------------------------- default
def jlc_candidates_for(kind: str, value: str, package: str, n: int = 6) -> list[dict]:
    """LCSC parts for a value + package. R and C use jlcsearch's category
    tables (numeric value in ohm / farad; these include basic parts whose
    stock jlcsearch reports as null), queried for basic, preferred and
    best-stocked parts; other types fall back to the text search."""
    found: list[dict] = []
    endpoint = {"R": ("resistors", "resistance"), "C": ("capacitors", "capacitance")}.get(kind)
    num = si_value(value)
    if endpoint and num is not None:
        for extra in ({"is_basic": "true"}, {"is_preferred": "true"}, {}):
            try:
                found += jlc_category(endpoint[0], package=package, **{endpoint[1]: num}, **extra)
            except Exception as e:
                warn(f"LCSC {endpoint[0]}: {e}")
                break
        found = list({jlc_code(c): c for c in found}.values())
    if not found:
        word = {"R": "resistor", "C": "capacitor", "L": "inductor", "LED": "LED", "D": "diode"}[kind]
        found = jlc_search(f"{value} {word}", 40, package=package)
    found = [c for c in found if package.upper() in str(c.get("package", "")).upper()
             and (jlc_stock(c) is None or jlc_stock(c) > 0)]
    found.sort(key=jlc_rank)
    return found[:n]


def describe(c: dict) -> str:
    if c.get("description"):
        return str(c["description"])
    out = []
    if c.get("voltage_rating"):
        out.append(f"{c['voltage_rating']:g} V")
    for k in ("tolerance_fraction", "power_watts", "dielectric", "temperature_coefficient"):
        if c.get(k) not in (None, ""):
            out.append(f"{k.split('_')[0]} {c[k]}")
    return " ".join(out)


def add_default(kind: str, value: str, package: str, a, keys: dict, interactive: bool) -> str | None:
    kind = kind.upper()
    if kind not in DEFAULT_TYPES and not a.base:
        sys.exit(f"type must be one of {', '.join(DEFAULT_TYPES)} (or give --base Lib:Symbol)")
    base, fp_prefix = DEFAULT_TYPES.get(kind, (a.base, kind))
    name = safe_name(a.name or f"{kind}_{value}_{package}")
    mpn, lcsc = (a.mpn or "").strip(), ""
    if not mpn:
        cands = jlc_candidates_for(kind, value, package)
        if not cands:
            warn(f"{name}: nothing in stock at LCSC for {value} {package} - give --mpn")
            return None
        pick = 0
        if interactive and len(cands) > 1:
            table([[i + 1, jlc_code(c), c.get("mfr"), jlc_tier(c),
                    "?" if jlc_stock(c) is None else jlc_stock(c), jlc_price(c), describe(c)]
                   for i, c in enumerate(cands)],
                  ["#", "LCSC", "MPN", "", "stock", "price", "details"])
            s = input("pick [1]: ").strip()
            pick = int(s) - 1 if s.isdigit() and 1 <= int(s) <= len(cands) else 0
        mpn, lcsc = str(cands[pick].get("mfr", "")), jlc_code(cands[pick])
    row = {"symbol": name, "base": a.base or base, "Value": value,
           "Footprint": a.footprint or f"{fp_prefix}_{package}", "MPN": mpn, "LCSC": lcsc}
    for dist, fn in (("Mouser", mouser), ("Farnell", farnell)):
        if keys[dist]:
            try:
                pn, manf, _ = fn(mpn, keys[dist])
                row[dist] = pn
                row["Manufacturer"] = row.get("Manufacturer") or manf
            except AuthError as e:
                warn(f"{dist}: {e}")
                keys[dist] = None
            except Exception as e:
                warn(f"{dist}: {e}")
    if not lcsc:
        try:
            hits = jlc_parts(mpn)
            row["LCSC"] = jlc_code(hits[0]) if hits else ""
        except Exception:
            pass
    status = upsert(DEFAULTS_CSV, DEFAULT_COLUMNS, row, overwrite=interactive or bool(a.mpn))
    print(f"{status:8s} {name:16s} {mpn:24s} LCSC {row.get('LCSC') or '-':9s} "
          f"Mouser {row.get('Mouser') or '-':20s} Farnell {row.get('Farnell') or '-'}")
    return name


def cmd_default(a) -> int:
    keys = api_keys()
    if a.starter:
        print("Adding the starter set (JLCPCB basic parts preferred, best stock first).\n")
        for kind, value, package in STARTER:
            if any(r.get("symbol") == f"{kind}_{value}_{package}" for r in read_csv(DEFAULTS_CSV)[1]):
                continue
            add_default(kind, value, package, a, keys, interactive=False)
        print(f"\nReview default_parts.csv (voltage rating / dielectric of the capacitors!),")
        print("change any MPN you do not like and run  ./parts update")
    else:
        if not (a.type and a.value and a.package):
            sys.exit("usage: ./parts default R 10k 0603   (or --starter)")
        if not add_default(a.type, a.value, a.package, a, keys, sys.stdin.isatty()):
            return 1
    if not a.no_build:
        build()
    return 0


# --------------------------------------------------------- alt / swap
def _one_row(query: str) -> tuple[Path, dict]:
    hits = find_rows(query)
    if not hits:
        sys.exit(f"'{query}' is not in the library  (./parts list)")
    exact = [(p, r) for p, r in hits if r.get("symbol") == query]
    if len(hits) > 1 and not exact:
        sys.exit("several matches: " + ", ".join(r["symbol"] for _, r in hits))
    return (exact or hits)[0]


def swap(path: Path, symbol: str, mpn: str, keys: dict, codes: dict | None = None,
         manufacturer: str = "") -> dict:
    """Give a part a new MPN: order codes from `codes`, the rest looked up;
    the old MPN is kept in previous_MPN, stale stock columns are cleared."""
    import stock_report
    fields, rows = read_csv(path)
    row = next(r for r in rows if r.get("symbol") == symbol)
    old = (row.get("MPN") or "").strip()
    if old and old.upper() != mpn.upper():
        prev = [x for x in (row.get("previous_MPN") or "").split("; ") if x]
        row["previous_MPN"] = "; ".join(dict.fromkeys(prev + [old]))
    row["MPN"], row["Manufacturer"] = mpn, manufacturer
    for d in ("Mouser", "Farnell", "LCSC"):
        row[d] = (codes or {}).get(d, "")
    for c in stock_report.CSV_COLUMNS:
        row[c] = ""
    for dist, fn in (("Mouser", mouser), ("Farnell", farnell), ("LCSC", jlc)):
        if row[dist] or not keys.get(dist):
            continue
        try:
            pn, manf, _ = fn(mpn, keys[dist])
            row[dist] = pn
            row["Manufacturer"] = row["Manufacturer"] or manf
        except Exception as e:
            warn(f"{dist}: {e}")
    extra = [c for c in ("previous_MPN",) if c not in fields]
    write_csv(path, fields + extra, rows)
    print(f"{symbol}: {old or '-'} -> {mpn}   Mouser {row['Mouser'] or '-'}   "
          f"Farnell {row['Farnell'] or '-'}   LCSC {row['LCSC'] or '-'}")
    if path == PARTS_CSV:
        print(f"{YEL}The symbol and footprint in {row.get('directory') or 'its folder'} stay the "
              f"same: check that {mpn} has the same package and pinout.{OFF}")
    return row


def cmd_alt(a) -> int:
    import stock_report
    path, row = _one_row(a.symbol)
    if not (row.get("MPN") or "").strip():
        sys.exit(f"{row['symbol']} has no MPN yet")
    keys = api_keys()
    if a.family:
        row = dict(row, family=a.family)
    repl = ""
    if keys.get("Mouser") and (row.get("Mouser") or "").strip():
        try:
            repl = (stock_report.mouser_info(row["Mouser"].strip(), keys["Mouser"]) or {}).get(
                "replacement", "")
        except Exception:
            pass
    print(f"{BOLD}{row['symbol']}{OFF}: {row['MPN']}   searching family "
          f"'{stock_report.family(row)}' (change with --family) ...\n")
    alts = stock_report.alternatives(row, a.qty, keys, repl, limit=a.n)
    if not alts:
        print("No in-stock alternatives found. Try a broader --family, e.g. --family 74LVC595")
        return 1

    def cell(x, d):
        return f"{x['codes'][d]} ({'?' if x['stock'][d] is None else x['stock'][d]})" \
            if d in x["codes"] else ""
    table([[i + 1, x["mpn"], x["manufacturer"], cell(x, "Mouser"), cell(x, "Farnell"),
            cell(x, "LCSC"), x["note"]] for i, x in enumerate(alts)],
          ["#", "MPN", "manufacturer", "Mouser (stock)", "Farnell (stock)", "LCSC (stock)", ""])
    print(f"\n{DIM}Same family is not the same part: compare package, pinout and specs in "
          f"the datasheet before you switch.{OFF}")
    if not sys.stdin.isatty():
        return 0
    s = input("use which one instead? [number, Enter = keep current]: ").strip()
    if not (s.isdigit() and 1 <= int(s) <= len(alts)):
        print("kept", row["MPN"])
        return 0
    x = alts[int(s) - 1]
    swap(path, row["symbol"], x["mpn"], keys, x["codes"], x["manufacturer"])
    if not a.no_build:
        build()
    return 0


def cmd_swap(a) -> int:
    path, row = _one_row(a.symbol)
    swap(path, row["symbol"], a.mpn.strip(), api_keys())
    if not a.no_build:
        build()
    return 0


# ------------------------------------------------------------------ check
def cmd_check(a) -> int:
    """One known part per source, to see which connections work."""
    keys = api_keys()
    mpn, code = "CC0603KRX7R9BB104", "C14663"
    rows = []

    def run(name, fn):
        try:
            rows.append([name, f"{GRN}ok{OFF}", fn()])
        except AuthError as e:
            rows.append([name, f"{YEL}KEY{OFF}", str(e)[:120]])
        except Exception as e:
            rows.append([name, f"{YEL}FAIL{OFF}", f"{type(e).__name__}: {str(e)[:110]}"])

    if keys["Mouser"]:
        run("Mouser", lambda: "{} -> {}".format(mpn, mouser(mpn, keys["Mouser"])[0] or "not found"))
    else:
        rows.append(["Mouser", "off", "no MOUSER_API_KEY in .env"])
    if keys["Farnell"]:
        run("Farnell", lambda: "{} -> {}".format(mpn, farnell(mpn, keys["Farnell"])[0] or "not found"))
    else:
        rows.append(["Farnell", "off", "no FARNELL_API_KEY in .env"])

    def lcsc_test():
        p = lcsc_by_code(code)
        if not p:
            return f"{code} not found"
        m = lcsc_by_mpn(mpn)
        return (f"{code}: stock {p['stock']}, price {p['price']}; "
                f"{mpn} -> {m[0]['code'] if m else 'not found'}")
    run(f"LCSC ({lcsc_source()})", lcsc_test)

    def jlc_test():
        c = next((c for c in jlc_search(code, 5) if jlc_code(c) == code), None)
        r = jlc_category("resistors", package="0603", resistance=10000.0, is_basic="true")
        return (f"{code}: {jlc_tier(c) if c else 'not found'}; "
                f"basic 10k 0603: {jlc_code(r[0]) if r else 'none'}")
    run("JLCPCB tiers (jlcsearch)", jlc_test)
    if keys["Farnell"]:
        import json
        import stock_report

        def farnell_stock_test():
            sku = farnell(mpn, keys["Farnell"])[0]
            if not sku:
                return f"{mpn} not found"
            raw = _farnell_get(f"id:{sku}", keys["Farnell"], 1, group="large")
            info = stock_report.farnell_info(sku, keys["Farnell"]) or {}
            print(f"{DIM}raw Farnell stock for {sku}: "
                  f"{json.dumps((raw[0] if raw else {}).get('stock'))[:400]}{OFF}")
            return (f"{sku}: EU now {info.get('now')}, total {info.get('total')}, "
                    f"warehouses: {info.get('warehouses') or 'none listed'}")
        run("Farnell stock", farnell_stock_test)
    table(rows, ["source", "status", "result"])
    if not lcsc_official():
        print(f"\n{DIM}LCSC runs on its public website endpoints. For the official API add "
              f"LCSC_API_KEY and LCSC_API_SECRET to .env (apply: https://www.lcsc.com/agent/apply)."
              f"{OFF}")
    return 0


# ------------------------------------------------------------------- edit
def cmd_edit(a) -> int:
    path = DEFAULTS_CSV if a.which == "defaults" else PARTS_CSV
    if not path.exists():
        write_csv(path, DEFAULT_COLUMNS if a.which == "defaults" else PART_COLUMNS, [])
    opener = "open" if sys.platform == "darwin" else "xdg-open"
    print(f"opening {path.relative_to(ROOT)}  - save it as CSV, then ./parts update")
    return subprocess.call([opener, str(path)])


# ------------------------------------------------------------------- main
def main() -> int:
    argv = sys.argv[1:]
    if argv and argv[0] == "stock":
        import stock_report
        return stock_report.main(argv[1:])
    if argv and argv[0] == "update":
        os.execv("/bin/bash", ["bash", str(SRC / "update_all.sh"), *argv[1:]])

    ap = argparse.ArgumentParser(prog="parts", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("search", help="search Mouser, Farnell and LCSC")
    s.add_argument("query", nargs="+")
    s.add_argument("-n", type=int, default=8, help="results per source")
    s.add_argument("--basic", action="store_true", help="LCSC: JLCPCB basic parts only")
    s.add_argument("--in-stock", action="store_true")
    s.add_argument("--only", help="comma list of mouser,farnell,lcsc")

    s = sub.add_parser("list", help="parts in the library")
    s.add_argument("filter", nargs="?")

    s = sub.add_parser("info", help="one part in detail, with live stock")
    s.add_argument("query")
    s.add_argument("--qty", type=int, default=1)
    s.add_argument("--offline", action="store_true")

    s = sub.add_parser("add", help="add a part by MPN")
    s.add_argument("mpn")
    s.add_argument("--to", help="target folder, e.g. active/analog or passive")
    s.add_argument("--name", help="symbol/folder name (default: the MPN)")
    s.add_argument("--no-ecad", action="store_true", help="do not fetch CAD files from LCSC")
    s.add_argument("--no-build", action="store_true")

    s = sub.add_parser("default", help="add a default part (R, C, L, LED, D)")
    s.add_argument("type", nargs="?")
    s.add_argument("value", nargs="?")
    s.add_argument("package", nargs="?")
    s.add_argument("--mpn", help="use this MPN instead of picking from LCSC")
    s.add_argument("--name", help="symbol name (default: R_10k_0603)")
    s.add_argument("--footprint", help="footprint (default: R_0603 from AA_passive)")
    s.add_argument("--base", help="stock base symbol, e.g. Device:R_Small")
    s.add_argument("--starter", action="store_true", help="add the starter set of R and C")
    s.add_argument("--no-build", action="store_true")

    s = sub.add_parser("alt", help="in-stock alternatives for a part, pick one")
    s.add_argument("symbol")
    s.add_argument("--qty", type=int, default=1, help="only parts with this much stock")
    s.add_argument("--family", help="search term instead of the one derived from the MPN")
    s.add_argument("-n", type=int, default=10)
    s.add_argument("--no-build", action="store_true")

    s = sub.add_parser("swap", help="use another MPN for a part")
    s.add_argument("symbol")
    s.add_argument("mpn")
    s.add_argument("--no-build", action="store_true")

    sub.add_parser("check", help="test the distributor connections")

    s = sub.add_parser("edit", help="open the parts table in the default app")
    s.add_argument("which", nargs="?", choices=["parts", "defaults"], default="parts")

    sub.add_parser("stock", help="stock report (see ./parts stock --help)")
    sub.add_parser("update", help="full refresh (see ./parts update --help)")

    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 0
    try:
        return {"search": cmd_search, "list": cmd_list, "info": cmd_info,
                "add": cmd_add, "default": cmd_default, "edit": cmd_edit,
                "alt": cmd_alt, "swap": cmd_swap, "check": cmd_check}[a.cmd](a)
    except KeyboardInterrupt:
        print()
        return 130


if __name__ == "__main__":
    sys.exit(main())
