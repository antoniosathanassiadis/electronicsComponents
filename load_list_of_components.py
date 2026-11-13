#!/usr/bin/env python3
"""
Maintain list_of_components.csv - one row per symbol, the single source of
truth for ordering data. build_kicad_libs.py writes its Manufacturer / MPN /
Farnell / Mouser columns into the symbols.

Safe to re-run at any time:
  * values already in the CSV are never overwritten
  * new symbols are appended
  * empty cells are seeded from fields the vendor export already carries
    (SamacSys "Manufacturer_Part_Number", "Mouser Part Number", ...) and
    from the symbol's Description
  * rows whose symbol disappeared (renamed?) are kept if they hold data, so
    nothing is lost silently, and reported
  * extra columns you add by hand are preserved

    python3 load_list_of_components.py
"""
import csv

from build_kicad_libs import (FIELD_ALIASES, ORDER_FIELDS, PARTS_CSV, PROP_RE,
                              VENDORED_STOCK, child_spans, discover, symbol_name,
                              top_level_blocks)

COLUMNS = ["symbol", "category", "directory", *ORDER_FIELDS, "description"]


def unescape(s: str) -> str:
    return s.replace('\\"', '"').replace("\\\\", "\\")


def scan() -> dict[str, dict[str, str]]:
    found: dict[str, dict[str, str]] = {}
    for part in discover():
        for symfile in part.syms:
            if symfile.name in VENDORED_STOCK:
                continue
            text = symfile.read_text(encoding="utf-8", errors="replace")
            for blk in top_level_blocks(text):
                if not blk.lstrip().startswith("(symbol"):
                    continue
                name = symbol_name(blk)
                if not name or name in found:
                    continue
                props = {}
                for a, _ in child_spans(blk):
                    m = PROP_RE.match(blk, a)
                    if m:
                        props[m.group(1)] = unescape(m.group(2)).strip()
                row = {"symbol": name, "category": part.category, "directory": part.rel}
                for field, aliases in FIELD_ALIASES.items():
                    row[field] = next((props[a] for a in aliases
                                       if props.get(a) not in (None, "", "~")), "")
                row["description"] = props.get("Description", "")
                found[name] = row
    return found


def main() -> None:
    old: dict[str, dict[str, str]] = {}
    extra: list[str] = []
    if PARTS_CSV.exists():
        with PARTS_CSV.open(newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            extra = [c for c in (reader.fieldnames or []) if c not in COLUMNS and c != "name"]
            for r in reader:
                key = (r.get("symbol") or r.get("name") or "").strip()  # "name" = old layout
                if key:
                    old[key] = r

    found = scan()
    rows, seeded = [], 0
    for name, new in found.items():
        row = dict(old.get(name, {}))
        row.update(symbol=name, category=new["category"], directory=new["directory"])
        for col in [*ORDER_FIELDS, "description"]:
            if not (row.get(col) or "").strip() and new[col]:
                row[col] = new[col]
                seeded += 1
        rows.append(row)

    orphans = [r for k, r in old.items() if k not in found
               and any((r.get(c) or "").strip() for c in ORDER_FIELDS)]
    for r in orphans:
        r["symbol"] = (r.get("symbol") or r.get("name") or "").strip()
    rows.sort(key=lambda r: (r.get("category", ""), r["symbol"].lower()))
    rows += orphans

    with PARTS_CSV.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS + extra, extrasaction="ignore", restval="",
                           lineterminator="\n")
        w.writeheader()
        w.writerows(rows)

    missing = [r["symbol"] for r in rows if not (r.get("MPN") or "").strip()]
    print(f"{len(found)} symbols -> {PARTS_CSV.name}, {seeded} empty cell(s) seeded from symbol fields")
    if missing:
        print(f"{len(missing)} without MPN: {', '.join(missing)}")
    for r in orphans:
        print(f"  kept orphan row '{r['symbol']}' (symbol no longer exists - move its data, then delete it)")


if __name__ == "__main__":
    main()
