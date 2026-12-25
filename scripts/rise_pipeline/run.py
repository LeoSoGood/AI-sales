#!/usr/bin/env python3
"""Run the rise-factor recommendation pipeline end to end.

Any failed step stops the run. The old 稳步上行 snapshot ranking is never used
as a fallback recommendation.
"""
from __future__ import annotations

import argparse
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from common import RECOMMENDATION, STATUS, update_status, utc_now, write_json  # noqa: E402
import analyze  # noqa: E402
import download_daily  # noqa: E402
import industry  # noqa: E402
import risk_check  # noqa: E402
import write_recommendation  # noqa: E402


def fail(step: str, exc: Exception) -> int:
    error = f"{type(exc).__name__}: {exc}"
    print(f"PIPELINE FAILED at {step}: {error}", flush=True)
    traceback.print_exc()
    update_status(step, False, error=error)
    write_json(
        RECOMMENDATION,
        {
            "ok": False,
            "generated_at": utc_now(),
            "failed_step": step,
            "error": error,
            "source": "rise_factor_pipeline",
            "fallback": "disabled",
            "note": "未回退到旧的稳步上行/09:38 推荐逻辑。",
        },
    )
    return 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-download", action="store_true")
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    write_json(STATUS, {"ok": False, "started_at": utc_now(), "steps": {}})

    if not args.skip_download:
        try:
            download_daily.run(workers=args.workers, limit=args.limit)
        except Exception as exc:
            return fail("data_refresh", exc)
    else:
        update_status("data_refresh", True, {"skipped": True})

    try:
        industry.run()
    except Exception as exc:
        return fail("industry", exc)

    try:
        analyze.run()
    except Exception as exc:
        # analyze records factor_test / stock_selection itself when it gets far enough
        status_step = "factor_test"
        return fail(status_step, exc)

    try:
        risk_check.run()
    except Exception as exc:
        return fail("risk_check", exc)

    try:
        write_recommendation.run()
    except Exception as exc:
        return fail("write_recommendation", exc)

    # Refresh the supplementary research page from the same outputs.
    try:
        sys.path.insert(0, str(HERE.parent))
        import build_rise_factors_page

        build_rise_factors_page.main()
    except Exception as exc:
        print(f"warning: rise-factors page rebuild failed: {exc}", flush=True)

    print("PIPELINE OK", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
