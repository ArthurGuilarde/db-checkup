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
}

/** Regra que falhou: as outras seguem. `code` é um ErrorKind da conexão ou rule_*. */
export interface RuleError {
  rule_id: string;
  title: string;
  code: string;
  message: string;
  detail: string;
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
}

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
}

export interface Inventory {
  engine: Engine;
  stats_since: string | null;
  tables: TableInfo[];
  indexes: IndexInfo[];
  index_sizes_available: boolean;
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
  findings: Finding[];
  errors: RuleError[];
  rules_run: number;
  duration_ms: number;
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
export type ClientState = "active" | "idle" | "idle_in_transaction" | "other";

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

export interface SamplingSettings {
  interval_seconds: number;
  retention_days: number;
  interval_range: [number, number];
  retention_range: [number, number];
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
  /** Pior estado visto no ponto. */
  state: ClientState;
  max_seconds: number | null;
  max_xact_seconds: number | null;
  query: string;
  pids: number[];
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
  params: { name: string; kind: "int" | "ident" | "text" }[];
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
  sql: string;
  status: "ok" | "error";
  result: string;
}

export interface InterventionStep {
  sql: string;
  /** Resposta do banco ao comando (linhas devolvidas, ou "ok"). */
  result: string;
  duration_ms: number;
}

export interface InterventionRun {
  status: "ok";
  result: string;
  entry: InterventionLogEntry;
  steps: InterventionStep[];
  duration_ms: number;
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
    params: { id: number; area?: DiagnosticArea | null; password?: string | null };
    result: DiagnosticsResult;
  };
  "inventory.tables_indexes": {
    params: { id: number; password?: string | null };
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
  /** Log de acesso do servidor e achados da área logs. */
  "logs.access": { params: { id: number; password?: string | null }; result: AccessLogResult };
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
    };
    result: FindingRun;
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
  "sampling.settings": { params: Record<string, never>; result: SamplingSettings };
  "sampling.set_settings": {
    params: { interval_seconds?: number; retention_days?: number };
    result: SamplingSettings;
  };
  "rules.compare": { params: Record<string, never>; result: RulesCompare };
  /** Relatório da aba do Diagnóstico. Erros: password_required, connection_lost. */
  "report.build": {
    params: { id: number; tab: string; password?: string | null };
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
