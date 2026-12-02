"""Shared helpers for AeroShield experiment scripts.

Handles run-ID generation and the small run_meta_<id>.json files that tie a
baseline or stimulus run's wall-clock window to the shared telemetry /
detections JSONL files, so collect_run.py and evaluate.py can filter by
run ID without needing a shared live connection between scripts.
"""
import json
import os
import uuid

DATA_DIR = os.environ.get("AEROSHIELD_DATA_DIR", "data")


def new_run_id():
    return str(uuid.uuid4())


def run_meta_path(run_id, data_dir=DATA_DIR):
    return os.path.join(data_dir, f"run_meta_{run_id}.json")


def save_run_meta(run_id, kind, start_time, end_time, params=None, data_dir=DATA_DIR):
    os.makedirs(data_dir, exist_ok=True)
    meta = {
        "run_id": run_id,
        "kind": kind,  # "baseline" or "stimulus"
        "start_time": start_time,
        "end_time": end_time,
        "params": params or {},
    }
    with open(run_meta_path(run_id, data_dir), "w") as f:
        json.dump(meta, f, indent=2)
    return meta


def load_run_meta(run_id, data_dir=DATA_DIR):
    path = run_meta_path(run_id, data_dir)
    if not os.path.exists(path):
        raise FileNotFoundError(f"No run_meta found for run_id={run_id} at {path}")
    with open(path) as f:
        return json.load(f)


def iter_jsonl_in_window(path, start_time, end_time, pad_s=2.0):
    """Yield JSON records from a JSONL file whose 'host_time' falls within
    [start_time - pad_s, end_time + pad_s]. Skips malformed lines."""
    if not os.path.exists(path):
        return
    lo, hi = start_time - pad_s, end_time + pad_s
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            t = rec.get("host_time")
            if t is None:
                continue
            if lo <= t <= hi:
                yield rec
