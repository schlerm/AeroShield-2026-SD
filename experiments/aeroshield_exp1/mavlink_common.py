"""
mavlink_common.py -- shared helpers for the AeroShield Experiment 1 (battery)
scripts, against Damn Vulnerable Drone's ArduPilot SITL, v3.

v3 fixes (this round of static review):
  - reboot_and_confirm() now proves a reboot happened using SYSTEM_TIME's
    monotonic time_boot_ms counter resetting to a SMALLER value than it
    was before the reboot command was sent. This is conclusive regardless
    of what sits in between (a persistent local MAVProxy hub does NOT
    itself restart when the simulated flight controller reboots, so
    "the connection dropped and reconnected" -- v2's method -- proves
    nothing in the corrected architecture below). It no longer closes/
    reopens the connection at all.
  - last_run_id_marker() writes the run_id to a small, fixed-path file so
    shell scripts/README steps can capture it reliably
    (`SOMEVAR=$(cat .last_run_id)`) instead of hand-copying a printed
    value into an unset variable.
  - connect() still accepts both udpin: (bind/listen -- what this bundle
    now uses by default, see README "Corrected connection architecture")
    and udpout: (client), and still refuses a bare, ambiguous udp:.
"""
import json
import os
import time
import uuid

from pymavlink import mavutil

MAV_COMP_ID_AUTOPILOT1 = 1
LAST_RUN_ID_FILE = ".last_run_id"


def new_run_id() -> str:
    return uuid.uuid4().hex[:12]


def write_last_run_id(run_id: str):
    with open(LAST_RUN_ID_FILE, "w") as fh:
        fh.write(run_id)


def read_last_run_id() -> str:
    with open(LAST_RUN_ID_FILE) as fh:
        return fh.read().strip()


def connect(endpoint: str, source_system: int, wait_heartbeat: bool = True):
    """Open a MAVLink connection.

    In the corrected architecture (see README), each script binds its OWN
    local port fed by a single locally-run MAVProxy hub:
        udpin:127.0.0.1:<this script's assigned port>
    MAVProxy's own '--out' entries push data TO that port as a client, so
    OUR side must bind/listen (udpin), not connect out (udpout) -- the
    reverse of this bundle's previous version, which assumed DVD exposed
    a host-reachable udp:14550 directly (unverified against the actual
    docker-compose; see README item 2's fix).
    """
    if endpoint.startswith("udp:") and not endpoint.startswith(("udpout:", "udpin:", "udpcast:")):
        raise ValueError(
            f"Ambiguous endpoint '{endpoint}'. Use 'udpin:host:port' to bind/listen for "
            f"the local MAVProxy hub's '--out' feed (the default in this bundle), or "
            f"'udpout:host:port' only if you are deliberately connecting out as a client."
        )
    conn = mavutil.mavlink_connection(endpoint, source_system=source_system)
    if wait_heartbeat:
        hb = conn.wait_heartbeat(timeout=20)
        if hb is None:
            raise TimeoutError(
                f"No heartbeat from {endpoint} within 20s. Run Step 0 of the README's "
                f"connection-verification procedure before anything else."
            )
    return conn


def now_ms() -> int:
    return int(time.time() * 1000)


class JsonlLogger:
    def __init__(self, path: str):
        self.path = path
        self._fh = open(path, "a", buffering=1)

    def write(self, **fields):
        fields.setdefault("t_ms", now_ms())
        self._fh.write(json.dumps(fields, sort_keys=True) + "\n")
        self._fh.flush()

    def close(self):
        self._fh.close()


def set_param(conn, name: str, value: float, timeout: float = 5.0, tolerance: float = 1e-3):
    """PARAM_SET, then verify the broadcast PARAM_VALUE matches what was
    requested (not just that a reply arrived)."""
    conn.mav.param_set_send(
        conn.target_system, conn.target_component,
        name.encode("utf-8"), float(value),
        mavutil.mavlink.MAV_PARAM_TYPE_REAL32,
    )
    deadline = time.time() + timeout
    while time.time() < deadline:
        msg = conn.recv_match(type="PARAM_VALUE", blocking=True, timeout=0.5)
        if msg is None:
            continue
        pname = msg.param_id.rstrip("\x00") if isinstance(msg.param_id, str) else msg.param_id
        if pname == name:
            matches = abs(msg.param_value - value) <= tolerance
            return {"delivered": True, "reported_value": msg.param_value, "matches_requested": matches}
    return {"delivered": False, "reported_value": None, "matches_requested": False}


def get_param(conn, name: str, timeout: float = 5.0):
    conn.mav.param_request_read_send(
        conn.target_system, conn.target_component, name.encode("utf-8"), -1
    )
    deadline = time.time() + timeout
    while time.time() < deadline:
        msg = conn.recv_match(type="PARAM_VALUE", blocking=True, timeout=0.5)
        if msg is None:
            continue
        pname = msg.param_id.rstrip("\x00") if isinstance(msg.param_id, str) else msg.param_id
        if pname == name:
            return msg.param_value
    return None


def total_battery_voltage(sys_status_msg=None, battery_status_msg=None):
    """Prefers SYS_STATUS.voltage_battery (unambiguous total, mV); falls
    back to summing populated BATTERY_STATUS cells (collapses to the
    documented cell[0]-as-pack convention when only one cell is populated).
    """
    if sys_status_msg is not None:
        v = sys_status_msg.voltage_battery
        if v is not None and v != 65535 and v > 0:
            return v / 1000.0
    if battery_status_msg is not None:
        cells = [c for c in battery_status_msg.voltages if c not in (65535, 0)]
        if cells:
            return sum(cells) / 1000.0
    return None


def send_command_long(conn, command, p1=0, p2=0, p3=0, p4=0, p5=0, p6=0, p7=0, timeout=5.0):
    conn.mav.command_long_send(
        conn.target_system, conn.target_component, command, 0,
        p1, p2, p3, p4, p5, p6, p7,
    )
    deadline = time.time() + timeout
    while time.time() < deadline:
        msg = conn.recv_match(type="COMMAND_ACK", blocking=True, timeout=0.5)
        if msg is None:
            continue
        if msg.command == command:
            return True, msg.result
    return False, None


def reboot_and_confirm(conn, pre_capture_s: float = 5.0, settle_s: float = 2.0, timeout_s: float = 60.0):
    """Sends MAV_CMD_PREFLIGHT_REBOOT_SHUTDOWN and proves the reboot
    happened via SYSTEM_TIME.time_boot_ms resetting to a SMALLER value
    than it was beforehand -- a monotonic counter on the FC itself, so it
    is conclusive even though nothing in the transport path (a persistent
    local MAVProxy hub) restarts. Does NOT close/reopen the connection:
    that proved nothing once a persistent hub sits in between.

    Returns (confirmed: bool, detail: dict) -- detail always includes
    before_boot_ms and after_boot_ms (or None), so a caller can log the
    actual evidence rather than a bare boolean.
    """
    before_boot_ms = None
    deadline0 = time.time() + pre_capture_s
    while time.time() < deadline0 and before_boot_ms is None:
        msg = conn.recv_match(type="SYSTEM_TIME", blocking=True, timeout=1.0)
        if msg:
            before_boot_ms = msg.time_boot_ms
    if before_boot_ms is None:
        return False, {"reason": "no SYSTEM_TIME observed before sending reboot; cannot prove anything", "before_boot_ms": None, "after_boot_ms": None}

    send_command_long(conn, mavutil.mavlink.MAV_CMD_PREFLIGHT_REBOOT_SHUTDOWN, p1=1, timeout=3.0)
    time.sleep(settle_s)

    deadline = time.time() + timeout_s
    while time.time() < deadline:
        msg = conn.recv_match(type="SYSTEM_TIME", blocking=True, timeout=1.0)
        if msg is None:
            continue
        if msg.time_boot_ms < before_boot_ms:
            return True, {"before_boot_ms": before_boot_ms, "after_boot_ms": msg.time_boot_ms}
    return False, {"reason": "time_boot_ms never reset within timeout", "before_boot_ms": before_boot_ms, "after_boot_ms": None}
