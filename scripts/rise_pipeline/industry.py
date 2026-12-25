#!/usr/bin/env python3
"""Fetch CSRC industry labels. Prefer baostock; fall back to Eastmoney F10."""
from __future__ import annotations

import time

import pandas as pd
import requests

from common import RESEARCH, UA, load_universe, update_status, write_json, z6
from csrc_codes import normalize_csrc

SESSION = requests.Session()
SESSION.headers.update(UA)


def fetch_baostock() -> tuple[pd.DataFrame | None, str | None]:
    try:
        import baostock as bs
    except Exception as exc:
        return None, f"baostock import failed: {exc}"

    result: dict = {}

    def _run():
        try:
            login = bs.login()
            if login.error_code != "0":
                result["error"] = f"baostock login {login.error_code} {login.error_msg}"
                return
            rs = bs.query_stock_industry()
            rows = []
            while rs.error_code == "0" and rs.next():
                rows.append(rs.get_row_data())
            if rs.error_code != "0":
                result["error"] = f"baostock query {rs.error_code} {rs.error_msg}"
                return
            df = pd.DataFrame(rows, columns=rs.fields)
            if df.empty:
                result["error"] = "baostock returned 0 industry rows"
                return
            df["code6"] = df["code"].astype(str).str.split(".").str[-1].map(z6)
            df["industry"] = df["industry"].astype(str)
            df["industry_raw"] = df["industry"]
            df["source"] = "baostock_csrc"
            result["df"] = df[["code6", "industry", "industry_raw", "source"]]
        except Exception as exc:
            result["error"] = f"baostock failed: {exc}"
        finally:
            try:
                bs.logout()
            except Exception:
                pass

    import threading

    worker = threading.Thread(target=_run, daemon=True)
    worker.start()
    worker.join(20)
    if worker.is_alive():
        return None, "baostock login/query timed out after 20s"
    if result.get("df") is not None:
        return result["df"], None
    return None, result.get("error") or "baostock returned no data"


def fetch_eastmoney_page(page: int, page_size: int = 500) -> dict:
    url = "https://datacenter.eastmoney.com/securities/api/data/v1/get"
    params = {
        "reportName": "RPT_F10_BASIC_ORGINFO",
        "columns": "SECURITY_CODE,SECURITY_NAME_ABBR,INDUSTRYCSRC1",
        "pageNumber": str(page),
        "pageSize": str(page_size),
        "source": "HSF10",
        "client": "PC",
    }
    last_err = None
    for attempt in range(4):
        try:
            response = SESSION.get(
                url,
                params=params,
                headers={**UA, "Referer": "https://emweb.securities.eastmoney.com/"},
                timeout=30,
            )
            response.raise_for_status()
            payload = response.json()
            if not payload.get("result"):
                raise RuntimeError(f"eastmoney empty result: {str(payload)[:200]}")
            return payload["result"]
        except Exception as exc:
            last_err = exc
            time.sleep(0.8 * (attempt + 1))
    raise RuntimeError(f"eastmoney industry page {page} failed: {last_err}")


def fetch_eastmoney() -> pd.DataFrame:
    first = fetch_eastmoney_page(1)
    pages = int(first.get("pages") or 1)
    rows = list(first.get("data") or [])
    for page in range(2, pages + 1):
        result = fetch_eastmoney_page(page)
        rows.extend(result.get("data") or [])
        time.sleep(0.12)
        if page % 5 == 0 or page == pages:
            print(f"eastmoney industry page {page}/{pages} rows={len(rows)}", flush=True)
    df = pd.DataFrame(rows)
    if df.empty:
        raise RuntimeError("eastmoney returned 0 industry rows")
    df["code6"] = df["SECURITY_CODE"].map(z6)
    df["industry_raw"] = df["INDUSTRYCSRC1"].fillna("").astype(str)
    df["industry"] = df["industry_raw"].map(normalize_csrc)
    df["source"] = "eastmoney_csrc"
    df = df.drop_duplicates("code6")
    return df[["code6", "industry", "industry_raw", "source"]]


def run() -> dict:
    universe = {row["code"] for row in load_universe()}
    notes = []
    df, bao_err = fetch_baostock()
    source = "baostock_csrc"
    if df is None:
        notes.append(f"baostock unavailable: {bao_err}")
        print(notes[-1], flush=True)
        df = fetch_eastmoney()
        source = "eastmoney_csrc"
        notes.append("used Eastmoney INDUSTRYCSRC1 as CSRC industry source")
    mapped = df[df["code6"].isin(universe)].copy()
    nonempty = int((mapped["industry"].astype(str).str.len() > 0).sum())
    coverage = nonempty / max(1, len(universe))
    RESEARCH.mkdir(parents=True, exist_ok=True)
    mapped.to_csv(RESEARCH / "industry_map_csrc.csv", index=False)
    audit_codes = ["000408", "600884", "600233", "001326", "603993"]
    audit = mapped[mapped["code6"].isin(audit_codes)].to_dict("records")
    detail = {
        "source": source,
        "universe": len(universe),
        "mapped": int(len(mapped)),
        "nonempty": nonempty,
        "coverage": round(coverage, 4),
        "notes": notes,
        "audit": audit,
        "concept_membership": "unavailable",
        "theme_unit": "CSRC industry",
    }
    write_json(RESEARCH / "industry_meta.json", detail)
    print("INDUSTRY", detail, flush=True)
    if coverage < 0.8:
        update_status("industry", False, detail, f"CSRC industry coverage {coverage:.3f} < 0.80")
        raise RuntimeError(f"industry mapping coverage {coverage:.3f} < 0.80")
    update_status("industry", True, detail)
    return detail


if __name__ == "__main__":
    run()
