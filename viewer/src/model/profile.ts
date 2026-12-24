// Built per schema version by read.ts; components read only this.

import type { Mark, Role } from "../lib/polars";

export type Metrics = Record<string, number | boolean> & { done?: boolean };

/** polars 2 and later. */
export interface CustomMetric {
  key: string;
  /** "1" a count, "By" bytes, "ns" a duration. */
  unit: string;
  /** Null when polars never set it. */
  value: number | null;
}

/** What one part of a node moved to disk and read back; sizes are in memory. */
export interface SpillMetric {
  name: string;
  bytes_spilled: number;
  bytes_unspilled: number;
  spill_time_ns: number;
  unspill_time_ns: number;
}

export interface PlanNode {
  id: number;
  kind: string;
  /** Derived when the profile predates it. */
  role: Role;
  /** What the node works on; see `nodeSubject`. */
  label: string;
  variant: string;
  marks: Mark[];
  inputs: number[];
  properties: Record<string, unknown>;
  metrics: Metrics | null;
  custom: CustomMetric[];
  spill: SpillMetric[];
}

export interface CallSite {
  filepath: string;
  lineno: number;
  function: string;
}

export type FindingLevel = "warn" | "info" | "applied";

export type Unit = "rows" | "count" | "ms" | "share" | "ratio";

export interface Measure {
  name: string;
  value: number;
  unit: Unit;
}

export interface Finding {
  rule: string;
  kind: "problem" | "applied";
  level: FindingLevel;
  node_id: number;
  /** Every node it covers: `node_id` alone, or each node of the same finding on several. */
  node_ids: number[];
  node_kind: string;
  cpu_share: number;
  blocked_share: number;
  title: string;
  fix: string;
  evidence: Measure[];
}

export interface Profile {
  query_id: string;
  /** Nested labels joined with "/". */
  label: string | null;
  /** The query this one ran inside, from a Python UDF of that query. */
  parent_query_id: string | null;
  /** What was masked before export, e.g. ["strings", "numbers"]; null if nothing. */
  redacted: string[] | null;
  schema: string;
  polars_version: string;
  fingerprint: string;
  started_unix_ns: number;
  wall_ms: number;
  /** Null before 0.6. */
  planning_ms: number | null;
  /** Included in wall_ms. */
  telemetry_ms: number | null;
  /** Polars' query-level counters as sent, e.g. io_total_active_ns; null when Polars sends none. */
  query_metrics: Record<string, number> | null;
  cpu_ms: number;
  result_rows: number | null;
  call_site: CallSite | null;
  failed: string | null;
  diagnostics: Record<string, unknown>;
  /** Most important first. */
  insights: Finding[] | null;
  plan: { physical: PlanNode[]; logical: PlanNode[] };
  /** Samples taken while the query ran, from an events file; null otherwise. */
  replay: Replay | null;
  /** The recording ended while the query ran: its counters are from its last sample. */
  unfinished: boolean;
}

/** A node's counters from each sample at which they changed, until the next. */
export interface Series {
  at: number[];
  metrics: Metrics[];
}

export interface Replay {
  /** Milliseconds since the query started, one per sample. */
  times: number[];
  nodes: Map<number, Series>;
}

export interface SessionInfo {
  id: string;
  name: string;
  importedAt: number;
  openedAt: number | null;
  bytes: number;
  count: number;
  /** Recognises a file opened twice without reading it. */
  runIds: string[];
  /** First and last query start, in ns. */
  ran: [number, number] | null;
}

export interface Session extends SessionInfo {
  /** Null until opened. */
  profiles: Profile[] | null;
  raw: unknown[] | null;
  /** The link fragment of a session opened from a link and not kept. */
  shared?: string;
}
