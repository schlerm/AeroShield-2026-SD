#!/usr/bin/env python3
"""
test_v4_corrections.py -- synthetic regression tests for the v4 fixes.

Runs collect_run.py and evaluate.py as real subprocesses (the actual CLI
tools, not mocks) against hand-built synthetic run directories, in an
isolated temp working directory. No network, no DVD, no MAVLink needed --
these tests only exercise the log-correlation and scoring logic.

Run with:  python3 tests/test_v4_corrections.py
Exits 0 and prints "ALL TESTS PASSED" if every check holds; otherwise
prints which assertion failed and exits 1.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

BUNDLE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

FAILURES = []


def check(label, condition, detail=""):
    status = "PASS" if condition else "FAIL"
    print(f"[{status}] {label}" + (f" -- {detail}" if detail and not condition else ""))
    if not condition:
        FAILURES.append(label)


def write_jsonl(path, records):
    with open(path, "w") as fh:
        for r in records:
            fh.write(json.dumps(r) + "\n")


def run(cmd, cwd):
    result = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    return result.returncode, result.stdout + result.stderr


def make_run_dir(workdir, run_id, records):
    rdir = os.path.join(workdir, "runs", run_id)
    os.makedirs(rdir, exist_ok=True)
    write_jsonl(os.path.join(rdir, "stimulus_log.jsonl"), records)
    return rdir


# ---------------------------------------------------------------------------
# Test 1 (item 1): latency must be computed from stimulus_confirmed_t_ms,
# which is DELIBERATELY set earlier than the run_end bookkeeping line's own
# t_ms (simulating real processing delay between confirmation and the
# run_end write). A detector flag arriving AFTER the default 5s window but
# within the sanity multiplier must trigger a WARNING, not be silently
# dropped without any trace.
# ---------------------------------------------------------------------------
def test_latency_anchored_to_stimulus_timestamp(workdir):
    run_id = "test-latency-001"
    t_confirm = 1_800_000_000_000          # the TRUE moment of confirmation
    t_bookkeeping = t_confirm + 1500        # run_end written 1.5s later (processing delay)
    records = [
        {"event": "run_start", "run_id": run_id, "category": "param-tamper", "t_ms": t_confirm - 50},
        {"category": "param-tamper", "param": "BATT_LOW_VOLT", "before": 10.5, "requested": 16.6,
         "stimulus_confirmed_t_ms": t_confirm, "delivered": True, "reported_value": 16.6,
         "matches_requested": True, "t_ms": t_confirm},
        {"event": "run_end", "run_id": run_id, "category": "param-tamper", "delivered": True,
         "before_value": 10.5, "stimulus_confirmed_t_ms": t_confirm, "t_ms": t_bookkeeping},
    ]
    make_run_dir(workdir, run_id, records)

    # A detector flag 600ms after the TRUE stimulus time, but only -900ms
    # relative to the (later) bookkeeping time. If latency were wrongly
    # anchored to t_bookkeeping, this flag would look like it preceded the
    # stimulus, which is nonsensical.
    det_path = os.path.join(workdir, "detections.jsonl")
    write_jsonl(det_path, [{"strategy": "A_threshold_crossing_watcher", "flag": True, "t_ms": t_confirm + 600}])
    write_jsonl(os.path.join(workdir, "telemetry_log.jsonl"), [{"event": "noop", "t_ms": t_confirm + 700}])

    # A SECOND, LATE flag at +6.2s (past the default 5s detector window,
    # but inside the 4x sanity bound) -- must be WARNED about, not silently vanish.
    write_jsonl(det_path, [
        {"strategy": "A_threshold_crossing_watcher", "flag": True, "t_ms": t_confirm + 600},
        {"strategy": "C_rate_of_change_anomaly", "flag": True, "t_ms": t_confirm + 6200},
    ])

    rc, out = run(["python3", "collect_run.py", "--run-id", run_id,
                   "--telemetry", "telemetry_log.jsonl", "--detections", "detections.jsonl"], workdir)
    check("test1: collect_run.py exits 0", rc == 0, out)
    check("test1: WARNING about the late (6.2s) flag is printed", "WARNING" in out and "late" in out.lower(), out)

    with open(os.path.join(workdir, "runs", run_id, "run_meta.json")) as fh:
        meta = json.load(fh)
    check("test1: run_meta records stimulus_confirmed_t_ms == the TRUE confirmation time, not bookkeeping time",
          meta["stimulus_confirmed_t_ms"] == t_confirm,
          f"got {meta['stimulus_confirmed_t_ms']}, expected {t_confirm} (bookkeeping was {t_bookkeeping})")

    with open(os.path.join(workdir, "runs", run_id, "detections_run.jsonl")) as fh:
        kept = [json.loads(l) for l in fh if l.strip()]
    check("test1: only the in-window (+600ms) flag is kept, the late (+6.2s) one is excluded",
          len(kept) == 1 and kept[0]["t_ms"] == t_confirm + 600, kept)

    rc, out = run(["python3", "evaluate.py", "--run-id", run_id], workdir)
    check("test1: evaluate.py reports a 600 ms latency (anchored to stimulus_confirmed_t_ms)",
          "600 ms" in out, out)
    check("test1: evaluate.py does NOT report a negative or bookkeeping-anchored latency",
          "-900 ms" not in out and "900 ms" not in out, out)


# ---------------------------------------------------------------------------
# Test 2 (item 2): a DataFlash file containing a plausible timestamp that is
# OUTSIDE this run's window must NOT be reported as CONFIRMED_ABSENT -- it
# must be UNKNOWN, because temporal coverage of the run's own window was
# never verified.
# ---------------------------------------------------------------------------
def test_dataflash_requires_verified_coverage(workdir):
    run_id = "test-coverage-001"
    t_confirm = 1_800_100_000_000
    records = [
        {"event": "run_start", "run_id": run_id, "category": "sim-fault", "t_ms": t_confirm - 50},
        {"category": "sim-fault", "param": "SIM_BATT_VOLTAGE", "before": 16.8, "requested": 9.5,
         "stimulus_confirmed_t_ms": t_confirm, "delivered": True, "reported_value": 9.5,
         "matches_requested": True, "t_ms": t_confirm},
        {"event": "run_end", "run_id": run_id, "category": "sim-fault", "delivered": True,
         "before_value": 16.8, "stimulus_confirmed_t_ms": t_confirm, "t_ms": t_confirm + 300},
    ]
    make_run_dir(workdir, run_id, records)
    write_jsonl(os.path.join(workdir, "detections.jsonl"), [])
    write_jsonl(os.path.join(workdir, "telemetry_log.jsonl"), [{"event": "noop", "t_ms": t_confirm + 400}])

    # A dataflash file whose ONLY plausible timestamp is from an entirely
    # different period -- one full hour before this run even started.
    # v3's check (`any(wall_ts is not None)`) would have wrongly accepted
    # this as "plausible timestamps present" and gone on to report
    # CONFIRMED_ABSENT. v4 must refuse.
    unrelated_ts = (t_confirm / 1000.0) - 3600
    write_jsonl(os.path.join(workdir, "dataflash_stale.jsonl"), [
        {"mavpackettype": "BAT", "Volt": 16.2, "wall_ts": unrelated_ts},
    ])

    rc, out = run(["python3", "collect_run.py", "--run-id", run_id,
                   "--telemetry", "telemetry_log.jsonl", "--detections", "detections.jsonl",
                   "--dataflash", "dataflash_stale.jsonl"], workdir)
    check("test2: collect_run.py exits 0", rc == 0, out)
    check("test2: collect_run.py prints the coverage-not-verified warning", "coverage" in out.lower(), out)

    with open(os.path.join(workdir, "runs", run_id, "run_meta.json")) as fh:
        meta = json.load(fh)
    check("test2: dataflash_coverage_verified is False for an out-of-window log",
          meta["dataflash_coverage_verified"] is False, meta)

    rc, out = run(["python3", "evaluate.py", "--run-id", run_id], workdir)
    check("test2: evaluate.py reports UNKNOWN, not CONFIRMED_ABSENT", "UNKNOWN" in out, out)
    check("test2: evaluate.py does NOT report CONFIRMED_ABSENT", "CONFIRMED_ABSENT" not in out, out)
    check("test2: evaluate.py's verdict is INCOMPLETE, not FAILURE", "INCOMPLETE" in out, out)

    # Now the positive case: a dataflash file that genuinely BRACKETS the
    # window (one entry before, one after) and has no matching ERR --
    # THIS should be CONFIRMED_ABSENT.
    t_start_s = (t_confirm - 1000) / 1000.0
    t_end_s = (t_confirm + 20000) / 1000.0
    write_jsonl(os.path.join(workdir, "dataflash_good.jsonl"), [
        {"mavpackettype": "BAT", "Volt": 16.2, "wall_ts": t_start_s + 0.1},
        {"mavpackettype": "BAT", "Volt": 16.1, "wall_ts": t_end_s - 0.1},
    ])
    rc, out = run(["python3", "collect_run.py", "--run-id", run_id,
                   "--telemetry", "telemetry_log.jsonl", "--detections", "detections.jsonl",
                   "--dataflash", "dataflash_good.jsonl"], workdir)
    with open(os.path.join(workdir, "runs", run_id, "run_meta.json")) as fh:
        meta2 = json.load(fh)
    check("test2b: a log that genuinely brackets the window IS verified",
          meta2["dataflash_coverage_verified"] is True, meta2)
    rc, out = run(["python3", "evaluate.py", "--run-id", run_id], workdir)
    check("test2b: evaluate.py now reports CONFIRMED_ABSENT (no ERR, but coverage verified)",
          "CONFIRMED_ABSENT" in out, out)


# ---------------------------------------------------------------------------
# Test 3 (item 3): telemetry-spoof must distinguish transmitted / received /
# detected, and must never report SUCCESS without independent receiver
# evidence.
# ---------------------------------------------------------------------------
def make_spoof_run(workdir, run_id, t_confirm, spoof_src=99):
    records = [
        {"event": "run_start", "run_id": run_id, "category": "telemetry-spoof", "t_ms": t_confirm - 50},
        {"category": "telemetry-spoof", "claimed_battery_remaining_pct": 5, "spoof_source_system": spoof_src,
         "transmitted": True, "send_error": None, "stimulus_confirmed_t_ms": t_confirm, "t_ms": t_confirm},
        {"event": "run_end", "run_id": run_id, "category": "telemetry-spoof", "delivered": True,
         "before_value": None, "stimulus_confirmed_t_ms": t_confirm,
         "spoof_source_system": spoof_src, "t_ms": t_confirm + 100},
    ]
    make_run_dir(workdir, run_id, records)
    return records


def test_telemetry_spoof_tiering(workdir):
    # Case A: transmitted + received (telemetry logger saw src=99) + detected -> SUCCESS
    run_a = "test-spoof-success"
    t0 = 1_800_200_000_000
    make_spoof_run(workdir, run_a, t0, spoof_src=99)
    write_jsonl(os.path.join(workdir, "telemetry_log.jsonl"),
                [{"mavpackettype": "BATTERY_STATUS", "src_system": 99, "src_component": 1, "t_ms": t0 + 50}])
    write_jsonl(os.path.join(workdir, "detections.jsonl"),
                [{"strategy": "D_spoofed_source_check", "flag": True, "src_system": 99, "t_ms": t0 + 80}])
    run(["python3", "collect_run.py", "--run-id", run_a,
         "--telemetry", "telemetry_log.jsonl", "--detections", "detections.jsonl"], workdir)
    with open(os.path.join(workdir, "runs", run_a, "run_meta.json")) as fh:
        meta_a = json.load(fh)
    check("test3a: telemetry_spoof_received is True when the telemetry logger independently saw src=99",
          meta_a["telemetry_spoof_received"] is True, meta_a)
    rc, out = run(["python3", "evaluate.py", "--run-id", run_a], workdir)
    check("test3a: VERDICT is SUCCESS when transmitted+received+detected all hold", "VERDICT: SUCCESS" in out, out)

    # Case B: transmitted, but NEVER received at all (telemetry logger saw
    # nothing from src=99) and not detected -- must be FAILURE (transport),
    # never SUCCESS, and must say so is a transport/architecture issue.
    run_b = "test-spoof-transport-failure"
    t1 = 1_800_300_000_000
    make_spoof_run(workdir, run_b, t1, spoof_src=99)
    write_jsonl(os.path.join(workdir, "telemetry_log.jsonl"), [{"event": "noop", "t_ms": t1 + 50}])
    write_jsonl(os.path.join(workdir, "detections.jsonl"), [])
    run(["python3", "collect_run.py", "--run-id", run_b,
         "--telemetry", "telemetry_log.jsonl", "--detections", "detections.jsonl"], workdir)
    with open(os.path.join(workdir, "runs", run_b, "run_meta.json")) as fh:
        meta_b = json.load(fh)
    check("test3b: telemetry_spoof_received is False when nothing arrived", meta_b["telemetry_spoof_received"] is False, meta_b)
    rc, out = run(["python3", "evaluate.py", "--run-id", run_b], workdir)
    check("test3b: VERDICT is FAILURE (transport), not SUCCESS", "FAILURE (transport)" in out, out)
    check("test3b: never reports SUCCESS without receiver evidence", "VERDICT: SUCCESS" not in out, out)

    # Case C: an INCONSISTENT case -- a detector flag exists but the
    # telemetry logger's own log shows nothing received. Must not be
    # silently accepted as SUCCESS; must be flagged as inconsistent.
    run_c = "test-spoof-inconsistent"
    t2 = 1_800_400_000_000
    make_spoof_run(workdir, run_c, t2, spoof_src=99)
    write_jsonl(os.path.join(workdir, "telemetry_log.jsonl"), [{"event": "noop", "t_ms": t2 + 50}])  # nothing received
    write_jsonl(os.path.join(workdir, "detections.jsonl"),
                [{"strategy": "D_spoofed_source_check", "flag": True, "src_system": 99, "t_ms": t2 + 80}])
    run(["python3", "collect_run.py", "--run-id", run_c,
         "--telemetry", "telemetry_log.jsonl", "--detections", "detections.jsonl"], workdir)
    rc, out = run(["python3", "evaluate.py", "--run-id", run_c], workdir)
    check("test3c: a 'detected' flag with no independent receipt is INCONSISTENT, not SUCCESS",
          "INCONSISTENT" in out and "VERDICT: SUCCESS" not in out, out)


def main():
    with tempfile.TemporaryDirectory() as tmp:
        workdir = os.path.join(tmp, "work")
        os.makedirs(workdir)
        for name in ("collect_run.py", "evaluate.py", "mavlink_common.py"):
            shutil.copy(os.path.join(BUNDLE_DIR, name), os.path.join(workdir, name))

        test_latency_anchored_to_stimulus_timestamp(workdir)
        test_dataflash_requires_verified_coverage(workdir)
        test_telemetry_spoof_tiering(workdir)

    print()
    if FAILURES:
        print(f"{len(FAILURES)} CHECK(S) FAILED:")
        for f in FAILURES:
            print(f"  - {f}")
        sys.exit(1)
    print("ALL TESTS PASSED")


if __name__ == "__main__":
    main()
