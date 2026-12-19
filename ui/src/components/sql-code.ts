/** Caixa de texto SQL com CodeMirror 6 (ADR-011): destaque, dialeto do banco e atalho de rodar. */
import { defaultKeymap, history, historyKeymap, indentWithTab } from "@codemirror/commands";
import { MySQL, PostgreSQL, sql } from "@codemirror/lang-sql";
import { bracketMatching, HighlightStyle, syntaxHighlighting } from "@codemirror/language";
import { Compartment, EditorState, Prec } from "@codemirror/state";
import { drawSelection, EditorView, highlightActiveLine, highlightActiveLineGutter, keymap, lineNumbers, placeholder } from "@codemirror/view";
import { tags } from "@lezer/highlight";
import { formatSql } from "./sql-format";
import { statementAt, type Dialect, type Statement } from "./sql-split";

export interface SqlCodeOptions {
  doc?: string;
  dialect?: Dialect;
  placeholder?: string;
  /** Ctrl+Enter (Cmd+Enter no Mac): rodar a seleção ou o comando sob o cursor. */
  onRun?: () => void;
  onChange?: (text: string) => void;
}

export interface SqlCode {
  root: HTMLElement;
  view: EditorView;
  getText(): string;
  setText(text: string): void;
  setDialect(dialect: Dialect): void;
  /** A seleção, se houver; senão, o comando sob o cursor. Null quando não há nada para rodar. */
  target(): { text: string; from: number; to: number; selection: boolean } | null;
  /** Ctrl+Shift+F: formata a seleção ou, sem seleção, o script inteiro, num passo de desfazer. */
  format(): boolean;
  focus(): void;
  destroy(): void;
}

/** Cores do tema escuro do app (mesmas variáveis do theme.css). */
const highlight = HighlightStyle.define([
  { tag: tags.keyword, color: "var(--accent)", fontWeight: "600" },
  { tag: [tags.string, tags.special(tags.string)], color: "var(--success)" },
  { tag: [tags.number, tags.bool, tags.null], color: "var(--warning)" },
  { tag: [tags.comment, tags.lineComment, tags.blockComment], color: "var(--text-muted)", fontStyle: "italic" },
  { tag: [tags.typeName, tags.standard(tags.name)], color: "var(--info)" },
  { tag: [tags.operator, tags.punctuation], color: "var(--text-secondary)" },
  { tag: tags.special(tags.name), color: "var(--text-primary)" },
]);

const theme = EditorView.theme(
  {
    "&": { height: "100%", backgroundColor: "var(--bg-canvas)", color: "var(--text-primary)", fontSize: "13px" },
    // o texto ocupa a caixa toda: clicar em qualquer parte dela coloca o cursor (e não só na linha 1)
    ".cm-content": { fontFamily: "var(--font-mono)", caretColor: "var(--accent)", minHeight: "100%" },
    ".cm-gutters": { backgroundColor: "var(--surface-panel)", color: "var(--text-muted)", border: "none" },
    ".cm-activeLine, .cm-activeLineGutter": { backgroundColor: "var(--surface-hover)" },
    // mesmo seletor do tema base do CodeMirror: com um mais fraco a seleção ficava quase invisível
    // no fundo escuro (#233), e em teste manual parecia que não dava para selecionar
    "& .cm-selectionBackground, &.cm-focused > .cm-scroller > .cm-selectionLayer .cm-selectionBackground, & .cm-content ::selection": {
      backgroundColor: "rgba(56, 189, 248, 0.35)",
    },
    ".cm-cursor": { borderLeftColor: "var(--accent)" },
    ".cm-scroller": { fontFamily: "var(--font-mono)", lineHeight: "1.55" },
  },
  { dark: true },
);

const DIALECTS = { postgresql: PostgreSQL, mysql: MySQL } as const;

export function createSqlCode(options: SqlCodeOptions = {}): SqlCode {
  let dialect: Dialect = options.dialect ?? "postgresql";
  const language = new Compartment();
  const root = document.createElement("div");
  root.className = "sql-code";
  root.dataset.dialect = dialect;
  const run = (): boolean => {
    options.onRun?.();
    return true;
  };
  const view = new EditorView({
    parent: root,
    state: EditorState.create({
      doc: options.doc ?? "",
      extensions: [
        lineNumbers(),
        highlightActiveLineGutter(),
        highlightActiveLine(),
        drawSelection(),
        history(),
        bracketMatching(),
        syntaxHighlighting(highlight),
        language.of(sql({ dialect: DIALECTS[dialect], upperCaseKeywords: true })),
        Prec.highest(
          keymap.of([
            { key: "Mod-Enter", run, preventDefault: true },
            { key: "Mod-Shift-f", run: () => code.format(), preventDefault: true },
          ]),
        ),
        keymap.of([...defaultKeymap, ...historyKeymap, indentWithTab]),
        placeholder(options.placeholder ?? ""),
        EditorView.updateListener.of((update) => {
          if (update.docChanged) options.onChange?.(update.state.doc.toString());
        }),
        theme,
      ],
    }),
  });

  // clique na área vazia abaixo do texto (ou ao redor) foca o editor, como antes
  root.addEventListener("mousedown", (event) => {
    if (event.target === root || event.target === view.dom || event.target === view.scrollDOM) {
      event.preventDefault();
      view.focus();
      view.dispatch({ selection: { anchor: view.state.doc.length }, scrollIntoView: true });
    }
  });

  const code: SqlCode = {
    root,
    view,
    getText: () => view.state.doc.toString(),
    setText(text) {
      view.dispatch({ changes: { from: 0, to: view.state.doc.length, insert: text } });
    },
    setDialect(next) {
      dialect = next;
      root.dataset.dialect = next;
      view.dispatch({ effects: language.reconfigure(sql({ dialect: DIALECTS[next], upperCaseKeywords: true })) });
    },
    target() {
      const text = view.state.doc.toString();
      const range = view.state.selection.main;
      if (!range.empty) {
        const selected = text.slice(range.from, range.to);
        if (selected.trim()) return { text: selected, from: range.from, to: range.to, selection: true };
      }
      const statement: Statement | null = statementAt(text, range.head, dialect);
      return statement ? { text: statement.text, from: statement.from, to: statement.to, selection: false } : null;
    },
    format() {
      const range = view.state.selection.main;
      const doc = view.state.doc.toString();
      const whole = range.empty || !doc.slice(range.from, range.to).trim();
      const from = whole ? 0 : range.from;
      const to = whole ? doc.length : range.to;
      const formatted = formatSql(doc.slice(from, to), dialect);
      if (formatted === null || formatted === doc.slice(from, to)) return true;
      view.dispatch({
        changes: { from, to, insert: formatted },
        selection: { anchor: from, head: from + formatted.length },
        userEvent: "input.format",
      });
      return true;
    },
    focus: () => view.focus(),
    destroy: () => view.destroy(),
  };
  return code;
}
