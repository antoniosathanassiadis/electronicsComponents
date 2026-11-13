#!/usr/bin/env python3
"""
stock_report.py - live stock, lead time, price, lifecycle status and
alternative parts for every row of list_of_components.csv that has a
Mouser or Farnell order number.

Volatile data: written to build/stock_report.csv, never into the symbols.

    pipenv run python stock_report.py                        # all parts, qty 1
    pipenv run python stock_report.py --qty 50               # need 50 of each
    pipenv run python stock_report.py --qty 10 TL071H OPA197IDGKR
    pipenv run python stock_report.py --alternatives all     # alternatives for every part

"Ships now" = Mouser stock on hand, or Farnell stock in the Liege (EU)
warehouse with lead time 0. Neither API exposes shipping options: express
delivery is chosen at checkout and only helps if the part ships now.

Alternatives (default: only for parts that cannot ship now in the requested
quantity or are flagged end-of-life) come from Mouser's suggested replacement
and an in-stock keyword search on the part family. The family is derived
from the MPN (TL071HIDR -> TL071, SN74LVC1G79DBVR -> 74LVC1G79); put an
explicit search term into an optional "family" column of the CSV where the
guess is poor. Alternatives are hints: check package, pinout and specs.
"""
import argparse
import csv
import os
import re
import sys
import time

from build_kicad_libs import PARTS_CSV, ROOT
from distributor_lookup import AuthError, _farnell_get, _mouser_post

OUT = ROOT / "build" / "stock_report.csv"
EOL_RE = re.compile(r"end.of.life|\beol\b|obsolete|discontinu|not recommended|nrnd|no.longer", re.I)
PAUSE = {"Mouser": 2.1, "Farnell": 0.6}          # API rate limits


def _int(v) -> int:
    m = re.search(r"\d[\d.,]*", str(v or ""))
    return int(re.sub(r"[.,]", "", m.group())) if m else 0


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
    return {"now": eu_now,
            "total": _int(st.get("level")),
            "lead": f"{lead} days" if lead else "",
            "price": prices[0].get("cost", "") if prices else "",
            "status": p.get("productStatus") or ""}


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
    if mouser_repl:
        found[mouser_repl.upper()] = f"{mouser_repl} (Mouser suggested replacement)"
    if keys.get("Mouser"):
        parts = _mouser_post("keyword", {"SearchByKeywordRequest": {
            "keyword": term, "records": 20, "startingRecord": 0,
            "searchOptions": "InStock"}}, keys["Mouser"])
        time.sleep(PAUSE["Mouser"])
        for p in sorted(parts, key=lambda p: -_int(p.get("AvailabilityInStock"))):
            mpn, n = p.get("ManufacturerPartNumber", ""), _int(p.get("AvailabilityInStock"))
            if mpn.upper() != own and n >= qty and mpn.upper() not in found:
                found[mpn.upper()] = f"{p.get('Manufacturer')} {mpn}: Mouser {p.get('MouserPartNumber')}, {n} in stock"
    if keys.get("Farnell"):
        prods = _farnell_get(f"any:{term}", keys["Farnell"], 20, group="medium",
                             extra={"resultsSettings.refinements.filters": "inStock"})
        time.sleep(PAUSE["Farnell"])
        for p in prods:
            mpn = p.get("translatedManufacturerPartNumber", "")
            st = p.get("stock") or {}
            n = _int(st.get("level"))
            if mpn.upper() == own or n < qty or _int(st.get("leastLeadTime")) != 0:
                continue
            txt = f"Farnell {p.get('sku')}, {n} in stock"
            found[mpn.upper()] = (found[mpn.upper()] + "; " + txt) if mpn.upper() in found \
                else f"{p.get('brandName')} {mpn}: {txt}"
    return list(found.values())[:6]


# --------------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("symbols", nargs="*", help="limit to these symbols")
    ap.add_argument("--qty", type=int, default=1, help="quantity needed per part (default 1)")
    ap.add_argument("--alternatives", choices=["auto", "all", "none"], default="auto")
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args()

    keys = {"Mouser": os.environ.get("MOUSER_API_KEY"), "Farnell": os.environ.get("FARNELL_API_KEY")}
    if not any(keys.values()):
        sys.exit("set MOUSER_API_KEY and/or FARNELL_API_KEY")

    with PARTS_CSV.open(newline="", encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f)
                if (r.get("Mouser") or r.get("Farnell"))
                and (not args.symbols or r["symbol"] in args.symbols)]

    out, problems = [], []
    print(f"{'symbol':30s} {'MPN':22s} {'Mouser now':>10s} {'Farnell EU':>10s}  ships now")
    for row in rows:
        mpn = row.get("MPN", "")
        m = f = None
        for dist, pn, fn in (("Mouser", row.get("Mouser"), mouser_info),
                             ("Farnell", row.get("Farnell"), farnell_info)):
            if not (pn and keys[dist]):
                continue
            try:
                res = fn(pn.strip(), keys[dist])
            except AuthError as e:
                sys.exit(f"{dist}: authentication failed ({e})")
            except Exception as e:
                problems.append(f"{row['symbol']}: {dist} error: {e}")
                res = None
            time.sleep(PAUSE[dist])
            if dist == "Mouser":
                m = res
            else:
                f = res

        ships = [d for d, r in (("Mouser", m), ("Farnell", f)) if r and r["now"] >= args.qty]
        status = "; ".join(s for s in {(m or {}).get("status", ""), (f or {}).get("status", "")} if s)
        eol = bool(EOL_RE.search(status))
        alts = []
        if args.alternatives == "all" or (args.alternatives == "auto" and (not ships or eol)):
            try:
                alts = alternatives(row, args.qty, keys, (m or {}).get("replacement", ""))
            except Exception as e:
                problems.append(f"{row['symbol']}: alternative search failed: {e}")

        flag = "+".join(ships) if ships else "NO"
        print(f"{row['symbol'][:30]:30s} {mpn[:22]:22s} "
              f"{(m or {}).get('now', '-')!s:>10s} {(f or {}).get('now', '-')!s:>10s}  "
              f"{flag}{'  [' + status + ']' if eol else ''}")
        out.append({
            "symbol": row["symbol"], "MPN": mpn, "qty": args.qty, "ships_now": flag, "lifecycle": status,
            "Mouser": row.get("Mouser", ""), "Mouser_stock": (m or {}).get("now", ""),
            "Mouser_lead": (m or {}).get("lead", ""), "Mouser_next_delivery": (m or {}).get("next", ""),
            "Mouser_price_1": (m or {}).get("price", ""),
            "Farnell": row.get("Farnell", ""), "Farnell_EU_now": (f or {}).get("now", ""),
            "Farnell_total": (f or {}).get("total", ""), "Farnell_lead": (f or {}).get("lead", ""),
            "Farnell_price_1": (f or {}).get("price", ""),
            "alternatives": " | ".join(alts)})
        if (not ships or eol) and alts:
            problems.append(f"{row['symbol']} ({mpn}) alternatives:\n      " + "\n      ".join(alts))
        elif not ships:
            problems.append(f"{row['symbol']} ({mpn}): cannot ship {args.qty} now, no in-stock alternative found")

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", newline="", encoding="utf-8") as fh:
        if out:
            w = csv.DictWriter(fh, fieldnames=list(out[0]), lineterminator="\n")
            w.writeheader()
            w.writerows(out)
    print(f"\n{len(out)} part(s) -> {args.out}")
    if problems:
        print("\nNeeds attention:\n  " + "\n  ".join(problems))
    return 0


if __name__ == "__main__":
    sys.exit(main())
