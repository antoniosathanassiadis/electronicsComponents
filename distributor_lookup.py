#!/usr/bin/env python3
"""
Fill the Farnell and Mouser columns of list_of_components.csv from the MPN
column, using the distributors' official APIs.

    export MOUSER_API_KEY=...    # https://www.mouser.de/api-search/
    export FARNELL_API_KEY=...   # https://partner.element14.com
    pipenv run python distributor_lookup.py              # only empty cells
    pipenv run python distributor_lookup.py --overwrite  # re-query everything
    pipenv run python distributor_lookup.py TL071H LM393 # only these symbols

Mouser part numbers are identical on mouser.de and mouser.com. Farnell order
codes are queried for the de.farnell.com store. Only exact MPN matches are
written. With several Farnell SKUs the cut-tape one is preferred (no "RL"
re-reel suffix, smallest minimum order); the alternatives are reported.
When nothing matches, similar parts from a keyword search are listed as
hints - they are never written to the CSV.
"""
import argparse
import csv
import os
import sys
import time

import requests


class AuthError(Exception):
    pass

from build_kicad_libs import PARTS_CSV

FARNELL_STORE = "de.farnell.com"


def _mouser_post(path: str, body: dict, key: str) -> list[dict]:
    r = requests.post(f"https://api.mouser.com/api/v1/search/{path}",
                      params={"apiKey": key}, json=body, timeout=20)
    r.raise_for_status()
    data = r.json()
    if data.get("Errors"):
        msgs = "; ".join(f"{e.get('PropertyName')}: {e.get('Message')}" for e in data["Errors"])
        if any(e.get("PropertyName") == "API Key" for e in data["Errors"]):
            raise AuthError(msgs)
        raise RuntimeError(msgs)
    return (data.get("SearchResults") or {}).get("Parts") or []


def mouser(mpn: str, key: str) -> tuple[str, str, list[str]]:
    parts = _mouser_post("partnumber", {"SearchByPartRequest": {
        "mouserPartNumber": mpn, "partSearchOptions": "Exact"}}, key)
    hits = [p for p in parts if p.get("ManufacturerPartNumber", "").upper() == mpn.upper()]
    if not hits:
        return "", "", []
    return (hits[0].get("MouserPartNumber", ""), hits[0].get("Manufacturer", ""),
            [p.get("MouserPartNumber", "") for p in hits[1:]])


def mouser_candidates(mpn: str, key: str) -> list[str]:
    parts = _mouser_post("keyword", {"SearchByKeywordRequest": {
        "keyword": mpn, "records": 5}}, key)
    return [f"{p.get('ManufacturerPartNumber')} -> {p.get('MouserPartNumber')}" for p in parts]


def _farnell_get(term: str, key: str, n: int, group: str = "medium",
                 extra: dict | None = None) -> list[dict]:
    r = requests.get("https://api.element14.com/catalog/products", params={
        "term": term,
        "storeInfo.id": FARNELL_STORE,
        "resultsSettings.offset": 0,
        "resultsSettings.numberOfResults": n,
        "resultsSettings.responseGroup": group,
        "callInfo.responseDataFormat": "json",
        "callInfo.apiKey": key, **(extra or {})}, timeout=20)
    if r.status_code in (401, 403):
        raise AuthError(f"HTTP {r.status_code} - key invalid, not yet activated, or not enabled for Product Search")
    r.raise_for_status()
    ret = next((v for v in r.json().values() if isinstance(v, dict)), {})
    return ret.get("products") or []


def _moq(p: dict) -> int:
    try:
        return int(p.get("translatedMinimumOrderQuality") or 10**9)  # sic, API spelling
    except (TypeError, ValueError):
        return 10**9


def farnell(mpn: str, key: str) -> tuple[str, str, list[str]]:
    hits = [p for p in _farnell_get(f"manuPartNum:{mpn}", key, 10)
            if p.get("translatedManufacturerPartNumber", "").upper() == mpn.upper()]
    if not hits:
        return "", "", []
    # prefer cut tape: no "RL" (re-reel, reeling fee), then smallest minimum order
    hits.sort(key=lambda p: (p.get("sku", "").upper().endswith("RL"), _moq(p)))
    return (hits[0].get("sku", ""), hits[0].get("brandName", ""),
            [f"{p.get('sku')} (MOQ {_moq(p) if _moq(p) < 10**9 else '?'})" for p in hits[1:]])


def farnell_candidates(mpn: str, key: str) -> list[str]:
    return [f"{p.get('translatedManufacturerPartNumber')} -> {p.get('sku')}"
            for p in _farnell_get(f"any:{mpn}", key, 5)]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("symbols", nargs="*", help="limit to these symbols")
    ap.add_argument("--overwrite", action="store_true", help="re-query filled cells too")
    args = ap.parse_args()

    keys = {"Mouser": os.environ.get("MOUSER_API_KEY"),
            "Farnell": os.environ.get("FARNELL_API_KEY")}
    lookups = {"Mouser": (mouser, mouser_candidates, 2.1),      # Mouser: max. 30 requests/min
               "Farnell": (farnell, farnell_candidates, 0.6)}   # element14: max. 2 requests/s
    for dist, k in keys.items():
        if k and k.strip(". ") == "":
            sys.exit(f"{dist.upper()}_API_KEY is a placeholder - set your real key")
    if not any(keys.values()):
        sys.exit("set MOUSER_API_KEY and/or FARNELL_API_KEY")

    with PARTS_CSV.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        fields, rows = reader.fieldnames, list(reader)

    report = []
    try:
        for row in rows:
            mpn = (row.get("MPN") or "").strip()
            if not mpn or (args.symbols and row["symbol"] not in args.symbols):
                continue
            for dist, (fn, cand_fn, pause) in lookups.items():
                if not keys[dist] or (row.get(dist) and not args.overwrite):
                    continue
                try:
                    pn, manf, alts = fn(mpn, keys[dist])
                except AuthError as e:
                    report.append(f"{dist}: authentication failed ({e}) - skipped all {dist} lookups")
                    keys[dist] = None
                    continue
                except Exception as e:                   # keep going, report at the end
                    report.append(f"{row['symbol']}: {dist} error: {e}")
                    continue
                finally:
                    time.sleep(pause)
                print(f"{row['symbol']:32s} {dist:8s} {mpn:28s} -> {pn or '-'}")
                if not pn:
                    msg = f"{row['symbol']}: {mpn} not found at {dist}"
                    try:
                        cands = cand_fn(mpn, keys[dist])
                        time.sleep(pause)
                    except Exception:
                        cands = []
                    msg += ("\n      similar: " + "\n               ".join(cands)) if cands \
                        else " (no similar parts either - probably not stocked)"
                    report.append(msg)
                    continue
                row[dist] = pn
                if not (row.get("Manufacturer") or "").strip():
                    row["Manufacturer"] = manf
                if alts:
                    report.append(f"{row['symbol']}: {dist} {mpn} -> took {pn}, alternatives: {', '.join(alts)}")
    finally:                                            # Ctrl-C still saves progress
        with PARTS_CSV.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=fields, restval="", lineterminator="\n")
            w.writeheader()
            w.writerows(rows)

    if report:
        print("\nCheck by hand:\n  " + "\n  ".join(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
