#!/usr/bin/env python3
"""
collect_run.py -- isolate one run's evidence from the continuously-running
telemetry/detector/dataflash logs, v4

v4 fixes (this round of static review):

  (item 1) The observation window is now anchored to the stimulus
  script's explicit `stimulus_confirmed_t_ms` (read from its run_end
  record), NOT to the spread between run_start/run_end -- those two
  happen moments apart since the stimulus script exits right after
  logging, so that spread was never a meaningful window boundary. The
  stimulus timestamp and each window's end are recorded as SEPARATE,
  named fields in run_meta.json (`stimulus_confirmed_t_ms`,
  `detector_window_end_ms`, `dataflash_window_end_ms`), so every later
  latency calculation anchors to the one real event, auditably. A new
  check also WARNS (does not silently drop) if detector flags exist
  after the window end but before a generous sanity bound -- evidence the
  margin was too tight, not nothing to see.

  (item 2) CONFIRMED_ABSENT for the DataFlash dimension now requires
  VERIFIED TEMPORAL COVERAGE: at least one entry (any type, not just ERR)
  with a plausible timestamp at or before the window start, AND at least
  one at or after the window end. A file that merely CONTAINS some
  plausible timestamp somewhere (v3's check) proved nothing about
  whether it actually covers the run's own window; a log from an
  unrelated period could satisfy that and still get reported as
  "confirmed absent," which is wrong. Without verified bracketing
  coverage, the status is UNKNOWN, regardless of whether a matching ERR
  entry happened to be found.

  (item 3) For telemetry-spoof runs, independently checks whether a
  BATTERY_STATUS record with the stimulus's own recorded
  spoof_source_system appears in the telemetry logger's OWN window
  (telemetry_run.jsonl) -- this is the 'received' dimension, confirmed
  or refuted from a log the stimulus script itself never touches.

Usage:
  python3 collect_run.py --run-id <id> \\
      --telemetry telemetry_log.jsonl --detections detections.jsonl \\
      [--dataflash dataflash_findings.jsonl]
"""
import argparse
import json
import os

COVERAGE_TOLERANCE_S = 2.0       # how close to window start/end a bracketing entry must be
LATE_FLAG_SANITY_MULTIPLIER = 4  # how far past the window to look for "late" flags worth a warning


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


def write_jsonl(path, records):
    with open(path, "w") as fh:
        for r in records:
            fh.write(json.dumps(r) + "\n")


def get_stimulus_record(stim, category):
    """Finds the category-specific stimulus record (not run_end) that
    carries stimulus_confirmed_t_ms and, for telemetry-spoof,
    spoof_source_system."""
    for r in stim:
        if r.get("category") == category and "stimulus_confirmed_t_ms" in r:
            return r
    return None


def verify_dataflash_coverage(dataflash, window_start_s, window_end_s, tolerance_s=COVERAGE_TOLERANCE_S):
    """Item 2's fix: requires an entry (ANY type) bracketing BOTH ends of
    the window, not merely the presence of some plausible timestamp
    anywhere in the file."""
    ts = [d["wall_ts"] for d in dataflash if d.get("wall_ts") is not None]
    if not ts:
        return False
    has_before = any(t <= window_start_s + tolerance_s for t in ts)
    has_after = any(t >= window_end_s - tolerance_s for t in ts)
    return has_before and has_after


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--telemetry", default="telemetry_log.jsonl")
    ap.add_argument("--detections", default="detections.jsonl")
    ap.add_argument("--dataflash", default=None)
    ap.add_argument("--detector-window-s", type=float, default=5.0,
                     help="how long after stimulus_confirmed_t_ms to look for live detector flags")
    ap.add_argument("--dataflash-window-s", type=float, default=20.0,
                     help="how long after stimulus_confirmed_t_ms to look for a DataFlash ERR "
                          "(must exceed BATT_LOW_TIMER, default 10s)")
    args = ap.parse_args()

    rdir = os.path.join("runs", args.run_id)
    stim_path = os.path.join(rdir, "stimulus_log.jsonl")
    stim = load_jsonl(stim_path)
    run_end = next((r for r in stim if r.get("event") == "run_end"), None)
    if run_end is None:
        raise SystemExit(f"run_id {args.run_id}: stimulus log at {stim_path} has no run_end record")
    category = run_end.get("category")

    if category == "normal-baseline":
        # No stimulus at all in this category -- anchor the window at
        # run_start instead of requiring a stimulus_confirmed_t_ms.
        run_start = next((r for r in stim if r.get("event") == "run_start"), None)
        if run_start is None:
            raise SystemExit(f"run_id {args.run_id}: normal-baseline has no run_start record")
        t_stim = run_start["t_ms"]
        category_record = {}
    else:
        category_record = get_stimulus_record(stim, category)
        if category_record is None or "stimulus_confirmed_t_ms" not in category_record:
            raise SystemExit(
                f"run_id {args.run_id}: no stimulus_confirmed_t_ms found for category={category}. "
                f"This run predates the v4 stimulus script, or the category-specific record is missing; "
                f"re-run the stimulus with the current stimulus_battery.py."
            )
        t_stim = category_record["stimulus_confirmed_t_ms"]

    if category == "normal-baseline":
        # The window is the whole baseline period, not a short post-stimulus margin.
        run_end_rec = next((r for r in stim if r.get("event") == "run_end"), None)
        det_window_end = run_end_rec["t_ms"]
        df_window_end = run_end_rec["t_ms"]
    else:
        det_window_end = t_stim + args.detector_window_s * 1000
        df_window_end = t_stim + args.dataflash_window_s * 1000

    detections = load_jsonl(args.detections)
    det_window = [d for d in detections if t_stim - 1000 <= d.get("t_ms", -1) <= det_window_end]
    write_jsonl(os.path.join(rdir, "detections_run.jsonl"), det_window)

    # Item 1's "do not silently drop late alerts" fix: look further past
    # the window and WARN if something is there, instead of just cutting
    # the window and moving on.
    late_window_end = t_stim + args.detector_window_s * 1000 * LATE_FLAG_SANITY_MULTIPLIER
    late_flags = [d for d in detections if det_window_end < d.get("t_ms", -1) <= late_window_end]
    if late_flags:
        print(f"WARNING: {len(late_flags)} detector flag(s) occurred AFTER the "
              f"{args.detector_window_s}s detector window but within "
              f"{args.detector_window_s * LATE_FLAG_SANITY_MULTIPLIER}s of the stimulus. "
              f"These are EXCLUDED from detections_run.jsonl -- re-run with a larger "
              f"--detector-window-s if these are legitimate delayed alerts, rather than "
              f"assuming the current window was sufficient.")
        for f in late_flags:
            print(f"    late (excluded): {f}")

    telemetry = load_jsonl(args.telemetry)
    tel_window = [d for d in telemetry if t_stim - 1000 <= d.get("t_ms", -1) <= df_window_end]
    write_jsonl(os.path.join(rdir, "telemetry_run.jsonl"), tel_window)

    # Item 3: independent 'received' check for telemetry-spoof, from the
    # telemetry logger's OWN log -- never the stimulus script's own claim.
    telemetry_spoof_received = None
    telemetry_spoof_received_t_ms = None
    if category == "telemetry-spoof":
        spoof_src = category_record.get("spoof_source_system")
        matches = [d for d in tel_window
                   if d.get("mavpackettype") == "BATTERY_STATUS" and d.get("src_system") == spoof_src]
        telemetry_spoof_received = bool(matches)
        if matches:
            telemetry_spoof_received_t_ms = min(d["t_ms"] for d in matches)

    dataflash_provided = args.dataflash is not None
    df_window = []
    coverage_verified = False
    if dataflash_provided:
        dataflash = load_jsonl(args.dataflash)
        t_start_s, t_end_s = (t_stim - 1000) / 1000.0, df_window_end / 1000.0
        coverage_verified = verify_dataflash_coverage(dataflash, t_start_s, t_end_s)
        df_window = [
            d for d in dataflash
            if d.get("wall_ts") is not None and t_start_s - 1.0 <= d["wall_ts"] <= t_end_s + 1.0
        ]
        write_jsonl(os.path.join(rdir, "dataflash_run.jsonl"), df_window)

    meta = {
        "run_id": args.run_id,
        "category": category,
        "stimulus_confirmed_t_ms": t_stim,
        "detector_window_end_ms": det_window_end,
        "dataflash_window_end_ms": df_window_end,
        "dataflash_provided": dataflash_provided,
        "dataflash_coverage_verified": coverage_verified,
        "dataflash_entries_in_window": len(df_window),
        "telemetry_spoof_received": telemetry_spoof_received,
        "telemetry_spoof_received_t_ms": telemetry_spoof_received_t_ms,
    }
    with open(os.path.join(rdir, "run_meta.json"), "w") as fh:
        json.dump(meta, fh, indent=2)

    print(f"run_id={args.run_id}: stimulus_confirmed_t_ms={t_stim}, "
          f"detector window ends at +{args.detector_window_s}s, "
          f"dataflash window ends at +{args.dataflash_window_s}s -> "
          f"{len(det_window)} detector record(s), {len(tel_window)} telemetry record(s)")
    if dataflash_provided:
        print(f"  dataflash: {len(df_window)} entrie(s) in window; "
              f"temporal coverage verified={coverage_verified}")
        if not coverage_verified:
            print("  WARNING: the DataFlash file does NOT demonstrably bracket this run's window "
                  "(no entry at/before the start AND at/after the end) -- status will be UNKNOWN, "
                  "not 'confirmed absent', regardless of whether a matching ERR entry was found.")
    else:
        print("  dataflash: NOT PROVIDED for this run -- failsafe-fired status is UNKNOWN.")
    if category == "telemetry-spoof":
        print(f"  telemetry-spoof received (independent, from telemetry logger): {telemetry_spoof_received}")


if __name__ == "__main__":
    main()
