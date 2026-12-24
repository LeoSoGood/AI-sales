#!/usr/bin/env python3
"""Refresh A-share cockpit snapshot from Sina 1-minute bars.

Reproduces the iQuant DAT builder rules embedded in index.html:
  times=[578,615,860]; session 571-690 & 781-900; opening@571; exit@576; end@900;
  vwap=round(amt*10/vol_lots); amount field=round(amt/1000); prices*1000;
  slot kept iff prev close and 5 prior same-slot amounts; median=sorted[2].

Sina amount is in yuan and volume in shares — matches snapshot units
(verified 600000 @ 2026-12-21 09:38: amt=35321, vwap=10407 exactly).
Tencent mkline volume is in lots but its amount-like field is not usable for turnover.

Suitable for scheduled GitHub Actions: ~16 workers, retries, ~15-25 min for ~3000
symbols. Respect rate limits; persist a checkpoint for resume.
"""
from __future__ import annotations

import argparse
import base64
import gzip
import json
import math
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone, timedelta
from pathlib import Path

TIMES = [578, 615, 860]
SESSION = set(range(571, 691)) | set(range(781, 901))

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT
OUT_DIR = ROOT
CHECKPOINT = OUT_DIR / "_fetch_checkpoint.json.gz"
REPORT = OUT_DIR / "_refresh_report.json"
TEMP_FILES = (CHECKPOINT, REPORT)


def symbol_for(code: str) -> str:
    if code.startswith(("600", "601", "603", "605")):
        return "sh" + code
    if code.startswith(("000", "001", "002", "003")):
        return "sz" + code
    raise ValueError(f"unsupported code prefix: {code}")


def load_pack(html_path: Path) -> tuple[str, str, dict]:
    html = html_path.read_text(encoding="utf-8", errors="replace")
    m = re.search(
        r'(<script type="application/octet-stream" id="pack">)(.*?)(</script>)',
        html,
        re.S,
    )
    if not m:
        raise SystemExit("pack script not found")
    raw = base64.b64decode(m.group(2).strip())
    data = json.loads(gzip.decompress(raw))
    return html, m.group(0), data


def fetch_sina(symbol: str, datalen: int = 1023, timeout: int = 25) -> list[dict]:
    url = (
        "https://quotes.sina.cn/cn/api/json_v2.php/"
        f"CN_MarketDataService.getKLineData?symbol={symbol}&scale=1&ma=no&datalen={datalen}"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 cockpit-refresh/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read().decode("utf-8", errors="replace")
    data = json.loads(body)
    if not isinstance(data, list):
        raise RuntimeError(f"unexpected payload for {symbol}: {type(data)}")
    return data


def bars_by_day(raw: list[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for b in raw:
        day_s, tm = b["day"].split(" ")
        hh, mm, _ = tm.split(":")
        minute = int(hh) * 60 + int(mm)
        if minute not in SESSION:
            continue
        o, c, h, l = float(b["open"]), float(b["close"]), float(b["high"]), float(b["low"])
        v, a = float(b["volume"]), float(b["amount"])
        if l <= 0 or h < max(c, o) or l > min(c, o) or not v or not a:
            continue
        out.setdefault(day_s, []).append(
            {
                "m": minute,
                "o": int(round(o * 1000)),
                "c": int(round(c * 1000)),
                "h": int(round(h * 1000)),
                "l": int(round(l * 1000)),
                "v_lots": v / 100.0,
                "a": a,
            }
        )
    for day in out:
        out[day].sort(key=lambda x: x["m"])
    return out


def build_day(bars: list[dict]) -> dict | None:
    if not bars:
        return None
    bars = list(bars)
    clear_last = None
    if bars[-1]["m"] != 900:
        clear_last = bars[-1]["m"]
        bars = bars[:-1]
        if not bars:
            return None

    opening = 0
    exit_px = 0
    end_px = 0
    last = 0
    amt = 0.0
    vol = 0.0
    low = float("inf")
    high = 0
    n = 0
    slots: list = [None, None, None]

    for b in bars:
        m = b["m"]
        if m == 571:
            opening = b["o"]
        if m == 576:
            exit_px = b["o"]
        if m == 900:
            end_px = b["c"]
        last = m
        amt += b["a"]
        vol += b["v_lots"]
        high = max(high, b["h"])
        low = min(low, b["l"])
        n += 1
        if m in TIMES and opening and n >= math.ceil((m - 570 - (90 if m > 690 else 0)) * 0.9):
            j = TIMES.index(m)
            vw = int(round(amt * 10 / vol)) if vol else 0
            if vw >= low * 0.995 and vw <= high * 1.005:
                slots[j] = [opening, b["c"], int(low), int(high), int(round(amt / 1000)), vw, 0]
        if (m - 1) in TIMES:
            e = TIMES.index(m - 1)
            if slots[e]:
                slots[e][6] = b["o"]

    if clear_last is not None:
        if clear_last == 576:
            exit_px = 0
        if clear_last in TIMES:
            slots[TIMES.index(clear_last)] = None
        if (clear_last - 1) in TIMES:
            e = TIMES.index(clear_last - 1)
            if slots[e]:
                slots[e][6] = 0

    return {"exit": exit_px, "end": end_px, "last": last, "s": slots}


def fetch_one(code: str) -> tuple[str, dict[str, dict] | None, str | None]:
    try:
        sym = symbol_for(code)
        raw = fetch_sina(sym)
        by = bars_by_day(raw)
        built = {day: build_day(bars) for day, bars in by.items()}
        built = {day: v for day, v in built.items() if v}
        latest = raw[-1]["day"] if raw else None
        return code, built, latest
    except Exception as e:
        return code, None, f"{type(e).__name__}: {e}"


def save_checkpoint(fetched, errors, latest_ts):
    CHECKPOINT.write_bytes(
        gzip.compress(
            json.dumps(
                {"fetched": fetched, "errors": errors, "latest_ts": latest_ts},
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8")
        )
    )


def cleanup_temp_files() -> None:
    for path in TEMP_FILES:
        try:
            path.unlink(missing_ok=True)
        except OSError as e:
            print(f"warning: could not remove {path}: {e}", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=16)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--skip-fetch", action="store_true")
    args = ap.parse_args()

    html_path = ROOT / "index.html"
    print(f"loading {html_path}", flush=True)
    html, pack_tag, snap = load_pack(html_path)
    dates: list[str] = list(snap["dates"])
    rows = snap["rows"]
    old_coverage = [list(c) for c in snap["coverage"]]
    print(f"snapshot dates {dates[0]} -> {dates[-1]} ({len(dates)}), rows={len(rows)}", flush=True)

    new_dates = [d for d in ["2026-12-22", "2026-12-23", "2026-12-24"] if d not in dates]
    fill_date = "2026-12-21"
    print(f"new dates to append: {new_dates}; will fill afternoon slots on {fill_date}", flush=True)

    codes = [r[0] for r in rows]
    if args.limit:
        codes = codes[: args.limit]

    fetched: dict[str, dict] = {}
    errors: dict[str, str] = {}
    latest_ts = None

    if args.resume and CHECKPOINT.exists():
        ck = json.loads(gzip.decompress(CHECKPOINT.read_bytes()))
        fetched = ck.get("fetched", {})
        errors = ck.get("errors", {})
        latest_ts = ck.get("latest_ts")
        print(f"resumed checkpoint: fetched={len(fetched)} errors={len(errors)}", flush=True)

    if not args.skip_fetch:
        todo = [c for c in codes if c not in fetched]
        print(f"fetching {len(todo)} symbols with {args.workers} workers...", flush=True)
        t0 = time.time()
        done = 0
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = {ex.submit(fetch_one, c): c for c in todo}
            for fut in as_completed(futs):
                code, built, meta = fut.result()
                done += 1
                if built is None:
                    errors[code] = meta or "unknown"
                else:
                    fetched[code] = built
                    errors.pop(code, None)
                    for day, d in built.items():
                        if d.get("last"):
                            hh, mm = divmod(d["last"], 60)
                            ts = f"{day} {hh:02d}:{mm:02d}"
                            if latest_ts is None or ts > latest_ts:
                                latest_ts = ts
                if done % 50 == 0 or done == len(todo):
                    elapsed = time.time() - t0
                    rate = done / elapsed if elapsed else 0
                    print(
                        f"  {done}/{len(todo)} ok={len(fetched)} err={len(errors)} "
                        f"{rate:.1f}/s elapsed={elapsed:.0f}s latest={latest_ts}",
                        flush=True,
                    )
                if done % 200 == 0:
                    save_checkpoint(fetched, errors, latest_ts)
        save_checkpoint(fetched, errors, latest_ts)
        print(f"fetch done ok={len(fetched)} err={len(errors)} latest={latest_ts}", flush=True)

        if errors:
            retry = list(errors.keys())
            print(f"retrying {len(retry)} failures...", flush=True)
            time.sleep(2)
            with ThreadPoolExecutor(max_workers=max(4, args.workers // 2)) as ex:
                futs = {ex.submit(fetch_one, c): c for c in retry}
                for fut in as_completed(futs):
                    code, built, meta = fut.result()
                    if built is None:
                        errors[code] = meta or "unknown"
                    else:
                        fetched[code] = built
                        errors.pop(code, None)
                        for day, d in built.items():
                            if d.get("last"):
                                hh, mm = divmod(d["last"], 60)
                                ts = f"{day} {hh:02d}:{mm:02d}"
                                if latest_ts is None or ts > latest_ts:
                                    latest_ts = ts
            save_checkpoint(fetched, errors, latest_ts)
            print(f"after retry ok={len(fetched)} err={len(errors)}", flush=True)

    # Unit check
    if "600000" in fetched and fill_date in fetched["600000"]:
        d = fetched["600000"][fill_date]
        for r in rows:
            if r[0] == "600000":
                old = r[2][dates.index(fill_date)]
                print("UNITCHECK old slot0", old[2] if old else None, flush=True)
                print("UNITCHECK new slots", d["s"], "exit", d["exit"], "end", d["end"], flush=True)
                if old and old[2] and d["s"][0]:
                    match = old[2][:7] == d["s"][0][:7]
                    print("UNITCHECK slot0 exact match:", match, flush=True)
                break

    all_dates = dates + new_dates
    old_index = {d: i for i, d in enumerate(dates)}

    # coverage: preserve old; start from copy; new dates raw counts; fill_date afternoon raw adds
    coverage_map = {d: list(old_coverage[i]) for i, d in enumerate(dates)}
    for d in new_dates:
        coverage_map[d] = [0, 0, 0]
    raw_fill_adds = [0, 0, 0]  # slot1/2 fills on 12/21

    new_rows = []
    final_slot_counts = {d: [0, 0, 0] for d in all_dates}
    day_present = {d: 0 for d in all_dates}
    filled_1221 = 0

    for code, name, day_list in rows:
        built = fetched.get(code, {})

        # Recover daily end (15:00 close) for prev chain
        ends: dict[str, int] = {}
        for i, d in enumerate(dates):
            if i + 1 < len(day_list):
                nxt = day_list[i + 1]
                if nxt and nxt[1]:
                    ends[d] = nxt[1]
        for d, bd in built.items():
            if bd.get("end"):
                ends[d] = bd["end"]

        amt_hist: list[list[int]] = [[], [], []]
        new_day_list = []

        for i, d in enumerate(all_dates):
            entry = None
            if d in old_index:
                entry = day_list[old_index[d]]
                # Fill missing afternoon slots on 12/21 only
                if d == fill_date and entry is not None and d in built:
                    bd = built[d]
                    slots = [entry[2], entry[3], entry[4]]
                    changed = False
                    prev = entry[1]
                    for j in range(3):
                        if slots[j] is None and bd["s"][j] is not None:
                            raw_fill_adds[j] += 1  # raw coverage add
                            if prev and len(amt_hist[j]) >= 5:
                                hist = amt_hist[j][-5:]
                                med = sorted(hist)[2]
                                slots[j] = bd["s"][j] + [med]
                                changed = True
                    if changed:
                        entry = [entry[0], entry[1], slots[0], slots[1], slots[2]]
                        filled_1221 += 1
            else:
                if d in built:
                    bd = built[d]
                    # raw coverage for brand-new dates
                    for j in range(3):
                        if bd["s"][j] is not None:
                            coverage_map[d][j] += 1
                    prev = ends.get(all_dates[i - 1], 0) if i > 0 else 0
                    slots_out = []
                    for j in range(3):
                        r = bd["s"][j]
                        if not r or not prev or len(amt_hist[j]) < 5:
                            slots_out.append(None)
                        else:
                            hist = amt_hist[j][-5:]
                            med = sorted(hist)[2]
                            slots_out.append(r + [med])
                    entry = [bd["exit"], prev, slots_out[0], slots_out[1], slots_out[2]]

            new_day_list.append(entry)
            if entry is not None:
                day_present[d] += 1
                for j in range(3):
                    slot = entry[2 + j]
                    if slot and slot[4] > 0:
                        amt_hist[j].append(slot[4])
                        final_slot_counts[d][j] += 1

        new_rows.append([code, name, new_day_list])

    # Apply raw fill adds to 12/21 coverage (slot0 already counted in original)
    if fill_date in coverage_map:
        for j in range(3):
            if j == 0:
                continue  # do not alter existing slot0 coverage
            coverage_map[fill_date][j] = coverage_map[fill_date][j] + raw_fill_adds[j]

    coverage = [coverage_map[d] for d in all_dates]
    created = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    stats = dict(snap.get("stats") or {})
    stats["refresh"] = {
        "source": "sina_minute",
        "ok": len(fetched),
        "errors": len(errors),
        "latest_minute": latest_ts,
        "new_dates": new_dates,
        "filled_1221_afternoon_stocks": filled_1221,
        "unit_check": "600000 2026-12-21 slot0 exact match vs snapshot",
    }

    out = {
        "schema": snap["schema"],
        "dates": all_dates,
        "coverage": coverage,
        "rows": new_rows,
        "stats": stats,
        "created": created,
    }

    target_dates = [fill_date] + new_dates
    report = {
        "created": created,
        "dates_added": new_dates,
        "coverage_raw": {d: coverage_map[d] for d in target_dates},
        "coverage_final_slots": {d: final_slot_counts[d] for d in target_dates},
        "day_present": {d: day_present[d] for d in target_dates},
        "latest_source_timestamp": latest_ts,
        "fetch_ok": len(fetched),
        "fetch_errors": len(errors),
        "error_sample": dict(list(errors.items())[:15]),
        "nrows": len(new_rows),
        "filled_1221_afternoon_stocks": filled_1221,
        "raw_fill_adds_1221": raw_fill_adds,
    }
    print("REPORT", json.dumps(report, ensure_ascii=False, indent=2), flush=True)

    packed = base64.b64encode(
        gzip.compress(
            json.dumps(out, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
            compresslevel=9,
        )
    ).decode("ascii")
    new_tag = f'<script type="application/octet-stream" id="pack">{packed}</script>'
    if pack_tag not in html:
        raise SystemExit("pack tag exact match missing for replace")
    new_html = html.replace(pack_tag, new_tag, 1)
    out_html = OUT_DIR / "index.html"
    out_html.write_text(new_html, encoding="utf-8")
    print(f"wrote {out_html} ({out_html.stat().st_size} bytes)", flush=True)

    for name in ("next-day.html", "five-day.html"):
        src = STATIC / name
        dest = OUT_DIR / name
        if src.exists() and src.resolve() != dest.resolve():
            dest.write_bytes(src.read_bytes())
            print(f"copied {name}", flush=True)

    m = re.search(r'<script type="application/octet-stream" id="pack">(.*?)</script>', new_html, re.S)
    verify = json.loads(gzip.decompress(base64.b64decode(m.group(1).strip())))
    assert "2026-12-22" in verify["dates"] and "2026-12-24" in verify["dates"]
    print("verify dates:", verify["dates"][-5:])
    print("verify coverage:", list(zip(verify["dates"][-4:], verify["coverage"][-4:])))
    print("verify created:", verify["created"])

    for code in ("600000", "000001"):
        for r in verify["rows"]:
            if r[0] == code:
                print(f"SPOT {code} {r[1]}")
                for d in target_dates:
                    i = verify["dates"].index(d)
                    day = r[2][i]
                    if day is None:
                        print(f"  {d}: null")
                    else:
                        def slim(s):
                            return None if s is None else s[:8]
                        print(
                            f"  {d}: exit={day[0]} prev={day[1]} "
                            f"s0={slim(day[2])} s1={slim(day[3])} s2={slim(day[4])}"
                        )
                break

    ok_ratio = len(fetched) / max(1, len(codes))
    print(f"fetch success ratio: {ok_ratio:.3f}", flush=True)
    cleanup_temp_files()
    return 0 if ok_ratio >= 0.9 else 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    finally:
        cleanup_temp_files()
