import { REPLAY, replayed } from "./replay";

export type DatasetMeta = {
  key: string;
  title: string;
  entity_noun: string;
  group_noun: string;
  kinds: string[];
  labels: { rejection: string; settle: string; aging: string; amount: string };
  groups: string[];
  months: string[];
  epoch: string;
  days: number;
  head_seq: number;
  first_system_time: string | null;
  last_system_time: string | null;
};

export type RejectionRow = {
  group: string;
  month: string;
  rejected: number;
  decided: number;
  rate: number | null;
};
export type SettleRow = { group: string; n: number; p50: number; p90: number };
export type AgingRow = { bucket: string; count: number; cents: number };
export type Views = {
  as_of: string;
  as_known_seq: number;
  head_seq: number;
  rejection: RejectionRow[];
  settle: SettleRow[];
  aging: AgingRow[];
};

export type RestatementRow = {
  system_time: string;
  seq: number;
  rejected: number;
  decided: number;
  rate: number | null;
};

export type ExplainEvent = {
  seq: number;
  system_time: string;
  entity_id: string;
  kind: string;
  valid_date: string;
  lag_days: number;
  label: string;
  contributions: Record<string, number>;
  values?: { days: number; change: number }[];
};
export type Explain = {
  metric: string;
  as_of: string;
  from_seq: number;
  to_seq: number;
  entries_scanned: number;
  before: Record<string, number>;
  after: Record<string, number>;
  sum_of_contributions: Record<string, number>;
  sums_match: boolean;
  events: ExplainEvent[];
  percentiles?: {
    before: Record<string, number | null>;
    after: Record<string, number | null>;
  };
};

export type LatenessCell = { valid_week: string; lag_days: number; count: number };
export type Lateness = { day_bin: number; lag_bin: number; cells: LatenessCell[] };

export type Metrics = {
  head_seq: number;
  applied_seq: number;
  events_applied: number;
  events_per_second: number | null;
  last_batch_events_per_second: number | null;
  checkpoint_seq: number;
  checkpoints: number;
  checkpoint_age_events: number;
  checkpoint_age_seconds: number | null;
  state_bytes: number;
  log_bytes: number;
  recovered_from_seq: number;
  recovery_seconds: number;
};

export type BenchSize = {
  events: number;
  target_events: number;
  incremental_end_to_end: { mean_us: number; p50_us: number; p95_us: number };
  incremental_apply_only_mean_us: number | null;
  recompute_python_s: number;
  recompute_oracle_s: number | null;
  recompute_duckdb_s: number;
  breakeven_batch_vs_duckdb: number;
  ingest_events_per_second_batched: number;
};
export type Bench =
  | { available: false }
  | {
      available: true;
      run_at: string;
      hardware: { cpu: string; cores: number; memory_gb: number | null };
      sizes: BenchSize[];
    };

export type CrashReport = {
  dataset: string;
  killed_mid_stream: boolean;
  kill_after_seconds: number;
  events_durable: number;
  checkpoint_seq: number;
  events_replayed: number;
  recovery_ms: number;
  log_chain_verified: boolean;
  days_compared: number[];
  views_match_oracle: boolean;
  oracle_ms: number;
  mismatches: number[];
};

export type EntityState = {
  status: string;
  group: string;
  amount_cents: number;
  open_date: string | null;
  first_decision: string | null;
  settled_date: string | null;
};
export type Arrived = {
  seq: number;
  system_time: string;
  entity_id: string;
  kind: string;
  valid_date: string;
  lag_days: number;
  label: string;
};
export type ChangedRow = {
  entity_id: string;
  before: EntityState;
  after: EntityState;
  arrived: Arrived[];
};
export type Changes = {
  as_of: string;
  from_seq: number;
  to_seq: number;
  total: number;
  moves: { before: string; after: string; count: number }[];
  rows: ChangedRow[];
};

export type Fate =
  | "counts"
  | "amended"
  | "voided"
  | "later"
  | "waiting"
  | "no_effect"
  | "not_arrived";
export type TraceEvent = Arrived & {
  event_id: string;
  group: string;
  amount_cents: number;
  amended_date: string | null;
  target_seq: number | null;
  then: Fate;
  now: Fate;
};
export type Trace = {
  entity_id: string;
  as_of: string;
  from_seq: number;
  to_seq: number;
  before: EntityState;
  after: EntityState;
  events: TraceEvent[];
};

export type Plane = {
  day_bin: number;
  cells: { valid_day: number; arrival_day: number; count: number }[];
};
export type IngestResult = {
  elapsed_us: number;
  stored: number;
  duplicates: number;
  head_seq: number;
};
export type Recompute = { events: number; elapsed_us: number; matches_live_views: boolean };

export type RefreshCase = {
  refresh_s: { median: number; min: number; max: number };
  ingest_median_s: number;
  answer_median_s: number;
  peak_rss_mb: number;
  disk_mb: number;
  rounds: number;
};
export type RefreshBench =
  | { available: false }
  | {
      available: true;
      run_at: string;
      hardware: { cpu: string; cores: number; memory_gb: number | null };
      sizes: {
        events: number;
        cases: {
          batch: number;
          duckdb_over_engine: number;
          engine: RefreshCase;
          duckdb: RefreshCase;
        }[];
      }[];
    };

export type NewEvent = {
  entity_id: string;
  kind: string;
  valid_date: string;
  group?: string;
  amount_cents?: number;
  amended_date?: string;
  target?: string;
  source_ref?: string;
};

type Params = Record<string, string | number>;

function address(path: string, params: Params = {}): string {
  const query = new URLSearchParams(Object.entries(params).map(([k, v]) => [k, String(v)]));
  return query.size > 0 ? `${path}?${query}` : path;
}

async function send<T>(method: "GET" | "POST", url: string, body?: unknown): Promise<T> {
  if (REPLAY) return replayed<T>(method, url);
  const response = await fetch(url, {
    method,
    headers: body === undefined ? undefined : { "content-type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) {
    const detail = (await response.json().catch(() => null)) as { detail?: unknown } | null;
    const reason = typeof detail?.detail === "string" ? `: ${detail.detail}` : "";
    throw new Error(`${url.split("?")[0]} answered ${response.status}${reason}`);
  }
  return (await response.json()) as T;
}

const get = <T>(path: string, params?: Params) => send<T>("GET", address(path, params));

export type Window = { from_known: string; to_known: string; as_of: string };

export const api = {
  datasets: () => get<DatasetMeta[]>("/api/datasets"),
  views: (key: string, asOf: string, asKnown: string) =>
    get<Views>(`/api/${key}/views`, { as_of: asOf, as_known: asKnown }),
  restatement: (key: string, group: string, month: string, asOf: string) =>
    get<RestatementRow[]>(`/api/${key}/restatement`, { group, month, as_of: asOf, points: 120 }),
  explain: (key: string, params: Params) => get<Explain>(`/api/${key}/explain`, params),
  changes: (key: string, group: string, month: string, window: Window) =>
    get<Changes>(`/api/${key}/changes`, { group, month, limit: 200, ...window }),
  entity: (key: string, id: string, window: Window) =>
    get<Trace>(`/api/${key}/entity/${encodeURIComponent(id)}`, window),
  plane: (key: string) => get<Plane>(`/api/${key}/plane`),
  lateness: (key: string, asKnown: string) =>
    get<Lateness>(`/api/${key}/lateness`, { as_known: asKnown }),
  metrics: (key: string) => get<Metrics>(`/api/${key}/metrics`),
  bench: () => get<Bench>("/api/bench"),
  refreshBench: () => get<RefreshBench>("/api/bench/refresh"),
  crash: (key: string) => send<CrashReport>("POST", `/api/${key}/crash`),
  recompute: (key: string) => send<Recompute>("POST", `/api/${key}/recompute`),
  ingest: (key: string, events: NewEvent[], systemTime: string) =>
    send<IngestResult>("POST", `/api/${key}/events`, { events, system_time: systemTime }),
};
