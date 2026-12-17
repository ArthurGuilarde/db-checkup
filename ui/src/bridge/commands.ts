/**
 * Comandos da ponte, espelhando o registro em src/dbcheckup/bridge/commands.py.
 * Ao criar um comando no Python, declare aqui os tipos de params e result.
 */
export interface AppInfo {
  name: string;
  version: string;
  platform: string;
}

export interface Settings {
  /** null no primeiro uso, antes de o usuário escolher. */
  language: string | null;
  supported_languages: string[];
}

export type Engine = "postgresql" | "mysql";

/** Dados do formulário de conexão (sem senha). Porta vazia usa a padrão do banco. */
export interface ConnectionForm {
  name: string;
  engine: Engine;
  host: string;
  port: number | string | null;
  username: string;
  database: string;
}

/** Conexão salva. Nunca traz a senha: só se ela está no cofre. */
export interface ConnectionRecord {
  id: number;
  name: string;
  engine: Engine;
  host: string;
  port: number;
  username: string;
  database: string;
  safe_mode: boolean;
  server_version: string | null;
  version_checked_at: string | null;
  password_saved: boolean;
  created_at: string;
  updated_at: string;
}

export interface ServerVersion {
  engine: Engine;
  product: "postgresql" | "mysql" | "mariadb";
  version: string;
  major: number;
  minor: number;
  patch: number | null;
  display: string;
  raw: string;
}

/**
 * Parte do pacote de regras que a versão detectada usa.
 * exact: versão exata; nearest: outra versão (avisar); unsupported: o pacote não cobre o banco;
 * unavailable: nenhum pacote válido carregado.
 */
export interface RulesSelection {
  package: string;
  engine: Engine;
  product: "postgresql" | "mysql" | "mariadb";
  detected: string;
  target: string | null;
  status: "exact" | "nearest" | "unsupported" | "unavailable";
  package_version: string | null;
  released_at: string | null;
  rule_count: number;
}

export interface RulesPackageInfo {
  version: string;
  released_at: string;
  source: "builtin" | "imported";
  sha256: string | null;
  rule_count: number;
  targets: { engine: Engine; version: string }[];
}

export interface RulesStatus {
  active: RulesPackageInfo | null;
  builtin: RulesPackageInfo | null;
  imported: RulesPackageInfo | null;
  errors: { source: string; errors: string[] }[];
}

export interface CompareEntry {
  rule_id: string;
  title: { pt: string; en: string };
  technical_term: string;
  sql: string;
  suggestion: { pt: string; en: string };
  suggested_sql: string | null;
  suggested_kind: string | null;
  versions: { min: string; max: string | null };
}

export interface CompareAction {
  /** Id da regra sem o banco, ex.: `locks.blocked_sessions`. */
  id: string;
  area: string;
  title: { pt: string; en: string };
  /** Chave `engine-versão` (ex.: `mysql-8.4`) -> como fazer nesse lado, ou null se o pacote não cobre. */
  sides: Record<string, CompareEntry | null>;
}

export interface RulesCompare {
  package_version: string | null;
  sides: { engine: string; target: string }[];
  actions: CompareAction[];
}

export interface ReportResult {
  filename: string;
  markdown: string;
  html: string;
  title: string;
  /** Parte da aba ficou sem leitura (ex.: sem permissão) e o relatório diz o quê. */
  partial: boolean;
  /** Cancelado durante a leitura: nada foi montado nem deve ser gravado. */
  cancelled: boolean;
}

export type Severity = "info" | "warning" | "critical";
export type DiagnosticArea =
  | "indexes"
  | "tables"
  | "locks"
  | "clients"
  | "logs"
  | "queries"
  | "config"
  | "replication"
  | "disk";

/** Achado de uma regra. Textos já no idioma escolhido; `*_template` + `values` para destacar valores. */
export interface Finding {
  rule_id: string;
  area: DiagnosticArea;
  severity: Severity;
  object: string;
  technical_term: string;
  title: string;
  explanation: string;
  suggestion: string;
  explanation_template: string;
  suggestion_template: string;
  values: Record<string, string>;
  /** Modelos nos dois idiomas, para trocar de idioma sem rodar de novo. */
  templates: Record<"pt" | "en", { title: string; explanation: string; suggestion: string }>;
  suggested_sql: string | null;
  suggested_sql_kind: "read" | "intervention" | null;
  docs: { url: string; title: string }[];
  /** Limites ajustáveis que a regra usou (id do limite, valor na unidade do usuário). */
  limits?: Record<string, number>;
}

/** Regra que falhou: as outras seguem. `code` é um ErrorKind da conexão ou rule_*. */
export interface RuleError {
  rule_id: string;
  title: string;
  code: string;
  message: string;
  detail: string;
}

export interface ProgressInfo {
  run_id: string;
  total: number;
  done: number;
  percent: number;
  rule_id: string | null;
  title: Record<string, string> | null;
  technical_term: string | null;
  elapsed_ms: number;
  finished: boolean;
  cancelled: boolean;
  /** Etapa de um comando com várias (exportar relatório: read, format). */
  stage?: string | null;
  /** Comando SQL em execução (intervenções e Executar) e sua posição na lista. */
  command?: string | null;
  command_index?: number;
  command_total?: number;
  /** Andamento real informado pelo banco; null quando ele não informa. */
  db?: DbProgress | null;
}

export interface DbProgress {
  source: string;
  phase: string | null;
  done: number | null;
  total: number | null;
  percent: number | null;
  /** Motivo de não haver andamento (ex.: stages_off no MySQL). */
  unavailable?: string | null;
}

export interface DiagnosticsResult {
  connection: ConnectionRecord;
  version: ServerVersion;
  rules: RulesSelection;
  area: DiagnosticArea | null;
  language: string;
  findings: Finding[];
  errors: RuleError[];
  rules_run: number;
  duration_ms: number;
  /** O usuário cancelou no meio: só as regras já rodadas entram. */
  cancelled: boolean;
}

/** Tabela do inventário. Uso em linhas lidas desde `stats_since`. */
export interface TableInfo {
  schema: string;
  name: string;
  estimated_rows: number;
  data_bytes: number;
  index_bytes: number;
  total_bytes: number;
  full_scan_rows: number;
  index_rows: number;
  has_primary_key: boolean;
  index_count: number;
  /** MySQL: espaço livre preso (DATA_FREE) e idade das estatísticas; null onde não existe. */
  free_bytes: number | null;
  free_pct: number | null;
  stats_updated_at: string | null;
  stats_age_days: number | null;
  /** Uso recente: último acesso, dias e contagens; null quando o servidor não informa. */
  last_used_at: string | null;
  last_used_days: number | null;
  inserts: number | null;
  updates: number | null;
  deletes: number | null;
  usage_status: UsageStatus;
  /** Dias de observação por trás de "sem uso" (MySQL); null quando não se aplica. */
  usage_window_days: number | null;
}

/** Estado de uso: ativa, parada, inativa, sem dados suficientes ou desconhecido. */
export type UsageStatus = "active" | "idle" | "inactive" | "insufficient" | "unknown";

/** Índice do inventário. `bytes` é null no MySQL sem permissão em mysql.innodb_index_stats. */
export interface IndexInfo {
  schema: string;
  table: string;
  name: string;
  columns: string;
  is_primary: boolean;
  is_unique: boolean;
  bytes: number | null;
  rows_read: number;
  /** Sustenta chave primária ou constraint (UNIQUE, exclusão): sem Apagar índice. */
  backs_constraint: boolean;
  /** Comando que recria o índice, mostrado antes de apagar. */
  definition: string;
  last_used_at: string | null;
  last_used_days: number | null;
  usage_status: UsageStatus;
  usage_window_days: number | null;
}

export interface Inventory {
  engine: Engine;
  stats_since: string | null;
  tables: TableInfo[];
  indexes: IndexInfo[];
  index_sizes_available: boolean;
  /** false no MySQL sem permissão em mysql.innodb_table_stats. */
  table_stats_available: boolean;
  /** Dias desde o início das estatísticas de uso; null se desconhecido. */
  stats_since_days: number | null;
  /** O servidor informa a data do último uso (PostgreSQL 16+). */
  usage_supported: boolean;
  /** MySQL: "building" com poucas leituras guardadas; "unavailable" sem permissão. */
  usage_note: "building" | "unavailable" | null;
  /** Dias entre a leitura guardada mais antiga e hoje. */
  usage_history_days: number | null;
  truncated: boolean;
}

export interface TablesIndexesResult {
  connection: ConnectionRecord;
  version: ServerVersion;
  rules: RulesSelection;
  language: string;
  /** Momento da leitura (ISO 8601, UTC). */
  read_at: string;
  inventory: Inventory;
  /** Limites efetivos da conexão (id do limite, valor na unidade do usuário) para os selos. */
  limits: Record<string, number>;
  findings: Finding[];
  errors: RuleError[];
  rules_run: number;
  duration_ms: number;
  cancelled: boolean;
}

/** Esquema do banco para o diagrama ER. */
export interface SchemaColumn {
  name: string;
  type: string;
  nullable: boolean;
  default: string | null;
  is_primary: boolean;
  is_foreign: boolean;
}

export interface SchemaIndex {
  name: string;
  columns: string;
  is_primary: boolean;
  is_unique: boolean;
  /** Comando que recria o índice. */
  definition: string;
}

export interface SchemaTable {
  schema: string;
  name: string;
  columns: SchemaColumn[];
  primary_key: string[];
  indexes: SchemaIndex[];
  ddl: string;
}

/** Chave estrangeira com a cardinalidade do pé de galinha: o lado pai é sempre "um". */
export interface SchemaRelation {
  name: string;
  child_schema: string;
  child_table: string;
  child_columns: string[];
  parent_schema: string;
  parent_table: string;
  parent_columns: string[];
  /** Falso quando as colunas da chave são únicas na tabela filha (um para um). */
  child_many: boolean;
  /** Verdadeiro quando alguma coluna da chave aceita nulo (a linha filha pode não ter pai). */
  parent_optional: boolean;
  on_delete: string;
  on_update: string;
}

export interface SchemaView {
  engine: Engine;
  tables: SchemaTable[];
  relations: SchemaRelation[];
  truncated: boolean;
}

export interface SchemaResult {
  connection: ConnectionRecord;
  version: ServerVersion;
  /** Momento da leitura (ISO 8601, UTC). */
  read_at: string;
  schema: SchemaView;
}

/** Estado da sessão, igual nos dois bancos (o texto do banco vem em `state_raw`). */
export type ClientState = "active" | "idle" | "idle_in_transaction" | "rolling_back" | "other";

export interface ClientSession {
  pid: number;
  user: string;
  application: string;
  client: string;
  database: string;
  state: ClientState;
  state_raw: string;
  query: string;
  /** Tempo da consulta em andamento (só sessões ativas). */
  query_seconds: number | null;
  /** Tempo no estado atual. */
  state_seconds: number | null;
  /** Tempo da transação aberta, se houver. */
  xact_seconds: number | null;
  connected_seconds: number | null;
  wait: string;
  /** MySQL: linhas alteradas e travadas pela transação aberta; em rollback, o tamanho do que se desfaz. */
  trx_rows_modified: number | null;
  trx_rows_locked: number | null;
  /** Tabelas travadas pela transação aberta; no PostgreSQL é aproximado e não há linhas. */
  trx_tables_locked: number | null;
  /** Sessão aberta por este app (diagnóstico, amostragem, editor): sem ações. */
  own: boolean;
}

export interface Clients {
  engine: Engine;
  sessions: ClientSession[];
  truncated: boolean;
}

export interface ClientsResult {
  connection: ConnectionRecord;
  version: ServerVersion;
  rules: RulesSelection;
  language: string;
  /** Momento da leitura (ISO 8601, UTC). */
  read_at: string;
  clients: Clients;
  /** Amostragem do histórico desta conexão. */
  sampling: SamplerStatus;
  findings: Finding[];
  errors: RuleError[];
  rules_run: number;
  duration_ms: number;
  cancelled: boolean;
}

/** Amostragem de clientes de uma conexão ligada. */
export interface SamplerStatus {
  running: boolean;
  interval_seconds: number;
  retention_days: number;
  started_at: string | null;
  last_sample_at: string | null;
  samples: number;
  /** Código do último erro (ex.: host_unreachable), ou null. */
  last_error: string | null;
}

export type LimitSource = "connection" | "global" | "default";

export interface LimitItem {
  id: string;
  group: string;
  label: { pt: string; en: string };
  explanation: { pt: string; en: string };
  unit: string;
  default: number;
  min: number;
  max: number;
  /** "app" (inventário e selos) ou "rule" (declarado por uma regra do pacote). */
  source_kind: "app" | "rule";
  global_value: number | null;
  override_value: number | null;
  /** Valor efetivo, já resolvido: conexão, global ou padrão. */
  value: number;
  source: LimitSource;
}

export interface LimitsResult {
  connection_id: number | null;
  limits: LimitItem[];
}

export interface SamplingSettings {
  interval_seconds: number;
  retention_days: number;
  max_rows: number;
  interval_range: [number, number];
  retention_range: [number, number];
  max_rows_range: [number, number];
}

/** Tamanho do histórico de clientes guardado no banco local. */
export interface HistoryStats {
  rows: number;
  estimated_bytes: number;
  db_bytes: number;
  reclaimable_bytes: number;
  max_rows: number;
  connections: {
    connection_id: number;
    rows: number;
    estimated_bytes: number;
    oldest: string | null;
    newest: string | null;
  }[];
  /** Nome de cada conexão com histórico, por id (vazio se a conexão foi apagada). */
  names: Record<string, string>;
}

/** Um ponto da linha do tempo de um cliente (várias amostras juntas quando a janela é longa). */
export interface HistoryBucket {
  start: string;
  end: string;
  samples: number;
  sessions: number;
  active: number;
  idle: number;
  idle_in_transaction: number;
  other: number;
  /** Sessões desfazendo uma transação (rollback) no ponto. */
  rolling_back: number;
  /** Duração do maior rollback visto no ponto, medida pelas leituras (mínimo); null sem rollback. */
  rollback_seconds: number | null;
  /** O que a transação aberta mais mexeu no ponto e a sessão de onde vem; PostgreSQL só tem tabelas. */
  max_rows_modified: number | null;
  max_rows_locked: number | null;
  max_tables_locked: number | null;
  locked_pid: number | null;
  /** Pior estado visto no ponto. */
  state: ClientState;
  max_seconds: number | null;
  max_xact_seconds: number | null;
  query: string;
  pids: number[];
  /** Sessão (pid) de onde vêm o pior estado e a consulta mostrados no ponto. */
  worst_pid: number | null;
  query_pid: number | null;
  /** Estado da sessão da consulta; parada = a consulta já terminou. */
  query_state: string;
}

/** Uma leitura de uma sessão: a visão aberta (não agrupada) do histórico. */
export interface SessionSample {
  sampled_at: string;
  pid: number;
  state: string;
  seconds: number | null;
  xact_seconds: number | null;
  query: string;
  rows_modified: number | null;
  rows_locked: number | null;
  tables_locked: number | null;
}

export interface SessionHistory {
  connection_id: number;
  since: string;
  until: string;
  rows: SessionSample[];
  truncated: boolean;
}

export interface ClientHistory {
  connection_id: number;
  user: string;
  application: string;
  client_host: string;
  since: string;
  until: string;
  bucket_seconds: number;
  buckets: HistoryBucket[];
  truncated: boolean;
}

/** Por que os acessos não aparecem (accesslog.Reason). */
export type AccessLogReason =
  | "logging_off"
  | "no_log_file"
  | "unsupported_format"
  | "permission_denied"
  | "log_to_file"
  | "audit_plugin";

export interface AccessEntry {
  at: string;
  event: "connect" | "disconnect" | "auth_failed";
  user: string;
  client: string;
  database: string;
  application: string;
  pid: string;
}

export interface AccessLog {
  engine: Engine;
  enabled: boolean;
  readable: boolean;
  reason: AccessLogReason | null;
  settings: Record<string, string>;
  source: string | null;
  /** PostgreSQL: formato lido e destinos de `log_destination`; no MySQL, null e vazio. */
  format?: "stderr" | "csvlog" | "jsonlog" | null;
  destinations?: string[];
  entries: AccessEntry[];
  truncated: boolean;
}

export interface AccessLogResult {
  connection: ConnectionRecord;
  version: ServerVersion;
  rules: RulesSelection;
  language: string;
  read_at: string;
  access_log: AccessLog;
  findings: Finding[];
  errors: RuleError[];
  rules_run: number;
  duration_ms: number;
  cancelled: boolean;
}

/** Um limite do servidor antes e depois de uma intervenção. */
export interface SettingChange {
  name: string;
  unit: string;
  before: string | null;
  after: string | null;
  pending_restart: boolean;
  /** `user`: limite de um usuário; texto vazio = ele não tem o seu e segue o do servidor. */
  scope: "server" | "user";
}

/** Limites e conexões do servidor. */
export type ServerLimitGroup = "idle" | "execution" | "lock" | "network" | "connections";

export interface ServerLimit {
  name: string;
  group: ServerLimitGroup;
  unit: "ms" | "s" | "count";
  value: number | null;
  raw: string;
  unlimited: boolean;
  risk: "idle_unlimited" | "idle_in_transaction_unlimited" | "long_idle" | null;
  needs_restart: boolean;
  pending_restart: boolean;
  source: string;
  default: string;
  /** O valor lido é o da sessão do app, não o do servidor. */
  session_override: boolean;
  when: { pt: string; en: string };
}

export interface ConnectionUsage {
  max: number | null;
  current: number | null;
  percent: number | null;
  warn_percent: number;
  near_limit: boolean;
  reserved: number | null;
  per_user_max: number | null;
  peak: number | null;
  peak_at: string | null;
  peak_source: "server" | "history" | "none";
  peak_since: string | null;
  peak_note: string | null;
}

export interface ServerOverride {
  scope: "role" | "database" | "role_database" | "account";
  role: string;
  database: string;
  name: string;
  value: string;
}

export interface ServerInfo {
  engine: Engine;
  limits: ServerLimit[];
  connections: ConnectionUsage;
  overrides: ServerOverride[];
  overrides_readable: boolean;
  started_at: string | null;
}

export interface ServerResult {
  connection: ConnectionRecord;
  version: ServerVersion;
  rules: RulesSelection;
  language: string;
  read_at: string;
  server: ServerInfo;
  limits: Record<string, number>;
}

export type UserState = "active" | "idle" | "inactive" | "unknown";

export interface UserActivity {
  user: string;
  hosts: string[];
  account_hosts: string[];
  state: UserState;
  registered: boolean | null;
  connected_now: number;
  interactions: number | null;
  connections: number | null;
  last_active_at: string | null;
  last_active_source: "connected" | "snapshots" | "history" | "counters" | null;
  never_seen: boolean;
  databases: number | null;
}

export interface UsersInfo {
  engine: Engine;
  source: "performance_schema" | "pg_stat_statements" | "history";
  counted_since: string | null;
  limit_days: number;
  users: UserActivity[];
  warnings: string[];
  snapshots: number;
  observed_since: string | null;
  counts: Record<UserState, number>;
  howto: string | null;
}

export interface UsersResult {
  connection: ConnectionRecord;
  version: ServerVersion;
  rules: RulesSelection;
  language: string;
  read_at: string;
  users: UsersInfo;
  limits: Record<string, number>;
}

export interface ObjectUse {
  kind: "database" | "schema" | "table";
  schema: string;
  name: string;
  count: number;
  source: "exact" | "approximate";
  since: string | null;
  until: string | null;
}

export interface ObjectsResult {
  engine: Engine;
  available: boolean;
  reason: string | null;
  howto: string | null;
  sources: string[];
  users: { user: string; objects: ObjectUse[] }[];
  shared: ObjectUse[];
  sampled: boolean;
}

export type QuerySort = "total_time" | "mean_time" | "calls" | "rows_read";

export interface HeavyQuery {
  rank: number;
  key: string;
  schema: string;
  user: string | null;
  sql: string;
  sample_sql: string | null;
  calls: number;
  total_ms: number;
  mean_ms: number;
  max_ms: number;
  rows: number;
  rows_read: number;
  no_index_calls: number | null;
  tables: { schema: string; name: string }[];
  truncated: boolean;
  first_seen: string | null;
  last_seen: string | null;
}

export interface HeavyQueriesResult {
  engine: Engine;
  available: boolean;
  reason: string | null;
  howto: string | null;
  intervention: string | null;
  since: string | null;
  until: string;
  sort: QuerySort;
  limit: number;
  table: string | null;
  include_system: boolean;
  accumulated: boolean;
  rows_read_kind: "rows_examined" | "blocks";
  candidates: number;
  matched: number;
  hidden: number;
  queries: HeavyQuery[];
}

export interface SnapshotInfo {
  id: number;
  taken_at: string;
  stats_since: string | null;
  items: number;
}

export interface CompareResult {
  engine: Engine;
  available: boolean;
  reason: string | null;
  period_from: string;
  period_to: string;
  to_now: boolean;
  incomplete: boolean;
  sort: QuerySort;
  limit: number;
  table: string | null;
  matched: number;
  queries: HeavyQuery[];
}

export interface UserLimit {
  name: string;
  unit: string;
  user_value: string | null;
  server_value: string | null;
}

export interface UserLimitsInfo {
  engine: Engine;
  user: string;
  host: string;
  readable: boolean;
  found: boolean;
  limits: UserLimit[];
}

export type AbortReason = "net_write" | "net_read" | "read_timeout" | "idle_timeout" | "other" | "";

export interface ErrorLogEntry {
  at: string;
  thread_id: number | null;
  level: string;
  code: string;
  subsystem: string;
  message: string;
  kind: "aborted_connection" | "other" | "connect" | "disconnect" | "auth_failed";
  user: string;
  host: string;
  database: string;
  reason: AbortReason;
  reason_text: string;
}

export interface ErrorLogResult {
  engine: Engine;
  available: boolean;
  reason: string | null;
  source: string | null;
  entries: ErrorLogEntry[];
  aborted: number;
  by_user: { user: string; aborted: number; reasons: Record<string, number> }[];
  truncated: boolean;
}

export const HISTORY_HOURS = [1, 6, 24, 168] as const;
export type HistoryHours = (typeof HISTORY_HOURS)[number];

export interface VaultStatus {
  available: boolean;
  backend: string;
}

/** Códigos de erro ao conectar (dbaccess.ErrorKind) e do cadastro. */
export const ConnectionErrorCode = [
  "host_unreachable",
  "timeout",
  "auth_failed",
  "database_not_found",
  "connection_failed",
  "password_required",
  "invalid_connection",
  "duplicate_connection_name",
  "connection_not_found",
  "connection_lost",
  "not_connected",
] as const;

/** Intervenção declarada: textos em pt e en e o comando com marcadores. */
export interface InterventionInfo {
  id: string;
  engine: Engine;
  title: Record<"pt" | "en", string>;
  description: Record<"pt" | "en", string>;
  effect: Record<"pt" | "en", string>;
  sql_template: string;
  params: { name: string; kind: "int" | "ident" | "text"; minimum?: number; maximum?: number }[];
  docs: { url: string; title: string }[];
  /** Parâmetro com o id de uma sessão do servidor: o app recusa as próprias. */
  session_param: string | null;
  /** Quando a mudança passa a valer (reload, reinício, só até reiniciar…). */
  applies: Record<"pt" | "en", string> | null;
}

/** Resultado de um comando do editor SQL. */
export interface StatementResult {
  sql: string;
  /** Nomes como o banco devolveu (sem mudar maiúsculas). */
  columns: string[];
  rows: (string | number | boolean | null)[][];
  /** Linhas devolvidas (até o limite) ou afetadas. */
  row_count: number;
  truncated: boolean;
  duration_ms: number;
  error: { code: string; message: string; detail: string } | null;
}

export interface EditorSettings {
  max_rows: number;
  choices: number[];
}

/** Detalhes do erro `confirmation_required` do editor: os comandos que escrevem. */
export interface EditorConfirmation {
  statements: string[];
  indexes: number[];
}

export interface EditorRunResult {
  results: StatementResult[];
  duration_ms: number;
  /** Um erro parou antes do último comando. */
  stopped: boolean;
  read_only: boolean;
  max_rows: number;
}

export type InterventionParams = Record<string, string | number>;

export interface InterventionPreview {
  connection: ConnectionRecord;
  intervention: InterventionInfo;
  /** O comando exato que vai rodar. */
  sql: string;
  safe_mode: boolean;
  /** Com o modo seguro ligado a intervenção não roda (erro safe_mode_on). */
  blocked: boolean;
}

/** Uma intervenção executada, no registro local. */
export interface InterventionLogEntry {
  id: number;
  executed_at: string;
  connection_id: number | null;
  connection_name: string;
  intervention_id: string;
  /** Tipo da ação no histórico. */
  kind: ActionKind;
  sql: string;
  status: "ok" | "error";
  result: string;
  duration_ms: number | null;
}

export type ActionKind = "intervention" | "finding" | "grid_edit" | "editor_write" | "safe_mode" | "setting";

/** Histórico de ações: as últimas ações do usuário e as preferências dele. */
export interface ActionsList {
  entries: InterventionLogEntry[];
  limit: number;
  keep_days: number;
  limit_range: [number, number];
  keep_days_range: [number, number];
  kinds: ActionKind[];
  total: number;
}

export interface InterventionStep {
  sql: string;
  /** Resposta do banco ao comando (linhas devolvidas, ou "ok"). */
  result: string;
  duration_ms: number;
}

/** O que ANALYZE, VACUUM ou OPTIMIZE mudaram na tabela, antes e depois. */
export interface MaintenanceReport {
  kind: "analyze" | "vacuum" | "optimize";
  engine: string;
  schema: string;
  table: string;
  /** false quando o estado da tabela não pôde ser lido antes ou depois. */
  available: boolean;
  changes: { field: string; before: string | number | null; after: string | number | null; changed: boolean }[];
  /** Quantos campos mudaram; 0 = nada mudou de forma visível. */
  changed: number;
}

export interface InterventionRun {
  status: "ok";
  result: string;
  entry: InterventionLogEntry;
  steps: InterventionStep[];
  duration_ms: number;
  /** Só nas manutenções de tabela (ANALYZE, VACUUM, OPTIMIZE). */
  maintenance?: MaintenanceReport | null;
  /** O limite do servidor que a intervenção mudou, antes e depois. */
  change?: SettingChange | null;
}

/** Detalhes do erro de `interventions.run` quando o banco recusou um comando. */
export interface InterventionFailure {
  detail?: string;
  log_id?: number;
  steps?: InterventionStep[];
  failed_sql?: string;
}

/** Executar o comando sugerido de um achado. */
export interface FindingPreview {
  connection: ConnectionRecord;
  statements: string[];
  /** "read" só lê; "write" altera o banco. */
  kind: "read" | "write";
  safe_mode: boolean;
  /** Escrita com o modo seguro ligado. */
  blocked: boolean;
}

export interface FindingRun {
  kind: "read" | "write";
  results: StatementResult[];
  steps: InterventionStep[];
  duration_ms: number;
  max_rows: number;
  entry: InterventionLogEntry | null;
}

/** Edição rápida na grade do editor SQL. */
export type EditValue = string | number | boolean | null;

export interface EditColumn {
  name: string;
  type: string;
  /** Binário, array ou geometria: não dá para editar como texto. */
  readonly: boolean;
  nullable: boolean;
}

export interface EditInfo {
  editable: boolean;
  /** Quando não dá: safe_mode, no_single_table, no_key, key_not_in_result, columns_not_plain, table_not_found. */
  reason: string;
  schema: string;
  table: string;
  key: string[];
  columns: EditColumn[];
}

export interface EditRowChange {
  key?: Record<string, EditValue>;
  set?: Record<string, EditValue>;
  values?: Record<string, EditValue>;
}

export interface EditChanges {
  updates: EditRowChange[];
  inserts: EditRowChange[];
  deletes: EditRowChange[];
}

export interface EditPreview {
  statements: string[];
  schema: string;
  table: string;
}

export interface EditApplied {
  ok: boolean;
  statements: string[];
  results: StatementResult[];
  duration_ms: number;
  rolled_back: boolean;
  error: { code: string; message: string; detail: string; index: number } | null;
  entry: InterventionLogEntry | null;
}

export interface EditTarget {
  id: number;
  schema: string;
  table: string;
  key: string[];
  changes: EditChanges;
}

export interface Commands {
  "app.info": { params: Record<string, never>; result: AppInfo };
  "app.ping": { params: { message?: string }; result: { message: string } };
  "settings.get": { params: Record<string, never>; result: Settings };
  "settings.set_language": { params: { language: string }; result: Settings };
  "vault.status": { params: Record<string, never>; result: VaultStatus };
  "connections.list": { params: Record<string, never>; result: ConnectionRecord[] };
  "connections.get": { params: { id: number }; result: ConnectionRecord };
  "connections.create": {
    params: { connection: ConnectionForm; password?: string | null; save_password?: boolean };
    result: ConnectionRecord;
  };
  "connections.update": {
    params: { id: number; connection: ConnectionForm; password?: string | null; save_password?: boolean };
    result: ConnectionRecord;
  };
  "connections.delete": { params: { id: number }; result: null };
  /** Desligar exige confirmed=true (ADR-008). */
  "connections.set_safe_mode": {
    params: { id: number; enabled: boolean; confirmed?: boolean };
    result: ConnectionRecord;
  };
  "connections.test": {
    params: { connection: ConnectionForm; password?: string | null; id?: number | null };
    result: { version: ServerVersion; rules: RulesSelection };
  };
  "diagnostics.run": {
    params: { id: number; area?: DiagnosticArea | null; password?: string | null; run_id?: string };
    result: DiagnosticsResult;
  };
  "inventory.tables_indexes": {
    params: { id: number; password?: string | null; run_id?: string };
    result: TablesIndexesResult;
  };
  /** Estrutura do banco para o diagrama ER. */
  "schema.read": { params: { id: number; password?: string | null }; result: SchemaResult };
  /** Posições das tabelas no diagrama, por conexão. Chave: "schema.tabela". */
  "er.get_positions": { params: { id: number }; result: { id: number; positions: Record<string, [number, number]> } };
  "er.save_positions": {
    params: { id: number; positions: Record<string, [number, number]> };
    result: { id: number; positions: Record<string, [number, number]> };
  };
  /** Sessões conectadas agora e achados da área clients. */
  "clients.list": {
    params: { id: number; password?: string | null };
    result: ClientsResult;
  };
  /** Linha do tempo de um cliente (usuário + programa + origem) nas últimas horas. */
  "clients.history": {
    params: { id: number; user: string; application: string; client: string; hours?: HistoryHours };
    result: ClientHistory;
  };
  /** Uma linha por sessão e leitura de um cliente; `pid` filtra uma sessão e `start`/`end` um ponto. */
  "clients.history_sessions": {
    params: { id: number; user: string; application: string; client: string; hours?: HistoryHours; pid?: number; start?: string; end?: string };
    result: SessionHistory;
  };
  /** Log de acesso do servidor e achados da área logs. */
  "logs.access": { params: { id: number; password?: string | null }; result: AccessLogResult };
  /** Limites de tempo e de conexões do servidor, uso agora e pico. */
  "server.info": { params: { id: number; password?: string | null }; result: ServerResult };
  /** Contas com estado de atividade e interações. */
  "users.list": { params: { id: number; password?: string | null }; result: UsersResult };
  /** Conexões que o servidor derrubou, por usuário ou número da sessão. */
  "users.error_log": { params: { id: number; user?: string; thread_id?: number; password?: string | null }; result: ErrorLogResult };
  /** Limites próprios de um usuário (MySQL: da conta user@host) ao lado dos do servidor. */
  "users.limits": { params: { id: number; user: string; host?: string; password?: string | null }; result: UserLimitsInfo };
  /** Bancos, schemas e tabelas por usuário, com origem (exato ou aproximado) e período. */
  "users.objects": { params: { id: number; password?: string | null }; result: ObjectsResult };
  /** As top N consultas mais pesadas, gerais ou de uma tabela; acumulado desde o reset das estatísticas. */
  "queries.top": {
    params: { id: number; sort?: QuerySort; limit?: number; table?: string | null; include_system?: boolean; password?: string | null };
    result: HeavyQueriesResult;
  };
  /** Guarda no SQLite local uma leitura do ranking (só texto normalizado e contagens). */
  "queries.snapshot": { params: { id: number; password?: string | null }; result: SnapshotInfo };
  "queries.snapshots": { params: { id: number }; result: SnapshotInfo[] };
  "queries.snapshot_delete": { params: { id: number; snapshot_id: number }; result: boolean };
  /** O que mais pesou entre um snapshot e outro (ou agora, sem `to_id`). Erros: snapshot_not_found, queries_unavailable. */
  "queries.compare": {
    params: { id: number; from_id: number; to_id?: number | null; sort?: QuerySort; limit?: number; table?: string | null; password?: string | null };
    result: CompareResult;
  };
  "interventions.list": { params: { engine?: Engine }; result: InterventionInfo[] };
  /** Comando exato e se está bloqueada. Erros: intervention_not_found, invalid_params, intervention_wrong_engine. */
  "interventions.preview": {
    params: { id: number; intervention: string; params?: InterventionParams };
    result: InterventionPreview;
  };
  /** Erros: safe_mode_on, confirmation_required, password_required e os de conexão/consulta. */
  "interventions.run": {
    params: {
      id: number;
      intervention: string;
      params?: InterventionParams;
      confirmed: boolean;
      password?: string | null;
      run_id?: string;
    };
    result: InterventionRun;
  };
  /** Erros: invalid_params, sql_incomplete (trecho <...> por preencher). */
  "findings.preview": { params: { id: number; statements: string[] }; result: FindingPreview };
  /** Erros: safe_mode_on (só escrita), confirmation_required, password_required e os de conexão. */
  "findings.run": {
    params: {
      id: number;
      statements: string[];
      rule_id?: string;
      confirmed: boolean;
      password?: string | null;
      run_id?: string;
    };
    result: FindingRun;
  };
  "actions.list": { params: { connection_id?: number | null; kind?: ActionKind | null }; result: ActionsList };
  "actions.set_settings": { params: { limit?: number; keep_days?: number }; result: ActionsList };
  "actions.export": {
    params: { connection_id?: number | null; kind?: ActionKind | null };
    result: { filename: string; markdown: string };
  };
  "interventions.log": { params: { id?: number; limit?: number }; result: InterventionLogEntry[] };
  "connections.close": {
    params: { id: number };
    result: { id: number; sampling_stopped: boolean; was_live: boolean };
  };
  "connections.live": { params: Record<string, never>; result: { live: number[] } };
  /** Erros: not_connected (conecte antes), connection_lost e os de conexão. */
  "editor.run": { params: { id: number; statements: string[]; max_rows?: number; confirmed?: boolean }; result: EditorRunResult };
  /** Esta grade dá para editar? Erros: not_connected, connection_lost. */
  "editor.edit_info": { params: { id: number; sql: string; columns: string[] }; result: EditInfo };
  /** Os UPDATE/INSERT/DELETE exatos. Erros: safe_mode_on, invalid_key, invalid_column, readonly_column, no_changes… */
  "editor.edit_preview": { params: EditTarget; result: EditPreview };
  /** Roda tudo numa transação. Erros: safe_mode_on, confirmation_required; falha do banco vem em `error`. */
  "editor.edit_apply": { params: EditTarget & { confirmed: boolean; password?: string | null }; result: EditApplied };
  "editor.settings": { params: Record<string, never>; result: EditorSettings };
  "editor.set_settings": { params: { max_rows: number }; result: EditorSettings };
  "editor.get_text": { params: { id: number }; result: { id: number; text: string } };
  "editor.save_text": { params: { id: number; text: string }; result: { id: number; text: string } };
  "sampling.status": { params: { id: number }; result: SamplerStatus };
  /** Andamento de um diagnóstico iniciado com `run_id`; null se a execução já foi esquecida. */
  "progress.get": { params: { run_id: string }; result: ProgressInfo | null };
  /** Pede para parar antes da próxima regra; false se já terminou. */
  "progress.cancel": { params: { run_id: string }; result: boolean };
  /** Limites ajustáveis com o valor efetivo (global ou da conexão). Erro: connection_not_found. */
  "limits.list": { params: { connection_id?: number | null }; result: LimitsResult };
  /** `value: null` volta ao padrão (ou ao valor global, se for de uma conexão). Erro: invalid_params. */
  "limits.set": {
    params: { id: string; value: number | null; connection_id?: number | null };
    result: LimitsResult;
  };
  "sampling.settings": { params: Record<string, never>; result: SamplingSettings };
  "sampling.set_settings": {
    params: { interval_seconds?: number; retention_days?: number; max_rows?: number };
    result: SamplingSettings;
  };
  "history.stats": { params: Record<string, never>; result: HistoryStats };
  "history.clear": {
    params: { connection_id?: number | null };
    result: { deleted: number; stats: HistoryStats };
  };
  "history.compact": {
    params: Record<string, never>;
    result: { expired: number; compacted: number; trimmed: number; vacuumed: boolean; stats: HistoryStats };
  };
  "rules.compare": { params: Record<string, never>; result: RulesCompare };
  /** Relatório da aba do Diagnóstico. Erros: password_required, connection_lost. */
  "report.build": {
    params: { id: number; tab: string; password?: string | null; run_id?: string };
    result: ReportResult;
  };
  /** Abre o "Salvar como" do sistema e grava. `cancelled` se o usuário desistiu. */
  "report.save": {
    params: { filename: string; content: string };
    result: { path: string | null; cancelled: boolean };
  };
  "rules.status": { params: Record<string, never>; result: RulesStatus };
  /** Bytes do arquivo baixado em base64. Erros: invalid_rules_package, rules_package_not_newer. */
  "rules.import": { params: { content_base64: string }; result: RulesStatus };
  "connections.open": {
    params: { id: number; password?: string | null };
    result: { connection: ConnectionRecord; version: ServerVersion; rules: RulesSelection };
  };
}

export type CommandName = keyof Commands;
export type ParamsOf<K extends CommandName> = Commands[K]["params"];
export type ResultOf<K extends CommandName> = Commands[K]["result"];
