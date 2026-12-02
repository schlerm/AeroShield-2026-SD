"""
baseline_normal.py -- records a NORMAL baseline window (no stimulus running).

Does not open its own MAVLink connection; it just marks a time window during
which telemetry_logger.py and the detector should already be running, and
saves that window plus a run ID for later comparison in evaluate.py.

Usage:
  python baseline_normal.py --duration-s 60
"""
import argparse
import time

from aero_common import new_run_id, save_run_meta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--duration-s", type=float, default=60.0)
    ap.add_argument("--data-dir", default="data")
    args = ap.parse_args()

    run_id = new_run_id()
    start = time.time()
    print(f"[baseline_normal] BASELINE_RUN_ID={run_id}")
    print(
        f"[baseline_normal] recording {args.duration_s}s of NORMAL telemetry "
        f"(make sure no stimulus script is running right now)"
    )
    time.sleep(args.duration_s)
    end = time.time()

    save_run_meta(
        run_id,
        kind="baseline",
        start_time=start,
        end_time=end,
        params={"duration_s": args.duration_s},
        data_dir=args.data_dir,
    )
    print(f"[baseline_normal] done. BASELINE_RUN_ID={run_id}  window=({start:.3f},{end:.3f})")


if __name__ == "__main__":
    main()
