"""
evaluate.py -- compares a test run against a baseline run and prints a
CONFIRMED / UNCONFIRMED verdict. Detector alerts alone are never treated as
proof of a flight-controller response -- that requires the optional
DataFlash .BIN cross-check.

Usage:
  python evaluate.py --run-id <RUN_ID> --baseline <BASELINE_RUN_ID> \
      [--bin /ardupilot/logs/00000001.BIN]
"""
import argparse
import os

from aero_common import iter_jsonl_in_window, load_run_meta


def summarize_detections(detections):
    alerts = [d for d in detections if d.get("alerts")]
    alert_types = {}
    for d in alerts:
        for a in d["alerts"]:
            alert_types[a] = alert_types.get(a, 0) + 1
    return len(detections), len(alerts), alert_types


def bin_attitude_check(bin_path):
    """Optional independent cross-check against ArduPilot's own DataFlash
    ATT messages. Returns (onboard_sample_count, max_abs_roll, max_abs_pitch)."""
    from pymavlink import mavutil

    conn = mavutil.mavlink_connection(bin_path)
    count, max_roll, max_pitch = 0, 0.0, 0.0
    while True:
        msg = conn.recv_match(type="ATT", blocking=False)
        if msg is None:
            break
        count += 1
        max_roll = max(max_roll, abs(getattr(msg, "Roll", 0.0)))
        max_pitch = max(max_pitch, abs(getattr(msg, "Pitch", 0.0)))
    return count, max_roll, max_pitch


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", required=True, help="test run ID")
    ap.add_argument("--baseline", required=True, help="baseline run ID")
    ap.add_argument("--detections", default="data/detections.jsonl")
    ap.add_argument(
        "--bin", default=None, help="path to ArduPilot .BIN DataFlash log (optional)"
    )
    args = ap.parse_args()

    test_meta = load_run_meta(args.run_id)
    base_meta = load_run_meta(args.baseline)

    test_det = list(
        iter_jsonl_in_window(args.detections, test_meta["start_time"], test_meta["end_time"])
    )
    base_det = list(
        iter_jsonl_in_window(args.detections, base_meta["start_time"], base_meta["end_time"])
    )

    t_total, t_alerts, t_types = summarize_detections(test_det)
    b_total, b_alerts, b_types = summarize_detections(base_det)

    print(f"=== Baseline (run_id={args.baseline}) ===")
    print(f"  detector messages: {b_total}   alerts: {b_alerts}   types: {b_types}")
    print(f"=== Test (run_id={args.run_id}) ===")
    print(f"  detector messages: {t_total}   alerts: {t_alerts}   types: {t_types}")

    detector_alerted = t_alerts > b_alerts  # above baseline noise floor
    print(f"\nDetector alerted above baseline: {'YES' if detector_alerted else 'NO'}")

    verdict = "UNCONFIRMED (detector-only; no independent controller evidence provided)"
    if args.bin:
        if not os.path.exists(args.bin):
            print(
                f"\n[evaluate] WARNING: --bin path {args.bin} not found; "
                f"skipping onboard cross-check."
            )
        else:
            params = test_meta.get("params", {})
            req_roll = params.get("roll")
            req_pitch = params.get("pitch")
            count, max_roll, max_pitch = bin_attitude_check(args.bin)
            print(f"\n=== Onboard DataFlash cross-check ({args.bin}) ===")
            print(f"  onboard ATT samples read: {count}")
            print(f"  onboard max |roll|: {max_roll:.3f}  (requested spoof roll: {req_roll})")
            print(f"  onboard max |pitch|: {max_pitch:.3f}  (requested spoof pitch: {req_pitch})")
            if req_roll is not None and req_pitch is not None:
                moved_with_spoof = (max_roll > 0.5 * abs(req_roll)) or (
                    max_pitch > 0.5 * abs(req_pitch)
                )
                if detector_alerted and moved_with_spoof:
                    verdict = (
                        "CONFIRMED -- detector alerted AND onboard DataFlash shows "
                        "attitude moved toward spoofed values"
                    )
                elif detector_alerted and not moved_with_spoof:
                    verdict = (
                        "UNCONFIRMED -- detector alerted but onboard DataFlash attitude "
                        "stayed near normal (injection likely did not affect the real "
                        "controller state)"
                    )
                else:
                    verdict = (
                        "NO EFFECT DETECTED -- neither detector nor onboard log showed "
                        "the spoofed condition"
                    )

    print(f"\nVERDICT: {verdict}")
    print(
        "Reminder: label an event CONFIRMED only when an independent readback "
        "or onboard log supports it. A successful packet send is never proof on its own."
    )


if __name__ == "__main__":
    main()
