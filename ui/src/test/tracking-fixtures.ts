/** Dados de teste do Acompanhar consulta; não entram no build. */
import type {
  HeavyQuery,
  TrackingComparison,
  TrackingDetail,
  TrackingExecution,
  TrackingListResult,
  TrackingSummary,
  TrackingVersion,
} from "../bridge/commands";

export const SLOW_SQL = "INSERT INTO ic_ferramentas.f_CartaoICP SELECT c.Ano_Mes FROM cartao c JOIN movimento m ON m.Cod_Cartao = c.Cod_Cartao WHERE c.Ano_Mes = ?";
export const FAST_SQL = "INSERT INTO ic_ferramentas.f_CartaoICP SELECT c.Ano_Mes FROM cartao c JOIN movimento m FORCE INDEX (ix_mov) ON m.Cod_Cartao = c.Cod_Cartao AND m.Ano_Mes = c.Ano_Mes WHERE c.Ano_Mes = ?";

export function heavy(change: Partial<HeavyQuery> = {}): HeavyQuery {
  return {
    rank: 1,
    key: "k-fast",
    schema: "ic_ferramentas",
    user: null,
    sql: FAST_SQL,
    sample_sql: null,
    calls: 1,
    total_ms: 5000,
    mean_ms: 5000,
    max_ms: 5000,
    rows: 0,
    rows_read: 884_223,
    no_index_calls: 0,
    tables: [{ schema: "ic_ferramentas", name: "f_CartaoICP" }],
    truncated: false,
    first_seen: "2026-12-18T19:08:00+00:00",
    last_seen: "2026-12-18T19:08:54+00:00",
    hint: null,
    digest: "4ad21b9c" + "0".repeat(56),
    ...change,
  };
}

export function version(change: Partial<TrackingVersion> & Pick<TrackingVersion, "id" | "number" | "role">): TrackingVersion {
  const slow = change.role === "previous";
  return {
    tracking_id: 7,
    key: `k${change.number}`,
    digest: slow ? "9f3c1a7e" + "0".repeat(56) : "4ad21b9c" + "0".repeat(56),
    schema: "ic_ferramentas",
    sql: slow ? SLOW_SQL : FAST_SQL,
    example: null,
    tables: [{ schema: "ic_ferramentas", name: "f_CartaoICP" }],
    first_seen: slow ? "2026-12-12T10:00:00+00:00" : "2026-12-18T19:08:00+00:00",
    last_seen: slow ? "2026-12-18T19:01:00+00:00" : "2026-12-18T19:08:54+00:00",
    base_executions: 0,
    base_mean_ms: 0,
    base_max_ms: 0,
    base_rows_read: 0,
    stats: slow
      ? { executions: 6, source: "recorded", mean_ms: 18_102_000, max_ms: 18_435_000, rows_read_avg: 54_100_000, rows_locked_max: 9_021_043, tables_locked_max: 2, batched: 0 }
      : { executions: 1, source: "recorded", mean_ms: 5000, max_ms: 5000, rows_read_avg: 884_223, rows_locked_max: 884_223, tables_locked_max: 2, batched: 0 },
    ...change,
  };
}

export function execution(change: Partial<TrackingExecution> & Pick<TrackingExecution, "id" | "version_number" | "ended_at">): TrackingExecution {
  return {
    version_id: change.version_number,
    started_at: change.ended_at,
    duration_ms: change.version_number === 1 ? 18_000_000 : 5000,
    rows_read: change.version_number === 1 ? 54_000_000 : 884_223,
    rows_sent: 0,
    rows_affected: null,
    rows_locked: change.version_number === 1 ? 9_000_000 : 884_223,
    tables_locked: 2,
    session_pid: 7_571_647,
    origin: "history",
    batch_count: 1,
    ...change,
  };
}

export const comparison: TrackingComparison = {
  available: true,
  previous_number: 1,
  current_number: 2,
  ratio: 3620,
  direction: "faster",
  duration_pct: -99.97,
  rows_read_pct: -98.4,
  rows_locked_pct: -90.2,
  tables_locked_pct: 0,
  low_sample: true,
};

export function detail(change: Partial<TrackingDetail> = {}): TrackingDetail {
  return {
    tracking: { id: 7, connection_id: 1, name: "Carga CartaoICP", mode: "digest", snippet: "", active: true, created_at: "2026-12-18T19:00:00+00:00" },
    versions: [version({ id: 1, number: 1, role: "previous" }), version({ id: 2, number: 2, role: "current" })],
    comparison,
    suggestions: [],
    hours: 168,
    since: "2026-12-12T00:00:00+00:00",
    until: "2026-12-19T00:00:00+00:00",
    executions: [
      execution({ id: 3, version_number: 2, ended_at: "2026-12-18T19:08:54+00:00", origin: "execution" }),
      execution({ id: 2, version_number: 1, ended_at: "2026-12-18T19:01:42+00:00" }),
      execution({ id: 1, version_number: 1, ended_at: "2026-12-16T10:00:00+00:00" }),
    ],
    truncated: false,
    rows_read_kind: "rows_examined",
    ...change,
  };
}

export function summary(change: Partial<TrackingSummary> = {}): TrackingSummary {
  return {
    id: 7,
    name: "Carga CartaoICP",
    mode: "digest",
    snippet: "",
    active: true,
    created_at: "2026-12-18T19:00:00+00:00",
    versions: 2,
    executions: 7,
    pending_suggestions: 0,
    last_execution_at: "2026-12-18T19:08:54+00:00",
    current_sql: FAST_SQL,
    ...change,
  };
}

export function list(change: Partial<TrackingListResult> = {}): TrackingListResult {
  return { trackings: [summary()], collecting: true, interval_seconds: 30, collector: null, ...change };
}
