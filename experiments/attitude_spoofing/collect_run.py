"""
collect_run.py -- bundles the telemetry and detection records that fall
within a run's time window into a single evidence file for later review.

Usage:
  python collect_run.py --run-id <RUN_ID> --telemetry data/telemetry_log.jsonl \
      --detections data/detections.jsonl
"""
import argparse
import json
import os

from aero_common import iter_jsonl_in_window, load_run_meta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--telemetry", default="data/telemetry_log.jsonl")
    ap.add_argument("--detections", default="data/detections.jsonl")
    ap.add_argument("--stimulus-log", default="data/stimulus_log.jsonl")
    ap.add_argument("--out-dir", default="data")
    args = ap.parse_args()

    meta = load_run_meta(args.run_id)
    start, end = meta["start_time"], meta["end_time"]

    telemetry = list(iter_jsonl_in_window(args.telemetry, start, end))
    detections = list(iter_jsonl_in_window(args.detections, start, end))
    stimulus = (
        list(iter_jsonl_in_window(args.stimulus_log, start, end))
        if os.path.exists(args.stimulus_log)
        else []
    )

    alert_count = sum(1 for d in detections if d.get("alerts"))

    bundle = {
        "run_id": args.run_id,
        "run_meta": meta,
        "telemetry_count": len(telemetry),
        "detection_count": len(detections),
        "detection_alert_count": alert_count,
        "stimulus_packet_count": len(stimulus),
        "telemetry": telemetry,
        "detections": detections,
        "stimulus": stimulus,
    }

    out_path = os.path.join(args.out_dir, f"run_{args.run_id}_evidence.json")
    with open(out_path, "w") as f:
        json.dump(bundle, f, indent=2)

    print(f"[collect_run] run_id={args.run_id} kind={meta['kind']}")
    print(
        f"[collect_run] telemetry_count={len(telemetry)} "
        f"detections={len(detections)} (alerts={alert_count}) "
        f"stimulus_packets={len(stimulus)}"
    )
    print(f"[collect_run] evidence bundle written to {out_path}")


if __name__ == "__main__":
    main()
