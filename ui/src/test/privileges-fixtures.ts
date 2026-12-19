/** Catálogo e relatórios de exemplo das permissões por recurso; não entram no build. */
import type { PrivilegeCatalog, PrivilegeFeature, PrivilegeReport } from "../bridge/commands";

const text = (pt: string, en = pt) => ({ pt, en });

export function pgCatalog(): PrivilegeCatalog {
  const feature = (id: string, category: PrivilegeFeature["category"], pt: string, en: string): PrivilegeFeature => ({
    id,
    kind: "tab",
    name: text(pt, en),
    category,
    requires: [],
    partial_without: [],
    partial_note: null,
  });
  return {
    engine: "postgresql",
    check_labels: {
      pg_monitor: text("pg_monitor"),
      pg_stat_statements: text("extensão pg_stat_statements", "pg_stat_statements extension"),
      pg_signal_backend: text("pg_signal_backend"),
      superuser: text("superusuário", "superuser"),
      pg_read_all_stats: text("pg_read_all_stats"),
    },
    intervention_groups: {
      "postgresql.sessions.cancel": "sessions.kill",
      "postgresql.access.user.create": "access.write",
      "postgresql.tables.vacuum": "maintenance",
    },
    segment_groups: { tables: "maintenance", indexes: "maintenance", logs: "config" },
    categories: [
      {
        id: "leitura",
        name: text("Leitura", "Read"),
        description: text("Ver tabelas e dados.", "See tables and data."),
        privileges: [text("CONNECT"), text("SELECT nas tabelas", "SELECT on tables")],
        grant_script: text("GRANT CONNECT ON DATABASE <banco> TO usuario_app;", "GRANT CONNECT ON DATABASE <database> TO app_user;"),
        checks: [],
      },
      {
        id: "monitoramento",
        name: text("Monitoramento", "Monitoring"),
        description: text("Ver o servidor.", "See the server."),
        privileges: [text("pg_monitor")],
        grant_script: text("GRANT pg_monitor TO usuario_app;", "GRANT pg_monitor TO app_user;"),
        checks: [["pg_monitor"], ["pg_stat_statements"]],
      },
      {
        id: "operacao",
        name: text("Operação", "Operations"),
        description: text("Agir nas sessões.", "Act on sessions."),
        privileges: [text("pg_signal_backend")],
        grant_script: text("GRANT pg_signal_backend TO usuario_app;", "GRANT pg_signal_backend TO app_user;"),
        checks: [["pg_signal_backend"]],
      },
      {
        id: "administracao",
        name: text("Administração", "Administration"),
        description: text("Controle total.", "Full control."),
        privileges: [text("superusuário", "superuser")],
        grant_script: text("ALTER ROLE usuario_app SUPERUSER;", "ALTER ROLE app_user SUPERUSER;"),
        checks: [["superuser"]],
      },
    ],
    features: [
      { ...feature("diagnostics", "leitura", "Diagnóstico", "Diagnostics"), kind: "screen" },
      { ...feature("sql-editor", "leitura", "Editor SQL", "SQL editor"), kind: "screen" },
      { ...feature("er-diagram", "leitura", "Diagrama ER", "ER diagram"), kind: "screen" },
      feature("tables-indexes", "leitura", "Inventário", "Inventory"),
      feature("clients", "monitoramento", "Sessões", "Sessions"),
      {
        ...feature("queries", "monitoramento", "Consultas", "Queries"),
        partial_without: [["pg_stat_statements"]],
        partial_note: text("Sem a extensão não há consultas acumuladas.", "Without the extension there are no accumulated queries."),
      },
      { ...feature("access.write", "administracao", "Acessos", "Access"), kind: "action" },
      { ...feature("sessions.kill", "operacao", "Sessões", "Sessions"), kind: "action" },
      { ...feature("maintenance", "operacao", "Manutenção", "Maintenance"), kind: "action" },
    ],
  };
}

export function mysqlCatalog(): PrivilegeCatalog {
  const base = pgCatalog();
  return {
    ...base,
    engine: "mysql",
    categories: base.categories.map((c) => ({
      ...c,
      privileges: [text(`${c.id.toUpperCase()} privilégio`, `${c.id.toUpperCase()} privilege`)],
      grant_script: text(`GRANT ${c.id} ON <banco>.* TO 'usuario_app'@'%';`, `GRANT ${c.id} ON <database>.* TO 'app_user'@'%';`),
    })),
  };
}

/** Usuário de Leitura: monitoramento em diante bloqueado ou parcial. */
export function readOnlyReport(): PrivilegeReport {
  return {
    engine: "postgresql",
    checks: { superuser: false, pg_monitor: false, pg_stat_statements: false, pg_signal_backend: false },
    features: {
      diagnostics: { status: "ok", missing: [], unknown: [] },
      "sql-editor": { status: "ok", missing: [], unknown: [] },
      "er-diagram": { status: "ok", missing: [], unknown: [] },
      "tables-indexes": { status: "ok", missing: [], unknown: [] },
      clients: { status: "blocked", missing: ["pg_monitor"], unknown: [] },
      queries: { status: "partial", missing: ["pg_stat_statements"], unknown: [] },
      "access.write": { status: "blocked", missing: ["superuser|pg_read_all_stats"], unknown: [] },
      "sessions.kill": { status: "partial", missing: ["superuser|pg_signal_backend"], unknown: [] },
      maintenance: { status: "ok", missing: [], unknown: [] },
    },
    level: "leitura",
    categories: {
      leitura: { met: true, missing: [] },
      monitoramento: { met: false, missing: ["pg_monitor", "pg_stat_statements"] },
      operacao: { met: false, missing: ["pg_monitor", "pg_stat_statements", "pg_signal_backend"] },
      administracao: { met: null, missing: ["pg_monitor", "pg_stat_statements", "pg_signal_backend"] },
    },
    notes: [],
  };
}
