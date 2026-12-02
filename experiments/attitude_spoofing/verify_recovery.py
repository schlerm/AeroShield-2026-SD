"""
verify_recovery.py -- confirms telemetry has returned to normal after a
stimulus run ends. Read-only: reads from the detector's log, does not
connect to MAVLink itself.

Usage:
  python verify_recovery.py --run-id <RUN_ID> --detections data/detections.jsonl \
      --watch-s 20
"""
import argparse
import json
import time

from aero_common import load_run_meta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--detections", default="data/detections.jsonl")
    ap.add_argument(
        "--watch-s",
        type=float,
        default=20.0,
        help="how long after the run ends to check for continued alerts",
    )
    args = ap.parse_args()

    meta = load_run_meta(args.run_id)
    end_time = meta["end_time"]
    window_end = end_time + args.watch_s

    now = time.time()
    if now < window_end:
        print(
            f"[verify_recovery] waiting {window_end - now:.1f}s after run end "
            f"to check for lingering alerts..."
        )
        time.sleep(window_end - now)

    post_alerts = []
    try:
        with open(args.detections) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                if end_time <= rec.get("host_time", 0) <= window_end and rec.get("alerts"):
                    post_alerts.append(rec)
    except FileNotFoundError:
        print(f"[verify_recovery] WARNING: {args.detections} not found")

    if post_alerts:
        print(
            f"[verify_recovery] FAIL -- {len(post_alerts)} alert(s) still firing "
            f"after stimulus ended. Do not consider this run recovered."
        )
        for a in post_alerts[:5]:
            print("   ", a)
    else:
        print(
            f"[verify_recovery] PASS -- no detector alerts in the "
            f"{args.watch_s:.0f}s window after stimulus end "
            f"({end_time:.3f} -> {window_end:.3f})."
        )
        print(
            "[verify_recovery] Still confirm manually in MAVProxy/DVD that the "
            "vehicle is in a safe state (landed/disarmed if applicable) before "
            "closing out this run."
        )


if __name__ == "__main__":
    main()
