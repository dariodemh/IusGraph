// osascript -l JavaScript clic_mac.js "Texto del botón"  — pulsa ese botón de la ventana de IusGraph
function run(argv) {
  const p = Application("System Events").processes.whose({ bundleIdentifier: "com.dariomorales.iusgraph" })[0];
  p.frontmost = true;
  const leer = (e, c) => { try { return String(e[c]() || ""); } catch (_) { return ""; } };
  const cola = p.windows().slice();
  for (let n = 0; cola.length && n < 4000; n++) {
    const e = cola.shift();
    if (leer(e, "role") === "AXButton" && [leer(e, "title"), leer(e, "description"), leer(e, "name")].some(t => t.includes(argv[0]))) {
      e.actions["AXPress"].perform();
      return "Pulsado: " + argv[0];
    }
    try { cola.push(...e.uiElements()); } catch (_) {}
  }
  throw new Error("No encuentro el botón «" + argv[0] + "»");
}
