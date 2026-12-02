"""
telemetry_logger.py -- READ-ONLY raw MAVLink telemetry logger for DVD/SITL.

Connects to a MAVProxy output port and logs every message received as JSONL.
Never sends anything.

Usage:
  python telemetry_logger.py --endpoint udpin:127.0.0.1:14553 \
      --duration-s 3600 --log data/telemetry_log.jsonl
"""
import argparse
import json
import os
import time

from pymavlink import mavutil


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--endpoint", required=True)
    ap.add_argument("--duration-s", type=float, required=True)
    ap.add_argument("--log", default="data/telemetry_log.jsonl")
    args = ap.parse_args()

    os.makedirs(os.path.dirname(args.log) or ".", exist_ok=True)
    conn = mavutil.mavlink_connection(args.endpoint)
    print(
        f"[telemetry_logger] listening (read-only) on {args.endpoint} "
        f"-> {args.log} for {args.duration_s}s"
    )

    t_end = time.time() + args.duration_s
    count = 0
    with open(args.log, "a") as f:
        while time.time() < t_end:
            msg = conn.recv_match(blocking=True, timeout=1.0)
            if msg is None:
                continue
            host_time = time.time()
            rec = msg.to_dict()
            rec["host_time"] = host_time
            rec["_msg_type"] = msg.get_type()
            rec["_src_system"] = msg.get_srcSystem()
            rec["_src_component"] = msg.get_srcComponent()
            f.write(json.dumps(rec) + "\n")
            f.flush()
            count += 1

    print(f"[telemetry_logger] done. logged {count} messages to {args.log}")


if __name__ == "__main__":
    main()
