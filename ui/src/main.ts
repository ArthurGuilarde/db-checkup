import { startApp } from "./app";
import { bridge } from "./bridge/client";

const root = document.getElementById("app");
if (root) {
  void startApp(root, bridge);
}
