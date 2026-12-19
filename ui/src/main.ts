import { startApp } from "./app";
import { bridge } from "./bridge/client";
import { inpMeterEnabled, startInpMeter } from "./components/inp-meter";

// Medidor de interações lentas, só com --debug ou a preferência dev.inp.
if (inpMeterEnabled()) startInpMeter();

const root = document.getElementById("app");
if (root) {
  void startApp(root, bridge);
}
