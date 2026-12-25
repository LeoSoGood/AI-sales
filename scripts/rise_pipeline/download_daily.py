#!/usr/bin/env python3
"""Refresh the unadjusted Sina daily panel for the cockpit main-board universe."""
from __future__ import annotations

import json
import random
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

from common import RAW_DAILY, RESEARCH, load_universe, prefix, update_status, utc_now, write_json

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "Mozilla/5.0 cockpit-rise-pipeline/1.0"})


def fetch_bars(symbol: str, datalen: int = 1023) -> list[dict]:
    url = "https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData"
    response = SESSION.get(
        url,
        params={"symbol": symbol, "scale": 240, "ma": "no", "datalen": datalen},
        timeout=25,
    )
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, list):
        raise RuntimeError(f"bad payload for {symbol}: {str(data)[:160]}")
    return data


def latest_market_day() -> str:
    bars = fetch_bars("sh000001", datalen=8)
    if not bars:
        raise RuntimeError("Sina returned no bars for sh000001")
    return str(bars[-1]["day"])[:10]


def save_one(code: str, target_day: str) -> dict:
    dest = RAW_DAILY / f"{code}.json"
    if dest.exists() and dest.stat().st_size > 100:
        try:
            rows = json.loads(dest.read_text(encoding="utf-8"))
            if rows and str(rows[-1].get("day", ""))[:10] >= target_day:
                return {
                    "code": code,
                    "n": len(rows),
                    "d0": rows[0]["day"],
                    "d1": rows[-1]["day"],
                    "st": "skip",
                }
        except Exception:
            pass
    last_err = None
    for attempt in range(4):
        try:
            rows = fetch_bars(prefix(code) + code)
            dest.write_text(json.dumps(rows, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            if not rows:
                return {"code": code, "n": 0, "d0": None, "d1": None, "st": "empty"}
            return {
                "code": code,
                "n": len(rows),
                "d0": rows[0]["day"],
                "d1": rows[-1]["day"],
                "st": "ok",
            }
        except Exception as exc:
            last_err = exc
            time.sleep(0.7 * (attempt + 1) + random.random())
    return {
        "code": code,
        "n": 0,
        "d0": None,
        "d1": None,
        "st": f"err:{type(last_err).__name__}:{last_err}",
    }


def run(workers: int = 12, limit: int = 0) -> dict:
    RAW_DAILY.mkdir(parents=True, exist_ok=True)
    universe = load_universe()
    codes = [row["code"] for row in universe]
    if limit:
        codes = codes[:limit]
    target_day = latest_market_day()
    print(f"download target_day={target_day} codes={len(codes)} workers={workers}", flush=True)

    results = []
    ok = skip = err = 0
    mins, maxs = [], []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(save_one, code, target_day): code for code in codes}
        done = 0
        for fut in as_completed(futures):
            done += 1
            row = fut.result()
            results.append(row)
            if row["st"] in ("ok", "skip"):
                if row["st"] == "ok":
                    ok += 1
                else:
                    skip += 1
                if row["d0"]:
                    mins.append(str(row["d0"])[:10])
                if row["d1"]:
                    maxs.append(str(row["d1"])[:10])
            else:
                err += 1
            if done % 100 == 0 or done == len(codes):
                print(f"progress {done}/{len(codes)} ok={ok} skip={skip} err={err}", flush=True)

    success = ok + skip
    ratio = success / max(1, len(codes))
    meta = {
        "source": "sina getKLineData scale=240 datalen=1023",
        "adjust": "none(raw)",
        "target_day": target_day,
        "n_codes": len(codes),
        "ok": ok,
        "skip": skip,
        "err": err,
        "success_ratio": round(ratio, 4),
        "date_min": min(mins) if mins else None,
        "date_max": max(maxs) if maxs else None,
        "includes_target_day": bool(maxs) and max(maxs) >= target_day,
        "finished_at": utc_now(),
        "errors": [row for row in results if row["st"] not in ("ok", "skip")][:80],
    }
    write_json(RAW_DAILY.parent / "download_meta.json", meta)
    RESEARCH.mkdir(parents=True, exist_ok=True)
    print("META", json.dumps({k: meta[k] for k in meta if k != "errors"}, ensure_ascii=False), flush=True)
    if ratio < 0.9:
        update_status("data_refresh", False, meta, f"daily download success ratio {ratio:.3f} < 0.90")
        raise RuntimeError(f"data_refresh failed: success ratio {ratio:.3f}")
    if not meta["includes_target_day"]:
        update_status("data_refresh", False, meta, f"panel missing target day {target_day}")
        raise RuntimeError(f"data_refresh failed: panel missing {target_day}")
    update_status("data_refresh", True, meta)
    return meta


if __name__ == "__main__":
    run()
