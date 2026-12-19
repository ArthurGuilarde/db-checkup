/** Dados de exemplo dos testes da interface (não entram no build). */
import type {
  ClientSession,
  ClientsResult,
  DiagnosticsResult,
  Finding,
  RulesSelection,
  SchemaRelation,
  SchemaResult,
  SchemaTable,
  ServerVersion,
  TablesIndexesResult,
} from "../bridge/commands";

export const pg17: ServerVersion = {
  engine: "postgresql",
  product: "postgresql",
  version: "17.12",
  major: 17,
  minor: 12,
  patch: null,
  display: "PostgreSQL 17.12",
  raw: "PostgreSQL 17.12",
};

export const exactRules: RulesSelection = {
  package: "postgresql-17",
  engine: "postgresql",
  product: "postgresql",
  detected: "17",
  target: "17",
  status: "exact",
  package_version: "0.1.0",
  released_at: "2026-12-14",
  rule_count: 1,
};

export function finding(change: Partial<Finding> = {}): Finding {
  return {
    rule_id: "postgresql.tables.no_primary_key",
    area: "tables",
    severity: "warning",
    object: "public.audit_log",
    technical_term: "PRIMARY KEY",
    title: "Tabela sem chave primária",
    explanation: "A tabela audit_log não tem chave primária.",
    suggestion: "Crie a chave primária.",
    explanation_template: "A tabela {table_name} não tem chave primária.",
    suggestion_template: "Crie a chave primária.",
    values: { table_schema: "public", table_name: "audit_log", estimated_rows: "0" },
    templates: {
      pt: {
        title: "Tabela sem chave primária",
        explanation: "A tabela {table_name} não tem chave primária.",
        suggestion: "Crie a chave primária.",
      },
      en: {
        title: "Table without a primary key",
        explanation: "Table {table_name} has no primary key.",
        suggestion: "Add the primary key.",
      },
    },
    suggested_sql: 'ALTER TABLE "public"."audit_log" ADD PRIMARY KEY (<column>);',
    suggested_sql_kind: "intervention",
    docs: [{ url: "https://www.postgresql.org/docs/17/ddl-constraints.html", title: "PostgreSQL 17: Primary Keys" }],
    ...change,
  };
}

export function diagnosticsResult(change: Partial<DiagnosticsResult> = {}): DiagnosticsResult {
  return {
    connection: {
      id: 1,
      name: "Conn 1",
      engine: "postgresql",
      host: "localhost",
      port: 55432,
      username: "dbcheckup",
      database: "shop",
      safe_mode: true,
      server_version: "17.12",
      version_checked_at: "2026-12-14T00:00:00Z",
      password_saved: true,
      created_at: "2026-12-14T00:00:00Z",
      updated_at: "2026-12-14T00:00:00Z",
    },
    version: pg17,
    rules: exactRules,
    area: null,
    language: "pt",
    findings: [finding()],
    errors: [],
    rules_run: 1,
    duration_ms: 12,
    cancelled: false,
    ...change,
  };
}

export function tablesIndexesResult(change: Partial<TablesIndexesResult> = {}): TablesIndexesResult {
  const base = diagnosticsResult();
  const unused = finding({
    rule_id: "postgresql.indexes.unused",
    area: "indexes",
    severity: "info",
    object: "public.idx_customers_created_at",
    technical_term: "pg_stat_user_indexes.idx_scan",
    title: "Índice sem uso",
    values: { index_schema: "public", table_name: "customers", index_name: "idx_customers_created_at", index_size: "216 kB" },
    templates: {
      pt: { title: "Índice sem uso", explanation: "O índice {index_name} não foi usado.", suggestion: "Apague." },
      en: { title: "Unused index", explanation: "Index {index_name} was not used.", suggestion: "Drop it." },
    },
  });
  const duplicate = finding({
    rule_id: "postgresql.indexes.duplicate",
    area: "indexes",
    severity: "warning",
    object: "public.idx_orders_customer_dup",
    title: "Índice duplicado",
    values: { index_schema: "public", table_name: "orders", index_name: "idx_orders_customer_dup", duplicate_of: "idx_orders_customer" },
    templates: {
      pt: { title: "Índice duplicado", explanation: "O índice {index_name} é igual ao {duplicate_of}.", suggestion: "Apague." },
      en: { title: "Duplicate index", explanation: "Index {index_name} equals {duplicate_of}.", suggestion: "Drop it." },
    },
  });
  return {
    connection: base.connection,
    version: pg17,
    rules: exactRules,
    language: "pt",
    read_at: "2026-12-15T10:30:00+00:00",
    inventory: {
      engine: "postgresql",
      stats_since: "2026-12-01",
      index_sizes_available: true,
      table_stats_available: true,
      stats_since_days: 15,
      usage_supported: false,
      usage_note: null,
      usage_history_days: null,
      truncated: false,
      tables: [
        { schema: "public", name: "orders", estimated_rows: 20000, data_bytes: 1253376, index_bytes: 2555904, total_bytes: 3842048, full_scan_rows: 0, index_rows: 12, has_primary_key: true, index_count: 5, free_bytes: null, free_pct: null, stats_updated_at: null, stats_age_days: null, last_used_at: null, last_used_days: null, inserts: null, updates: null, deletes: null, usage_status: "unknown", usage_window_days: null },
        { schema: "public", name: "audit_log", estimated_rows: 2000, data_bytes: 106496, index_bytes: 0, total_bytes: 147456, full_scan_rows: 24000, index_rows: 0, has_primary_key: false, index_count: 0, free_bytes: null, free_pct: null, stats_updated_at: null, stats_age_days: null, last_used_at: null, last_used_days: null, inserts: null, updates: null, deletes: null, usage_status: "unknown", usage_window_days: null },
        { schema: "public", name: "customers", estimated_rows: 5000, data_bytes: 475136, index_bytes: 778240, total_bytes: 1286144, full_scan_rows: 0, index_rows: 0, has_primary_key: true, index_count: 3, free_bytes: null, free_pct: null, stats_updated_at: null, stats_age_days: null, last_used_at: null, last_used_days: null, inserts: null, updates: null, deletes: null, usage_status: "unknown", usage_window_days: null },
      ],
      indexes: [
        { schema: "public", table: "orders", name: "orders_pkey", columns: "id", is_primary: true, is_unique: true, bytes: 466944, rows_read: 23, backs_constraint: true, definition: "CREATE UNIQUE INDEX orders_pkey ON public.orders USING btree (id);", last_used_at: null, last_used_days: null, usage_status: "unknown", usage_window_days: null },
        { schema: "public", table: "orders", name: "idx_orders_customer_dup", columns: "customer_id", is_primary: false, is_unique: false, bytes: 360448, rows_read: 0, backs_constraint: false, definition: "CREATE INDEX idx_orders_customer_dup ON public.orders USING btree (customer_id);", last_used_at: null, last_used_days: null, usage_status: "unknown", usage_window_days: null },
        { schema: "public", table: "customers", name: "idx_customers_created_at", columns: "created_at", is_primary: false, is_unique: false, bytes: 221184, rows_read: 0, backs_constraint: false, definition: "CREATE INDEX idx_customers_created_at ON public.customers USING btree (created_at);", last_used_at: null, last_used_days: null, usage_status: "unknown", usage_window_days: null },
      ],
    },
    limits: {},
    findings: [duplicate, finding(), unused],
    errors: [],
    rules_run: 7,
    duration_ms: 30,
    cancelled: false,
    ...change,
  };
}

export function clientSession(change: Partial<ClientSession> = {}): ClientSession {
  return {
    pid: 4242,
    user: "app",
    application: "billing",
    client: "10.0.0.5",
    database: "shop",
    state: "active",
    state_raw: "active",
    query: "SELECT * FROM orders",
    query_seconds: 3,
    state_seconds: 3,
    xact_seconds: 3,
    connected_seconds: 600,
    wait: "",
    trx_rows_modified: null,
    trx_rows_locked: null,
    trx_tables_locked: null,
    own: false,
    ...change,
  };
}

export function clientsResult(change: Partial<ClientsResult> = {}): ClientsResult {
  const base = diagnosticsResult();
  return {
    connection: base.connection,
    version: pg17,
    rules: exactRules,
    language: "pt",
    read_at: "2026-12-15T10:30:00+00:00",
    clients: {
      engine: "postgresql",
      truncated: false,
      sessions: [
        clientSession(),
        clientSession({
          pid: 7,
          user: "report",
          application: "metabase",
          state: "idle_in_transaction",
          state_raw: "idle in transaction",
          query: "UPDATE products SET stock = stock WHERE id = 1",
          query_seconds: null,
          state_seconds: 95,
          xact_seconds: 120,
        }),
        clientSession({ pid: 9, user: "app", application: "", state: "idle", state_raw: "idle", query: "", query_seconds: null, state_seconds: 40, xact_seconds: null }),
      ],
    },
    session_limits: {
      active: { name: "statement_timeout", seconds: null },
      idle: { name: "idle_session_timeout", seconds: 60 },
      idle_in_transaction: { name: "idle_in_transaction_session_timeout", seconds: 100 },
    },
    duration_margin_pct: 20,
    sampling: {
      running: true,
      interval_seconds: 30,
      retention_days: 7,
      started_at: "2026-12-15T10:00:00+00:00",
      last_sample_at: "2026-12-15T10:29:30+00:00",
      samples: 60,
      last_error: null,
    },
    findings: [
      finding({
        rule_id: "postgresql.clients.idle_in_transaction",
        area: "clients",
        severity: "warning",
        object: "7 · report@10.0.0.5 · metabase",
        technical_term: "idle in transaction",
        title: "Sessão parada no meio de uma transação",
        values: { pid: "7", user_name: "report", app: "metabase", idle_seconds: "95" },
        templates: {
          pt: { title: "Sessão parada no meio de uma transação", explanation: "A sessão {pid} está parada há {idle_seconds} s.", suggestion: "Veja {app}." },
          en: { title: "Session idle in the middle of a transaction", explanation: "Session {pid} has been idle for {idle_seconds} s.", suggestion: "Check {app}." },
        },
        suggested_sql: "SELECT * FROM pg_stat_activity WHERE pid = 7;",
        suggested_sql_kind: "read",
      }),
    ],
    errors: [],
    rules_run: 2,
    duration_ms: 9,
    cancelled: false,
    ...change,
  };
}

function schemaTable(name: string, columns: [string, string, { pk?: boolean; fk?: boolean; nullable?: boolean }?][]): SchemaTable {
  return {
    schema: "public",
    name,
    columns: columns.map(([column, type, flags]) => ({
      name: column,
      type,
      nullable: flags?.nullable ?? !flags?.pk,
      default: null,
      is_primary: flags?.pk ?? false,
      is_foreign: flags?.fk ?? false,
    })),
    primary_key: columns.filter(([, , f]) => f?.pk).map(([c]) => c),
    indexes: [],
    ddl: `CREATE TABLE "public"."${name}" ();`,
  };
}

/** Esquema pequeno (clientes, pedidos, itens, auditoria) para os testes do diagrama ER. */
export function schemaResult(change: Partial<SchemaResult> = {}): SchemaResult {
  const base = diagnosticsResult();
  return {
    connection: base.connection,
    version: base.version,
    read_at: "2026-12-15T12:00:00+00:00",
    schema: {
      engine: "postgresql",
      truncated: false,
      total_tables: 4,
      omitted: 0,
      tables: [
        schemaTable("customers", [["id", "bigint", { pk: true }], ["name", "text"]]),
        schemaTable("orders", [["id", "bigint", { pk: true }], ["customer_id", "bigint", { fk: true, nullable: false }], ["status", "text"]]),
        schemaTable("order_items", [["order_id", "bigint", { pk: true, fk: true }], ["quantity", "integer"]]),
        schemaTable("audit_log", [["action", "text"]]),
      ],
      relations: [
        {
          name: "orders_customer_fkey",
          child_schema: "public",
          child_table: "orders",
          child_columns: ["customer_id"],
          parent_schema: "public",
          parent_table: "customers",
          parent_columns: ["id"],
          child_many: true,
          parent_optional: false,
          on_delete: "NO ACTION",
          on_update: "NO ACTION",
        },
        {
          name: "items_order_fkey",
          child_schema: "public",
          child_table: "order_items",
          child_columns: ["order_id"],
          parent_schema: "public",
          parent_table: "orders",
          parent_columns: ["id"],
          child_many: true,
          parent_optional: false,
          on_delete: "CASCADE",
          on_update: "NO ACTION",
        },
      ],
    },
    ...change,
  };
}

/** Banco de exemplo com 300 tabelas: cada `tN` aponta para `t0`. */
export function bigSchema(count = 300): { tables: SchemaTable[]; relations: SchemaRelation[] } {
  const base = schemaResult().schema;
  const proto = base.tables[0] as SchemaTable;
  const rel = base.relations[0] as SchemaRelation;
  const tables = Array.from({ length: count }, (_, i) => ({ ...proto, name: `t${i}` }));
  const relations = Array.from({ length: count - 1 }, (_, i) => ({
    ...rel,
    name: `fk${i + 1}`,
    child_table: `t${i + 1}`,
    parent_table: "t0",
  }));
  return { tables, relations };
}
