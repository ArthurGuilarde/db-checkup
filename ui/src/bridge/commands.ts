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
  | "disk"
  | "audit";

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

export type AuditQuestion = "who" | "when" | "where" | "what" | "result";
export type AuditStatus = "meets" | "partial" | "fails";

/** O que falta numa pergunta de auditoria: achado da regra, regra que não leu, ou pedido de marcar tabelas. */
export interface AuditMissing {
  rule_id: string;
  kind: "finding" | "error" | "mark_tables";
  object: string;
  title: string;
  suggestion: string;
  severity: Severity;
}

export interface AuditQuestionState {
  question: AuditQuestion;
  status: AuditStatus;
  rules_total: number;
  rules_ok: number;
  missing: AuditMissing[];
}

/** Item do plano de implantação da auditoria: aplicável (comandos) ou passo a passo. */
export interface AuditRolloutItem {
  id: string;
  kind: "apply" | "manual";
  title: string;
  description: string;
  statements: string[];
  steps: string[];
  rule_ids: string[];
  object: string;
}

export interface AuditRolloutResult {
  connection: ConnectionRecord;
  engine: string;
  items: AuditRolloutItem[];
  tables: string[];
  /** O modo seguro barra os itens aplicáveis até ser desligado (ADR-008). */
  safe_mode: boolean;
}

/** Filtros da consulta do rastro. Horários em America/Sao_Paulo, com milissegundos. */
export interface AuditTrailQuery {
  user?: string;
  start?: string;
  end?: string;
  object?: string;
  action?: string;
  result?: string;
  source?: "all" | "trail" | "log";
  limit?: number;
}

export interface AuditTrailEvent {
  key: string;
  source: "trail" | "log";
  at: string;
  at_local: string;
  user: string;
  host: string;
  application: string;
  schema: string;
  table: string;
  object: string;
  action: string;
  result: string;
  rows: number | null;
  before: Record<string, unknown> | null;
  after: Record<string, unknown> | null;
  changed: string[];
}

export interface AuditTrailResult {
  connection: ConnectionRecord;
  read_at: string;
  trail_exists: boolean;
  trail_error: string | null;
  events: AuditTrailEvent[];
  truncated: boolean;
  limit: number;
  log: { enabled: boolean; readable: boolean; reason: string | null } | null;
  zone: string;
}

export interface AuditReadinessResult {
  connection: ConnectionRecord;
  version: ServerVersion;
  rules: RulesSelection;
  language: string;
  read_at: string;
  questions: AuditQuestionState[];
  /** Tabelas críticas da conexão ("schema.tabela"), lembradas no SQLite local. */
  critical_tables: string[];
  rules_run: number;
  errors: RuleError[];
  duration_ms: number;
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
  /** Uptime, idade dos contadores e recursos ligados; null se não deu para ler. */
  context?: CounterContext | null;
}

/** Contexto dos contadores no topo do diagnóstico. */
export interface CounterContext {
  engine: "postgresql" | "mysql";
  started_at: string | null;
  uptime_seconds: number | null;
  counters_since: string | null;
  counters_age_seconds: number | null;
  /** `stats_reset` (PostgreSQL), `server_start` ou `unknown`. */
  counters_source: "stats_reset" | "server_start" | "unknown";
  /** Limite (dias): contadores mais novos que isso avisam. */
  min_age_days: number;
  young: boolean;
  features: {
    id: "pg_stat_statements" | "performance_schema" | "sys_schema";
    state: "on" | "off" | "unknown";
    reason: string;
  }[];
  /** Regras cujos achados dependem dos contadores. */
  counter_rules: string[];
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
  /** Tabelas do banco dentro do filtro pedido. */
  total_tables: number;
  /** Quantas passaram do limite de leitura e ficaram de fora. */
  omitted: number;
}

/** Escuta de tabelas. */
export interface ListenSet {
  id: number;
  connection_id: number;
  name: string;
  /** "schema.tabela" */
  tables: string[];
  created_at: string;
}
export interface ListenerStatus {
  set_id: number;
  running: boolean;
  started_at: string | null;
  last_read_at: string | null;
  reads: number;
  events: number;
  io_rows: number;
  /** Avisos do que o servidor não deixa ver: query_hidden, locks_unavailable, io_unavailable. */
  notes: string[];
  last_error: string | null;
}
export interface ListenSetsResult {
  sets: ListenSet[];
  statuses: ListenerStatus[];
  interval_seconds: number;
  retention_days: number;
}
export type ListenEventKind = "access" | "lock" | "wait" | "mdl" | "mdl_wait";
export interface ListenEventRow {
  sampled_at: string;
  kind: ListenEventKind;
  table: string;
  pid: number;
  user: string;
  host: string;
  application: string;
  state: string;
  detail: string;
  sql: string;
}
export interface ListenEventsResult {
  set: ListenSet;
  since: string;
  until: string;
  events: ListenEventRow[];
  truncated: boolean;
}
/** Soma do I/O de uma tabela no período, como diferença entre leituras. */
export interface ListenIoTotal {
  table: string;
  reads: number;
  writes: number;
  disk_reads: number;
}
export interface ListenIoRow extends ListenIoTotal {
  sampled_at: string;
}
export interface ListenIoResult {
  set: ListenSet;
  since: string;
  until: string;
  totals: ListenIoTotal[];
  rows: ListenIoRow[];
}
/** Linha do tempo do período: janelas com acessos, locks, esperas, leituras e escritas. */
export interface ListenCounts {
  access: number;
  locks: number;
  waits: number;
  reads: number;
  writes: number;
}
export interface ListenTimelinePoint {
  start: string;
  end: string;
  total: ListenCounts;
  tables: Record<string, ListenCounts>;
}
export interface ListenTimelineResult {
  since: string;
  until: string;
  bucket_seconds: number;
  tables: string[];
  points: ListenTimelinePoint[];
  totals: Record<string, ListenCounts>;
}
/** O que o servidor deixa ler para a escuta. */
export interface ListenSources {
  locks: boolean;
  statements: boolean;
  io: boolean;
}

/** Uma chave estrangeira declarada, só com as pontas: um salto da linhagem. */
export interface SchemaEdge {
  name: string;
  child_schema: string;
  child_table: string;
  parent_schema: string;
  parent_table: string;
}

export interface SchemaNeighborsResult {
  connection: ConnectionRecord;
  read_at: string;
  edges: SchemaEdge[];
}

export interface SchemaNamesResult {
  connection: ConnectionRecord;
  read_at: string;
  names: {
    engine: Engine;
    database: string;
    schemas: { name: string; tables: string[] }[];
    truncated: boolean;
  };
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
  /** a consulta veio cortada pelo servidor (só o começo fica guardado) ou pelo app; null = inteira. */
  query_cut?: "server" | "app" | null;
}

/** parâmetro do servidor que limita o texto guardado da consulta de cada sessão. */
export interface QueryTextLimit {
  name: string;
  bytes: number;
}

export interface Clients {
  engine: Engine;
  sessions: ClientSession[];
  truncated: boolean;
  /** o parâmetro que corta o texto das consultas no servidor; null quando não se sabe. */
  query_limit?: QueryTextLimit | null;
}

/** Parâmetro do servidor que limita sessões num estado; `seconds` null = sem limite. */
export interface SessionLimit {
  name: string;
  seconds: number | null;
  /** sem limite no servidor, o limite do app que vale de referência (nome de Configurações). */
  app_reference?: { param: string; label: string; seconds: number } | null;
}

export interface SessionLimits {
  active: SessionLimit | null;
  idle: SessionLimit | null;
  idle_in_transaction: SessionLimit | null;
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
  /** Limite de tempo do servidor por estado, referência do filtro de Duração; null se não leu. */
  session_limits?: SessionLimits | null;
  /** Margem em % para mais e para menos em torno do limite (Configurações). */
  duration_margin_pct?: number;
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
  /** Origens (IP ou nome, sem porta) das sessões do ponto e a da sessão do pior estado. */
  hosts: string[];
  worst_host: string | null;
}

/** Uma leitura de uma sessão: a visão aberta (não agrupada) do histórico. */
export interface SessionSample {
  sampled_at: string;
  pid: number;
  /** Programa e origem (sem porta) da sessão: o histórico do usuário inteiro mistura vários. */
  application: string;
  client_host: string;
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
  /** null: todos os programas do usuário. */
  application: string | null;
  /** null: todas as origens do usuário. */
  client_host: string | null;
  since: string;
  until: string;
  bucket_seconds: number;
  buckets: HistoryBucket[];
  truncated: boolean;
}

/** Um cliente (usuário + programa + origem) gravado no histórico. */
export interface SeenClient {
  user: string;
  application: string;
  client_host: string;
  first_seen: string;
  last_seen: string;
  samples: number;
}

export interface HistoryClients {
  connection_id: number;
  clients: SeenClient[];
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
  /** `grants`: permissões diretas do alvo, separadas por vírgula; `name` é o nível. */
  /**
   * `user` com `name` `account_login` / `account_password_expiry`: estado da conta,
   * `active`/`inactive` ou a validade (ISO) / `no_expiry`.
   */
  /** `user`: limite de um usuário; texto vazio = ele não tem o seu e segue o do servidor. */
  scope: "server" | "user" | "grants";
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

/** Permissões por recurso. `requires` e `partial_without`: grupos E de alternativas OU de ids de verificação. */
export type PrivilegeCategoryId = "leitura" | "monitoramento" | "operacao" | "administracao";
export type PrivilegeGroups = string[][];

export interface PrivilegeText {
  pt: string;
  en: string;
}

export interface PrivilegeCategory {
  id: PrivilegeCategoryId;
  name: PrivilegeText;
  description: PrivilegeText;
  privileges: PrivilegeText[];
  grant_script: PrivilegeText;
  checks: PrivilegeGroups;
}

export interface PrivilegeFeature {
  id: string;
  kind: "screen" | "tab" | "action";
  name: PrivilegeText;
  category: PrivilegeCategoryId;
  requires: PrivilegeGroups;
  partial_without: PrivilegeGroups;
  partial_note: PrivilegeText | null;
}

export interface PrivilegeCatalog {
  engine: Engine;
  /** Rótulo legível de cada id de verificação (os ids de `missing`). */
  check_labels: Record<string, PrivilegeText>;
  /** Id da intervenção do motor -> grupo de ações (`sessions.kill`, `maintenance`...). */
  intervention_groups: Record<string, string>;
  /** Segmento do id de uma regra (`<motor>.<segmento>.…`) -> grupo de ações; vale para achados. */
  segment_groups: Record<string, string>;
  categories: PrivilegeCategory[];
  features: PrivilegeFeature[];
}

export interface PrivilegeFeatureStatus {
  status: "ok" | "partial" | "blocked";
  /** Um item por grupo que falta; alternativas ("A ou B") vêm unidas por "|". */
  missing: string[];
  /** Grupos que não deu para verificar: não bloqueiam. */
  unknown: string[];
}

export interface PrivilegeReport {
  engine: Engine;
  /** true/false; null = não deu para verificar. */
  checks: Record<string, boolean | null>;
  features: Record<string, PrivilegeFeatureStatus>;
  /** Maior categoria atendida em sequência; null se nada foi lido. */
  level: PrivilegeCategoryId | null;
  categories: Record<string, { met: boolean | null; missing: string[] }>;
  notes: string[];
}

export interface PrivilegesResult {
  connection: ConnectionRecord;
  version: ServerVersion;
  report: PrivilegeReport;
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

export type GrantOrigin = "direct" | "inherited" | "public" | "other" | "superuser";

export interface GrantSource {
  origin: GrantOrigin;
  /** Grupos da cadeia, do mais próximo do papel até o que guarda a permissão (vazio se direta). */
  via: string[];
  grantable: boolean;
  grantor: string;
  /** A herança está valendo (PostgreSQL: INHERIT na cadeia; MySQL: role ativa). */
  active: boolean;
  /** Nível em que a permissão está guardada (MySQL: global, database, table). */
  level: string;
}

export interface GrantPrivilege {
  privilege: string;
  effective: boolean;
  sources: GrantSource[];
}

export interface GrantObject {
  /** PostgreSQL: database, schema, table, sequence; MySQL: global, database, table. */
  kind: string;
  database: string;
  schema: string;
  name: string;
  owner: string;
  relkind: string;
  privileges: GrantPrivilege[];
  columns: { column: string; privilege: string; origin: GrantOrigin; via: string[]; active: boolean }[];
}

export interface GrantMembership {
  group: string;
  path: string[];
  inherits: boolean;
  default_role: boolean;
}

export interface GrantDefaultPrivileges {
  owner: string;
  owner_origin: GrantOrigin;
  /** null = todos os schemas. */
  schema: string | null;
  object_type: string;
  grants: { grantee: string; privilege: string; grantable: boolean; origin: GrantOrigin; via: string[] }[];
}

export interface GrantsResult {
  engine: Engine;
  subject: {
    name: string;
    host: string;
    kind: "user" | "group";
    inherit: boolean;
    superuser: boolean;
    login: boolean | null;
    locked: boolean | null;
  };
  memberships: GrantMembership[];
  objects: GrantObject[];
  default_privileges: GrantDefaultPrivileges[];
  total_objects: number;
  returned: number;
  /** Quantos objetos ficaram de fora (limite e deslocamento). */
  omitted: number;
  limit: number;
  offset: number;
  filters: { database: string | null; schema: string | null; table: string | null };
  warnings: string[];
  /** MySQL: SHOW GRANTS ... USING. */
  grants_sql: string[];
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
  /** O que quer dizer um tipo conhecido de consulta (COMMIT, SET...), do pacote de regras. */
  hint: { id: string; title: { pt: string; en: string }; meaning: { pt: string; en: string } } | null;
  /** Identificador no servidor (MySQL DIGEST, PostgreSQL queryid); null quando o servidor não diz. */
  digest?: string | null;
  /** MySQL: o exemplo com valores também veio cortado (performance_schema_max_sql_text_length). */
  sample_truncated?: boolean;
  /** MySQL: o texto inteiro, com valores reais, quando o normalizado veio cortado. */
  full_sql?: string | null;
  /** De onde veio o texto inteiro: uma sessão que executa a consulta agora, o exemplo inteiro ou o
   * texto guardado no arquivo local numa leitura anterior. */
  full_sql_source?: "running" | "sample" | "saved" | null;
  /** "saved": quando o app pegou o texto (ISO 8601 UTC). */
  full_sql_seen_at?: string | null;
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
  /** Filtro de banco/schema inteiro. */
  schema: string | null;
  /** Bancos/schemas das consultas lidas, para o seletor. */
  schemas: string[];
  include_system: boolean;
  accumulated: boolean;
  rows_read_kind: "rows_examined" | "blocks";
  candidates: number;
  matched: number;
  hidden: number;
  queries: HeavyQuery[];
  /** MySQL: os limites do servidor que cortam o texto, em bytes. */
  text_limits?: { digest: number; sql_text: number } | null;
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
  schema: string | null;
  schemas: string[];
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

export type AccessKind = "user" | "group";

export interface AccessPassword {
  /** Sem validade, com data que ainda não chegou ou expirada. */
  state: "no_expiry" | "valid" | "expired";
  /** Data de expiração (ISO 8601 UTC); null sem validade. */
  expires_at: string | null;
}

export interface AccessRole {
  name: string;
  /** MySQL: host da conta; PostgreSQL: vazio. */
  host: string;
  kind: AccessKind;
  can_login: boolean;
  inactive: boolean;
  superuser: boolean;
  /** Papel de sistema do PostgreSQL (pg_*). */
  system: boolean;
  /** A conta desta conexão: não pode ser removida nem marcada para ações em lote. */
  own?: boolean;
  password: AccessPassword;
  /** Grupos de que participa. */
  groups: string[];
  /** Para um grupo, os membros. */
  members: string[];
}

export interface AccessNotice {
  code: "permission_denied" | "groups_unavailable" | "groups_unreadable";
  message: string;
}

export interface AccessRolesResult {
  engine: Engine;
  readable: boolean;
  groups_available: boolean;
  users: AccessRole[];
  groups: AccessRole[];
  warnings: AccessNotice[];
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

export type ReconcileModel = "read" | "read_write" | "all";

/** Um objeto sem a permissão esperada, ou um schema sem permissão padrão para um dono. */
export interface ReconcileItem {
  kind: "missing_grant" | "missing_default";
  /** `schema` ou `schema.objeto`. */
  object: string;
  type: "schema" | "table" | "view" | "sequence";
  owner: string;
  missing: string[];
}

/** Uma execução de intervenção de permissão, na ordem em que deve rodar (pelo `interventions.run`). */
export interface ReconcileAction {
  intervention: string;
  params: Record<string, unknown>;
  summary: string;
}

export interface ReconcilePlan {
  engine: string;
  applicable: boolean;
  group: string;
  schema: string | null;
  model: ReconcileModel;
  items: ReconcileItem[];
  actions: ReconcileAction[];
  /** "mysql_not_applicable" | "superuser_owner". */
  warnings: string[];
  explanation: { pt?: string; en?: string };
}

/** Aviso do plano de clone: o que não é clonado, com a contagem e os números de apoio. */
export interface CloneWarning {
  /**
   * attributes_not_cloned | owned_objects | grant_option | column_privileges | routine_privileges |
   * other_database | superuser | global_defaults | unknown_privilege | self_membership |
   * role_host | no_roles.
   */
  code: string;
  count: number;
  /** `source`/`target` (contagens de cada lado), `privileges` (unknown_privilege)... */
  details: Record<string, unknown>;
}

/** Uma mudança do plano de clone, por objeto. */
export interface CloneItem {
  kind: "grant" | "revoke" | "join" | "leave";
  /** database | schema | table | sequence | default_tables | default_sequences | group | global. */
  type: string;
  object: string;
  /** PostgreSQL: dono das permissões padrão. */
  owner: string;
  privileges: string[];
  /** o item mexe só no direito de repassar (GRANT OPTION). */
  option?: boolean;
  /** Posição da ação que executa o item em `actions`. */
  action: number;
}

/** Uma intervenção do catálogo com os parâmetros prontos; `summary` é o comando exato. */
export interface CloneAction {
  intervention: string;
  params: Record<string, unknown>;
  summary: string;
}

export interface ClonePlan {
  engine: string;
  source: string;
  target: string;
  items: CloneItem[];
  /** Na ordem de execução: entrar nos grupos, conceder, revogar, sair dos grupos. */
  actions: CloneAction[];
  warnings: CloneWarning[];
  counts: { grant: number; revoke: number; join: number; leave: number };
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
  "reconnected",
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
  params: { name: string; kind: "int" | "ident" | "text" | "secret" | "privs" | "ints" | "flag" | "tables" | "switch" | "accounts"; minimum?: number; maximum?: number }[];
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
  /** O usuário apertou Parar. */
  cancelled: boolean;
  read_only: boolean;
  max_rows: number;
  /** comando de escrita do MySQL que passou do limite e segue no servidor. */
  background?: BackgroundNotice | null;
}

export interface BackgroundNotice {
  job_id: string;
  sql: string;
  /** Posição do comando no lote (a partir de 0). */
  index: number;
  started_at: string;
  /** Quantos comandos seguintes não vão rodar. */
  skipped: number;
  limit_s: number;
}

export interface BackgroundJob extends BackgroundNotice {
  connection_id: number;
  connection_name: string;
  state: "running" | "done" | "failed" | "stopped";
  elapsed_ms: number;
  duration_ms: number | null;
  result: StatementResult | null;
  stop_requested: boolean;
}

/** Valores dos parâmetros; lista de inteiros só nas intervenções em lote. */
export type InterventionParams = Record<string, string | number | number[] | [string, string][] | boolean>;

export interface InterventionPreview {
  connection: ConnectionRecord;
  intervention: InterventionInfo;
  /** O comando exato que vai rodar. */
  sql: string;
  safe_mode: boolean;
  /** Com o modo seguro ligado a intervenção não roda (erro safe_mode_on). */
  blocked: boolean;
  /** Intervenções de grupo: membros, dependentes e o motivo de não poder rodar. */
  group_check?: GroupCheck | null;
  /**
   * Inativar usuário: sessões abertas da conta, que a inativação não derruba; a tela
   * oferece encerrá-las com as intervenções de sessão (`pid`). null se não deu para ler.
   */
  open_sessions?: { pid: number; detail: string }[] | null;
  /** Remover ou inativar contas em lote: o que existe em volta de cada uma. */
  account_impact?: AccountImpact[] | null;
}

export interface AccountImpact {
  name: string;
  host: string;
  /** null = não deu para ler. */
  sessions: number | null;
  /** PostgreSQL: objetos do papel e permissões que ele tem. */
  owned_objects: number | null;
  privileges: number | null;
  /** MySQL: views, rotinas, triggers e eventos com a conta como DEFINER. */
  definers: number | null;
}

/** O que existe em volta de um grupo e se o servidor tem grupos. */
export interface GroupCheck {
  engine: string;
  supported: boolean;
  server: string;
  group: string | null;
  exists: boolean | null;
  members: number | null;
  owned_objects: number | null;
  privileges: number | null;
  blocked: boolean;
  reason: "unsupported_version" | "has_objects" | null;
  message: { pt: string; en: string } | null;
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
  /** Num lote, a mensagem do banco quando este comando falhou e os outros seguiram. */
  error?: string | null;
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

// --- Acompanhar consulta ---

export type TrackingMode = "digest" | "text";
export type TrackingRole = "previous" | "current" | "older";
export type TrackingOrigin = "execution" | "batch" | "history";
export type TrackingHours = 24 | 168 | 720;

/** O que se sabe de uma consulta ao virar versão: vem da aba Consultas (HeavyQuery) ou de um snapshot. */
export type TrackingVersionInput = Pick<HeavyQuery, "sql"> &
  Partial<Pick<HeavyQuery, "key" | "digest" | "schema" | "sample_sql" | "tables" | "calls" | "mean_ms" | "max_ms" | "rows_read" | "first_seen" | "last_seen">>;

export interface TrackingSummary {
  id: number;
  name: string;
  mode: TrackingMode;
  snippet: string;
  active: boolean;
  created_at: string;
  versions: number;
  executions: number;
  pending_suggestions: number;
  last_execution_at: string | null;
  current_sql: string;
}

export interface TrackingCollectorStatus {
  last_round_at: string | null;
  rounds: number;
  notes: string[];
  last_error: string | null;
}

export interface TrackingListResult {
  trackings: TrackingSummary[];
  /** A amostragem da conexão está rodando: a coleta pega carona nela. */
  collecting: boolean;
  interval_seconds: number;
  collector: TrackingCollectorStatus | null;
}

export interface TrackingVersionStats {
  executions: number;
  /** recorded = coletadas pelo app; imported = resumo da aba Consultas. */
  source: "recorded" | "imported" | "none";
  mean_ms: number | null;
  max_ms: number | null;
  rows_read_avg: number | null;
  rows_locked_max: number | null;
  tables_locked_max: number | null;
  batched: number;
}

export interface TrackingVersion {
  id: number;
  tracking_id: number;
  number: number;
  key: string;
  digest: string | null;
  schema: string;
  sql: string;
  example: string | null;
  tables: { schema: string; name: string }[];
  role: TrackingRole;
  first_seen: string | null;
  last_seen: string | null;
  base_executions: number;
  base_mean_ms: number;
  base_max_ms: number;
  base_rows_read: number;
  stats: TrackingVersionStats;
}

export interface TrackingComparison {
  available: boolean;
  previous_number: number | null;
  current_number: number | null;
  /** Quantas vezes a atual é mais rápida (>1) ou mais lenta (<1). */
  ratio: number | null;
  direction: "faster" | "slower" | "same" | null;
  duration_pct: number | null;
  rows_read_pct: number | null;
  rows_locked_pct: number | null;
  tables_locked_pct: number | null;
  low_sample: boolean;
}

export interface TrackingExecution {
  id: number;
  version_id: number;
  version_number: number;
  started_at: string;
  ended_at: string;
  duration_ms: number;
  rows_read: number | null;
  rows_sent: number | null;
  rows_affected: number | null;
  rows_locked: number | null;
  tables_locked: number | null;
  session_pid: number | null;
  origin: TrackingOrigin;
  batch_count: number;
}

export interface TrackingSuggestion {
  id: number;
  tracking_id: number;
  digest: string;
  key: string;
  schema: string;
  sql: string;
  tables: { schema: string; name: string }[];
  calls: number;
  mean_ms: number;
  max_ms: number;
  rows_read: number;
  status: string;
  seen_at: string;
}

export interface TrackingDetail {
  tracking: { id: number; connection_id: number; name: string; mode: TrackingMode; snippet: string; active: boolean; created_at: string };
  versions: TrackingVersion[];
  comparison: TrackingComparison;
  suggestions: TrackingSuggestion[];
  hours: number;
  since: string;
  until: string;
  executions: TrackingExecution[];
  truncated: boolean;
  rows_read_kind: "rows_examined" | "blocks";
}

export interface TrackingSourceStatus {
  engine: Engine;
  available: boolean;
  /** digest_off | history_off | permission_denied | not_available | pgss_missing | pgss_needs_restart */
  missing: string[];
  notes: string[];
  howto: string | null;
  intervention: string | null;
  history: boolean;
  session_digest: boolean;
}

export interface TrackingPreviousCandidate {
  source: "current" | "snapshot";
  snapshot_id: number | null;
  taken_at: string | null;
  writes_target: boolean;
  query: HeavyQuery;
}

export interface TrackingJoinSuggestion {
  tracking_id: number;
  name: string;
  already_version: boolean;
  reason: string;
}

export interface TrackingSessionInfo {
  digest: string | null;
  digest_source: "statement_digest" | "query_id" | "text" | null;
  sql: string;
  tables: { schema: string; name: string }[];
  query: HeavyQuery | null;
  join: TrackingJoinSuggestion | null;
  candidates: TrackingPreviousCandidate[];
  source: TrackingSourceStatus;
}

export interface TrackingExported {
  path: string | null;
  cancelled: boolean;
  rows: number;
}

/**
 * Alterar tabela pelo Diagrama ER: contrato fixo com o Python.
 * Mensagens chegam como código + parâmetros; a tela traduz em `erTable.msg.<code>`.
 */
export interface DesignMsg {
  code: string;
  params: Record<string, string | number>;
}

export interface DesignColumn {
  name: string;
  type: string;
  nullable: boolean;
  /** Expressão SQL pronta ('new', 0, now()); null = sem padrão. */
  default: string | null;
  comment: string | null;
  is_primary: boolean;
  is_foreign: boolean;
  referenced: boolean;
  generated: boolean;
  auto_increment: boolean;
  /** Motivo de não poder mudar o tipo. */
  type_locked: DesignMsg | null;
  /** Motivo de não poder mudar nada. */
  locked: DesignMsg | null;
}

export interface TableDesign {
  engine: Engine;
  version: string;
  schema: string;
  table: string;
  rows_estimate: number | null;
  bytes: number | null;
  safe_mode: boolean;
  columns: DesignColumn[];
  indexes: { name: string; columns: string[]; is_unique: boolean; is_primary: boolean }[];
  type_suggestions: string[];
  blocked: DesignMsg | null;
}

export interface DesignChanges {
  columns: { name: string; type?: string; nullable?: boolean; default?: string | null }[];
  indexes: { name: string; columns: { name: string; desc: boolean }[]; unique: boolean; concurrently: boolean }[];
  lock_wait_s: number;
}

export interface DesignStatement {
  sql: string;
  kind: "session" | "alter" | "index";
  lock: "none" | "writes" | "all";
  rewrite: "none" | "copy" | "rebuild" | "scan";
  subject: string;
  notes: DesignMsg[];
}

export interface DesignPlan {
  statements: DesignStatement[];
  problems: DesignMsg[];
  warnings: DesignMsg[];
  lossy: boolean;
  needs_name: boolean;
}

export interface DesignCheck {
  items: { level: "ok" | "warn" | "error"; msg: DesignMsg }[];
  sessions: { pid: number; user: string; seconds: number }[];
}

export interface DesignRun {
  status: "ok" | "error" | "cancelled";
  steps: { sql: string; result: string; duration_ms: number; error: string | null }[];
  failed_index: number | null;
  leftover_index: { name: string; drop_sql: string } | null;
  msg: DesignMsg | null;
  duration_ms: number;
  entry: unknown;
}

/** Amostra de linhas. Em binário, `text` é o tamanho em bytes. */
export type SampleCell = null | { text: string; cut: boolean; binary: boolean };

export interface TableSample {
  columns: { name: string; type: string }[];
  rows: SampleCell[][];
  limit: number;
  read_at: string;
}

export interface Commands {
  "table.design_read": { params: { id: number; schema: string; table: string }; result: TableDesign };
  "table.design_plan": { params: { id: number; schema: string; table: string; changes: DesignChanges }; result: DesignPlan };
  "table.design_check": { params: { id: number; schema: string; table: string; changes: DesignChanges }; result: DesignCheck };
  /** Erros: safe_mode_on, confirmation_required, name_mismatch, plan_changed, plan_blocked, not_connected. */
  "table.design_run": {
    params: {
      id: number;
      schema: string;
      table: string;
      changes: DesignChanges;
      statements: string[];
      confirmed: true;
      typed_name: string | null;
      run_id: string;
    };
    result: DesignRun;
  };
  "schema.sample": { params: { id: number; schema: string; table: string }; result: TableSample };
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
    /** `privileges`: o que o usuário testado pode fazer; null se a verificação falhou. */
    result: { version: ServerVersion; rules: RulesSelection; privileges?: PrivilegeReport | null };
  };
  /** Categorias de permissão e recursos do motor, sem conexão. */
  "privileges.catalog": { params: { engine: Engine | "mariadb" }; result: PrivilegeCatalog };
  /** O que o usuário da conexão pode fazer: verificações, recursos e nível. */
  "privileges.check": { params: { id: number; password?: string | null }; result: PrivilegesResult };
  "diagnostics.run": {
    params: { id: number; area?: DiagnosticArea | null; password?: string | null; run_id?: string };
    result: DiagnosticsResult;
  };
  /** Prontidão da auditoria: situação das cinco perguntas e o que falta. */
  "audit.readiness": { params: { id: number; password?: string | null }; result: AuditReadinessResult };
  "audit.set_critical": { params: { id: number; tables: string[] }; result: { id: number; tables: string[] } };
  /** Plano de implantação a partir da prontidão lida. Aplicar = findings.run. */
  "audit.rollout_plan": {
    params: { id: number; result: AuditReadinessResult; password?: string | null };
    result: AuditRolloutResult;
  };
  /** Rastro: tabela de trilha e logs de acesso do servidor. Erro: invalid_params. */
  "audit.trail_search": {
    params: { id: number; query?: AuditTrailQuery; password?: string | null };
    result: AuditTrailResult;
  };
  /** CSV dos eventos exibidos; quem grava é report.save. */
  "audit.trail_export": { params: { events: AuditTrailEvent[] }; result: { filename: string; content: string } };
  "audit.report": { params: { id: number; result: AuditReadinessResult }; result: ReportResult };
  "inventory.tables_indexes": {
    params: { id: number; password?: string | null; run_id?: string };
    result: TablesIndexesResult;
  };
  /** Estrutura do banco para o diagrama ER. */
  "schema.read": { params: { id: number; password?: string | null; tables?: string[] }; result: SchemaResult };
  /** Só os nomes das tabelas por schema: a consulta leve da árvore de seleção. */
  "schema.names": { params: { id: number; password?: string | null }; result: SchemaNamesResult };
  "schema.neighbors": { params: { id: number; tables: string[]; password?: string | null }; result: SchemaNeighborsResult };
  /** Escuta de tabelas: conjuntos, ligar e parar, eventos gravados e o que o servidor deixa ler. */
  "listen.sets": { params: { id: number }; result: ListenSetsResult };
  "listen.save_set": { params: { id: number; name: string; tables: string[]; set_id?: number }; result: ListenSetsResult };
  "listen.delete_set": { params: { id: number; set_id: number }; result: ListenSetsResult };
  "listen.start": { params: { id: number; set_id: number }; result: ListenSetsResult };
  "listen.stop": { params: { id: number; set_id: number }; result: ListenSetsResult };
  "listen.sources": { params: { id: number; password?: string | null }; result: ListenSources };
  "listen.io": {
    params: { id: number; set_id: number; hours?: number; table?: string | null; since?: string; until?: string };
    result: ListenIoResult;
  };
  "listen.queries": {
    params: { id: number; set_id: number; sort?: QuerySort; limit?: number; password?: string | null };
    result: HeavyQueriesResult;
  };
  "listen.timeline": {
    params: { id: number; set_id: number; hours?: number; table?: string | null; since?: string; until?: string };
    result: ListenTimelineResult;
  };
  /** Acompanhar consulta: acompanhamentos, versões, sugestões, execuções e exportação. */
  "tracking.list": { params: { id: number }; result: TrackingListResult };
  "tracking.sources": { params: { id: number; password?: string | null }; result: TrackingSourceStatus };
  "tracking.previous_candidates": {
    params: { id: number; sql: string; tables?: { schema: string; name: string }[]; digest?: string | null; password?: string | null };
    result: { candidates: TrackingPreviousCandidate[] };
  };
  "tracking.create": {
    params: {
      id: number;
      name: string;
      query: TrackingVersionInput;
      previous?: TrackingVersionInput | null;
      mode?: TrackingMode;
      snippet?: string | null;
      join_tracking_id?: number | null;
    };
    result: TrackingDetail;
  };
  "tracking.session_info": { params: { id: number; pid: number; query: string; password?: string | null }; result: TrackingSessionInfo };
  "tracking.create_from_session": {
    params: {
      id: number;
      pid: number;
      query: string;
      name: string;
      mode?: TrackingMode;
      snippet?: string | null;
      previous?: TrackingVersionInput | null;
      join_tracking_id?: number | null;
      password?: string | null;
    };
    result: TrackingDetail;
  };
  "tracking.add_version": { params: { id: number; tracking_id: number; query: TrackingVersionInput }; result: TrackingDetail };
  "tracking.remove_version": { params: { id: number; tracking_id: number; version_id: number }; result: TrackingDetail };
  "tracking.accept_suggestion": { params: { id: number; tracking_id: number; suggestion_id: number }; result: TrackingDetail };
  "tracking.ignore_suggestion": { params: { id: number; tracking_id: number; suggestion_id: number }; result: TrackingDetail };
  "tracking.rename": { params: { id: number; tracking_id: number; name: string }; result: TrackingListResult };
  "tracking.pause": { params: { id: number; tracking_id: number }; result: TrackingListResult };
  "tracking.resume": { params: { id: number; tracking_id: number }; result: TrackingListResult };
  "tracking.delete": { params: { id: number; tracking_id: number }; result: TrackingListResult };
  "tracking.detail": { params: { id: number; tracking_id: number; hours?: TrackingHours }; result: TrackingDetail };
  "tracking.export": { params: { id: number; tracking_id: number; hours?: TrackingHours }; result: TrackingExported };
  "listen.report": {
    params: { id: number; set_id: number; hours?: number; since?: string; until?: string };
    result: ReportResult;
  };
  "listen.events": {
    params: { id: number; set_id: number; hours?: number; table?: string | null; kind?: string | null; since?: string; until?: string };
    result: ListenEventsResult;
  };
  /** Tabelas marcadas na árvore, por conexão. Chave: "schema.tabela". */
  "er.get_selection": { params: { id: number }; result: { id: number; tables: string[] } };
  "er.save_selection": { params: { id: number; tables: string[] }; result: { id: number; tables: string[] } };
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
    params: { id: number; user: string; application?: string; client?: string; hours?: HistoryHours };
    result: ClientHistory;
  };
  /** Quem aparece no histórico gravado, com ou sem sessão aberta agora. */
  "clients.history_clients": { params: { id: number }; result: HistoryClients };
  /** Uma linha por sessão e leitura de um cliente; `pid` filtra uma sessão e `start`/`end` um ponto. */
  "clients.history_sessions": {
    params: { id: number; user: string; application?: string; client?: string; hours?: HistoryHours; pid?: number; start?: string; end?: string };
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
  /** Usuários e grupos: login, inativo, validade da senha e quem está em cada grupo. */
  "access.roles": { params: { id: number; password?: string | null }; result: AccessRolesResult };
  /** Bancos, schemas e tabelas por usuário, com origem (exato ou aproximado) e período. */
  "users.objects": { params: { id: number; password?: string | null }; result: ObjectsResult };
  /** Permissões de um usuário ou grupo por objeto, com a origem de cada uma. */
  "access.grants": {
    params: {
      id: number;
      name: string;
      host?: string;
      database?: string | null;
      schema?: string | null;
      table?: string | null;
      include_system?: boolean;
      limit?: number | null;
      offset?: number;
      password?: string | null;
    };
    result: GrantsResult;
  };
  /** O que falta ao grupo (modelo read | read_write | all) e as intervenções que corrigem; MySQL: applicable=false. */
  "access.reconcile_plan": {
    params: { id: number; group: string; model: ReconcileModel; schema?: string | null; password?: string | null };
    result: ReconcilePlan;
  };
  /** O que muda para o destino ficar com as permissões diretas da origem e as intervenções em ordem. Erros: invalid_params (origem = destino), role_not_found, account_not_found, mysql_unreadable. */
  "access.clone_plan": {
    params: { id: number; source: string; target: string; source_host?: string; target_host?: string; password?: string | null };
    result: ClonePlan;
  };
  /** As top N consultas mais pesadas, gerais ou de uma tabela; acumulado desde o reset das estatísticas. */
  "queries.top": {
    params: { id: number; sort?: QuerySort; limit?: number; table?: string | null; schema?: string | null; include_system?: boolean; password?: string | null };
    result: HeavyQueriesResult;
  };
  /** Guarda no SQLite local uma leitura do ranking (só texto normalizado e contagens). */
  "queries.snapshot": { params: { id: number; password?: string | null }; result: SnapshotInfo };
  "queries.snapshots": { params: { id: number }; result: SnapshotInfo[] };
  "queries.snapshot_delete": { params: { id: number; snapshot_id: number }; result: boolean };
  /** O que mais pesou entre um snapshot e outro (ou agora, sem `to_id`). Erros: snapshot_not_found, queries_unavailable. */
  "queries.compare": {
    params: { id: number; from_id: number; to_id?: number | null; sort?: QuerySort; limit?: number; table?: string | null; schema?: string | null; password?: string | null };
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
  "editor.run": {
    params: { id: number; statements: string[]; max_rows?: number; confirmed?: boolean; run_id?: string };
    result: EditorRunResult;
  };
  /** Botão Parar do editor: cancela o comando em curso e os seguintes da execução. */
  "editor.cancel": { params: { id: number; run_id?: string }; result: { sent: number } };
  /** Comandos em segundo plano. Erro de `get`: unknown_job. */
  "editor.background_list": { params: { id?: number }; result: BackgroundJob[] };
  "editor.background_get": { params: { job_id: string }; result: BackgroundJob };
  "editor.background_cancel": { params: { job_id: string }; result: { sent: number } };
  "editor.background_dismiss": { params: { job_id: string }; result: boolean };
  /** Parar uma execução acompanhada por `run_id`. */
  "commands.cancel": { params: { run_id: string }; result: { sent: number } };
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
  /** Grava a tabela mostrada (cabeçalho + linhas) em CSV ou xlsx, no caminho escolhido. */
  "report.save_table": {
    params: {
      filename: string;
      format: "csv" | "xlsx";
      headers: string[];
      rows: (string | number | boolean | null)[][];
      /** Linhas (rótulo, valor) no topo do arquivo: de onde a tabela saiu. */
      origin?: string[][];
      /** Nome da aba do xlsx. */
      sheet?: string;
    };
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
