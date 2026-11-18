#!/usr/bin/env python3
"""
bom_fields.py - ordering data for parts that have no row in
list_of_components.csv (Device:R / Device:C, generic connectors, ...).

  template  collect all such placed parts of a project into generic_parts.csv,
            one row per (symbol, Value, Footprint); existing rows are kept
  lookup    fill empty Mouser / Farnell / LCSC cells from the MPN column
            (uses distributor_lookup.py of the electronicsComponents repo)
  apply     write Manufacturer / MPN / Farnell / Mouser into the placed
            symbols of the schematics; in_bom=no excludes the group from the BOM

    python3 bom_fields.py template ~/proj/board.kicad_sch
    #  -> fill MPN (and in_bom=no for test points, holes, solder jumpers)
    python3 ~/Libs/electronicsComponents/src/bom_fields.py lookup  (from the repo's pipenv)
    python3 bom_fields.py apply ~/proj/board.kicad_sch      # KiCad closed!

Sub-sheets referenced by the root schematic are processed automatically.
Parts whose symbol already carries an MPN field (library parts) are skipped.
"""
import argparse, csv, os, re, sys, time
from pathlib import Path

FIELDS = ["Manufacturer", "MPN", "Farnell", "Mouser", "LCSC"]
COLS = ["lib_id", "Value", "Footprint", "qty", "refs", *FIELDS, "in_bom"]
STR = r'"((?:[^"\\]|\\.)*)"'

def block_end(t, s):
    d, i, q = 0, s, False
    while i < len(t):
        c = t[i]
        if q:
            if c == "\\": i += 1
            elif c == '"': q = False
        elif c == '"': q = True
        elif c == "(": d += 1
        elif c == ")":
            d -= 1
            if d == 0: return i + 1
        i += 1
    raise ValueError("unbalanced")

def children(t, s, e):
    i = s + 1
    while True:
        j = t.find("(", i, e - 1)
        if j < 0: return
        k = block_end(t, j); yield j, k; i = k

def placed_symbols(t):
    root = t.index("(kicad_sch")
    for s, e in children(t, root, block_end(t, root)):
        if re.match(r'\(symbol\s*\(lib_id', t[s:s + 40].replace("\n", " ").replace("\t", " ")) \
                or re.match(r'\(symbol\s+\(lib_id', t[s:s+200]):
            yield s, e

def props(blk):
    out = {}
    for s, e in children(blk, 0, len(blk)):
        m = re.match(r'\(property\s+' + STR + r'\s+' + STR, blk[s:e])
        if m: out[m.group(1)] = (m.group(2), s, e)
    return out

def info(blk):
    lid = re.search(r'\(lib_id\s+' + STR, blk).group(1)
    p = props(blk)
    ref = re.search(r'\(reference\s+' + STR, blk)
    return lid, p, ref.group(1) if ref else p.get("Reference", ("?",))[0]

def sheets(root: Path):
    seen, todo = [], [root]
    while todo:
        f = todo.pop()
        if f in seen: continue
        seen.append(f)
        for m in re.finditer(r'\(property\s+"Sheetfile"\s+' + STR, f.read_text(encoding="utf-8")):
            todo.append(f.parent / m.group(1))
    return seen

def generic(p):
    return not (p.get("MPN", ("",))[0].strip())

def esc(s): return s.replace("\\", "\\\\").replace('"', '\\"')

def set_fields(blk, values, in_bom):
    p = props(blk)
    tmpl = blk[p["Datasheet"][1]:p["Datasheet"][2]] if "Datasheet" in p else None
    edits = []
    for name, val in values.items():
        if not val: continue
        new = re.sub(r'^\(property\s+' + STR + r'\s+' + STR, f'(property "{esc(name)}" "{esc(val)}"', tmpl, count=1)
        if "(hide yes)" not in new:
            new = new.replace("(effects", "(hide yes)\n\t\t\t(effects", 1)
        if name in p: edits.append((p[name][1], p[name][2], new))
        else:
            last = max(v[2] for v in p.values())
            ind = blk[blk.rfind("\n", 0, p["Datasheet"][1]) + 1:p["Datasheet"][1]]
            edits.append((last, last, "\n" + ind + new))
    if in_bom is not None:
        m = re.search(r'\(in_bom (yes|no)\)', blk)
        if m: edits.append((m.start(), m.end(), f"(in_bom {'yes' if in_bom else 'no'})"))
    for s, e, new in sorted(edits, key=lambda x: x[0], reverse=True):
        blk = blk[:s] + new + blk[e:]
    return blk

def key(lid, p): return (lid, p.get("Value", ("",))[0], p.get("Footprint", ("",))[0])

def cmd_template(a):
    rows = {}
    if Path(a.csv).exists():
        for r in csv.DictReader(open(a.csv, encoding="utf-8")):
            rows[(r["lib_id"], r["Value"], r["Footprint"])] = r
    groups = {}
    for f in sheets(Path(a.sch)):
        t = f.read_text(encoding="utf-8")
        for s, e in placed_symbols(t):
            lid, p, ref = info(t[s:e])
            if lid.startswith("power:") or ref.startswith("#") or not generic(p): continue
            groups.setdefault(key(lid, p), []).append(ref)
    for k, refs in groups.items():
        r = rows.setdefault(k, dict(zip(["lib_id", "Value", "Footprint"], k)))
        r["qty"] = str(len(refs)); r["refs"] = " ".join(sorted(refs, key=lambda z: (re.sub(r"\d", "", z), int(re.sub(r"\D", "", z) or 0))))
        r.setdefault("in_bom", "no" if k[0].startswith(("Connector:TestPoint", "Mechanical:", "Jumper:SolderJumper")) else "yes")
    with open(a.csv, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=COLS, extrasaction="ignore", restval="", lineterminator="\n")
        w.writeheader(); w.writerows(sorted(rows.values(), key=lambda r: (r["lib_id"], r["Footprint"], r["Value"])))
    print(f"{len(groups)} group(s) -> {a.csv}; fill MPN, set in_bom=no for parts you don't order")

def cmd_lookup(a):
    repo = Path(a.repo).expanduser()
    sys.path[:0] = [str(repo / "src"), str(repo)]       # tooling moved to src/
    from distributor_lookup import api_keys, farnell, jlc, mouser
    keys = api_keys()
    rows = list(csv.DictReader(open(a.csv, encoding="utf-8")))
    for r in rows:
        mpn = (r.get("MPN") or "").strip()
        if not mpn: continue
        for dist, fn, pause in (("Mouser", mouser, 2.1), ("Farnell", farnell, 0.6), ("LCSC", jlc, 0.5)):
            if not keys[dist] or r.get(dist): continue
            try:
                pn, manf, alts = fn(mpn, keys[dist])
            except Exception as e:
                print(f"  {mpn}: {dist} error {e}"); continue
            finally:
                time.sleep(pause)
            print(f"{mpn:28s} {dist:8s} -> {pn or '-'}{'  (alternatives: ' + ', '.join(alts) + ')' if alts else ''}")
            if pn:
                r[dist] = pn
                r["Manufacturer"] = r.get("Manufacturer") or manf
    with open(a.csv, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=COLS, extrasaction="ignore", restval="", lineterminator="\n")
        w.writeheader(); w.writerows(rows)

def cmd_apply(a):
    table = {(r["lib_id"], r["Value"], r["Footprint"]): r for r in csv.DictReader(open(a.csv, encoding="utf-8"))}
    for f in sheets(Path(a.sch)):
        t = f.read_text(encoding="utf-8"); edits = []; n = 0
        for s, e in placed_symbols(t):
            blk = t[s:e]; lid, p, ref = info(blk)
            r = table.get(key(lid, p))
            if not r: continue
            vals = {k: (r.get(k) or "").strip() for k in FIELDS}
            inb = (r.get("in_bom") or "").strip().lower()
            new = set_fields(blk, vals, None if inb not in ("yes", "no") else inb == "yes")
            if new != blk: edits.append((s, e, new)); n += 1
        for s, e, new in sorted(edits, key=lambda x: x[0], reverse=True):
            t = t[:s] + new + t[e:]
        if edits:
            f.with_suffix(f.suffix + ".bak").write_text(f.read_text(encoding="utf-8"), encoding="utf-8")
            f.write_text(t, encoding="utf-8")
        print(f"{f.name}: {n} symbol(s) updated")

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("template", "apply"):
        s = sub.add_parser(c); s.add_argument("sch"); s.add_argument("--csv", default="generic_parts.csv")
    s = sub.add_parser("lookup"); s.add_argument("--csv", default="generic_parts.csv")
    s.add_argument("--repo", default="~/Libs/electronicsComponents")
    a = ap.parse_args()
    {"template": cmd_template, "lookup": cmd_lookup, "apply": cmd_apply}[a.cmd](a)
