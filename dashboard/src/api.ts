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

async function get<T>(path: string, params: Record<string, string | number> = {}): Promise<T> {
  const query = new URLSearchParams(
    Object.entries(params).map(([k, v]) => [k, String(v)]),
  ).toString();
  const response = await fetch(query ? `${path}?${query}` : path);
  if (!response.ok) {
    throw new Error(`${path} answered ${response.status}`);
  }
  return (await response.json()) as T;
}

export const api = {
  datasets: () => get<DatasetMeta[]>("/api/datasets"),
  views: (key: string, asOf: string, asKnown: string) =>
    get<Views>(`/api/${key}/views`, { as_of: asOf, as_known: asKnown }),
  restatement: (key: string, group: string, month: string) =>
    get<RestatementRow[]>(`/api/${key}/restatement`, { group, month, points: 80 }),
  explain: (key: string, params: Record<string, string | number>) =>
    get<Explain>(`/api/${key}/explain`, params),
  lateness: (key: string, asKnown: string) =>
    get<Lateness>(`/api/${key}/lateness`, { as_known: asKnown }),
  metrics: (key: string) => get<Metrics>(`/api/${key}/metrics`),
  bench: () => get<Bench>("/api/bench"),
  crash: async (key: string): Promise<CrashReport> => {
    const response = await fetch(`/api/${key}/crash`, { method: "POST" });
    if (!response.ok) {
      throw new Error(`The crash test answered ${response.status}`);
    }
    return (await response.json()) as CrashReport;
  },
};
