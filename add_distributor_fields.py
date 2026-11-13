#!/usr/bin/env python3
"""
add_distributor_fields.py

  fill   : look up Farnell (de.farnell.com) and Mouser order codes for every
           row of list_of_components.csv that has an MPN, write them back.
  inject : write Manufacturer / MPN / Farnell / Mouser as hidden properties
           into the matching symbols of the .kicad_sym libraries.

API keys via environment variables: MOUSER_API_KEY, FARNELL_API_KEY

Usage:
  pipenv run python add_distributor_fields.py fill
  pipenv run python add_distributor_fields.py inject            # build/*.kicad_sym
  pipenv run python add_distributor_fields.py inject --key Name some_lib.kicad_sym
"""
import argparse
import csv
import os
import re
import sys
import time
from glob import glob
from pathlib import Path

FIELDS = ["Manufacturer", "MPN", "Farnell", "Mouser"]
STR = r'"((?:[^"\\]|\\.)*)"'
HDR = re.compile(r'\((property|symbol)\s+' + STR)


# --------------------------------------------------------------------- CSV
def read_csv(path):
    with open(path, newline="", encoding="utf-8") as f:
        sample = f.read(4096)
        f.seek(0)
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        reader = csv.DictReader(f, dialect=dialect)
        return list(reader), list(reader.fieldnames), dialect


def write_csv(path, rows, fieldnames, dialect):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames, dialect=dialect, restval="")
        w.writeheader()
        w.writerows(rows)


# ----------------------------------------------------- distributor lookups
def mouser_lookup(mpn, key):
    import requests
    r = requests.post(
        "https://api.mouser.com/api/v1/search/partnumber",
        params={"apiKey": key},
        json={"SearchByPartRequest": {"mouserPartNumber": mpn,
                                      "partSearchOptions": "Exact"}},
        timeout=20)
    r.raise_for_status()
    parts = (r.json().get("SearchResults") or {}).get("Parts") or []
    hits = [p for p in parts
            if p.get("ManufacturerPartNumber", "").upper() == mpn.upper()]
    if len(hits) > 1:
        print(f"  [Mouser]  {mpn}: {len(hits)} matches, taking first - please check")
    return (hits[0].get("MouserPartNumber", ""), hits[0].get("Manufacturer", "")) if hits else ("", "")


def farnell_lookup(mpn, key, store="de.farnell.com"):
    import requests
    r = requests.get("https://api.element14.com/catalog/products", params={
        "term": f"manuPartNum:{mpn}",
        "storeInfo.id": store,
        "resultsSettings.offset": 0,
        "resultsSettings.numberOfResults": 10,
        "resultsSettings.responseGroup": "small",
        "callInfo.responseDataFormat": "json",
        "callInfo.apiKey": key}, timeout=20)
    r.raise_for_status()
    ret = next((v for v in r.json().values() if isinstance(v, dict)), {})
    products = ret.get("products") or []
    hits = [p for p in products
            if p.get("translatedManufacturerPartNumber", "").upper() == mpn.upper()]
    if len(hits) > 1:  # typically cut tape vs. reel
        print(f"  [Farnell] {mpn}: {len(hits)} SKUs {[p.get('sku') for p in hits]}, taking first - please check")
    return (hits[0].get("sku", ""), hits[0].get("brandName", "")) if hits else ("", "")


def cmd_fill(args):
    rows, fieldnames, dialect = read_csv(args.csv)
    for f in FIELDS:
        if f not in fieldnames:
            fieldnames.append(f)
    mkey, fkey = os.environ.get("MOUSER_API_KEY"), os.environ.get("FARNELL_API_KEY")
    if not (mkey or fkey):
        sys.exit("Set MOUSER_API_KEY and/or FARNELL_API_KEY")
    missing = []
    for row in rows:
        mpn = (row.get("MPN") or "").strip()
        if not mpn:
            continue
        print(mpn)
        if mkey and (args.overwrite or not row.get("Mouser")):
            pn, manf = mouser_lookup(mpn, mkey)
            row["Mouser"] = pn
            row["Manufacturer"] = row.get("Manufacturer") or manf
            time.sleep(2.1)  # Mouser: max. 30 requests / minute
        if fkey and (args.overwrite or not row.get("Farnell")):
            pn, manf = farnell_lookup(mpn, fkey)
            row["Farnell"] = pn
            row["Manufacturer"] = row.get("Manufacturer") or manf
            time.sleep(0.6)
        if not row.get("Mouser") or not row.get("Farnell"):
            missing.append(mpn)
    write_csv(args.csv, rows, fieldnames, dialect)
    if missing:
        print("\nNot found at one or both distributors:\n  " + "\n  ".join(missing))


# ------------------------------------------------- s-expression handling
def find_block_end(text, start):
    """Index after the ')' closing the '(' at text[start]; respects strings."""
    depth, i, in_str = 0, start, False
    while i < len(text):
        c = text[i]
        if in_str:
            if c == "\\":
                i += 1
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    raise ValueError("unbalanced parentheses")


def child_blocks(text, start, end):
    """Direct child lists of the list that opens at text[start]."""
    i = HDR.match(text, start).end() if HDR.match(text, start) else start + 1
    while True:
        j = text.find("(", i, end - 1)
        if j < 0:
            return
        e = find_block_end(text, j)
        yield j, e
        i = e


def top_level_symbols(text):
    root = text.index("(kicad_symbol_lib")
    for s, e in child_blocks(text, root, find_block_end(text, root)):
        m = HDR.match(text, s)
        if m and m.group(1) == "symbol":
            yield m.group(2), s, e


def q(s):
    return s.replace("\\", "\\\\").replace('"', '\\"')


def make_property(template, name, value, indent):
    if template:  # clone an existing hidden field -> always the right file-format flavour
        new = re.sub(r'^\(property\s+' + STR + r'\s+' + STR,
                     lambda _: f'(property "{q(name)}" "{q(value)}"', template, count=1)
        return re.sub(r'\s*\(id \d+\)', "", new)
    t = indent + "\t"
    return (f'(property "{q(name)}" "{q(value)}"\n{t}(at 0 0 0)\n'
            f'{t}(effects\n{t}\t(font\n{t}\t\t(size 1.27 1.27)\n{t}\t)\n'
            f'{t}\t(hide yes)\n{t})\n{indent})')


def set_props(block, props):
    existing, template, last_end, indent = {}, None, None, "\t\t"
    for s, e in child_blocks(block, 0, len(block)):
        m = HDR.match(block, s)
        if m and m.group(1) == "property":
            existing[m.group(2)] = (s, e)
            last_end = e
            indent = block[block.rfind("\n", 0, s) + 1:s]
            if m.group(2) in ("Datasheet", "Footprint", "Description") and template is None:
                template = block[s:e]
    if last_end is None:
        return block
    edits, inserts = [], []
    for name, value in props.items():
        new = make_property(template, name, value, indent)
        if name in existing:
            edits.append((*existing[name], new))
        else:
            inserts.append(new)
    if inserts:
        edits.append((last_end, last_end, "".join("\n" + indent + p for p in inserts)))
    for s, e, new in sorted(edits, key=lambda x: x[0], reverse=True):
        block = block[:s] + new + block[e:]
    return block


def cmd_inject(args):
    rows, _, _ = read_csv(args.csv)
    table = {r[args.key].strip(): r for r in rows if (r.get(args.key) or "").strip()}
    libs = args.libs or sorted(glob("build/*.kicad_sym"))
    for lib in libs:
        text = Path(lib).read_text(encoding="utf-8")
        edits = []
        for name, s, e in top_level_symbols(text):
            row = table.get(name)
            if not row:
                continue
            props = {f: (row.get(f) or "").strip() for f in FIELDS if (row.get(f) or "").strip()}
            if props:
                edits.append((s, e, set_props(text[s:e], props)))
        for s, e, new in sorted(edits, key=lambda x: x[0], reverse=True):
            text = text[:s] + new + text[e:]
        Path(lib).write_text(text, encoding="utf-8")
        print(f"{lib}: {len(edits)} symbol(s) updated")


# ---------------------------------------------------------------------- main
if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fill", help="look up distributor order codes")
    f.add_argument("--csv", default="list_of_components.csv")
    f.add_argument("--overwrite", action="store_true", help="re-query rows that already have codes")
    i = sub.add_parser("inject", help="write fields into .kicad_sym files")
    i.add_argument("--csv", default="list_of_components.csv")
    i.add_argument("--key", default="Symbol", help="CSV column holding the symbol name")
    i.add_argument("libs", nargs="*", help="default: build/*.kicad_sym")
    args = ap.parse_args()
    {"fill": cmd_fill, "inject": cmd_inject}[args.cmd](args)
