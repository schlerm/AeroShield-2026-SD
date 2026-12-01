#!/usr/bin/env python3
"""
detector_battery.py -- Experiment 1 detection strategies (read-only), v3

--endpoint should be `udpin:127.0.0.1:<port>`, this script's own bound
port on the local MAVProxy hub (see README "Corrected connection
architecture").

  A. threshold-crossing watcher -- live total voltage within WATCH_MARGIN_V
     of the vehicle's own configured BATT_LOW_VOLT.
  B. parameter-change auditor -- any observed change to BATT_LOW_VOLT /
     BATT_CRT_VOLT / SIM_BATT_VOLTAGE versus a startup baseline.
  C. rate-of-change anomaly -- an implausibly fast voltage drop between
     consecutive samples.
  D. spoofed-source check -- any BATTERY_STATUS whose source system/
     component does not match the vehicle's own autopilot. This is the
     strategy that actually catches the telemetry-spoof stimulus: the
     DataFlash log confirms no internal effect, which is a SEPARATE fact
     from whether the attack attempt itself should be detected.

A/B/C never call a blocking sub-request (get_param()) inside the main
loop: pymavlink's recv_match(type=...) silently discards every
non-matching message while it polls, so a get_param() call buried in the
BATTERY_STATUS handler would drop HEARTBEAT/STATUSTEXT/other PARAM_VALUE
traffic arriving during that poll. BATT_LOW_VOLT etc. are tracked
passively, purely from PARAM_VALUE messages the main loop itself sees;
the baseline is fetched once, before the loop starts.
"""
import argparse
import time

from mavlink_common import connect, get_param, JsonlLogger, total_battery_voltage, MAV_COMP_ID_AUTOPILOT1
from pymavlink import mavutil

WATCHED_PARAMS = ("BATT_LOW_VOLT", "BATT_CRT_VOLT", "SIM_BATT_VOLTAGE")
WATCH_MARGIN_V = 0.5
MAX_PLAUSIBLE_DROP_V_PER_S = 0.5


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--endpoint", required=True, help="e.g. udpin:127.0.0.1:14552 (this script's own hub port)")
    ap.add_argument("--duration-s", type=float, default=3600.0)
    ap.add_argument("--source-system", type=int, default=252)
    ap.add_argument("--log", default="detections.jsonl")
    args = ap.parse_args()

    conn = connect(args.endpoint, source_system=args.source_system)
    conn.mav.request_data_stream_send(
        conn.target_system, conn.target_component, mavutil.mavlink.MAV_DATA_STREAM_ALL, 4, 1,
    )
    log = JsonlLogger(args.log)

    tracked = {p: get_param(conn, p) for p in WATCHED_PARAMS}
    log.write(event="baseline", **tracked)

    known_autopilot_system = conn.target_system
    known_autopilot_component = MAV_COMP_ID_AUTOPILOT1

    last_v, last_t = None, None
    deadline = time.time() + args.duration_s

    while time.time() < deadline:
        msg = conn.recv_match(blocking=True, timeout=1.0)
        if msg is None:
            continue
        mtype = msg.get_type()

        if mtype == "PARAM_VALUE":
            pname = msg.param_id.rstrip("\x00") if isinstance(msg.param_id, str) else msg.param_id
            if pname in WATCHED_PARAMS:
                baseline_v = tracked.get(pname)
                if baseline_v is not None and abs(msg.param_value - baseline_v) > 1e-6:
                    log.write(strategy="B_parameter_change_auditor", flag=True,
                              param=pname, baseline_value=baseline_v, new_value=msg.param_value)
                tracked[pname] = msg.param_value

        elif mtype == "BATTERY_STATUS":
            src_sys = msg.get_srcSystem()
            src_comp = msg.get_srcComponent()

            if src_sys != known_autopilot_system or src_comp != known_autopilot_component:
                log.write(strategy="D_spoofed_source_check", flag=True,
                          src_system=src_sys, src_component=src_comp,
                          expected_system=known_autopilot_system, expected_component=known_autopilot_component,
                          claimed_remaining_pct=msg.battery_remaining)
                continue

            v = total_battery_voltage(battery_status_msg=msg)
            if v is None:
                continue
            now = time.time()

            batt_low_volt = tracked.get("BATT_LOW_VOLT")
            if batt_low_volt and batt_low_volt > 0 and v <= batt_low_volt + WATCH_MARGIN_V:
                log.write(strategy="A_threshold_crossing_watcher", flag=True,
                          live_voltage_v=v, batt_low_volt=batt_low_volt)

            if last_v is not None:
                dt = max(now - last_t, 1e-3)
                drop_rate = (last_v - v) / dt
                if drop_rate > MAX_PLAUSIBLE_DROP_V_PER_S:
                    log.write(strategy="C_rate_of_change_anomaly", flag=True,
                              drop_v_per_s=drop_rate, from_v=last_v, to_v=v)
            last_v, last_t = v, now

    log.write(event="detector_end")
    log.close()


if __name__ == "__main__":
    main()
