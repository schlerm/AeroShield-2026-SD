#!/usr/bin/env python3
"""
baseline_normal.py -- a TRUE normal-operation baseline

Does nothing to the vehicle at all. Marks a time window, in the same
run-log format stimulus_battery.py uses (category="normal-baseline"), so
evaluate.py can treat every detector flag inside this window as an
unconditional false positive.

Run this with the detector and telemetry logger already running, BEFORE
any stimulus category.
"""
import argparse
import os
import time

from mavlink_common import JsonlLogger, new_run_id, write_last_run_id


def run_dir_for(run_id: str) -> str:
    d = os.path.join("runs", run_id)
    os.makedirs(d, exist_ok=True)
    return d


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--duration-s", type=float, default=120.0)
    ap.add_argument("--run-id", default=None)
    args = ap.parse_args()

    run_id = args.run_id or new_run_id()
    rdir = run_dir_for(run_id)
    log = JsonlLogger(os.path.join(rdir, "stimulus_log.jsonl"))

    log.write(event="run_start", run_id=run_id, category="normal-baseline")
    print(f"run_id={run_id} normal-baseline running for {args.duration_s}s -- do not touch the vehicle")
    time.sleep(args.duration_s)
    log.write(event="run_end", run_id=run_id, category="normal-baseline", delivered=True, before_value=None)
    log.close()
    write_last_run_id(run_id)
    print(f"run_id={run_id} normal-baseline complete; log_dir={rdir}")


if __name__ == "__main__":
    main()
