#!/usr/bin/env python3
"""Day 29: the sizing arithmetic of the Camunda 8.10 sizing pages, as code, for the order management system.

What it does, and where each rule comes from (pages read on 2026-12-26, docs version 8.10):

* ``load``       "Size your environment": instances per second from the peak day and the length of the business window,
                 times a buffer ("about 20x your average load"), times the number of service tasks of the process.
* ``partitions`` same page, "Payload size": one partition handles up to about 1 GB of payload; round up to a multiple
                 of the replication factor (the page's example: 4 needed, 6 used with a factor of 3).
* ``disk``       "Self-Managed resource planning", "Disk space": the page's formula, written out as it stands.
* ``memory``     same page, "Memory": the default RocksDB share (10 %) and the 32 MB per partition floor from the cluster
                 scaling page.
* ``workers``    "Writing good workers": for the Java client ``maxJobsActive < threads x (job timeout / average handler
                 duration)``; the page's own example (30 threads, 1800 ms, 300 ms) gives 180. The same bound with the worst
                 duration instead of the average is my stricter variant. The page says other SDKs implement capacity
                 differently, so for them only the plain arithmetic "jobs in flight = jobs per second x seconds per job" is
                 used. That is Little's law, mine, not the page's.

What it does NOT do: it measures nothing. The business inputs (orders on the peak day, payload size, handler durations,
the reserve factor of the disk formula) are ASSUMPTIONS written at the top of this file. The pages give none of them.
Change them to yours with the options, and read the output as arithmetic about those numbers, not as a prediction.

    python tools/size_deployment.py report
    python tools/size_deployment.py report --peak-day-orders 200000 --json
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path

KIB, MIB, GIB = 1024, 1024**2, 1024**3

# ---- the assumptions of this repository's example (mine, not the docs') -----------------------------------------------
SCENARIO = {
    "peak_day_orders": 50_000,  # orders started on the busiest day
    "window_hours": 8,  # the page sizes for the business hours of the peak day
    "buffer": 20,  # the page's rule of thumb "about 20x your average load"
    "payload_bytes": 2 * KIB,  # variables of one order
    "in_flight_orders": 150_000,  # orders running at once: about three days of orders waiting on shipment
}
# Per job type: seconds per job on average and worst case (the worst case of payment is its API timeout, 10 s, day 11),
# the job timeout and the jobs held at once of the two applications as they are configured today.
WORKERS = {
    "validate-customer": {"avg": 0.2, "worst": 1.0, "timeout": 30, "python_max_jobs": 10, "java_max_jobs": 10},
    "reserve-inventory": {"avg": 0.01, "worst": 0.1, "timeout": 30, "python_max_jobs": 16, "java_max_jobs": 16},
    "process-payment": {"avg": 1.0, "worst": 10.0, "timeout": 60, "python_max_jobs": 4, "java_max_jobs": 4},
}
JAVA_EXECUTION_THREADS = 4  # application.yaml, shared by the three workers (day 13)

# ---- numbers taken from the 8.10 pages --------------------------------------------------------------------------------
PAYLOAD_PER_PARTITION_BYTES = GIB  # "up to one GB of payload in total" per partition
EVENT_LOG_MIN_BYTES = 128 * MIB  # "a minimum size of 128 MB per partition"
ROCKSDB_HEAVY_LOAD_BYTES = 2 * GIB  # "around 2 GB under heavy load with long-running processes"
ROCKSDB_FRACTION_DEFAULT = 0.1  # "FRACTION (the default starting with 8.10)... default 0.1"
ROCKSDB_FLOOR_PER_PARTITION_BYTES = 32 * MIB  # "at least 32 MB of RocksDB memory per partition after scaling"
BASELINE = {  # the sizing page's baseline table
    "brokers": 3, "partitions": 3, "replication_factor": 3, "vcpu": 4, "memory_bytes": 4 * GIB,
    "disk_bytes": 64 * GIB, "iops": 4000, "tasks_per_second": 100, "instances_per_second": 51,
}
# Mine: the page's formula has a "reserveForPartialSystemFailure" and gives no value.
RESERVE_FOR_PARTIAL_FAILURE = 2.0


def service_tasks(model: Path) -> dict[str, int]:
    """Job types of the service tasks of a BPMN file, and how many tasks use each."""
    text = Path(model).read_text(encoding="utf-8")
    found: dict[str, int] = {}
    for body in re.findall(r"<bpmn:serviceTask\b.*?</bpmn:serviceTask>", text, flags=re.S):
        match = re.search(r'taskDefinition\s+type="([^"]+)"', body)
        if match:
            found[match.group(1)] = found.get(match.group(1), 0) + 1
    return found


def load(peak_day_orders: float, window_hours: float, buffer: float, tasks_per_instance: int) -> dict[str, float]:
    per_second = peak_day_orders / (window_hours * 3600)
    return {
        "instances_per_second": per_second,
        "instances_per_second_buffered": per_second * buffer,
        "tasks_per_instance": tasks_per_instance,
        "tasks_per_day": peak_day_orders * tasks_per_instance,
        "tasks_per_second": per_second * tasks_per_instance,
        "tasks_per_second_buffered": per_second * buffer * tasks_per_instance,
    }


def min_partitions(instances: int, payload_bytes: int, replication_factor: int) -> dict[str, int | float]:
    """The page's payload rule: partitions needed, then rounded up to a multiple of the replication factor."""
    total = instances * payload_bytes
    needed = max(1, math.ceil(total / PAYLOAD_PER_PARTITION_BYTES))
    rounded = math.ceil(needed / replication_factor) * replication_factor
    return {"total_payload_bytes": total, "needed": needed, "rounded_to_replication_factor": rounded}


def disk_per_broker(partitions: int, brokers: int, replication_factor: int, event_log_bytes: int = EVENT_LOG_MIN_BYTES,
                    snapshot_bytes: int = ROCKSDB_HEAVY_LOAD_BYTES, reserve: float = RESERVE_FOR_PARTIAL_FAILURE,
                    rocksdb_bytes: int = ROCKSDB_HEAVY_LOAD_BYTES) -> dict[str, float]:
    """The disk formula of the resource page, as written. Two details of it, seen when coding it:

    * followerPartitionsPerNode = partitions x replicationFactor / nodes counts every replica a node holds, leaders
      included, so partitionsPerNode (leader + follower) counts the leaders twice. The result is on the high side.
      I kept the formula unchanged.
    * "neededDiskSpace = replicatedState + localState" has no formula for localState. I used the replicas a node holds
      times the RocksDB size ("around 2 GB under heavy load"), because the page says every partition instance a broker
      hosts keeps such a projection. That line is mine.
    """
    leader = partitions / brokers
    follower = partitions * replication_factor / brokers
    per_node = leader + follower
    event_log = follower * event_log_bytes * reserve
    snapshots = per_node * snapshot_bytes * 2  # the last snapshot plus the next one in transit
    local_state = (partitions * replication_factor / brokers) * rocksdb_bytes
    return {
        "leader_partitions_per_node": leader, "follower_partitions_per_node": follower, "partitions_per_node": per_node,
        "total_event_log_bytes": event_log, "total_snapshot_bytes": snapshots,
        "replicated_state_bytes": event_log + snapshots, "local_state_bytes": local_state,
        "needed_bytes": event_log + snapshots + local_state,
    }


def rocksdb_memory(memory_bytes: int, partitions: int, brokers: int, replication_factor: int,
                   fraction: float = ROCKSDB_FRACTION_DEFAULT) -> dict[str, float]:
    """The FRACTION strategy: one share of the broker's memory, split across the replicas it holds."""
    replicas_per_broker = partitions * replication_factor / brokers
    share = memory_bytes * fraction
    return {
        "replicas_per_broker": replicas_per_broker,
        "rocksdb_bytes": share,
        "per_partition_bytes": share / replicas_per_broker,
        "floor_bytes": ROCKSDB_FLOOR_PER_PARTITION_BYTES,
        "max_replicas_at_floor": math.floor(share / ROCKSDB_FLOOR_PER_PARTITION_BYTES),
        "meets_floor": share / replicas_per_broker >= ROCKSDB_FLOOR_PER_PARTITION_BYTES,
    }


def java_max_jobs_bound(threads: int, timeout_seconds: float, handler_seconds: float) -> float:
    """The docs' bound for the Java client: maxJobsActive must stay below this. The page uses the AVERAGE handler duration."""
    return threads * (timeout_seconds / handler_seconds)


def workers(jobs_per_second: float, java_threads: int = JAVA_EXECUTION_THREADS) -> list[dict]:
    """For each job type: jobs in flight at the given rate against what the two applications hold today."""
    rows = []
    for job_type, w in WORKERS.items():
        in_flight = jobs_per_second * w["avg"]
        bound = java_max_jobs_bound(java_threads, w["timeout"], w["avg"])
        bound_worst = java_max_jobs_bound(java_threads, w["timeout"], w["worst"])
        rows.append({
            "job_type": job_type,
            "jobs_per_second": jobs_per_second,
            "in_flight": in_flight,
            "python_max_jobs": w["python_max_jobs"],
            "python_enough": in_flight <= w["python_max_jobs"],
            "java_max_jobs": w["java_max_jobs"],
            "java_max_jobs_bound": bound,
            "java_max_jobs_bound_worst_case": bound_worst,
            "java_max_jobs_within_bound": w["java_max_jobs"] < bound,
            "java_max_jobs_within_worst_case_bound": w["java_max_jobs"] < bound_worst,
        })
    threads_needed = sum(r["in_flight"] for r in rows)
    for r in rows:
        r["java_threads_needed_all_types"] = threads_needed
        r["java_threads_enough"] = threads_needed <= java_threads
    return rows


MODEL_NAME = "day14_order_fulfillment.bpmn"


def find_model() -> Path | None:
    """The order model: bpmn/ of the repository (from any folder), or beside this file (the Day-29 snapshot)."""
    here = Path(__file__).resolve().parent
    for candidate in (Path("bpmn") / MODEL_NAME, here.parent / "bpmn" / MODEL_NAME, here / MODEL_NAME):
        if candidate.exists():
            return candidate
    return None


def report(scenario: dict, model: Path | None = None) -> dict:
    found = bool(model and Path(model).exists())
    tasks = service_tasks(model) if found else {k: 1 for k in WORKERS}
    n_tasks = sum(tasks.values())
    rate = load(scenario["peak_day_orders"], scenario["window_hours"], scenario["buffer"], n_tasks)
    parts = min_partitions(scenario["in_flight_orders"], scenario["payload_bytes"], BASELINE["replication_factor"])
    disk = disk_per_broker(BASELINE["partitions"], BASELINE["brokers"], BASELINE["replication_factor"])
    mem = rocksdb_memory(BASELINE["memory_bytes"], BASELINE["partitions"], BASELINE["brokers"], BASELINE["replication_factor"])
    per_type = rate["instances_per_second"]  # one job of each type per order
    return {
        "scenario": scenario,
        "model_found": found,
        "service_tasks": tasks,
        "load": rate,
        "partitions": {**parts, "baseline_partitions": BASELINE["partitions"],
                       "chosen": max(parts["rounded_to_replication_factor"], BASELINE["partitions"])},
        "disk_per_broker": disk,
        "disk_baseline_limit_bytes": BASELINE["disk_bytes"],
        "memory": mem,
        "baseline_covers_load": {
            "tasks_per_second": rate["tasks_per_second"], "tasks_per_second_buffered": rate["tasks_per_second_buffered"],
            "baseline_tasks_per_second": BASELINE["tasks_per_second"],
        },
        "workers_at_peak": workers(per_type),
        "workers_at_buffered_peak": workers(per_type * scenario["buffer"]),
    }


def _gib(n: float) -> str:
    return f"{n / GIB:.2f} GiB"


def render(r: dict) -> str:
    s, load_, p, d, m, c = r["scenario"], r["load"], r["partitions"], r["disk_per_broker"], r["memory"], r["baseline_covers_load"]
    out = [
        "Sizing arithmetic for the order management system (assumptions in tools/size_deployment.py, not measurements)",
        "",
        f"Load: {s['peak_day_orders']:,} orders on the peak day over {s['window_hours']} h, {load_['tasks_per_instance']} service "
        f"task(s) per order ({', '.join(r['service_tasks'])})"
        + ("" if r["model_found"] else "; the model was not found, so one task per known job type is assumed"),
        f"  {load_['instances_per_second']:.2f} orders/s, {load_['tasks_per_second']:.2f} tasks/s; with the x{s['buffer']} buffer "
        f"{load_['instances_per_second_buffered']:.2f} orders/s, {load_['tasks_per_second_buffered']:.2f} tasks/s",
        f"  The docs' baseline (3 brokers) sustains {c['baseline_tasks_per_second']} completed tasks/s, measured with another, heavier process.",
        "",
        f"Partitions: {s['in_flight_orders']:,} orders in flight x {s['payload_bytes']} B = {_gib(p['total_payload_bytes'])} of payload "
        f"-> at least {p['needed']}, rounded to a multiple of the replication factor: {p['rounded_to_replication_factor']}; "
        f"the baseline has {p['baseline_partitions']}; chosen: {p['chosen']}",
        "",
        f"Disk per broker (formula of the page, partitions {BASELINE['partitions']}, brokers {BASELINE['brokers']}, replication {BASELINE['replication_factor']}): "
        f"event log {_gib(d['total_event_log_bytes'])} + snapshots {_gib(d['total_snapshot_bytes'])} + local state {_gib(d['local_state_bytes'])} "
        f"= {_gib(d['needed_bytes'])} of the {_gib(r['disk_baseline_limit_bytes'])} baseline disk",
        "",
        f"Memory: RocksDB gets {m['rocksdb_bytes'] / MIB:.0f} MiB of {BASELINE['memory_bytes'] / GIB:.0f} GiB, shared by "
        f"{m['replicas_per_broker']:.0f} partition replicas = {m['per_partition_bytes'] / MIB:.0f} MiB each; floor 32 MiB "
        f"({'met' if m['meets_floor'] else 'NOT met'}); at most {m['max_replicas_at_floor']} replicas per broker at this size",
        "",
    ]
    for label, key in (("at the peak rate", "workers_at_peak"), ("with the buffer", "workers_at_buffered_peak")):
        out.append(f"Workers {label} ({r[key][0]['jobs_per_second']:.2f} jobs/s of each type):")
        for w in r[key]:
            out.append(
                f"  {w['job_type']:<18} in flight {w['in_flight']:>6.2f}   python holds {w['python_max_jobs']:>2} "
                f"{'ok' if w['python_enough'] else 'SHORT':<5}   java holds {w['java_max_jobs']:>2} (docs bound {w['java_max_jobs_bound']:.0f}, "
                f"{'within' if w['java_max_jobs_within_bound'] else 'ABOVE'}; worst-case bound {w['java_max_jobs_bound_worst_case']:.0f}, "
                f"{'within' if w['java_max_jobs_within_worst_case_bound'] else 'ABOVE'})")
        w0 = r[key][0]
        out.append(f"  Java: {w0['java_threads_needed_all_types']:.2f} handlers busy at once against {JAVA_EXECUTION_THREADS} threads: "
                   f"{'ok' if w0['java_threads_enough'] else 'SHORT'}")
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=["report"])
    parser.add_argument("--peak-day-orders", type=int, default=SCENARIO["peak_day_orders"])
    parser.add_argument("--window-hours", type=float, default=SCENARIO["window_hours"])
    parser.add_argument("--buffer", type=float, default=SCENARIO["buffer"])
    parser.add_argument("--payload-bytes", type=int, default=SCENARIO["payload_bytes"])
    parser.add_argument("--in-flight-orders", type=int, default=SCENARIO["in_flight_orders"])
    parser.add_argument("--model", type=Path, default=find_model(), help=f"the order model (default: {MODEL_NAME} in bpmn/ or beside this file)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    scenario = {"peak_day_orders": args.peak_day_orders, "window_hours": args.window_hours, "buffer": args.buffer,
                "payload_bytes": args.payload_bytes, "in_flight_orders": args.in_flight_orders}
    result = report(scenario, args.model)
    print(json.dumps(result, indent=2) if args.json else render(result), end="" if not args.json else "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
