#!/usr/bin/env python3
"""
stock_report.py - live stock, lead time, price, lifecycle status and
alternative parts for every part in list_of_components.csv and
default_parts.csv that has a Mouser, Farnell or LCSC order code.
Normally run through ./parts stock.

    pipenv run python stock_report.py                        # all parts, qty 1
    pipenv run python stock_report.py --qty 50               # need 50 of each
    pipenv run python stock_report.py --qty 10 TL071H R_10k_0603
    pipenv run python stock_report.py --alternatives all

Results go to build/stock_report.csv and, unless --no-csv, into extra columns
of the two CSVs (with a stock_checked date). They never reach the KiCad
symbols: the build only writes Manufacturer / MPN / Farnell / Mouser / LCSC.

"Ships now" lists the sources that have the requested quantity today:
Mouser stock on hand, Farnell stock in the Liege (EU) warehouse with lead
time 0, LCSC stock (ships from China; same stock JLCPCB assembles from).
Express delivery is chosen at checkout and only helps if a part ships now.

Alternatives (default: only for parts that cannot ship now or are flagged
end-of-life) come from Mouser's suggested replacement and an in-stock search
on the part family (TL071HIDR -> TL071). Set a "family" column where the
guess is poor. Alternatives are hints: check package, pinout and specs.
"""
import argparse
import os
import re
import sys
import time
from datetime import date
from pathlib import Path

from build_kicad_libs import DEFAULTS_CSV, PARTS_CSV, ROOT, read_csv, write_csv
from distributor_lookup import (PAUSE, AuthError, _farnell_get, _int, api_keys, jlc_basic,
                                jlc_stock, jlc_tier,
                                jlc_code, jlc_price, jlc_search, mouser_keyword, _mouser_post)

OUT = ROOT / "build" / "stock_report.csv"
EOL_RE = re.compile(r"end.of.life|\beol\b|obsolete|discontinu|not recommended|nrnd|no.longer", re.I)
CSV_COLUMNS = ["stock_checked", "stock_qty", "ships_now", "lifecycle",
               "Mouser_stock", "Mouser_lead", "Mouser_next_delivery", "Mouser_price_1",
               "Farnell_EU_now", "Farnell_total", "Farnell_lead", "Farnell_price_1",
               "LCSC_stock", "LCSC_basic", "LCSC_price_1", "alternatives"]


# ------------------------------------------------------------------ lookups
def mouser_info(pn: str, key: str) -> dict | None:
    parts = _mouser_post("partnumber", {"SearchByPartRequest": {
        "mouserPartNumber": pn, "partSearchOptions": "Exact"}}, key)
    p = next((x for x in parts if x.get("MouserPartNumber", "").upper() == pn.upper()), None)
    if not p:
        return None
    on_order = [o for o in (p.get("AvailabilityOnOrder") or []) if o.get("Date")]
    nxt = min(on_order, key=lambda o: o["Date"]) if on_order else None
    breaks = p.get("PriceBreaks") or []
    status = p.get("LifecycleStatus") or ""
    if str(p.get("IsDiscontinued")).lower() == "true":
        status = status or "Discontinued"
    return {"now": _int(p.get("AvailabilityInStock") or p.get("Availability")),
            "lead": p.get("LeadTime") or "",
            "next": f"{_int(nxt.get('Quantity'))} on {nxt['Date'][:10]}" if nxt else "",
            "price": breaks[0].get("Price", "") if breaks else "",
            "status": status,
            "replacement": p.get("SuggestedReplacement") or ""}


def farnell_info(sku: str, key: str) -> dict | None:
    prods = _farnell_get(f"id:{sku}", key, 1, group="large")
    if not prods:
        return None
    p = prods[0]
    st = p.get("stock") or {}
    regions = st.get("regionalBreakdown") or []
    if regions:
        eu_now = sum(_int(r.get("level")) for r in regions
                     if str(r.get("warehouse", "")).lower().startswith("liege")
                     and _int(r.get("leastLeadTime")) == 0)
    else:
        eu_now = _int(st.get("level")) if _int(st.get("leastLeadTime")) == 0 else 0
    prices = p.get("prices") or []
    lead = _int(st.get("leastLeadTime"))
    return {"now": eu_now, "total": _int(st.get("level")),
            "lead": f"{lead} days" if lead else "",
            "price": prices[0].get("cost", "") if prices else "",
            "status": p.get("productStatus") or ""}


def lcsc_info(code: str, key=None) -> dict | None:
    c = next((c for c in jlc_search(code, 5) if jlc_code(c).upper() == code.upper()), None)
    if not c:
        return None
    # stock None = unknown (jlcsearch reports null for many basic parts)
    return {"now": jlc_stock(c), "price": jlc_price(c),
            "basic": jlc_tier(c) or "extended", "status": ""}


def family(row: dict) -> str:
    if (row.get("family") or "").strip():
        return row["family"].strip()
    core = re.split(r"[-,#/]", row["MPN"].strip().upper())[0]
    core = re.sub(r"Q1$", "", core)                  # automotive grade
    core = re.sub(r"^SN(?=\d)", "", core)            # TI prefix on logic
    stripped = re.sub(r"[A-Z]+$", "", core)          # package / temp / reel suffix
    return stripped if len(stripped) >= 4 else core


def alternatives(row: dict, qty: int, keys: dict, mouser_repl: str) -> list[str]:
    term, own = family(row), row["MPN"].strip().upper()
    found: dict[str, str] = {}

    def add(mpn: str, txt: str, manf: str = "") -> None:
        k = mpn.upper()
        if k == own:
            return
        found[k] = f"{found[k]}; {txt}" if k in found else f"{manf} {mpn}: {txt}".strip()

    if mouser_repl:
        found[mouser_repl.upper()] = f"{mouser_repl} (Mouser suggested replacement)"
    if keys.get("Mouser"):
        parts = mouser_keyword(term, keys["Mouser"], 20, in_stock=True)
        time.sleep(PAUSE["Mouser"])
        for p in sorted(parts, key=lambda p: -_int(p.get("AvailabilityInStock"))):
            n = _int(p.get("AvailabilityInStock"))
            if n >= qty:
                add(p.get("ManufacturerPartNumber", ""),
                    f"Mouser {p.get('MouserPartNumber')} ({n})", p.get("Manufacturer", ""))
    if keys.get("Farnell"):
        prods = _farnell_get(f"any:{term}", keys["Farnell"], 20, group="medium",
                             extra={"resultsSettings.refinements.filters": "inStock"})
        time.sleep(PAUSE["Farnell"])
        for p in prods:
            st = p.get("stock") or {}
            n = _int(st.get("level"))
            if n >= qty and _int(st.get("leastLeadTime")) == 0:
                add(p.get("translatedManufacturerPartNumber", ""),
                    f"Farnell {p.get('sku')} ({n})", p.get("brandName", ""))
    if keys.get("LCSC"):
        for c in jlc_search(term, 20):
            n = jlc_stock(c)
            if n is None or n >= qty:
                add(str(c.get("mfr", "")), f"LCSC {jlc_code(c)} ({'?' if n is None else n}"
                    f"{', ' + jlc_tier(c) if jlc_tier(c) else ''})")
        time.sleep(PAUSE["LCSC"])
    return list(found.values())[:8]


# --------------------------------------------------------------------- main
def check(row: dict, args, keys: dict, problems: list[str]) -> dict | None:
    res: dict[str, dict | None] = {}
    for dist, fn in (("Mouser", mouser_info), ("Farnell", farnell_info), ("LCSC", lcsc_info)):
        pn = (row.get(dist) or "").strip()
        if not (pn and keys.get(dist)):
            res[dist] = None
            continue
        try:
            res[dist] = fn(pn, keys[dist])
        except AuthError as e:
            sys.exit(f"{dist}: authentication failed ({e})")
        except Exception as e:
            problems.append(f"{row['symbol']}: {dist} error: {e}")
            res[dist] = None
        time.sleep(PAUSE[dist])
    m, f, j = res["Mouser"], res["Farnell"], res["LCSC"]
    mpn = row.get("MPN", "")
    ships = [d for d, r in res.items() if r and (r["now"] or 0) >= args.qty]
    if j and j["now"] is None and j["basic"] in ("basic", "preferred"):
        ships.append("LCSC?")                    # stock unknown, but a JLCPCB basic part
    status = "; ".join(sorted({s for s in ((m or {}).get("status"), (f or {}).get("status")) if s}))
    eol = bool(EOL_RE.search(status))
    alts = []
    if mpn and (args.alternatives == "all" or (args.alternatives == "auto" and (not ships or eol))):
        try:
            alts = alternatives(row, args.qty, keys, (m or {}).get("replacement", ""))
        except Exception as e:
            problems.append(f"{row['symbol']}: alternative search failed: {e}")

    flag = "+".join(ships) if ships else "NO"
    print(f"{row['symbol'][:28]:28s} {mpn[:22]:22s} "
          f"{(m or {}).get('now', '-')!s:>9s} {(f or {}).get('now', '-')!s:>9s} "
          f"{('-' if not j else '?' if j['now'] is None else j['now'])!s:>9s}  {flag}{'  [' + status + ']' if eol else ''}")
    if not (m or f or j):
        problems.append(f"{row['symbol']}: no data from any distributor, CSV row left unchanged")
        return None
    if (not ships or eol) and alts:
        problems.append(f"{row['symbol']} ({mpn}) alternatives:\n      " + "\n      ".join(alts))
    elif not ships:
        problems.append(f"{row['symbol']} ({mpn}): cannot ship {args.qty} now, no in-stock alternative found")
    return {"symbol": row["symbol"], "MPN": mpn,
            "stock_checked": date.today().isoformat(), "stock_qty": args.qty,
            "ships_now": flag, "lifecycle": status,
            "Mouser": row.get("Mouser", ""), "Mouser_stock": (m or {}).get("now", ""),
            "Mouser_lead": (m or {}).get("lead", ""), "Mouser_next_delivery": (m or {}).get("next", ""),
            "Mouser_price_1": (m or {}).get("price", ""),
            "Farnell": row.get("Farnell", ""), "Farnell_EU_now": (f or {}).get("now", ""),
            "Farnell_total": (f or {}).get("total", ""), "Farnell_lead": (f or {}).get("lead", ""),
            "Farnell_price_1": (f or {}).get("price", ""),
            "LCSC": row.get("LCSC", ""), "LCSC_stock": (j or {}).get("now", ""),
            "LCSC_basic": (j or {}).get("basic", ""), "LCSC_price_1": (j or {}).get("price", ""),
            "alternatives": " | ".join(alts)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("symbols", nargs="*", help="limit to these symbols")
    ap.add_argument("--qty", type=int, default=1, help="quantity needed per part (default 1)")
    ap.add_argument("--alternatives", choices=["auto", "all", "none"], default="auto")
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--no-csv", action="store_true",
                    help="do not write the results into the parts CSVs")
    args = ap.parse_args(argv)
    keys = api_keys()

    files = {p: read_csv(p) for p in (PARTS_CSV, DEFAULTS_CSV)}
    out: list[dict] = []
    problems: list[str] = []
    print(f"{'symbol':28s} {'MPN':22s} {'Mouser':>9s} {'FarnellEU':>9s} {'LCSC':>9s}  ships now")
    try:
        for path, (_, rows) in files.items():
            for row in rows:
                if not any((row.get(d) or "").strip() for d in ("Mouser", "Farnell", "LCSC")):
                    continue
                if args.symbols and row.get("symbol") not in args.symbols:
                    continue
                r = check(row, args, keys, problems)
                if r:
                    out.append(r)
                    if not args.no_csv:
                        row.update({c: r.get(c, "") for c in CSV_COLUMNS})
    finally:                     # Ctrl-C still writes what was fetched so far
        os.makedirs(os.path.dirname(args.out), exist_ok=True)
        if out:
            write_csv(Path(args.out), list(out[0]), out)
        if not args.no_csv and out:
            for path, (fields, rows) in files.items():
                if rows:
                    write_csv(path, fields + [c for c in CSV_COLUMNS if c not in fields], rows)
        print(f"\n{len(out)} part(s) -> {args.out}"
              + ("" if args.no_csv else " and the parts CSVs"))
        if problems:
            print("\nNeeds attention:\n  " + "\n  ".join(problems))
    return 0


if __name__ == "__main__":
    sys.exit(main())
