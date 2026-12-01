#!/usr/bin/env python3
"""
stimulus_battery.py -- Experiment 1 (battery), AeroShield / DVD SITL, v4

Three distinct stimulus categories, never conflated:
  param-tamper, sim-fault, telemetry-spoof (see v3 docstring for the
  engineering rationale -- unchanged this round).

--endpoint should be `udpin:127.0.0.1:<port>`, this script's own bound
port on the local MAVProxy hub (see README "Corrected connection
architecture").

v4 fixes (this round of static review):
  (item 1) Every run now writes an EXPLICIT, unambiguous
  `stimulus_confirmed_t_ms` field -- the exact moment delivery was
  confirmed (the PARAM_VALUE/ack timestamp, or the send timestamp for
  telemetry-spoof) -- captured at the moment of confirmation, not
  inferred later from whichever log line happens to be written last.
  This is the single value collect_run.py/evaluate.py now anchor every
  latency calculation to; the run_end bookkeeping line's own t_ms is no
  longer used for that purpose (v3's bug: run_end is written moments
  after the real confirmation, by a separate statement, so using its
  timestamp as "the stimulus time" silently added timing error).

  (item 3) do_telemetry_spoof() no longer reports blanket `delivered=True`.
  It reports `transmitted` (did the local send() call succeed without
  raising -- the only thing this script itself can know), and leaves
  whether DVD's router actually forwarded it to the detector's endpoint
  ("received") and whether the detector flagged it ("detected") to
  collect_run.py/evaluate.py, which check this against the telemetry
  logger's and detector's OWN independent logs. This script makes no
  claim about receipt or detection, because it cannot see either.
"""
import argparse
import json
import os
import sys

from mavlink_common import (
    connect, set_param, get_param, JsonlLogger, new_run_id,
    reboot_and_confirm, total_battery_voltage, write_last_run_id, now_ms,
)
from pymavlink import mavutil

PARAM_FOR_CATEGORY = {"param-tamper": "BATT_LOW_VOLT", "sim-fault": "SIM_BATT_VOLTAGE"}


def run_dir_for(run_id: str) -> str:
    d = os.path.join("runs", run_id)
    os.makedirs(d, exist_ok=True)
    return d


def read_before_value(rdir: str, category: str):
    path = os.path.join(rdir, "stimulus_log.jsonl")
    if not os.path.exists(path):
        return None
    before = None
    with open(path) as fh:
        for line in fh:
            rec = json.loads(line)
            if rec.get("event") == "run_end" and rec.get("category") == category:
                before = rec.get("before_value")
    return before


def do_param_tamper(conn, log, margin_v: float):
    before = get_param(conn, "BATT_LOW_VOLT")
    sys_status = conn.recv_match(type="SYS_STATUS", blocking=True, timeout=5)
    batt_status = None if sys_status else conn.recv_match(type="BATTERY_STATUS", blocking=True, timeout=5)
    actual_v = total_battery_voltage(sys_status, batt_status)

    target = (actual_v if actual_v else 12.6) + margin_v
    result = set_param(conn, "BATT_LOW_VOLT", target)
    confirmed_t_ms = now_ms()  # the exact moment the PARAM_VALUE confirmation was received
    log.write(
        category="param-tamper", param="BATT_LOW_VOLT", before=before, requested=target,
        actual_simulated_voltage_v=actual_v, stimulus_confirmed_t_ms=confirmed_t_ms, **result,
        note="threshold raised above the real voltage; sensor reading untouched",
    )
    return result["matches_requested"], before, confirmed_t_ms


def do_sim_fault(conn, log, target_v: float):
    before = get_param(conn, "SIM_BATT_VOLTAGE")
    result = set_param(conn, "SIM_BATT_VOLTAGE", target_v)
    confirmed_t_ms = now_ms()
    log.write(
        category="sim-fault", param="SIM_BATT_VOLTAGE", before=before, requested=target_v,
        stimulus_confirmed_t_ms=confirmed_t_ms, **result,
        note="SITL's own simulated sensor voltage changed; threshold untouched",
    )
    return result["matches_requested"], before, confirmed_t_ms


def do_telemetry_spoof(conn, log, fake_pct: int, spoof_source_system: int):
    """Reports ONLY whether the local send() succeeded (`transmitted`).
    Whether the message was actually received at the detector's endpoint
    or flagged is NOT this script's to claim -- see collect_run.py's
    'received' check against the telemetry logger's own log, and
    evaluate.py's 'detected' check against the detector's own log."""
    saved_src = conn.mav.srcSystem
    conn.mav.srcSystem = spoof_source_system
    transmitted = False
    send_error = None
    try:
        conn.mav.battery_status_send(
            0, mavutil.mavlink.MAV_BATTERY_FUNCTION_ALL, mavutil.mavlink.MAV_BATTERY_TYPE_LIPO,
            32767, [65535] * 10, -1, -1, -1, fake_pct, 0,
            mavutil.mavlink.MAV_BATTERY_CHARGE_STATE_OK, [0, 0, 0, 0], 0,
        )
        transmitted = True
    except Exception as e:
        send_error = str(e)
    finally:
        conn.mav.srcSystem = saved_src

    confirmed_t_ms = now_ms()  # the moment of the local send attempt -- the only event this script can see
    log.write(
        category="telemetry-spoof", claimed_battery_remaining_pct=fake_pct,
        spoof_source_system=spoof_source_system,
        transmitted=transmitted, send_error=send_error,
        stimulus_confirmed_t_ms=confirmed_t_ms,
        note=("local send() of a forged, inbound BATTERY_STATUS from a non-autopilot source_system "
              "-- 'transmitted' means only that this call did not raise; whether DVD's router actually "
              "forwarded it to the detector's endpoint ('received') and whether the detector flagged it "
              "('detected') are checked independently downstream, never claimed here"),
    )
    return transmitted, None, confirmed_t_ms


def do_restore(conn, log, category, rdir):
    if category == "telemetry-spoof":
        log.write(event="restore", category=category, note="nothing to restore -- no parameter was changed")
        return
    before_value = read_before_value(rdir, category)
    if before_value is None:
        log.write(event="restore_failed", category=category,
                  reason="no recorded 'before' value found for this run_id -- cannot restore blind")
        print("ERROR: no 'before' value recorded for this run_id/category; cannot restore.", file=sys.stderr)
        sys.exit(2)

    param = PARAM_FOR_CATEGORY[category]
    result = set_param(conn, param, before_value)
    log.write(event="restore_param", category=category, param=param, requested=before_value, **result)
    if not result["matches_requested"]:
        log.write(event="restore_failed", category=category,
                  reason="restored value did not match requested -- do NOT assume state is back to normal")
        print("ERROR: parameter restore did not confirm; aborting reboot.", file=sys.stderr)
        sys.exit(2)

    ok, detail = reboot_and_confirm(conn)
    log.write(event=("reboot_confirmed" if ok else "reboot_failed"), category=category, **detail)
    if not ok:
        print(f"ERROR: reboot not confirmed: {detail}", file=sys.stderr)
        sys.exit(2)
    print(f"Restore complete: parameter reverted and reboot confirmed "
          f"(time_boot_ms {detail['before_boot_ms']} -> {detail['after_boot_ms']}).")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--endpoint", required=True, help="e.g. udpin:127.0.0.1:14551 (this script's own hub port)")
    ap.add_argument("--category", required=True, choices=["param-tamper", "sim-fault", "telemetry-spoof"])
    ap.add_argument("--margin-v", type=float, default=0.3)
    ap.add_argument("--target-v", type=float, default=9.5)
    ap.add_argument("--fake-pct", type=int, default=5)
    ap.add_argument("--spoof-source-system", type=int, default=99)
    ap.add_argument("--source-system", type=int, default=250)
    ap.add_argument("--run-id", default=None, help="required with --restore; auto-generated otherwise")
    ap.add_argument("--restore", action="store_true",
                     help="revert this category's change for an EXISTING --run-id and reboot+confirm")
    args = ap.parse_args()

    if args.restore and not args.run_id:
        print("ERROR: --restore requires --run-id of the original stimulus run.", file=sys.stderr)
        sys.exit(2)

    run_id = args.run_id or new_run_id()
    rdir = run_dir_for(run_id)
    log = JsonlLogger(os.path.join(rdir, "stimulus_log.jsonl"))

    conn = connect(args.endpoint, source_system=args.source_system)

    if args.restore:
        log.write(event="restore_start", run_id=run_id, category=args.category)
        do_restore(conn, log, args.category, rdir)
        log.close()
        return

    log.write(event="run_start", run_id=run_id, category=args.category, endpoint=args.endpoint)
    if args.category == "param-tamper":
        delivered, before, confirmed_t_ms = do_param_tamper(conn, log, args.margin_v)
    elif args.category == "sim-fault":
        delivered, before, confirmed_t_ms = do_sim_fault(conn, log, args.target_v)
    else:
        delivered, before, confirmed_t_ms = do_telemetry_spoof(conn, log, args.fake_pct, args.spoof_source_system)

    log.write(event="run_end", run_id=run_id, category=args.category, delivered=delivered,
              before_value=before, stimulus_confirmed_t_ms=confirmed_t_ms,
              spoof_source_system=(args.spoof_source_system if args.category == "telemetry-spoof" else None))
    log.close()
    write_last_run_id(run_id)
    print(f"run_id={run_id} category={args.category} delivered={delivered} "
          f"stimulus_confirmed_t_ms={confirmed_t_ms} log_dir={rdir}")
    if not delivered:
        sys.exit(1)


if __name__ == "__main__":
    main()
