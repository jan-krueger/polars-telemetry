import json
from typing import Any
from uuid import uuid4

from polars_telemetry.adapter.build import build_metrics, build_plan
from polars_telemetry.adapter.decode import metrics_additions, metrics_breaks, metrics_problems
from polars_telemetry.adapter.profiles import _counters
from polars_telemetry.export.attributes import plan_json
from polars_telemetry.export.events import progress_event
from polars_telemetry.export.profile import build_profile
from polars_telemetry.model.types import COUNTER_NAMES, Progress, Query, SpillMetric

SORT: dict[str, Any] = {
    "name": "sort",
    "bytes_spilled": 4096,
    "bytes_unspilled": 2048,
    "spill_time_ns": 70,
    "unspill_time_ns": 30,
}
IDLE: dict[str, Any] = {**dict.fromkeys(SORT, 0), "name": "sort-partition"}


def _record(**extra: object) -> dict[str, Any]:
    return {**dict.fromkeys(COUNTER_NAMES, 0), "phys_node_key": 1, "done": True, **extra}


def test_spill_metrics_meet_the_contract() -> None:
    assert metrics_problems([_record(spill=[])]) == []
    assert metrics_problems([_record(spill=[SORT, IDLE])]) == []


def test_malformed_spill_metrics_are_reported_without_costing_the_counters() -> None:
    no_time = {k: v for k, v in SORT.items() if k != "spill_time_ns"}
    for spill in (SORT, ["sort"], [{**SORT, "bytes_spilled": "4096"}], [no_time]):
        record = _record(spill=spill, rows_sent=5)
        assert metrics_breaks([record]) == []
        assert metrics_additions([record])
        (metric,) = build_metrics([record]).values()
        assert (metric.rows_sent, metric.spill) == (5, ())


def test_only_the_parts_that_spilled_are_kept() -> None:
    assert build_metrics([_record(spill=[IDLE, SORT])])[1].spill == (SpillMetric(**SORT),)
    assert build_metrics([_record(spill=[IDLE])])[1].spill == ()
    assert build_metrics([_record()])[1].spill == ()


def test_every_document_carries_the_spill_of_a_node_that_spilled() -> None:
    plan = build_plan([{"id": i, "input_ids": [], "properties": {"type": "Sort"}} for i in (1, 2)])
    metrics = build_metrics([_record(spill=[SORT]), _record(phys_node_key=2, spill=[IDLE])])
    query = Query(query_id=uuid4(), wall_ms=1.0, plan=plan, metrics=metrics)

    spilled, idle = build_profile(query)["plan"]["physical"]
    assert spilled["metrics"]["spill"] == [SORT]
    assert "spill" not in idle["metrics"]
    assert build_metrics([{"phys_node_key": 1, **_counters(spilled["metrics"])}])[1] == metrics[1]

    spilled, idle = json.loads(plan_json(query))["physical"]
    assert spilled["spill"] == [SORT]
    assert "spill" not in idle

    nodes = progress_event(Progress(query.query_id, 1.0, metrics))["nodes"]
    assert nodes["1"]["spill"] == [SORT]
    assert "spill" not in nodes["2"]
