import { afterEach, describe, expect, it } from "vitest";
import { setLanguage } from "../i18n";
import { fakeClient } from "../test/helpers";
import { openDialog } from "./dialog";
import { showExecution } from "./execution-panel";
import { chooseLanguage } from "./language";
import { openModal } from "./modal";

afterEach(() => {
  document.body.replaceChildren();
  setLanguage("pt");
});

const dialogEl = () => document.querySelector("dialog");
const tick = () => new Promise((resolve) => setTimeout(resolve, 5));

describe("Diálogos nativos", () => {
  it("Confirmação, execução e idioma abrem um <dialog> modal, sem overlay nem role escritos à mão", async () => {
    void openDialog({ title: "Apagar?", body: "", confirm: "accessMatrix.dialog.next", cancel: "interventions.cancel" });
    expect(dialogEl()?.dataset.modal).toBe("true");
    expect(dialogEl()?.hasAttribute("open")).toBe(true);
    expect(document.querySelector(".overlay")).toBeNull();
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    expect(document.querySelector("[aria-modal]")).toBeNull();
    document.body.replaceChildren();

    const { client } = fakeClient({ "progress.get": () => ({ ok: true, result: null }) });
    const handle = showExecution(client, "Executando", "x");
    expect(dialogEl()?.querySelector(".execution-panel")).not.toBeNull();
    expect(dialogEl()?.dataset.modal).toBe("true");
    handle.stop();
    expect(dialogEl()).toBeNull();

    void chooseLanguage("pt");
    expect(dialogEl()?.querySelector(".lang-dialog")).not.toBeNull();
    expect(dialogEl()?.dataset.modal).toBe("true");
  });

  it("Confirmação fecha com Esc e clique fora (closedby=any) e resolve null", async () => {
    const promise = openDialog({ title: "Apagar?", body: "", confirm: "accessMatrix.dialog.next", cancel: "interventions.cancel" });
    const dialog = dialogEl() as HTMLDialogElement;
    expect(dialog.getAttribute("closedby")).toBe("any");
    dialog.requestClose();
    expect(await promise).toBeNull();
    expect(dialogEl()).toBeNull();
  });

  it("O aviso sem cancelar também fecha com Esc; confirmar continua resolvendo true", async () => {
    const aviso = openDialog({ title: "Pronto", body: "", confirm: "interventions.result.close" });
    (dialogEl() as HTMLDialogElement).requestClose();
    expect(await aviso).toBeNull();
    const confirmar = openDialog({ title: "Seguir?", body: "", confirm: "accessMatrix.dialog.next", cancel: "interventions.cancel" });
    document.querySelector<HTMLButtonElement>('[data-action="confirm"]')?.click();
    expect(await confirmar).toBe(true);
    expect(dialogEl()).toBeNull();
  });

  it("A escolha de idioma do primeiro uso não fecha com Esc nem clique fora", async () => {
    const promise = chooseLanguage("pt");
    const dialog = dialogEl() as HTMLDialogElement;
    expect(dialog.getAttribute("closedby")).toBe("none");
    dialog.requestClose();
    await tick();
    expect(dialog.hasAttribute("open")).toBe(true);
    expect(dialogEl()).not.toBeNull();
    document.querySelector<HTMLElement>('.lang-choice[data-language="en"]')?.click();
    expect(await promise).toBe("en");
  });

  it("A janela de execução esconde com Esc (closedby=closerequest), não com clique fora", async () => {
    const { client } = fakeClient({ "progress.get": () => ({ ok: true, result: null }) });
    const handle = showExecution(client, "Executando", "x");
    const dialog = dialogEl() as HTMLDialogElement;
    expect(dialog.getAttribute("closedby")).toBe("closerequest");
    dialog.requestClose();
    await tick();
    expect(dialogEl()).toBeNull();
    handle.stop();
  });

  it("O diálogo tem nome pelo título e o foco começa no campo, ou em Cancelar", async () => {
    void openDialog({ title: "Senha de app", body: "", confirm: "accessMatrix.dialog.next", cancel: "interventions.cancel", input: "password" });
    let dialog = dialogEl() as HTMLDialogElement;
    const title = document.getElementById(dialog.getAttribute("aria-labelledby") ?? "");
    expect(title?.textContent).toBe("Senha de app");
    expect(document.activeElement).toBe(dialog.querySelector("input"));
    document.body.replaceChildren();

    void openDialog({ title: "Apagar a tabela?", body: "", confirm: "accessMatrix.dialog.next", cancel: "interventions.cancel", danger: true });
    dialog = dialogEl() as HTMLDialogElement;
    expect(document.activeElement).toBe(dialog.querySelector('[data-action="cancel"]'));
  });

  it("Cancelar pelo botão resolve null e digitar resolve com o texto", async () => {
    const cancelado = openDialog({ title: "t", body: "", confirm: "accessMatrix.dialog.next", cancel: "interventions.cancel", input: "text" });
    document.querySelector<HTMLButtonElement>('[data-action="cancel"]')?.click();
    expect(await cancelado).toBeNull();
    const digitado = openDialog({ title: "t", body: "", confirm: "accessMatrix.dialog.next", cancel: "interventions.cancel", input: "text" });
    (document.querySelector("dialog input") as HTMLInputElement).value = "abc";
    document.querySelector<HTMLFormElement>("dialog form")?.requestSubmit();
    expect(await digitado).toBe("abc");
  });
});

describe("host fora da página", () => {
  it("resultado aberto pela bandeja depois que a tela saiu vai para o body", () => {
    const gone = document.createElement("div"); // tela que não está mais na página
    const modal = openModal(document.createElement("div"), { closedBy: "any", host: gone });
    expect(modal.dialog.parentElement).toBe(document.body);
    modal.close();
  });
});
