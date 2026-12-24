/**
 * Permissões da conexão ativa: guarda o relatório de `privileges.check` por conexão e
 * diz, para cada recurso (tela, aba ou grupo de ações), se ele está livre, parcial ou bloqueado e
 * por quê. Barra lateral, abas e botões de ação consultam este módulo; quando o relatório muda,
 * quem está ligado a ele se repinta sozinho.
 */
import type { BridgeClient, BridgeError } from "../bridge/client";
import type { Engine, PrivilegeCatalog, PrivilegeFeature, PrivilegeReport } from "../bridge/commands";
import { getLanguage, t } from "../i18n";
import { markUnavailable } from "./hint";

export interface PrivilegeState {
  report: PrivilegeReport;
  catalog: PrivilegeCatalog;
}

const states = new Map<number, PrivilegeState>();
const listeners = new Set<() => void>();
const catalogs = new Map<Engine, Promise<PrivilegeCatalog | null>>();

function notify(): void {
  for (const listener of [...listeners]) listener();
}

/** O relatório guardado de uma conexão (null = ainda não lido ou não deu para ler). */
export function privilegeState(id: number | null): PrivilegeState | null {
  return id === null ? null : (states.get(id) ?? null);
}

/** Guarda (ou apaga, com null) o relatório de uma conexão e avisa quem desenha. */
export function setPrivilegeState(id: number, state: PrivilegeState | null): void {
  if (state) states.set(id, state);
  else states.delete(id);
  notify();
}

export function clearPrivileges(): void {
  states.clear();
  catalogs.clear();
  notify();
}

export function onPrivilegesChange(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** O catálogo do motor, pedido uma vez só (ele não depende de conexão). */
export function loadCatalog(client: BridgeClient, engine: Engine): Promise<PrivilegeCatalog | null> {
  let pending = catalogs.get(engine);
  if (!pending) {
    pending = client.call("privileges.catalog", { engine }).then((res) => (res.ok ? res.result : null));
    catalogs.set(engine, pending);
    void pending.then((value) => {
      if (value === null) catalogs.delete(engine);
    });
  }
  return pending;
}

/**
 * Lê as permissões da conexão e guarda o relatório. Se a leitura falha, o relatório que já havia
 * fica como está (sem informação nada bloqueia) e o erro volta para quem chamou.
 */
export async function checkPrivileges(
  client: BridgeClient,
  id: number,
  engine: Engine,
  password?: string | null,
): Promise<{ state: PrivilegeState | null; error: BridgeError | null }> {
  const [catalog, res] = await Promise.all([
    loadCatalog(client, engine),
    client.call("privileges.check", password ? { id, password } : { id }),
  ]);
  if (!res.ok) return { state: null, error: res.error };
  if (!catalog) return { state: null, error: null };
  const state = { report: res.result.report, catalog };
  setPrivilegeState(id, state);
  return { state, error: null };
}

/** Texto de um privilégio ou categoria no idioma da tela. */
export function localized(text: { pt: string; en: string }): string {
  return text[getLanguage()];
}

/** "PROCESS, SELECT em sys"; alternativas ("A|B") viram "A ou B". */
export function missingText(catalog: PrivilegeCatalog, missing: string[]): string {
  const label = (id: string): string => {
    const known = catalog.check_labels[id];
    return known ? localized(known) : id;
  };
  return missing.map((group) => group.split("|").map(label).join(t("privileges.or"))).join(", ");
}

function categoryName(catalog: PrivilegeCatalog, feature: PrivilegeFeature): string {
  const category = catalog.categories.find((c) => c.id === feature.category);
  return category ? localized(category.name) : feature.category;
}

/**
 * Categoria que traz o que falta: a primeira da escada cujas verificações incluem um dos itens de
 * `missing` (ex.: SELECT em performance_schema é de Monitoramento, mesmo numa aba de Leitura).
 * Sem nenhuma, a categoria mínima do recurso.
 */
function missingCategoryName(catalog: PrivilegeCatalog, feature: PrivilegeFeature, missing: string[]): string {
  const ids = new Set(missing.flatMap((group) => group.split("|")));
  const category = catalog.categories.find((c) => c.checks.some((group) => group.some((check) => ids.has(check))));
  return category ? localized(category.name) : categoryName(catalog, feature);
}

function featureOf(id: number | null, featureId: string): { state: PrivilegeState; feature: PrivilegeFeature } | null {
  const state = privilegeState(id);
  const feature = state?.catalog.features.find((f) => f.id === featureId);
  return state && feature ? { state, feature } : null;
}

/** Motivo de um recurso estar bloqueado ("Precisa da categoria X: falta Y"); null se pode usar. */
export function blockReason(id: number | null, featureId: string): string | null {
  const found = featureOf(id, featureId);
  const status = found?.state.report.features[featureId];
  if (!found || !status || status.status !== "blocked") return null;
  return t("privileges.needs", {
    category: categoryName(found.state.catalog, found.feature),
    missing: missingText(found.state.catalog, status.missing),
  });
}

/**
 * Colocar e tirar conta de grupo: além de Acessos, o MySQL pede ROLE_ADMIN, SUPER ou WITH
 * ADMIN OPTION no grupo. Desconhecido não bloqueia.
 */
export function memberBlockReason(id: number | null): string | null {
  return blockReason(id, "access.write") ?? (privilegeState(id)?.report.checks.role_admin === false ? t("privileges.needsRoleAdmin") : null);
}

export interface PartialInfo {
  /** O que fica de fora (a nota do catálogo). */
  note: string;
  /** O que falta, já com o nome da categoria. */
  missing: string;
}

/** Recurso que abre com menos do que tem; null se completo, bloqueado ou desconhecido. */
export function partialInfo(id: number | null, featureId: string): PartialInfo | null {
  const found = featureOf(id, featureId);
  const status = found?.state.report.features[featureId];
  if (!found || !status || status.status !== "partial") return null;
  return {
    note: found.feature.partial_note ? localized(found.feature.partial_note) : "",
    missing: t("privileges.partialMissing", {
      missing: missingText(found.state.catalog, status.missing),
      category: missingCategoryName(found.state.catalog, found.feature, status.missing),
    }),
  };
}

/** Grupo de ações (`sessions.kill`, `maintenance`...) de uma intervenção da conexão. */
export function interventionGroup(id: number | null, interventionId: string): string | null {
  return privilegeState(id)?.catalog.intervention_groups[interventionId] ?? null;
}

/** Motivo de uma intervenção estar bloqueada para o usuário da conexão; null se pode rodar. */
export function interventionBlockReason(id: number | null, interventionId: string): string | null {
  const group = interventionGroup(id, interventionId);
  return group ? blockReason(id, group) : null;
}

/** Executar de um achado: só os que sugerem uma intervenção dependem de permissão (grupo pelo id da regra). */
export function findingBlockReason(
  id: number | null,
  finding: { rule_id: string; suggested_sql_kind: "read" | "intervention" | null },
): string | null {
  if (finding.suggested_sql_kind !== "intervention") return null;
  const segment = finding.rule_id.split(".")[1] ?? "";
  const group = privilegeState(id)?.catalog.segment_groups[segment];
  return group ? blockReason(id, group) : null;
}

// Elementos que se repintam quando o relatório muda. Referências fracas, porque as telas guardadas
// Em memória e as refeitas a cada leitura largam elementos o tempo todo.
const painters = new WeakMap<HTMLElement, () => void>();
const watched = new Set<WeakRef<HTMLElement>>();
let watching = false;

/** Repinta `target` com `paint` agora e a cada mudança dos relatórios, enquanto ele existir. */
export function watchPrivileges(target: HTMLElement, paint: () => void): void {
  if (!watching) {
    watching = true;
    onPrivilegesChange(() => {
      for (const ref of [...watched]) {
        const node = ref.deref();
        if (node) painters.get(node)?.();
        else watched.delete(ref);
      }
    });
  }
  if (!painters.has(target)) watched.add(new WeakRef(target));
  painters.set(target, paint);
  paint();
}

/** Deixa o controle opaco, com o motivo, enquanto a regra der um motivo; acompanha o relatório. */
export function gateControl(
  target: HTMLElement,
  connection: () => number | null,
  reason: (connection: number | null) => string | null,
): void {
  watchPrivileges(target, () => markUnavailable(target, reason(connection())));
}

/** Botão que roda uma intervenção: opaco enquanto o grupo dela estiver bloqueado para a conexão. */
export function gateIntervention(
  target: HTMLElement,
  connection: () => number | null,
  interventionId: string | (() => string),
): void {
  gateControl(target, connection, (id) =>
    interventionBlockReason(id, typeof interventionId === "function" ? interventionId() : interventionId),
  );
}
