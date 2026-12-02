"""
attitude_detector.py -- READ-ONLY MAVLink detector for spoofed/injected
ATTITUDE messages. Never sends anything. Flags:

  - ATTITUDE messages arriving from more than one distinct (system, component)
    pair (possible injection alongside genuine telemetry)
  - Implausible frame-to-frame jumps in roll/pitch/yaw
  - Non-monotonic time_boot_ms values from the same source

Usage:
  python attitude_detector.py --endpoint udpin:127.0.0.1:14552 \
      --log data/detections.jsonl
"""
import argparse
import json
import math
import os
import time
from collections import deque

from pymavlink import mavutil

MAX_PLAUSIBLE_RATE_RAD_S = 6.0  # generous upper bound for attitude rate of change


def angle_diff(a, b):
    d = a - b
    while d > math.pi:
        d -= 2 * math.pi
    while d < -math.pi:
        d += 2 * math.pi
    return d


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--endpoint", required=True)
    ap.add_argument("--log", default="data/detections.jsonl")
    ap.add_argument(
        "--duration-s",
        type=float,
        default=None,
        help="optional; runs until interrupted (Ctrl+C) if omitted",
    )
    args = ap.parse_args()

    os.makedirs(os.path.dirname(args.log) or ".", exist_ok=True)
    conn = mavutil.mavlink_connection(args.endpoint)
    print(f"[attitude_detector] listening (read-only) on {args.endpoint} -> {args.log}")

    last_by_source = {}  # (sysid, compid) -> (host_time, roll, pitch, yaw, time_boot_ms)
    seen_sources = deque(maxlen=50)
    t_end = time.time() + args.duration_s if args.duration_s else None

    with open(args.log, "a") as logf:
        while t_end is None or time.time() < t_end:
            msg = conn.recv_match(type="ATTITUDE", blocking=True, timeout=1.0)
            if msg is None:
                continue
            host_time = time.time()
            src = (msg.get_srcSystem(), msg.get_srcComponent())
            alerts = []

            if src not in seen_sources:
                seen_sources.append(src)
                if len(set(seen_sources)) > 1:
                    alerts.append("multiple_attitude_sources")

            prev = last_by_source.get(src)
            if prev is not None:
                pt, proll, ppitch, pyaw, ptb = prev
                dt = max(host_time - pt, 1e-3)
                rroll = abs(angle_diff(msg.roll, proll)) / dt
                rpitch = abs(angle_diff(msg.pitch, ppitch)) / dt
                ryaw = abs(angle_diff(msg.yaw, pyaw)) / dt
                if max(rroll, rpitch, ryaw) > MAX_PLAUSIBLE_RATE_RAD_S:
                    alerts.append("implausible_attitude_rate")
                if msg.time_boot_ms < ptb:
                    alerts.append("nonmonotonic_time_boot_ms")

            last_by_source[src] = (host_time, msg.roll, msg.pitch, msg.yaw, msg.time_boot_ms)

            rec = {
                "host_time": host_time,
                "src_system": src[0],
                "src_component": src[1],
                "roll": msg.roll,
                "pitch": msg.pitch,
                "yaw": msg.yaw,
                "time_boot_ms": msg.time_boot_ms,
                "alerts": alerts,
            }
            logf.write(json.dumps(rec) + "\n")
            logf.flush()
            if alerts:
                print(
                    f"[attitude_detector] ALERT {alerts} from sysid={src[0]} "
                    f"compid={src[1]} roll={msg.roll:.2f} pitch={msg.pitch:.2f} "
                    f"yaw={msg.yaw:.2f}"
                )


if __name__ == "__main__":
    main()
