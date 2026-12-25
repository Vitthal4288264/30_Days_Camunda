"""Day 29: the sizing arithmetic reproduces the worked examples of the 8.10 sizing pages, then applies the same rules to the orders.

The inputs of the order example (orders on the peak day, payload size, handler durations) are the author's assumptions and are
asserted here only as what the tool uses; no test claims they are measurements.

This file is copied unchanged into Day-29/tests. It finds the model relative to its own folder, like the deploy tests.
"""

import json
import math
from pathlib import Path

import pytest

import size_deployment as sd

HERE = Path(__file__).resolve().parent.parent
MODEL = next(p for p in (HERE / "bpmn" / "day14_order_fulfillment.bpmn", HERE / "day14_order_fulfillment.bpmn") if p.exists())


def truncated(value: float, places: int = 2) -> float:
    """The sizing page cuts its peak rates after two decimals (5.2083 -> 5.20, 104.1666 -> 104.16)."""
    return math.floor(value * 10**places) / 10**places


# ---- the page's own examples ----------------------------------------------------------------------------------------------
def test_the_peak_day_example_of_the_page():
    result = sd.load(peak_day_orders=150_000, window_hours=8, buffer=20, tasks_per_instance=1)
    assert truncated(result["instances_per_second"]) == 5.20
    assert truncated(result["instances_per_second_buffered"]) == 104.16
    assert result["instances_per_second_buffered"] == pytest.approx(result["instances_per_second"] * 20)


def test_the_yearly_example_of_the_page():
    per_day = 5_000_000 / 250
    assert per_day == 20_000
    tasks_per_day = per_day * 5
    assert tasks_per_day == 100_000
    assert round(tasks_per_day / (24 * 60 * 60), 2) == 1.16  # the page divides by the seconds of a whole day here


def test_the_payload_example_of_the_page():
    result = sd.min_partitions(instances=1_000_000, payload_bytes=4 * sd.KIB, replication_factor=3)
    assert result["total_payload_bytes"] / sd.GIB == pytest.approx(3.8, abs=0.1)  # the page rounds this to 3.9 GB
    assert result["needed"] == 4 and result["rounded_to_replication_factor"] == 6


def test_the_max_jobs_active_example_of_the_page():
    assert sd.java_max_jobs_bound(threads=30, timeout_seconds=1.8, handler_seconds=0.3) == pytest.approx(180)


@pytest.mark.parametrize(("needed_gib", "factor", "rounded"), [(0.2, 3, 3), (1.0, 3, 3), (1.01, 3, 3), (3.1, 3, 6), (6.0, 3, 6), (6.5, 3, 9), (4.0, 1, 4), (2.0, 5, 5)])
def test_partitions_round_up_to_a_multiple_of_the_replication_factor(needed_gib, factor, rounded):
    result = sd.min_partitions(instances=int(needed_gib * sd.GIB), payload_bytes=1, replication_factor=factor)
    assert result["rounded_to_replication_factor"] == rounded and result["rounded_to_replication_factor"] % factor == 0


def test_one_instance_still_needs_one_partition():
    assert sd.min_partitions(instances=1, payload_bytes=1, replication_factor=1)["needed"] == 1


# ---- the formulas, as written -----------------------------------------------------------------------------------------------
def test_the_baseline_disk_figure_is_what_the_formula_gives_with_the_documented_inputs():
    disk = sd.disk_per_broker(partitions=3, brokers=3, replication_factor=3)
    assert disk["leader_partitions_per_node"] == 1 and disk["follower_partitions_per_node"] == 3
    assert disk["partitions_per_node"] == 4  # the page's formula counts the leader twice; kept as written
    assert disk["total_event_log_bytes"] == 3 * 128 * sd.MIB * 2
    assert disk["total_snapshot_bytes"] == 4 * 2 * sd.GIB * 2
    assert disk["needed_bytes"] < sd.BASELINE["disk_bytes"]
    assert disk["needed_bytes"] == disk["replicated_state_bytes"] + disk["local_state_bytes"]


def test_more_partitions_per_broker_need_more_disk_and_more_replicas_need_more_still():
    base = sd.disk_per_broker(3, 3, 3)["needed_bytes"]
    assert sd.disk_per_broker(6, 3, 3)["needed_bytes"] > base
    assert sd.disk_per_broker(3, 3, 1)["needed_bytes"] < base


def test_rocksdb_memory_is_a_tenth_by_default_and_shared_by_the_replicas():
    memory = sd.rocksdb_memory(memory_bytes=4 * sd.GIB, partitions=3, brokers=3, replication_factor=3)
    assert memory["rocksdb_bytes"] == pytest.approx(0.4 * sd.GIB)
    assert memory["replicas_per_broker"] == 3 and memory["meets_floor"] is True
    assert memory["max_replicas_at_floor"] == 12


def test_too_many_partitions_for_the_memory_break_the_floor():
    assert sd.rocksdb_memory(memory_bytes=4 * sd.GIB, partitions=18, brokers=3, replication_factor=3)["meets_floor"] is False


# ---- the model decides how many tasks an order has -------------------------------------------------------------------------
def test_the_service_tasks_are_read_from_the_model():
    assert sd.service_tasks(MODEL) == {"validate-customer": 1, "reserve-inventory": 1, "process-payment": 1}


def test_the_job_types_of_the_assumptions_are_the_job_types_of_the_model():
    assert set(sd.WORKERS) == set(sd.service_tasks(MODEL))


def test_a_model_without_service_tasks_counts_none(tmp_path):
    path = tmp_path / "m.bpmn"
    path.write_text('<bpmn:definitions xmlns:bpmn="x"><bpmn:userTask id="a"/></bpmn:definitions>', encoding="utf-8")
    assert sd.service_tasks(path) == {}


def test_a_task_type_used_twice_is_counted_twice(tmp_path):
    task = '<bpmn:serviceTask id="{i}"><bpmn:extensionElements><zeebe:taskDefinition type="pay"/></bpmn:extensionElements></bpmn:serviceTask>'
    path = tmp_path / "m.bpmn"
    path.write_text("<bpmn:definitions>" + task.format(i="a") + task.format(i="b") + "</bpmn:definitions>", encoding="utf-8")
    assert sd.service_tasks(path) == {"pay": 2}


# ---- the order example ------------------------------------------------------------------------------------------------------
def test_the_order_report_follows_the_documented_arithmetic():
    report = sd.report(sd.SCENARIO, MODEL)
    load = report["load"]
    assert load["tasks_per_instance"] == 3
    assert load["instances_per_second"] == pytest.approx(50_000 / (8 * 3600))
    assert load["tasks_per_second"] == pytest.approx(3 * 50_000 / (8 * 3600))
    assert load["tasks_per_second_buffered"] == pytest.approx(20 * load["tasks_per_second"])
    assert load["tasks_per_day"] == 150_000
    # The baseline of the docs sustains 100 completed tasks per second; the buffered peak is about that.
    assert report["baseline_covers_load"]["tasks_per_second_buffered"] == pytest.approx(104.17, abs=0.01)
    assert report["partitions"]["needed"] == 1 and report["partitions"]["chosen"] == 3


def test_payment_is_the_job_type_that_runs_short_first():
    report = sd.report(sd.SCENARIO, MODEL)
    peak = {w["job_type"]: w for w in report["workers_at_peak"]}
    buffered = {w["job_type"]: w for w in report["workers_at_buffered_peak"]}
    assert all(w["python_enough"] for w in peak.values()) and all(w["java_threads_enough"] for w in peak.values())
    assert [t for t, w in buffered.items() if not w["python_enough"]] == ["process-payment"]
    assert not buffered["process-payment"]["java_threads_enough"]


def test_the_worker_settings_of_the_assumptions_are_the_ones_the_applications_use():
    import yaml

    deploy = HERE / "deploy" / "kubernetes" / "order-services"
    java = next(d for d in yaml.safe_load_all((deploy / "java" / "order-worker.yaml").read_text(encoding="utf-8")) if d["kind"] == "ConfigMap")
    assert int(java["data"]["CAMUNDA_CLIENT_EXECUTIONTHREADS"]) == sd.JAVA_EXECUTION_THREADS


def test_the_worst_case_bound_is_stricter_than_the_docs_bound():
    for row in sd.workers(jobs_per_second=1.0):
        assert row["java_max_jobs_bound_worst_case"] < row["java_max_jobs_bound"]


def test_changing_the_inputs_changes_the_answer():
    small = sd.report({**sd.SCENARIO, "peak_day_orders": 5_000}, MODEL)
    large = sd.report({**sd.SCENARIO, "peak_day_orders": 500_000}, MODEL)
    assert large["load"]["tasks_per_second"] == pytest.approx(100 * small["load"]["tasks_per_second"])
    assert all(w["python_enough"] for w in small["workers_at_buffered_peak"])
    assert not all(w["python_enough"] for w in large["workers_at_peak"])


def test_a_large_payload_needs_more_partitions_than_the_baseline():
    report = sd.report({**sd.SCENARIO, "payload_bytes": 64 * sd.KIB}, MODEL)
    assert report["partitions"]["needed"] > 3 and report["partitions"]["chosen"] == report["partitions"]["rounded_to_replication_factor"]


# ---- the command line --------------------------------------------------------------------------------------------------------
def test_the_text_report_names_the_assumptions_and_every_section(capsys):
    assert sd.main(["report", "--model", str(MODEL)]) == 0
    out = capsys.readouterr().out
    for needle in ("not measurements", "50,000 orders on the peak day", "validate-customer, reserve-inventory, process-payment",
                   "Partitions:", "Disk per broker", "Memory: RocksDB", "Workers at the peak rate", "Workers with the buffer", "SHORT"):
        assert needle in out, needle


def test_the_json_report_is_valid_and_complete(capsys):
    assert sd.main(["report", "--model", str(MODEL), "--json", "--peak-day-orders", "150000"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["scenario"]["peak_day_orders"] == 150_000
    assert set(data) >= {"scenario", "service_tasks", "load", "partitions", "disk_per_broker", "memory", "workers_at_peak"}
    assert truncated(data["load"]["instances_per_second"]) == 5.20


def test_a_missing_model_falls_back_to_one_task_per_known_job_type_and_says_so(tmp_path, capsys):
    report = sd.report(sd.SCENARIO, tmp_path / "nothing.bpmn")
    assert report["load"]["tasks_per_instance"] == len(sd.WORKERS) and report["model_found"] is False
    assert "the model was not found" in sd.render(report)


def test_the_default_model_is_found_from_any_folder(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    assert sd.find_model() is not None and sd.find_model().name == sd.MODEL_NAME
    assert sd.report(sd.SCENARIO, sd.find_model())["model_found"] is True
