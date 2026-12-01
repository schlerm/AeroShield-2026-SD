#!/usr/bin/env python3
"""
dataflash_check.py -- the independent, ground-truth check

Parses the DataFlash .bin log DVD's SITL instance writes, independent of
anything the stimulus/telemetry/detector scripts observed live. Looks for:
  ERR  Subsys == 6 (FAILSAFE_BATT): ECode 1 = triggered, ECode 0 = resolved
  MODE entries
  BAT  entries (the autopilot's OWN recorded voltage, never the
       attacker's claimed value)

Timestamp note: TimeUS is microseconds SINCE BOOT, not wall-clock. pymavlink's
DFReader estimates a wall-clock '_timestamp' per message from the log's own
GPS time references when present; this is a best-effort estimate, not a
guarantee. If it is missing or clearly wrong (e.g. before 2020), 'wall_ts'
is reported as None so collect_run.py never silently uses a bad value.

Usage:
  python3 dataflash_check.py --log /path/to/00000001.BIN
Pull the log via DVD's Companion Computer Web Interface (http://localhost:3000),
which exposes the simulated SD card's flight logs (see README).
"""
import argparse
import json
import time

from pymavlink import DFReader

FAILSAFE_BATT_SUBSYS = 6
PLAUSIBLE_EPOCH_FLOOR = time.mktime((2020, 1, 1, 0, 0, 0, 0, 0, 0))


def plausible_timestamp(msg):
    ts = getattr(msg, "_timestamp", None)
    if ts is None or ts < PLAUSIBLE_EPOCH_FLOOR:
        return None
    return ts


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--log", required=True)
    ap.add_argument("--out", default="dataflash_findings.jsonl")
    args = ap.parse_args()

    reader = DFReader.DFReader_binary(args.log)
    findings = []

    while True:
        msg = reader.recv_msg()
        if msg is None:
            break
        mtype = msg.get_type()
        wall_ts = plausible_timestamp(msg)

        if mtype == "ERR":
            findings.append({
                "mavpackettype": "ERR", "TimeUS": getattr(msg, "TimeUS", None), "wall_ts": wall_ts,
                "Subsys": msg.Subsys, "ECode": msg.ECode,
                "is_battery_failsafe": msg.Subsys == FAILSAFE_BATT_SUBSYS,
            })
        elif mtype == "MODE":
            findings.append({
                "mavpackettype": "MODE", "TimeUS": getattr(msg, "TimeUS", None), "wall_ts": wall_ts,
                "Mode": getattr(msg, "Mode", getattr(msg, "ModeNum", None)), "Rsn": getattr(msg, "Rsn", None),
            })
        elif mtype == "BAT":
            findings.append({
                "mavpackettype": "BAT", "TimeUS": getattr(msg, "TimeUS", None), "wall_ts": wall_ts,
                "Volt": getattr(msg, "Volt", None), "Inst": getattr(msg, "Inst", None),
            })

    with open(args.out, "w") as fh:
        for f in findings:
            fh.write(json.dumps(f) + "\n")

    battery_failsafe_events = [f for f in findings if f.get("is_battery_failsafe")]
    print(f"Parsed {len(findings)} relevant entries -> {args.out}")
    print(f"Battery-failsafe ERR entries found: {len(battery_failsafe_events)}")
    for e in battery_failsafe_events:
        verdict = "TRIGGERED" if e["ECode"] == 1 else ("RESOLVED" if e["ECode"] == 0 else f"ECode={e['ECode']}")
        print(f"  TimeUS={e['TimeUS']} wall_ts={e['wall_ts']}  {verdict}")
    if not battery_failsafe_events:
        print("No ERR Subsys=6 entries found in THIS log -- the internal battery failsafe did NOT fire "
              "in the period this log covers. This is a confirmed-absent finding only for a log you "
              "actually parsed; it says nothing about a run you never pulled a log for at all.")


if __name__ == "__main__":
    main()
