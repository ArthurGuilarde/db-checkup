import { viteSingleFile } from "vite-plugin-singlefile";
import { defineConfig } from "vitest/config";

// O build vai para dentro do pacote Python, que abre o index.html pelo pywebview (ADR-005, ADR-011).
// Tudo (JS, CSS, fontes) fica embutido num único index.html: o WebView abre o arquivo local
// direto, sem servidor de rede e sem depender de carregar módulos via file://.
export default defineConfig({
  base: "./",
  plugins: [viteSingleFile()],
  build: {
    outDir: "../src/dbcheckup/web",
    emptyOutDir: true,
  },
  test: {
    environment: "jsdom",
    css: false,
    setupFiles: ["src/test/setup.ts"],
  },
});
