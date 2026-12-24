"""The profile document — the contract a viewer codes against."""

from __future__ import annotations

import dataclasses
import json
from uuid import uuid4

import pytest

from polars_telemetry.adapter.build import build_metrics, build_plan, enrich
from polars_telemetry.export.profile import SCHEMA, build_profile
from polars_telemetry.model.types import NodeMetrics, Query
from tests.fixture_paths import fixture_metrics, latest_fixture

FIXTURE = latest_fixture()


@pytest.fixture
def query():
    # Enriched as ingress would, so the fingerprint and diagnostics are set.
    return enrich(
        Query(
            query_id=uuid4(),
            wall_ms=40.0,
            plan=build_plan(json.loads((FIXTURE / "physical.json").read_text())),
            logical=build_plan(json.loads((FIXTURE / "ir.json").read_text())),
            metrics=build_metrics(fixture_metrics(FIXTURE)),
            started_unix_ns=1_700_000_000_000_000_000,
        )
    )


def test_document_is_self_describing(query):
    doc = build_profile(query)
    assert doc["schema"] == SCHEMA
    assert doc["polars_version"]
    assert doc["polars_telemetry_version"]


def test_both_versions_are_recorded(query):
    """Two sources of change: this schema, and polars' counter set."""
    doc = build_profile(query)
    assert "polars_version" in doc
    assert "polars_telemetry_version" in doc


def test_carries_both_plans_with_properties(query):
    plan = build_profile(query)["plan"]
    assert plan["physical"]
    assert plan["logical"]
    for node in plan["physical"]:
        assert {"id", "kind", "inputs", "properties"} <= node.keys()
    # Properties are what let a viewer label nodes with the user's own columns.
    assert any(n["properties"].get("keys") for n in plan["logical"] if n["kind"] == "GroupBy")


def test_every_counter_polars_delivers_is_in_the_document(query):
    import dataclasses

    expected = {f.name for f in dataclasses.fields(NodeMetrics)} - {"node_id", "custom", "spill"}
    physical = build_profile(query)["plan"]["physical"]
    with_metrics = [n for n in physical if "metrics" in n]
    assert with_metrics
    for node in with_metrics:
        assert set(node["metrics"]) - {"custom", "spill"} == expected


def test_a_nodes_custom_metrics_are_written_with_their_units(query):
    from polars_telemetry.model.types import CustomMetric

    node_id = next(iter(query.metrics))
    groups = (
        CustomMetric("group_by.actual_groups", "1", 3),
        CustomMetric("group_by.estimated_groups", "1", None),
    )
    metrics = {**query.metrics, node_id: dataclasses.replace(query.metrics[node_id], custom=groups)}
    node = next(
        n
        for n in build_profile(dataclasses.replace(query, metrics=metrics))["plan"]["physical"]
        if n["id"] == node_id
    )
    assert node["metrics"]["custom"] == [
        {"key": "group_by.actual_groups", "unit": "1", "value": 3},
        {"key": "group_by.estimated_groups", "unit": "1", "value": None},
    ]


def test_is_json_serialisable(query):
    blob = json.dumps(build_profile(query))
    assert json.loads(blob)["schema"] == SCHEMA


def test_diagnostics_omit_absent_signals(query):
    diagnostics = build_profile(query)["diagnostics"]
    assert None not in diagnostics.values()
    assert "parallel_efficiency" in diagnostics


def test_fingerprint_matches_the_shape(query):
    from polars_telemetry.adapter.fingerprint import fingerprint

    assert build_profile(query)["fingerprint"] == fingerprint(query.logical)


def test_every_node_carries_its_role(query):
    """Readers use the role rather than re-learning polars' kind names."""
    from polars_telemetry.model.types import NodeRole

    document = build_profile(query)
    roles = {
        NodeRole(n["role"]) for side in ("physical", "logical") for n in document["plan"][side]
    }
    assert NodeRole.UNKNOWN not in roles
    assert NodeRole.JOIN in roles


def test_a_profile_says_what_was_masked():
    from uuid import uuid4

    from polars_telemetry.export.profile import build_profile
    from polars_telemetry.model.redaction import Redaction, redact_query
    from polars_telemetry.model.types import Query

    query = Query(query_id=uuid4(), wall_ms=1.0, plan={})
    assert build_profile(query)["redacted"] is None
    masked = build_profile(redact_query(query, Redaction(paths=True)))
    assert masked["redacted"] == ["strings", "numbers", "temporal", "paths"]
