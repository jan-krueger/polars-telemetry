import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import type { PlanNode, Profile } from "../src/model/profile";
import { compact, inputs, customLabel, customValue, joinGrowth, nodeFacts, shapeName, span } from "../src/lib/format";
import { GLOSSARY } from "../src/lib/glossary";
import { readProfile } from "../src/model/read";

const asProfile = (p: object) => p as unknown as Profile;
const profile = (over = {}) => asProfile({
  schema: "polars-telemetry/profile@1",
  plan: { physical: [{ id: 0, inputs: [] }], logical: [{ id: 0, inputs: [] }] },
  ...over,
});

describe("shapeName", () => {
  it("never throws on a profile that passed validation", () => {
    expect(() => shapeName(profile())).not.toThrow();
  });
});

describe("human units", () => {
  it("scales durations and counts", () => {
    expect([span(0.04), span(5.25), span(940), span(88_906.5), span(456_000), span(781_494)]).toEqual(["40 µs", "5.3 ms", "940 ms", "88.9 s", "456 s", "13.0 min"]);
    expect([compact(940), compact(12_345), compact(301_000), compact(57_718_060)]).toEqual(["940", "12,345", "301K", "57.7M"]);
  });
});

describe("shapeName, contents", () => {
  it("names the first table read, without counting joins or listing keys", () => {
    const p = {
      plan: {
        physical: [],
        logical: [
          { id: 3, kind: "GroupBy", role: "aggregation", inputs: [0], properties: { keys: ["col(\"n_name\")"] } },
          { id: 0, kind: "Join", role: "join", inputs: [1, 2], properties: {} },
          { id: 1, kind: "Scan", role: "scan", inputs: [], properties: { first_source: "/d/part.parquet" } },
          { id: 2, kind: "Scan", role: "scan", inputs: [], properties: { first_source: "/d/lineitem.parquet" } },
        ],
      },
    };
    expect(shapeName(asProfile(p))).toBe("part.parquet");
  });

  it("lists every table read, once each, in plan order", () => {
    const scan = (id: number, source: string) => ({ id, kind: "Scan", role: "scan", inputs: [], properties: { first_source: source } });
    const p = asProfile({ plan: { physical: [], logical: [
      { id: 0, kind: "Join", role: "join", inputs: [1, 2, 3], properties: {} },
      scan(1, "/d/orders.parquet"), scan(2, "/d/lineitem.parquet"), scan(3, "/e/orders.parquet"),
      { id: 4, kind: "DataFrameScan", role: "scan", inputs: [], properties: {} },
    ] } });
    expect(inputs(p)).toEqual(["orders.parquet", "lineitem.parquet"]);
  });
});

describe("join growth", () => {
  const node = (id: number, kind: string, inputs: number[], rows: number) =>
    ({ id, kind, inputs, metrics: { rows_sent: rows } }) as unknown as PlanNode;

  it("compares a join with its larger input, so a small table joined to a big one is no explosion", () => {
    expect(joinGrowth([node(1, "MultiScan", [], 100), node(2, "MultiScan", [], 1_000_000), node(3, "EquiJoin", [1, 2], 1_000_000)])).toBe(1);
    expect(joinGrowth([node(1, "MultiScan", [], 2_000), node(2, "MultiScan", [], 1_000), node(3, "EquiJoin", [1, 2], 10_000)])).toBe(5);
  });

  it("counts a shared input once per consumer", () => {
    const plan = [node(1, "MultiScan", [], 10), node(2, "Multiplexer", [], 4_000), node(3, "EquiJoin", [1, 2], 1_000),
      node(4, "Select", [2], 1_000), node(5, "Select", [2], 1_000), node(6, "Select", [2], 1_000)];
    expect(joinGrowth(plan)).toBe(1);
  });

  it("is a node's own figure, next to its rows kept and morsel skew", () => {
    const plan = [node(1, "MultiScan", [], 2_000), node(2, "MultiScan", [], 1_000), node(3, "EquiJoin", [1, 2], 10_000),
      { id: 4, kind: "Filter", inputs: [3], metrics: { rows_received: 10_000, rows_sent: 2_500, morsels_received: 10, largest_morsel_received: 3_000 } } as unknown as PlanNode];
    expect(nodeFacts(plan[2]!, plan).map((f) => [f.key, f.value])).toEqual([["join_growth", "5.00×"]]);
    expect(nodeFacts(plan[3]!, plan).map((f) => [f.key, f.value])).toEqual([["rows_kept", "25.0%"], ["morsel_skew", "3.00×"]]);
    expect(nodeFacts(plan[0]!, plan)).toEqual([]);
  });
});

describe("join growth parity", () => {
  it("computes in the viewer what the exporter wrote", () => {
    const document = JSON.parse(readFileSync(new URL("./fixtures/profile.json", import.meta.url), "utf8"));
    expect(joinGrowth(document.plan.physical)).toBeCloseTo(document.diagnostics.join_growth, 9);
  });
});

describe("join growth on healthy plans", () => {
  it("stays at or below 2 for every TPC-H query, where the deprecated amplification flagged q9 as fan-out", () => {
    const lines = readFileSync(new URL("../../examples/tpch-sf1.jsonl", import.meta.url), "utf8").split("\n").filter(Boolean);
    const worst = Math.max(...lines.map((line: string) => joinGrowth(JSON.parse(line).plan.physical) ?? 0));
    expect(worst).toBeLessThanOrEqual(2);
  });
});

describe("custom node metrics", () => {
  it("are named for a reader and shown in their unit", () => {
    expect(customLabel("group_by.actual_groups")).toBe("Actual groups");
    expect(customValue({ key: "k", unit: "1", value: 12345 })).toBe("12,345");
    expect(customValue({ key: "k", unit: "By", value: 2 * 1048576 })).toBe("2.0 MiB");
    expect(customValue({ key: "k", unit: "ns", value: 5e6 })).toBe("5.00 ms");
    expect(customValue({ key: "k", unit: "1", value: null })).toBe("—");
  });
});

describe("spill metrics", () => {
  const read = (metrics: Record<string, unknown>) => {
    const node = { id: 1, kind: "Sort", inputs: [], properties: {}, metrics };
    const result = readProfile({ schema: "polars-telemetry/profile@1", plan: { physical: [node], logical: [] } });
    if ("problem" in result) throw new Error(result.problem);
    return result.profile.plan.physical;
  };
  const part = (name: string) =>
    ({ name, bytes_spilled: 2 * 1048576, bytes_unspilled: 1048576, spill_time_ns: 3e6, unspill_time_ns: 1e6 });

  it("add up the parts of a node, with an explanation for each figure", () => {
    const plan = read({ rows_sent: 1, spill: [part("sort"), part("sort-partition"), "not a part"] });
    const facts = nodeFacts(plan[0]!, plan);
    expect(facts.map((f) => [f.key, f.value])).toEqual([["spilled", "4.0 MiB"], ["unspilled", "2.0 MiB"], ["spill_time", "8.00 ms"]]);
    expect(facts.filter((f) => !GLOSSARY[f.key])).toEqual([]);
  });

  it("are not shown for a node that did not spill", () => {
    const plan = read({ rows_sent: 1 });
    expect(nodeFacts(plan[0]!, plan)).toEqual([]);
  });
});
