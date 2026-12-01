#!/usr/bin/env python3
"""
telemetry_logger.py -- read-only observer for Experiment 1 (battery), v3

--endpoint should be `udpin:127.0.0.1:<port>`, this script's own bound
port on the local MAVProxy hub (see README "Corrected connection
architecture").

Runs continuously across many stimulus/baseline runs; collect_run.py
slices out each run's window afterward -- restarting this process per run
would create gaps right when a stimulus fires.

Uses total_battery_voltage() (prefers SYS_STATUS.voltage_battery) instead
of a raw, possibly per-cell, BATTERY_STATUS.voltages[0].
"""
import argparse
import time

from mavlink_common import connect, JsonlLogger, total_battery_voltage
from pymavlink import mavutil

WATCHED_TYPES = {"HEARTBEAT", "SYS_STATUS", "BATTERY_STATUS", "STATUSTEXT", "PARAM_VALUE"}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--endpoint", required=True, help="e.g. udpin:127.0.0.1:14553 (this script's own hub port)")
    ap.add_argument("--duration-s", type=float, default=3600.0, help="run long; it spans many stimulus runs")
    ap.add_argument("--source-system", type=int, default=251)
    ap.add_argument("--log", default="telemetry_log.jsonl")
    args = ap.parse_args()

    conn = connect(args.endpoint, source_system=args.source_system)
    conn.mav.request_data_stream_send(
        conn.target_system, conn.target_component, mavutil.mavlink.MAV_DATA_STREAM_ALL, 4, 1,
    )

    log = JsonlLogger(args.log)
    log.write(event="listener_start", endpoint=args.endpoint, duration_s=args.duration_s)

    last_sys_status = None
    deadline = time.time() + args.duration_s
    try:
        while time.time() < deadline:
            msg = conn.recv_match(blocking=True, timeout=1.0)
            if msg is None:
                continue
            mtype = msg.get_type()
            if mtype not in WATCHED_TYPES:
                continue
            record = {"mavpackettype": mtype, "src_system": msg.get_srcSystem(), "src_component": msg.get_srcComponent()}
            if mtype == "HEARTBEAT":
                record["custom_mode"] = msg.custom_mode
                record["base_mode"] = msg.base_mode
            elif mtype == "SYS_STATUS":
                last_sys_status = msg
                record["onboard_control_sensors_health"] = msg.onboard_control_sensors_health
                record["battery_remaining_pct"] = msg.battery_remaining
                record["total_voltage_v"] = total_battery_voltage(sys_status_msg=msg)
            elif mtype == "BATTERY_STATUS":
                record["battery_remaining_pct"] = msg.battery_remaining
                record["total_voltage_v"] = total_battery_voltage(sys_status_msg=last_sys_status, battery_status_msg=msg)
            elif mtype == "STATUSTEXT":
                record["text"] = msg.text
                record["severity"] = msg.severity
            elif mtype == "PARAM_VALUE":
                pname = msg.param_id.rstrip("\x00") if isinstance(msg.param_id, str) else msg.param_id
                record["param_id"] = pname
                record["param_value"] = msg.param_value
            log.write(**record)
    finally:
        log.write(event="listener_end")
        log.close()


if __name__ == "__main__":
    main()
