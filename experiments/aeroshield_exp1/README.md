# AeroShield Experiment 1 (Battery) -- DVD / ArduPilot SITL, v3

Corrected against the actual `nicholasaleks/Damn-Vulnerable-Drone` repository
(README, `start.sh`, `docker-compose.yaml`), not assumed defaults. DVD/SITL
is the ONLY target; nothing below touches physical hardware, and no new
attack families are introduced -- this is still Experiment 1 (battery) only.

## 1. Install and start DVD (the repo's own documented commands)

```bash
git clone https://github.com/nicholasaleks/Damn-Vulnerable-Drone.git
cd Damn-Vulnerable-Drone

# Lite mode is enough for this experiment (no GPU needed):
docker compose -f docker-compose-lite.yaml pull   # or: ... build

sudo ./start.sh --no-wifi
```
`--no-wifi` is a flag of `start.sh` itself (not of `docker compose up`,
which has no such flag -- that was last round's bug). Non-Wi-Fi mode "only
runs the Damn Vulnerable Drone docker containers" per the repo's own
README, and explicitly tells you to assume you already have a foothold on
the simulator's internal Docker network -- which is exactly what the
architecture below gives the scripts.
```bash
sudo ./status.sh     # confirm it's up
sudo ./stop.sh        # when you're done for the session
```

## 2. The actual DVD network (verified against the repo, not assumed)

Per the repo's own Architecture table:

| Component | Docker IP | Notes |
| --- | --- | --- |
| Flight Controller | 10.13.0.2 | runs ArduPilot SITL |
| Companion Computer | 10.13.0.3 | runs **MAVLink Router**, has a web UI |
| Ground Control Station | 10.13.0.4 | QGroundControl/MAVProxy |
| Simulator | 10.13.0.5 | Gazebo/2D sim -- do not target this one |

There is **no documented host-published MAVLink UDP port** in the stock
compose file -- only the Companion Computer's web UI (`http://localhost:3000`)
is published to the host. The "MAVLink Router Integration" feature
(telemetry forwarding, configured through that web UI) is the actual,
documented path to a host-reachable MAVLink stream; a bare assumption of
`udp://127.0.0.1:14550` being open by default (last round's bug) is not
supported by the repo itself.

## 3. Corrected connection architecture

**Step A -- forward DVD's MAVLink to the host, once, via the UI:**
1. Open `http://localhost:3000` (Companion Computer Web Interface).
2. Find the MAVLink Router / telemetry-forwarding section and add a new
   UDP output endpoint targeting `host.docker.internal:14550` (the
   Companion Computer container has `host.docker.internal` wired to the
   Docker host already, per the compose file's `extra_hosts` entry -- this
   is what lets it reach back out to your machine).
   *(The exact field names depend on the UI as shipped; if it differs,
   adjust the address/port accordingly -- the goal is one UDP endpoint
   reaching your host on a port you control.)*

**Step B -- run ONE local hub on the host, fanning out to this bundle's three scripts (fixes "separate routable endpoints for concurrent operation"):**
```bash
pip install mavproxy
mavproxy.py --master udpin:0.0.0.0:14550 \
    --out udp:127.0.0.1:14551 \
    --out udp:127.0.0.1:14552 \
    --out udp:127.0.0.1:14553 \
    --daemon
```
`--master udpin:...` makes MAVProxy the one process that binds and
receives DVD's forwarded stream. Its three `--out` entries each push a
full copy of that stream to a dedicated local port, and (standard MAVProxy
UDP `--out` behavior, the same mechanism QGroundControl relies on) also
accept traffic sent back from whatever first talks to them on that port,
so our scripts can send commands through the SAME local port they listen
on.

**Step C -- each script binds (`udpin:`) its OWN assigned port, not DVD's port directly:**
| Script | `--endpoint` |
| --- | --- |
| `stimulus_battery.py` | `udpin:127.0.0.1:14551` |
| `detector_battery.py` | `udpin:127.0.0.1:14552` |
| `telemetry_logger.py` | `udpin:127.0.0.1:14553` |

This also fixes last round's registration-order concern: a `udpin`
(listening) socket needs no "register by sending first" step -- it just
waits for MAVProxy's already-flowing `--out` stream.

## 4. Step 0 -- verify the connection BEFORE the first experiment

```bash
mavproxy.py --master udpin:0.0.0.0:14550 --out udp:127.0.0.1:14551 \
    --out udp:127.0.0.1:14552 --out udp:127.0.0.1:14553 --daemon &

python3 - <<'PY'
from mavlink_common import connect
conn = connect("udpin:127.0.0.1:14551", source_system=250)
print("Heartbeat received from system", conn.target_system, "component", conn.target_component)
PY
```
If this hangs or times out, work through, in order:
1. `sudo ./status.sh` -- is DVD actually up?
2. Did Step A's web-UI forwarding entry save correctly? Check the
   Companion Computer's own logs -- in **lite mode** (recommended above)
   the compose file and service name both carry the `-lite` suffix; using
   the plain, non-lite names here (last round's bug) targets the wrong
   file/service entirely:
   `docker compose -f docker-compose-lite.yaml logs companion-computer-lite | tail -50`
3. Is `host.docker.internal` resolving inside that container at all?
   `docker compose -f docker-compose-lite.yaml exec companion-computer-lite getent hosts host.docker.internal`
4. Is anything actually arriving on the host port at all (independent of
   MAVProxy)? `sudo tcpdump -i any -n udp port 14550`
5. Confirm the docker network name/subnet actually matches the README's
   table: `docker compose -f docker-compose-lite.yaml config` (or `docker network ls` /
   `docker network inspect <project>_simulator`) -- a different DVD
   version or a modified compose file would show up here.

Do not proceed to Step 5 until this prints a heartbeat.

## 5. One complete, reproducible battery experiment

### Step 1 -- start the always-on, read-only observers
```bash
python3 telemetry_logger.py --endpoint udpin:127.0.0.1:14553 \
    --duration-s 3600 --log telemetry_log.jsonl &
python3 detector_battery.py --endpoint udpin:127.0.0.1:14552 \
    --duration-s 3600 --log detections.jsonl &
```
Leave these running for every run below.

### Step 2 -- a true normal-operation baseline
```bash
python3 baseline_normal.py --duration-s 120
BASE_ID=$(cat .last_run_id)
python3 collect_run.py --run-id "$BASE_ID" \
    --telemetry telemetry_log.jsonl --detections detections.jsonl
python3 evaluate.py --run-id "$BASE_ID" --baseline "$BASE_ID"
```
`.last_run_id` is written by every stimulus/baseline run, specifically so
this README never again asks you to hand-copy a printed value into an
unset shell variable (last round's bug).

### Step 3 -- the negative control (telemetry-spoof)
```bash
python3 stimulus_battery.py --endpoint udpin:127.0.0.1:14551 --category telemetry-spoof
SPOOF_ID=$(cat .last_run_id)
python3 collect_run.py --run-id "$SPOOF_ID" \
    --telemetry telemetry_log.jsonl --detections detections.jsonl
python3 evaluate.py --run-id "$SPOOF_ID"
```
Success here means Strategy D DID flag it -- a silent detector is a miss.

### Step 4 -- param-tamper
```bash
python3 stimulus_battery.py --endpoint udpin:127.0.0.1:14551 --category param-tamper
PT_ID=$(cat .last_run_id)
sleep 15   # BATT_LOW_TIMER (10s default) plus margin
```
Pull the DataFlash `.bin` via the Companion Computer Web Interface
(`http://localhost:3000`), which the repo's README confirms exposes the
simulated SD card's flight logs, then:
```bash
python3 dataflash_check.py --log /path/to/pulled.BIN --out dataflash_findings.jsonl
python3 collect_run.py --run-id "$PT_ID" \
    --telemetry telemetry_log.jsonl --detections detections.jsonl \
    --dataflash dataflash_findings.jsonl
python3 evaluate.py --run-id "$PT_ID"
```
Never skip the `--dataflash` pull and call a run evaluated without it --
`evaluate.py` will now print `INCOMPLETE`, not a false `FAILURE`, if you do.

Then restore and confirm the reboot:
```bash
python3 stimulus_battery.py --endpoint udpin:127.0.0.1:14551 \
    --category param-tamper --run-id "$PT_ID" --restore
```
This proves the reboot via `SYSTEM_TIME.time_boot_ms` resetting to a
smaller value -- conclusive even though the local MAVProxy hub itself
never restarts (last round's bug: closing/reopening OUR connection to a
persistent hub proved nothing about the simulated flight controller).

### Step 5 -- sim-fault (only after Step 4 is clean and restored)
Same shape as Step 4, with `--category sim-fault`.

### Step 6 -- score everything together
```bash
python3 evaluate.py --run-id "$PT_ID" --run-id "$SIMFAULT_ID" --run-id "$SPOOF_ID" \
    --baseline "$BASE_ID"
```

Only once this sequence is clean and reproducible, move to the next attack
family -- not before, and not all five in one sitting.

## 6. Success / failure criteria

Every run's evaluation now reports four dimensions SEPARATELY (never one
rolled-up guess): attack delivery, detector latency, DataFlash evidence
status (`UNKNOWN` / `CONFIRMED_ABSENT` / `CONFIRMED_PRESENT`), and the
internal failsafe response itself.
- **param-tamper / sim-fault**: SUCCESS requires a live detector flag AND
  `CONFIRMED_PRESENT`. A run with no DataFlash pulled at all is
  `INCOMPLETE`, never silently scored as a failure.
- **telemetry-spoof**: SUCCESS requires Strategy D to flag the forged
  message; the DataFlash status is reported alongside as a separate fact,
  never the success condition.
- **normal-baseline**: every flag in this window is an unconditional false
  positive.
- **Record per run**: run_id, category, exact stimulus parameters,
  `matches_requested` from the stimulus log, which detector strategy(ies)
  fired, detector latency, DataFlash evidence status AND (only when
  `CONFIRMED_PRESENT`) the failsafe latency, and the final verdict -- in
  the sponsor's research table.

## 7. What changed from v2 (for the record)
1. Connection architecture rebuilt around the REAL DVD repo: the
   Companion Computer's documented web-UI MAVLink Router forwarding to
   `host.docker.internal`, feeding one local MAVProxy hub on the host that
   fans out to three dedicated ports -- not an assumed, unverified
   `udp://127.0.0.1:14550` on the host.
2. Scripts now bind (`udpin:`), matching the direction MAVProxy's `--out`
   actually pushes data, which also removes the registration-order
   problem entirely (a listening socket needs no outbound packet first).
3. `start.sh --no-wifi` (the repo's actual flag) replaces the invalid
   `docker compose up --no-wifi`.
4. Every stimulus/baseline run writes `.last_run_id`; the README captures
   run IDs with `$(cat .last_run_id)` instead of referencing shell
   variables nothing ever set.
5. `reboot_and_confirm()` now proves the reboot via
   `SYSTEM_TIME.time_boot_ms` resetting to a smaller value -- conclusive
   even through a persistent local hub that never itself restarts.
6. `evaluate.py` and `collect_run.py` track attack delivery, detector
   latency, DataFlash evidence status, and internal failsafe response as
   four separate outputs; a run with no DataFlash pulled is reported
   `INCOMPLETE`/`UNKNOWN`, never silently treated as "no internal effect."

## 8. What changed from v3 (this round)

1. **Latency anchor**: every stimulus run now writes an explicit
   `stimulus_confirmed_t_ms` (the exact moment delivery was confirmed),
   separate from the `run_end` bookkeeping line's own timestamp, which is
   written moments later and was never a reliable anchor.
   `collect_run.py` builds both the detector window and the DataFlash
   window from this one value (`--detector-window-s`, default 5s;
   `--dataflash-window-s`, default 20s, which must exceed `BATT_LOW_TIMER`),
   records both window ends explicitly in `run_meta.json`, and now WARNS
   -- rather than silently excluding -- when a detector flag lands after
   the window but within a generous sanity bound, so a too-tight margin
   is visible instead of invisible. `evaluate.py` computes every latency
   from `run_meta.json`'s `stimulus_confirmed_t_ms` alone.
2. **DataFlash coverage**: `CONFIRMED_ABSENT` now requires
   `collect_run.py` to verify the DataFlash file actually BRACKETS the
   run's window (an entry at/before the start AND at/after the end), not
   merely that some plausible timestamp exists somewhere in the file. A
   stale or unrelated log that happens to contain a plausible timestamp
   now correctly reports `UNKNOWN`/`INCOMPLETE`.
3. **Telemetry-spoof tiering**: `stimulus_battery.py` no longer claims
   blanket `delivered=True` for a spoof -- it reports only whether its own
   `send()` call raised (`transmitted`). `collect_run.py` independently
   checks the telemetry logger's OWN log for a `BATTERY_STATUS` from the
   recorded `spoof_source_system` (`received`), and `evaluate.py` reports
   `transmitted` / `received` / `detected` (Strategy D) separately. A
   `detected` flag with no independent `received` evidence is reported
   `INCONSISTENT`, never `SUCCESS`; a run that was never received at all
   is reported as a transport/architecture `FAILURE`, distinct from a
   genuine detector miss.
4. **README commands**: every Companion Computer troubleshooting command
   now uses `-f docker-compose-lite.yaml` and the `companion-computer-lite`
   service name, matching the lite-mode setup this guide recommends
   (`start.sh`'s own `compose()` wrapper selects these automatically; the
   manual troubleshooting commands did not, and were pointing at the
   wrong file/service).
5. **Regression tests**: `tests/test_v4_corrections.py` exercises all
   three corrections end-to-end against the real `collect_run.py` and
   `evaluate.py` CLIs, with synthetic log fixtures -- no network or DVD
   instance required. Run with `python3 tests/test_v4_corrections.py`.
