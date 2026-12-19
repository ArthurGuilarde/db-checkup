/**
 * Diálogo Acompanhar consulta: aberto pelo botão Acompanhar da aba Consultas e da aba
 * Sessões. Pede o nome, mostra a versão atual e a anterior (linha de base) e como reconhecer as
 * próximas execuções. Na aba Sessões, se a consulta parece versão nova de um acompanhamento,
 * oferece juntar.
 */
import type { BridgeClient } from "../bridge/client";
import type {
  ConnectionRecord,
  HeavyQuery,
  TrackingDetail,
  TrackingJoinSuggestion,
  TrackingMode,
  TrackingPreviousCandidate,
  TrackingSessionInfo,
  TrackingSummary,
  TrackingVersionInput,
} from "../bridge/commands";
import { bind, t, type MessageKey } from "../i18n";
import { formatMs, summarizeSql } from "../screens/queries";
import { formatDateTime, formatNumber } from "../screens/tables-indexes";
import { CURRENT_COLOR, PREVIOUS_COLOR } from "./tracking-chart";
import { el } from "./dom";
import { openModal } from "./modal";
import { showToast } from "./toast";

export interface TrackDeps {
  connectionId: () => number;
  connection: (id: number) => ConnectionRecord | undefined;
  askPassword: (record: ConnectionRecord) => Promise<string | null>;
  /** Depois de criar: abre a aba Acompanhar no acompanhamento. */
  openTracking?: (trackingId: number) => void;
}

/** A sessão da aba Sessões que o botão Acompanhar leva ao diálogo. */
export interface TrackSession {
  pid: number;
  query: string;
  user: string;
  host: string;
  seconds: number | null;
  rowsLocked: number | null;
  tablesLocked: number | null;
}

/** Chama o comando e, se faltar a senha da conexão, pede e tenta de novo. */
export async function callAsking<K extends "tracking.previous_candidates" | "tracking.session_info" | "tracking.create_from_session" | "tracking.sources">(
  client: BridgeClient,
  deps: Pick<TrackDeps, "connectionId" | "connection" | "askPassword">,
  command: K,
  extra: Record<string, unknown>,
) {
  const id = deps.connectionId();
  const call = (password?: string) => client.call(command, { id, ...extra, ...(password === undefined ? {} : { password }) } as never);
  let res = await call();
  if (!res.ok && res.error.code === "password_required") {
    const record = deps.connection(id);
    const password = record ? await deps.askPassword(record) : null;
    if (password === null) return null;
    res = await call(password);
  }
  return res;
}

const shortDigest = (digest: string | null): string => (digest ? digest.slice(0, 8) : "—");

export function executionsText(count: number): string {
  return t(count === 1 ? "tracking.meta.executionOne" : "tracking.meta.executionMany", { count: formatNumber(count) });
}

/** Resumo de uma consulta numa linha: digest, execuções, média, maior, linhas lidas. */
export function queryMeta(q: Pick<HeavyQuery, "digest" | "calls" | "mean_ms" | "max_ms" | "rows_read"> & { first_seen?: string | null }, withMax = false): string {
  const parts = [t("tracking.meta.digest", { digest: shortDigest(q.digest ?? null) })];
  if (q.calls > 0) {
    parts.push(executionsText(q.calls), t("tracking.meta.mean", { value: formatMs(q.mean_ms) }));
    if (withMax && q.max_ms > 0) parts.push(t("tracking.meta.max", { value: formatMs(q.max_ms) }));
    parts.push(t("tracking.meta.rowsRead", { count: formatNumber(q.rows_read) }));
  }
  if (q.first_seen) parts.push(t("tracking.meta.firstSeen", { at: formatDateTime(q.first_seen) }));
  return parts.join(" · ");
}

/** Nome sugerido: a tabela de destino ou a primeira tabela da consulta. */
export function suggestName(sql: string, tables: { name: string }[]): string {
  const write = /^\s*(?:insert\s+(?:ignore\s+)?into|replace\s+into|update|delete\s+from)\s+([`"\w.]+)/i.exec(sql);
  const table = write ? (write[1] ?? "").replace(/[`"]/g, "").split(".").pop() : tables[0]?.name;
  return table ? t("tracking.dialog.defaultName", { table }) : summarizeSql(sql, 40);
}

/** O começo da consulta, para o modo trecho do texto (sem valores: corta antes do primeiro WHERE). */
export function suggestSnippet(sql: string): string {
  const flat = sql.replace(/\s+/g, " ").trim();
  const cut = flat.search(/\b(select|where|values|set)\b/i);
  const head = cut > 10 ? flat.slice(0, cut).trim() : flat.slice(0, 60);
  return head.slice(0, 120);
}

type SubmitResult = { ok: true; detail: TrackingDetail } | { ok: false; message: string };

interface FormInput {
  name: string;
  mode: TrackingMode;
  snippet: string;
  previous: TrackingVersionInput | null;
  join: number | null;
}

interface FormSpec {
  title: string;
  subtitle?: string;
  currentLabel: MessageKey;
  currentHint?: MessageKey;
  current: { sql: string; meta: string };
  candidates: TrackingPreviousCandidate[];
  defaultName: string;
  snippet: string;
  /** Avisos acima dos botões (sem digest, sem fonte no servidor). */
  warnings: string[];
  /** Quando preenchido, a consulta parece versão nova deste acompanhamento. */
  join: { suggestion: TrackingJoinSuggestion; summary: TrackingSummary | null } | null;
  confirmLabel: MessageKey;
  submit(input: FormInput): Promise<SubmitResult>;
}

const dot = (color: string): HTMLElement => {
  const node = el("span", "tracking-dot");
  node.style.background = color;
  return node;
};

function versionBlock(color: string, label: MessageKey, hint: MessageKey | null, sql: string, meta: string | HTMLElement, extra?: HTMLElement): HTMLElement {
  const tag = el("div", "tracking-ver-tag");
  tag.append(bind(el("strong"), (n) => (n.textContent = t(label))));
  if (hint) tag.append(bind(el("small"), (n) => (n.textContent = t(hint))));
  const body = el("div", "tracking-ver-body", el("div", "tracking-sql", summarizeSql(sql, 140)), typeof meta === "string" ? el("div", "tracking-meta muted", meta) : meta);
  (body.firstElementChild as HTMLElement).title = sql;
  if (extra) body.append(extra);
  const block = el("div", "tracking-ver", dot(color), tag, body);
  block.style.borderColor = "";
  return block;
}

function candidateLabel(c: TrackingPreviousCandidate): string {
  const q = c.query;
  const bits = [shortDigest(q.digest ?? null), `${formatNumber(q.calls)}×`, formatMs(q.mean_ms)];
  return `${summarizeSql(q.sql, 60)}  ·  ${bits.join(" · ")}`;
}

function candidateInput(c: TrackingPreviousCandidate): TrackingVersionInput {
  const q = c.query;
  return { key: q.key, digest: q.digest ?? null, schema: q.schema, sql: q.sql, sample_sql: q.sample_sql, tables: q.tables, calls: q.calls, mean_ms: q.mean_ms, max_ms: q.max_ms, rows_read: q.rows_read, first_seen: q.first_seen, last_seen: q.last_seen };
}

function openForm(spec: FormSpec): Promise<TrackingDetail | "open" | null> {
  return new Promise((resolve) => {
    let result: TrackingDetail | "open" | null = null;
    const title = el("h2", undefined, spec.title);
    const sub = spec.subtitle ? el("p", "muted tracking-dialog-sub", spec.subtitle) : null;
    const nameInput = el("input", "field-input");
    nameInput.name = "tracking-name";
    nameInput.value = spec.defaultName;
    nameInput.maxLength = 80;
    nameInput.autocomplete = "off";
    const nameField = el("div", "tracking-field", bind(el("label"), (n) => (n.textContent = t("tracking.dialog.name"))), nameInput);
    (nameField.firstElementChild as HTMLLabelElement).htmlFor = "tracking-name-input";
    nameInput.id = "tracking-name-input";

    const form = el("form", "dialog tracking-dialog", title);
    if (sub) form.append(sub);
    form.append(bind(el("p", "muted"), (n) => (n.textContent = t("tracking.dialog.intro"))));

    // juntar ou criar (aba Sessões)
    const joining = spec.join !== null && !spec.join.suggestion.already_version;
    let joinChoice: "join" | "new" = joining ? "join" : "new";
    const radios = el("div", "tracking-radios");
    const createBox = el("div", "tracking-create");

    const currentBlock = versionBlock(CURRENT_COLOR, spec.currentLabel, spec.currentHint ?? null, spec.current.sql, spec.current.meta);

    // versão anterior
    const select = el("select", "field-input tracking-previous");
    select.name = "tracking-previous";
    const none = el("option", undefined, "");
    none.value = "";
    bind(none, (n) => (n.textContent = t("tracking.dialog.none")));
    select.append(none);
    const groups = new Map<string, HTMLOptGroupElement>();
    spec.candidates.forEach((c, index) => {
      const key = c.source === "snapshot" ? `snap-${c.snapshot_id}` : c.writes_target ? "write" : "read";
      let group = groups.get(key);
      if (!group) {
        group = el("optgroup");
        bind(group, (n) => {
          n.label = c.source === "snapshot" ? t("tracking.dialog.fromSnapshot", { at: c.taken_at ? formatDateTime(c.taken_at) : "" }) : c.writes_target ? t("tracking.dialog.suggestedWrite") : t("tracking.dialog.suggestedRead");
        });
        groups.set(key, group);
        select.append(group);
      }
      const option = el("option", undefined, candidateLabel(c));
      option.value = String(index);
      group.append(option);
    });
    const firstSuggestion = spec.candidates.findIndex((c) => c.writes_target);
    select.value = firstSuggestion >= 0 ? String(firstSuggestion) : "";
    bind(select, (n) => n.setAttribute("aria-label", t("tracking.dialog.previousSelect")));
    const previousDetail = el("div", "tracking-meta muted");
    const previousSql = el("div", "tracking-sql");
    const previousTag = el("div", "tracking-ver-tag", bind(el("strong"), (n) => (n.textContent = t("tracking.dialog.previous"))), bind(el("small"), (n) => (n.textContent = t("tracking.dialog.previousHint"))));
    const previousBlock = el("div", "tracking-ver tracking-ver-previous", dot(PREVIOUS_COLOR), previousTag, el("div", "tracking-ver-body", previousSql, previousDetail, select));
    const baselineHint = el("p", "tracking-hint");
    bind(baselineHint, (n) => (n.textContent = t("tracking.dialog.baselineHint")));
    const refreshPrevious = (): void => {
      const chosen = select.value === "" ? null : spec.candidates[Number(select.value)];
      previousSql.textContent = chosen ? summarizeSql(chosen.query.sql, 140) : t("tracking.dialog.noPrevious");
      previousSql.title = chosen?.query.sql ?? "";
      previousDetail.textContent = chosen ? queryMeta(chosen.query, true) : "";
      baselineHint.hidden = chosen === null;
    };
    select.addEventListener("change", refreshPrevious);
    bind(previousSql, refreshPrevious);

    // como reconhecer
    let mode: TrackingMode = "digest";
    const snippetInput = el("input", "field-input tracking-snippet");
    snippetInput.name = "tracking-snippet";
    snippetInput.value = spec.snippet;
    bind(snippetInput, (n) => n.setAttribute("aria-label", t("tracking.dialog.snippetLabel")));
    const modeRows = (["digest", "text"] as const).map((value) => {
      const input = el("input");
      input.type = "radio";
      input.name = "tracking-mode";
      input.value = value;
      input.checked = value === mode;
      input.addEventListener("change", () => {
        mode = value;
        snippetInput.disabled = mode !== "text";
      });
      const label = bind(el("span"), (n) => (n.textContent = t(value === "digest" ? "tracking.dialog.byDigest" : "tracking.dialog.byText")));
      const hint = bind(el("small", "muted"), (n) => (n.textContent = t(value === "digest" ? "tracking.dialog.byDigestHint" : "tracking.dialog.byTextHint")));
      const body = el("div", undefined, label, hint);
      if (value === "text") body.append(snippetInput);
      return el("label", "tracking-radio", input, body);
    });
    snippetInput.disabled = true;

    createBox.append(
      nameField,
      bind(el("div", "tracking-lbl"), (n) => (n.textContent = t("tracking.dialog.versions"))),
      currentBlock,
      previousBlock,
      baselineHint,
      bind(el("div", "tracking-lbl"), (n) => (n.textContent = t("tracking.dialog.recognize"))),
      ...modeRows,
    );

    if (spec.join) {
      const s = spec.join.suggestion;
      const note = el("p", "tracking-hint");
      bind(note, (n) => {
        n.textContent = s.already_version
          ? t("tracking.dialog.alreadyVersion", { name: s.name })
          : t("tracking.dialog.joinHint", { name: s.name, reason: t(`tracking.dialog.reason.${s.reason}` as MessageKey) });
      });
      form.append(currentBlock.cloneNode(true) as HTMLElement, note);
      if (joining) {
        const next = (spec.join.summary?.versions ?? 1) + 1;
        const options = [
          { value: "join" as const, label: t("tracking.dialog.joinOption", { name: s.name, number: String(next) }), hint: t("tracking.dialog.joinOptionHint", { number: String(next - 1), executions: String(spec.join.summary?.executions ?? 0) }) },
          { value: "new" as const, label: t("tracking.dialog.newOption"), hint: t("tracking.dialog.newOptionHint") },
        ];
        form.append(bind(el("div", "tracking-lbl"), (n) => (n.textContent = t("tracking.dialog.whatToDo"))));
        for (const option of options) {
          const input = el("input");
          input.type = "radio";
          input.name = "tracking-join";
          input.value = option.value;
          input.checked = option.value === joinChoice;
          input.addEventListener("change", () => {
            joinChoice = option.value;
            createBox.hidden = joinChoice === "join";
          });
          radios.append(el("label", "tracking-radio", input, el("div", undefined, el("span", undefined, option.label), el("small", "muted", option.hint))));
        }
        form.append(radios);
        createBox.hidden = true;
        form.append(createBox);
      }
    } else {
      form.append(createBox);
    }

    const problem = el("p", "tracking-problem");
    problem.hidden = true;
    problem.setAttribute("role", "alert");
    const warnings = spec.warnings.map((text) => el("p", "tracking-warning", text));
    const cancel = el("button", "btn", "");
    cancel.type = "button";
    cancel.dataset.action = "cancel";
    bind(cancel, (n) => (n.textContent = t("tracking.dialog.cancel")));
    const confirm = el("button", "btn btn-primary", "");
    confirm.type = "submit";
    confirm.dataset.action = "confirm-track";
    bind(confirm, (n) => (n.textContent = t(spec.join?.suggestion.already_version ? "tracking.dialog.open" : spec.confirmLabel)));
    form.append(...warnings, problem, el("div", "dialog-actions", cancel, confirm));

    const modal = openModal(form, { closedBy: "closerequest", title, className: "tracking-modal", onClose: () => resolve(result) });
    cancel.addEventListener("click", () => modal.close());
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      if (spec.join?.suggestion.already_version) {
        result = "open";
        modal.close();
        return;
      }
      const chosen = select.value === "" ? null : spec.candidates[Number(select.value)];
      confirm.disabled = true;
      problem.hidden = true;
      void spec
        .submit({
          name: nameInput.value,
          mode,
          snippet: snippetInput.value,
          previous: chosen ? candidateInput(chosen) : null,
          join: joining && joinChoice === "join" ? (spec.join?.suggestion.tracking_id ?? null) : null,
        })
        .then((done) => {
          if (done.ok) {
            result = done.detail;
            modal.close();
            return;
          }
          problem.textContent = done.message;
          problem.hidden = false;
          confirm.disabled = false;
        });
    });
    nameInput.focus();
  });
}

async function finish(deps: TrackDeps, detail: TrackingDetail | null): Promise<TrackingDetail | null> {
  if (detail) {
    showToast(t("tracking.dialog.created", { name: detail.tracking.name }), { kind: "success" });
    deps.openTracking?.(detail.tracking.id);
  }
  return detail;
}

/** Botão Acompanhar de uma linha da aba Consultas: a linha vira a versão atual. */
export async function openTrackQueryDialog(client: BridgeClient, deps: TrackDeps, query: HeavyQuery): Promise<TrackingDetail | null> {
  const id = deps.connectionId();
  const found = await callAsking(client, deps, "tracking.previous_candidates", { sql: query.sql, tables: query.tables, digest: query.digest ?? null });
  const candidates = found?.ok ? found.result.candidates : [];
  const outcome = await openForm({
    title: t("tracking.dialog.title"),
    currentLabel: "tracking.dialog.current",
    currentHint: "tracking.dialog.currentHint",
    current: { sql: query.sql, meta: queryMeta(query) },
    candidates,
    defaultName: suggestName(query.sql, query.tables),
    snippet: suggestSnippet(query.sql),
    warnings: query.digest ? [] : [t("tracking.dialog.noDigest")],
    join: null,
    confirmLabel: "tracking.dialog.start",
    async submit(input) {
      const res = await client.call("tracking.create", {
        id,
        name: input.name,
        query,
        previous: input.previous,
        mode: input.mode,
        snippet: input.mode === "text" ? input.snippet : null,
      });
      return res.ok ? { ok: true, detail: res.result } : { ok: false, message: res.error.message };
    },
  });
  return finish(deps, outcome === "open" ? null : outcome);
}

/** Botão Acompanhar de uma sessão com consulta em execução (aba Sessões). */
export async function openTrackSessionDialog(client: BridgeClient, deps: TrackDeps, session: TrackSession): Promise<TrackingDetail | null> {
  const id = deps.connectionId();
  const res = await callAsking(client, deps, "tracking.session_info", { pid: session.pid, query: session.query });
  if (!res) return null;
  if (!res.ok) {
    showToast(t("tracking.dialog.sessionFailed", { message: res.error.message }), { kind: "error", durationMs: 8000 });
    return null;
  }
  const info: TrackingSessionInfo = res.result;
  let summary: TrackingSummary | null = null;
  if (info.join) {
    const list = await client.call("tracking.list", { id });
    summary = list.ok ? (list.result.trackings.find((x) => x.id === info.join?.tracking_id) ?? null) : null;
  }
  const parts = [session.user, session.host];
  if (session.seconds !== null) parts.push(t("tracking.dialog.activeFor", { duration: formatMs(session.seconds * 1000) }));
  if (session.rowsLocked !== null) parts.push(t("tracking.dialog.locked", { rows: formatNumber(session.rowsLocked), tables: String(session.tablesLocked ?? 0) }));
  else if (session.tablesLocked !== null) parts.push(t("tracking.dialog.lockedTables", { tables: String(session.tablesLocked) }));
  const q = info.query;
  const meta = q ? `${queryMeta(q)} · ${t("tracking.dialog.foundInQueries")}` : t("tracking.dialog.notInQueries", { digest: shortDigest(info.digest) });
  const warnings: string[] = [];
  if (!info.digest) warnings.push(t("tracking.dialog.noDigest"));
  if (!info.source.available) warnings.push(t(`tracking.missing.${info.source.missing[0] ?? "not_available"}` as MessageKey));
  const detail = await openForm({
    title: t("tracking.dialog.sessionTitle", { pid: String(session.pid) }),
    subtitle: parts.filter(Boolean).join(" · "),
    currentLabel: "tracking.dialog.thisQuery",
    current: { sql: info.sql, meta },
    candidates: info.candidates,
    defaultName: suggestName(info.sql, info.tables),
    snippet: suggestSnippet(info.sql),
    warnings,
    join: info.join ? { suggestion: info.join, summary } : null,
    confirmLabel: "tracking.dialog.confirmSession",
    async submit(input) {
      if (input.join !== null && q === null) {
        // sem a linha da aba Consultas: a versão nova é a consulta da sessão, sem resumo
        const add = await client.call("tracking.add_version", { id, tracking_id: input.join, query: { sql: info.sql, digest: info.digest, tables: info.tables } });
        return add.ok ? { ok: true, detail: add.result } : { ok: false, message: add.error.message };
      }
      const created = await callAsking(client, deps, "tracking.create_from_session", {
        pid: session.pid,
        query: session.query,
        name: input.name,
        mode: input.mode,
        snippet: input.mode === "text" ? input.snippet : null,
        previous: input.previous,
        join_tracking_id: input.join,
      });
      if (!created) return { ok: false, message: t("tracking.dialog.passwordNeeded") };
      return created.ok ? { ok: true, detail: created.result } : { ok: false, message: created.error.message };
    },
  });
  if (detail === "open") {
    if (info.join) deps.openTracking?.(info.join.tracking_id);
    return null;
  }
  return finish(deps, detail);
}
