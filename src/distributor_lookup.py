#!/usr/bin/env python3
"""
Distributor access (Mouser, Farnell, JLCPCB/LCSC) and the order-code filler.

Fills empty Mouser / Farnell / LCSC cells of list_of_components.csv and
default_parts.csv from the MPN column. Normally run through ./parts:

    ./parts update                      # includes this step
    pipenv run python distributor_lookup.py              # only empty cells
    pipenv run python distributor_lookup.py --overwrite  # re-query everything
    pipenv run python distributor_lookup.py TL071H R_10k_0603   # only these

Keys: MOUSER_API_KEY, FARNELL_API_KEY in the environment or in .env.
LCSC: the official LCSC API when LCSC_API_KEY and LCSC_API_SECRET are set
(apply at https://www.lcsc.com/agent/apply), otherwise LCSC's public website
endpoints (no key, unofficial). JLCPCB basic/preferred tiers and the R/C
tables come from the free jlcsearch community API.

Mouser numbers are the same on mouser.de and mouser.com; Farnell codes are
queried for de.farnell.com. Only exact MPN matches are written. Farnell:
cut tape preferred (no "RL" re-reel suffix, smallest MOQ). LCSC: JLCPCB
"basic" parts preferred (no assembly setup fee), then highest stock.
"""
import argparse
import hashlib
import json
import os
import random
import re
import string
import sys
import time
import urllib.parse
from pathlib import Path

import requests

from build_kicad_libs import DEFAULTS_CSV, ORDER_FIELDS, PARTS_CSV, ROOT, read_csv, write_csv

FARNELL_STORE = "de.farnell.com"
JLC_SEARCH = "https://jlcsearch.tscircuit.com/api/search"
PAUSE = {"Mouser": 2.1, "Farnell": 0.6, "LCSC": 0.5}    # API rate limits
HEADERS = {"User-Agent": "electronicsComponents/1.0 (KiCad library tooling)"}


class AuthError(Exception):
    pass


def load_env() -> None:
    """Read KEY=value lines (optionally 'export KEY=...') from .env into os.environ."""
    f = ROOT / ".env"
    if not f.exists():
        return
    for line in f.read_text(encoding="utf-8").splitlines():
        m = re.match(r"""^\s*(?:export\s+)?([A-Za-z_]\w*)\s*=\s*(['"]?)(.*?)\2\s*(?:#.*)?$""", line)
        if m and m.group(1) not in os.environ:
            os.environ[m.group(1)] = m.group(3)


def api_keys() -> dict[str, str | None]:
    load_env()
    keys = {"Mouser": os.environ.get("MOUSER_API_KEY"),
            "Farnell": os.environ.get("FARNELL_API_KEY"),
            "LCSC": "free"}
    for k in ("Mouser", "Farnell"):
        if keys[k] is not None and keys[k].strip(". …") == "":
            keys[k] = None                          # placeholder "..."
    return keys


def _int(v) -> int:
    m = re.search(r"\d[\d.,]*", str(v if v is not None else ""))
    return int(re.sub(r"[.,]", "", m.group())) if m else 0


# ------------------------------------------------------------------ Mouser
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


def mouser_parts(mpn: str, key: str) -> list[dict]:
    """Full Mouser records whose MPN matches exactly."""
    parts = _mouser_post("partnumber", {"SearchByPartRequest": {
        "mouserPartNumber": mpn, "partSearchOptions": "Exact"}}, key)
    return [p for p in parts if p.get("ManufacturerPartNumber", "").upper() == mpn.upper()]


def mouser(mpn: str, key: str) -> tuple[str, str, list[str]]:
    hits = mouser_parts(mpn, key)
    if not hits:
        return "", "", []
    return (hits[0].get("MouserPartNumber", ""), hits[0].get("Manufacturer", ""),
            [p.get("MouserPartNumber", "") for p in hits[1:]])


def mouser_keyword(q: str, key: str, n: int = 10, in_stock: bool = False) -> list[dict]:
    body = {"keyword": q, "records": n, "startingRecord": 0}
    if in_stock:
        body["searchOptions"] = "InStock"
    return _mouser_post("keyword", {"SearchByKeywordRequest": body}, key)


def mouser_candidates(mpn: str, key: str) -> list[str]:
    return [f"{p.get('ManufacturerPartNumber')} -> {p.get('MouserPartNumber')}"
            for p in mouser_keyword(mpn, key, 5)]


# ----------------------------------------------------------------- Farnell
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
        raise AuthError(f"HTTP {r.status_code} - key invalid, not yet activated, "
                        f"or not enabled for Product Search")
    r.raise_for_status()
    ret = next((v for v in r.json().values() if isinstance(v, dict)), {})
    return ret.get("products") or []


def _moq(p: dict) -> int:
    try:
        return int(p.get("translatedMinimumOrderQuality") or 10**9)  # sic, API spelling
    except (TypeError, ValueError):
        return 10**9


def farnell_parts(mpn: str, key: str, group: str = "medium") -> list[dict]:
    """Farnell records whose MPN matches exactly, cut tape first."""
    hits = [p for p in _farnell_get(f"manuPartNum:{mpn}", key, 10, group)
            if p.get("translatedManufacturerPartNumber", "").upper() == mpn.upper()]
    hits.sort(key=lambda p: (p.get("sku", "").upper().endswith("RL"), _moq(p)))
    return hits


def farnell(mpn: str, key: str) -> tuple[str, str, list[str]]:
    hits = farnell_parts(mpn, key)
    if not hits:
        return "", "", []
    return (hits[0].get("sku", ""), hits[0].get("brandName", ""),
            [f"{p.get('sku')} (MOQ {_moq(p) if _moq(p) < 10**9 else '?'})" for p in hits[1:]])


def farnell_candidates(mpn: str, key: str) -> list[str]:
    return [f"{p.get('translatedManufacturerPartNumber')} -> {p.get('sku')}"
            for p in _farnell_get(f"any:{mpn}", key, 5)]


# ------------------------------------------------------------ JLCPCB / LCSC
def jlc_search(q: str, limit: int = 20, **filters) -> list[dict]:
    """Full-text search. Server-side filters: package="0603", is_basic="true",
    is_preferred="true". NOTE: jlcsearch's text search only returns parts with
    stock > 0, and many basic parts have stock = null there - use
    jlc_category() for resistors/capacitors, or an exact C-number."""
    r = requests.get(JLC_SEARCH, params={"q": q, "limit": limit, "full": "true", **filters},
                     headers=HEADERS, timeout=20)
    r.raise_for_status()
    return r.json().get("components") or []


SI = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3, "": 1.0,
      "R": 1.0, "r": 1.0, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9}


def si_value(v: str) -> float | None:
    """'4k7' -> 4700, '100n' / '100nF' -> 1e-7, '10R' -> 10, '1M' -> 1e6."""
    s = re.sub(r"(?i)(ohms?|Ω|F|H)$", "", v.strip().replace(" ", ""))
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([pnuµmkKMGRr]?)(\d*)", s)
    if not m:
        return None
    a, unit, frac = m.groups()
    return float(f"{a}.{frac}" if frac else a) * SI[unit]


def jlc_category(table: str, **params) -> list[dict]:
    """jlcsearch category list (e.g. table='capacitors', package='0603',
    capacitance=1e-7, is_basic='true'). Values are numeric in base units
    (ohm, farad); at most 100 rows, sorted by stock."""
    r = requests.get(f"https://jlcsearch.tscircuit.com/{table}/list.json",
                     params=params, headers=HEADERS, timeout=20)
    r.raise_for_status()
    return next((v for v in r.json().values() if isinstance(v, list)), [])


def jlc_code(c: dict) -> str:
    n = str(c.get("lcsc") or "").strip()
    return n if n.upper().startswith("C") else (f"C{n}" if n else "")


def jlc_basic(c: dict) -> bool:
    return str(c.get("is_basic", c.get("basic", ""))).lower() in ("true", "1", "yes")


def jlc_preferred(c: dict) -> bool:
    return str(c.get("is_preferred", "")).lower() in ("true", "1", "yes")


def jlc_tier(c: dict) -> str:
    """'basic' / 'preferred' (both: no JLCPCB assembly setup fee) or ''."""
    return "basic" if jlc_basic(c) else ("preferred" if jlc_preferred(c) else "")


def jlc_stock(c: dict) -> int | None:
    """jlcsearch often reports stock as null, typically for basic parts that
    JLCPCB always keeps - None means unknown, not zero."""
    s = c.get("stock")
    return None if s is None or str(s).strip() == "" else _int(s)


def jlc_rank(c: dict) -> tuple:
    """Sort key: basic, then preferred, then known stock (unknown counts as 0)."""
    return (not jlc_basic(c), not jlc_preferred(c), -(jlc_stock(c) or 0))


def jlc_price(c: dict) -> str:
    p = c.get("price") if c.get("price") not in (None, "") else c.get("price1", "")
    if isinstance(p, list) and p:
        p = p[0].get("price", "") if isinstance(p[0], dict) else p[0]
    return str(p or "")


def jlc_parts(mpn: str) -> list[dict]:
    """JLC records whose MPN matches exactly, basic parts first, then stock."""
    hits = [c for c in jlc_search(mpn) if str(c.get("mfr", "")).upper() == mpn.upper()]
    hits.sort(key=jlc_rank)
    return hits


# ------------------------------------------------------------------- LCSC
LCSC_PUBLIC = "https://wmsc.lcsc.com"
LCSC_PUBLIC_HEADERS = {
    "accept": "application/json, text/plain, */*", "accept-language": "en",
    "content-type": "application/json;charset=UTF-8",
    "origin": "https://www.lcsc.com", "referer": "https://www.lcsc.com/",
    "user-agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"}
_lcsc_last = 0.0


def lcsc_official() -> bool:
    return bool(os.environ.get("LCSC_API_KEY") and os.environ.get("LCSC_API_SECRET"))


def lcsc_source() -> str:
    return "official LCSC API" if lcsc_official() else "LCSC website (public, no key)"


def _lcsc_pace(seconds: float = 1.2) -> None:
    """The public endpoints are unofficial: stay polite."""
    global _lcsc_last
    wait = seconds - (time.monotonic() - _lcsc_last)
    if wait > 0:
        time.sleep(wait)
    _lcsc_last = time.monotonic()


def _lcsc_check(data: dict, where: str) -> dict:
    code = data.get("code")
    if data.get("success") is False or (code is not None and str(code) not in ("200", "0")):
        msg = data.get("msg") or data.get("message") or str(data)[:200]
        if re.search(r"sign|key|auth|nonce|timestamp|permission", str(msg), re.I):
            raise AuthError(f"LCSC: {msg}")
        raise RuntimeError(f"{where}: {msg}")
    return data


def _lcsc_signed_headers(payload: dict) -> dict:
    """Signature as documented at https://www.lcsc.com/agent/authentication."""
    key, secret = os.environ["LCSC_API_KEY"], os.environ["LCSC_API_SECRET"]
    nonce = "".join(random.choices(string.ascii_lowercase + string.digits, k=16))
    ts = str(int(time.time()))

    def conv(v):
        if isinstance(v, dict):
            return json.dumps({k: conv(v[k]) for k in sorted(v)}, separators=(",", ":"),
                              ensure_ascii=False)
        if isinstance(v, list):
            return json.dumps([conv(x) for x in v], separators=(",", ":"), ensure_ascii=False)
        return str(v)

    base = f"key={key}&nonce={nonce}&secret={secret}&timestamp={ts}"
    params = sorted((k, conv(v)) for k, v in payload.items() if v is not None)
    if params:
        base += "&" + "&".join(f"{urllib.parse.quote_plus(k)}={urllib.parse.quote_plus(v)}"
                               for k, v in params)
    return {"key": key, "nonce": nonce, "timestamp": ts,
            "signature": hashlib.sha256(base.encode("utf-8")).hexdigest()}


def _lcsc_official_get(path: str, payload: dict) -> dict:
    base = os.environ.get("LCSC_API_BASE", "https://api.lcsc.com").rstrip("/")
    r = requests.get(base + path, headers=_lcsc_signed_headers(payload), params=payload,
                     timeout=20)
    if r.status_code in (401, 403):
        raise AuthError(f"LCSC: HTTP {r.status_code} - key/secret wrong or API not approved yet")
    r.raise_for_status()
    return _lcsc_check(r.json(), "LCSC API")


def _find_products(obj) -> list[dict]:
    """The product records in any LCSC response shape."""
    if isinstance(obj, dict):
        if "productCode" in obj or "productModel" in obj:
            return [obj]
        for k in ("exactMatchResult", "productList", "dataList", "list", "result", "data"):
            if k in obj:
                found = _find_products(obj[k])
                if found:
                    return found
        for v in obj.values():
            found = _find_products(v)
            if found:
                return found
    elif isinstance(obj, list):
        if obj and all(isinstance(x, dict) and ("productCode" in x or "productModel" in x)
                       for x in obj):
            return obj
        for v in obj:
            found = _find_products(v)
            if found:
                return found
    return []


def lcsc_norm(p: dict) -> dict:
    prices = p.get("productPriceList") or p.get("priceList") or []
    price = ""
    if prices and isinstance(prices[0], dict):
        q = prices[0]
        price = next((q[k] for k in ("discountPrice", "usdPrice", "productPrice",
                                     "currencyPrice", "price") if q.get(k) not in (None, "")), "")
    return {"code": str(p.get("productCode") or ""),
            "mpn": str(p.get("productModel") or p.get("mpn") or ""),
            "manufacturer": str(p.get("brandNameEn") or p.get("manufacturer") or ""),
            "stock": _int(p.get("stockNumber", p.get("stock"))),
            "price": price,
            "package": str(p.get("encapStandard") or ""),
            "description": str(p.get("productIntroEn") or p.get("productDescEn")
                               or p.get("productNameEn") or ""),
            "datasheet": str(p.get("pdfUrl") or ""),
            "moq": _int(p.get("minBuyNumber"))}


def lcsc_keyword(q: str, limit: int = 10) -> list[dict]:
    """LCSC search by LCSC code, MPN or keyword -> normalised records."""
    if lcsc_official():
        data = _lcsc_official_get("/rest/api/agent/product/v1/keywordsearch", {
            "keyword": q, "offset": "1", "limit": str(limit), "returnInformation": "All",
            "currency": "USD", "inStockOnly": "false"})
    else:
        _lcsc_pace()
        r = requests.post(f"{LCSC_PUBLIC}/ftps/wm/search/v3/global", headers=LCSC_PUBLIC_HEADERS,
                          json={"keyword": q, "secondKeyword": "", "brandIdList": [],
                                "catalogIdList": [], "isStock": False, "isAsianBrand": False,
                                "isDeals": False, "isEnvironment": False}, timeout=20)
        r.raise_for_status()
        data = _lcsc_check(r.json(), "LCSC search").get("result") or {}
        if data.get("scene") == "REDIRECT_PRODUCT_DETAIL" and data.get("tipProductDetailUrlVO"):
            one = lcsc_by_code(data["tipProductDetailUrlVO"].get("productCode", ""))
            return [one] if one else []
    return [lcsc_norm(p) for p in _find_products(data)][:limit]


def lcsc_by_code(code: str) -> dict | None:
    """One LCSC part (C-number) with live stock and price."""
    code = code.strip().upper()
    if not code:
        return None
    if lcsc_official():
        return next((p for p in lcsc_keyword(code, 5) if p["code"].upper() == code), None)
    _lcsc_pace()
    r = requests.get(f"{LCSC_PUBLIC}/ftps/wm/product/detail", params={"productCode": code},
                     headers=LCSC_PUBLIC_HEADERS, timeout=20)
    r.raise_for_status()
    found = _find_products(_lcsc_check(r.json(), "LCSC detail").get("result"))
    return lcsc_norm(found[0]) if found else None


def lcsc_by_mpn(mpn: str) -> list[dict]:
    """LCSC parts whose MPN matches exactly, best stock first."""
    hits = [p for p in lcsc_keyword(mpn, 10) if p["mpn"].upper() == mpn.upper()]
    return sorted(hits, key=lambda p: -p["stock"])


def jlc(mpn: str, key: str | None = None) -> tuple[str, str, list[str]]:
    """LCSC code for an MPN: LCSC itself first (finds every part it sells,
    with or without stock), jlcsearch as fallback."""
    try:
        hits = lcsc_by_mpn(mpn)
        if hits:
            return hits[0]["code"], hits[0]["manufacturer"], [h["code"] for h in hits[1:]]
    except AuthError:
        raise
    except Exception:
        pass
    hits = jlc_parts(mpn)
    if not hits:
        return "", "", []
    return jlc_code(hits[0]), "", [jlc_code(c) for c in hits[1:]]


def jlc_candidates(mpn: str, key: str | None = None) -> list[str]:
    return [f"{c.get('mfr')} -> {jlc_code(c)}" for c in jlc_search(mpn, 5)]


LOOKUPS = {"Mouser": (mouser, mouser_candidates),
           "Farnell": (farnell, farnell_candidates),
           "LCSC": (jlc, jlc_candidates)}


# ------------------------------------------------------------- CSV filling
def fill_file(path: Path, args, keys: dict, report: list[str]) -> None:
    fields, rows = read_csv(path)
    if not rows:
        return
    for col in ORDER_FIELDS:                         # older CSVs lack LCSC
        if col not in fields:
            fields.insert(fields.index("Mouser") + 1 if "Mouser" in fields else len(fields), col)
    try:
        for row in rows:
            mpn = (row.get("MPN") or "").strip()
            if not mpn or (args.symbols and row["symbol"] not in args.symbols):
                continue
            for dist, (fn, cand_fn) in LOOKUPS.items():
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
                    time.sleep(PAUSE[dist])
                print(f"{row['symbol']:32s} {dist:8s} {mpn:28s} -> {pn or '-'}")
                if not pn:
                    msg = f"{row['symbol']}: {mpn} not found at {dist}"
                    try:
                        cands = cand_fn(mpn, keys[dist])
                        time.sleep(PAUSE[dist])
                    except Exception:
                        cands = []
                    msg += ("\n      similar: " + "\n               ".join(cands)) if cands \
                        else " (no similar parts either - probably not stocked)"
                    report.append(msg)
                    continue
                row[dist] = pn
                if not (row.get("Manufacturer") or "").strip() and manf:
                    row["Manufacturer"] = manf
                if alts:
                    report.append(f"{row['symbol']}: {dist} {mpn} -> took {pn}, "
                                  f"alternatives: {', '.join(alts)}")
    finally:                                            # Ctrl-C still saves progress
        write_csv(path, fields, rows)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("symbols", nargs="*", help="limit to these symbols")
    ap.add_argument("--overwrite", action="store_true", help="re-query filled cells too")
    ap.add_argument("--no-jlc", action="store_true", help="skip JLCPCB/LCSC")
    args = ap.parse_args()

    keys = api_keys()
    if args.no_jlc:
        keys["LCSC"] = None
    for dist in ("Mouser", "Farnell"):
        if not keys[dist]:
            print(f"(no {dist.upper()}_API_KEY - {dist} skipped)")

    report: list[str] = []
    for path in (PARTS_CSV, DEFAULTS_CSV):
        fill_file(path, args, keys, report)
    if report:
        print("\nCheck by hand:\n  " + "\n  ".join(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
