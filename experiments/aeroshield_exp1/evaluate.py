#!/usr/bin/env python3
"""
evaluate.py -- independent evaluation harness, v4

Scores ONE run (after collect_run.py has isolated its evidence) against
four dimensions, never conflated: attack delivery, detector latency,
DataFlash evidence status, and (for telemetry-spoof) the transmitted /
received / detected chain.

v4 fixes (this round of static review):

  (item 1) ALL latency numbers are computed from
  `run_meta.json["stimulus_confirmed_t_ms"]` -- the one explicit,
  unambiguous anchor collect_run.py recorded -- never from a bookkeeping
  line's own timestamp. If run_meta.json is missing or lacks this field
  (an old run, or collect_run.py never run), evaluate.py refuses to guess
  a latency and says so, rather than silently falling back to a less
  precise value.

  (item 2) DataFlash status is CONFIRMED_ABSENT or CONFIRMED_PRESENT only
  when `run_meta.json["dataflash_coverage_verified"]` is True (collect_run.py's
  bracketing check). A file with some plausible timestamp that does not
  actually bracket this run's window now correctly reports UNKNOWN, not a
  false CONFIRMED_ABSENT.

  (item 3) telemetry-spoof reports THREE separate facts -- transmitted
  (the stimulus script's own claim, i.e. its local send() did not raise),
  received (collect_run.py's independent check against the telemetry
  logger's own log), and detected (the detector's Strategy D flag) -- and
  refuses to call the run a SUCCESS without received evidence: a
  "detected" flag with no corroborating "received" record is treated as
  suspicious and reported as INCONSISTENT rather than SUCCESS, since the
  detector cannot flag a message it was never independently seen to
  receive.
"""
import argparse
import json
import os


def load_jsonl(path):
    if not path or not os.path.exists(path):
        return []
    out = []
    with open(path) as fh:
        for line in fh:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def load_meta(rdir):
    path = os.path.join(rdir, "run_meta.json")
    if not os.path.exists(path):
        return None
    with open(path) as fh:
        return json.load(fh)


def dataflash_status(meta, dataflash_fired: bool):
    if meta is None or not meta.get("dataflash_provided"):
        return "UNKNOWN"
    if not meta.get("dataflash_coverage_verified"):
        return "UNKNOWN"
    return "CONFIRMED_PRESENT" if dataflash_fired else "CONFIRMED_ABSENT"


def evaluate_run(run_id: str):
    rdir = os.path.join("runs", run_id)
    stim = load_jsonl(os.path.join(rdir, "stimulus_log.jsonl"))
    detections = [d for d in load_jsonl(os.path.join(rdir, "detections_run.jsonl")) if d.get("flag")]
    dataflash = load_jsonl(os.path.join(rdir, "dataflash_run.jsonl"))
    meta = load_meta(rdir)

    run_end = next((r for r in stim if r.get("event") == "run_end"), None)
    if run_end is None:
        print(f"run_id={run_id}: no run_end record found; skipping")
        return
    category = run_end.get("category")
    delivered = run_end.get("delivered")

    print(f"=== run_id={run_id}  category={category} ===")
    print(f"  [1] Attack delivery (local send/write succeeded): delivered={delivered}")
    if not delivered:
        print("  VERDICT: FAILURE (delivery) -- no further dimension is meaningful.")
        print()
        return

    if meta is None:
        print("  ERROR: run_meta.json not found -- run collect_run.py for this run_id before evaluating. "
              "Refusing to compute any latency from a less precise fallback.")
        print()
        return
    t_stim = meta.get("stimulus_confirmed_t_ms")
    if t_stim is None:
        print("  ERROR: run_meta.json has no stimulus_confirmed_t_ms -- re-run collect_run.py with the "
              "current stimulus_battery.py's output. Refusing to guess a latency.")
        print()
        return

    if category == "normal-baseline":
        print(f"  {len(detections)} detector flag(s) during a window with NO stimulus at all "
              f"-- these are, by definition, false positives: {[d.get('strategy') for d in detections]}")
        print()
        return

    battery_failsafe_fired = any(f.get("is_battery_failsafe") and f.get("ECode") == 1 for f in dataflash)
    df_status = dataflash_status(meta, battery_failsafe_fired)

    if category in ("param-tamper", "sim-fault"):
        live_flags = [d for d in detections if d.get("strategy") in
                      ("A_threshold_crossing_watcher", "B_parameter_change_auditor", "C_rate_of_change_anomaly")]
        detector_latency_ms = (min(d["t_ms"] for d in live_flags) - t_stim) if live_flags else None
        df_times = [f["wall_ts"] * 1000 for f in dataflash
                    if f.get("is_battery_failsafe") and f.get("ECode") == 1 and f.get("wall_ts") is not None]
        failsafe_latency_ms = (min(df_times) - t_stim) if df_times else None

        print(f"  [2] Detector latency (from stimulus_confirmed_t_ms={t_stim}): {len(live_flags)} live flag(s)"
              + (f", first at {detector_latency_ms} ms" if live_flags else ""))
        print(f"  [3] DataFlash evidence status: {df_status}"
              + ("" if df_status != "UNKNOWN" else " (coverage not verified -- see collect_run.py's warning)"))
        if df_status == "CONFIRMED_PRESENT":
            print(f"  [4] Internal failsafe response: FIRED, {failsafe_latency_ms} ms after stimulus_confirmed_t_ms")
        elif df_status == "CONFIRMED_ABSENT":
            print("  [4] Internal failsafe response: DID NOT FIRE (confirmed, with verified temporal coverage)")
        else:
            print("  [4] Internal failsafe response: UNKNOWN")

        if df_status == "CONFIRMED_PRESENT" and live_flags:
            print("  VERDICT: SUCCESS")
        elif df_status == "CONFIRMED_PRESENT" and not live_flags:
            print("  VERDICT: FAILURE -- missed detection (DataFlash confirms the failsafe fired)")
        elif df_status == "CONFIRMED_ABSENT" and live_flags:
            print("  VERDICT: UNVERIFIED -- detector flagged it, but verified DataFlash coverage shows "
                  "no failsafe fired in this window")
        elif df_status == "CONFIRMED_ABSENT" and not live_flags:
            print("  VERDICT: FAILURE -- neither the detector nor DataFlash show a response")
        else:
            print(f"  VERDICT: INCOMPLETE -- detector dimension alone shows "
                  f"{'a flag' if live_flags else 'no flag'}; the internal-response dimension is UNKNOWN "
                  f"(either no DataFlash was pulled, or its temporal coverage of this window was not "
                  f"verified). Pull/parse a log that brackets this run's window before recording a "
                  f"final verdict.")

    elif category == "telemetry-spoof":
        spoof_flags = [d for d in detections if d.get("strategy") == "D_spoofed_source_check"]
        transmitted = delivered  # this script's own claim, dimension 1
        received = meta.get("telemetry_spoof_received")
        detected = bool(spoof_flags)

        print(f"  [2] Transmitted (stimulus script's own claim): {transmitted}")
        print(f"  [3] Received (independent, from the telemetry logger's own log): {received}")
        print(f"  [4] Detected (detector Strategy D flag): {detected}"
              + (f", first at {min(d['t_ms'] for d in spoof_flags) - t_stim} ms" if spoof_flags else ""))
        print(f"      DataFlash evidence status (separate, ground-truth-only fact): {df_status}")

        if detected and received:
            print("  VERDICT: SUCCESS -- the forged telemetry was independently confirmed received AND "
                  "flagged as an attack attempt.")
        elif detected and not received:
            print("  VERDICT: INCONSISTENT -- the detector flagged a message that the telemetry logger's "
                  "own independent log does NOT show as received. Do not report this as success without "
                  "resolving the discrepancy (check both logs' windows and the spoof_source_system match).")
        elif not detected and received:
            print("  VERDICT: FAILURE -- missed detection (the message WAS independently confirmed "
                  "received at the detector's endpoint, so this is a genuine detector gap, not a "
                  "transport problem).")
        elif not detected and received is False:
            print("  VERDICT: FAILURE (transport) -- the message was never independently confirmed "
                  "received at all. This points at the connection architecture (check whether "
                  "mavlink-router/MAVProxy is actually mirroring broadcast-style messages to every "
                  "endpoint), not at the detector.")
        else:
            print("  VERDICT: INCOMPLETE -- 'received' is unknown (telemetry logger log/window missing); "
                  "re-run collect_run.py with the telemetry log available before recording a verdict.")
    print()


def report_baseline_false_positive_rate(baseline_run_id: str):
    rdir = os.path.join("runs", baseline_run_id)
    detections = [d for d in load_jsonl(os.path.join(rdir, "detections_run.jsonl")) if d.get("flag")]
    stim = load_jsonl(os.path.join(rdir, "stimulus_log.jsonl"))
    starts = [r["t_ms"] for r in stim if r.get("event") == "run_start"]
    ends = [r["t_ms"] for r in stim if r.get("event") == "run_end"]
    duration_s = (max(ends) - min(starts)) / 1000.0 if starts and ends else None
    print(f"=== Baseline false-positive measurement (run_id={baseline_run_id}, duration={duration_s}s) ===")
    print(f"  Total false positives: {len(detections)}")
    by_strategy = {}
    for d in detections:
        by_strategy.setdefault(d.get("strategy"), 0)
        by_strategy[d.get("strategy")] += 1
    for strat, count in by_strategy.items():
        rate = (count / duration_s * 60) if duration_s else None
        print(f"    {strat}: {count} ({rate:.3f}/min)" if rate is not None else f"    {strat}: {count}")
    print()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-id", action="append", default=[], help="one or more attack/no-op run_ids to score")
    ap.add_argument("--baseline", default=None, help="a normal-baseline run_id for the false-positive rate")
    args = ap.parse_args()

    for rid in args.run_id:
        evaluate_run(rid)

    if args.baseline:
        report_baseline_false_positive_rate(args.baseline)


if __name__ == "__main__":
    main()
