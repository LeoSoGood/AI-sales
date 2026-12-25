#!/usr/bin/env python3
"""Shared helpers for the rise-factor recommendation pipeline."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
RAW_DAILY = DATA / "raw" / "mainboard_daily_sina"
CACHE = DATA / "cache"
UNIVERSE = DATA / "universe.json"
RECOMMENDATION = DATA / "recommendation.json"
STATUS = DATA / "pipeline_status.json"
RESEARCH = ROOT / "research" / "pass2"

UA = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
    )
}


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def prefix(code: str) -> str:
    return "sh" if str(code).startswith(("5", "6", "9")) else "sz"


def z6(value) -> str:
    return str(value).split(".")[0].zfill(6)


def load_universe() -> list[dict]:
    payload = json.loads(UNIVERSE.read_text(encoding="utf-8"))
    stocks = payload["stocks"] if isinstance(payload, dict) else payload
    out = []
    for row in stocks:
        if isinstance(row, dict):
            out.append({"code": z6(row["code"]), "name": row.get("name") or ""})
        else:
            out.append({"code": z6(row[0]), "name": row[1] if len(row) > 1 else ""})
    if len(out) < 2000:
        raise RuntimeError(f"universe too small: {len(out)}")
    return out


def write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def read_json(path: Path, default=None):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def update_status(step: str, ok: bool, detail: dict | None = None, error: str | None = None) -> dict:
    status = read_json(STATUS, default={"steps": {}, "ok": False})
    status["updated_at"] = utc_now()
    status["steps"][step] = {
        "ok": ok,
        "at": utc_now(),
        "detail": detail or {},
        "error": error,
    }
    status["ok"] = all(item.get("ok") for item in status["steps"].values()) and bool(status["steps"])
    if not ok:
        status["failed_step"] = step
        status["error"] = error
    write_json(STATUS, status)
    return status
