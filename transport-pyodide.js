"use strict";

/*
 * Transport for the GitHub Pages build: no server anywhere, the same Python
 * core runs inside the browser through Pyodide.
 *
 * This file only talks to the worker. All the interesting work is in
 * pyodide-worker.js, and the analysis itself is the unmodified cdf package.
 */

let worker = null;
let booted = null;

function spawn() {
  if (worker) return worker;
  worker = new Worker("pyodide-worker.js");
  return worker;
}

window.Transport = {
  name: "pyodide",

  /*
   * The runtime and fontTools together are a sizeable download, so warming up
   * is worth reporting on. Once done, the worker stays alive: recalculating
   * with different thresholds costs nothing extra.
   */
  prepare(onStatus) {
    if (booted) return booted;
    const w = spawn();
    booted = new Promise((resolve, reject) => {
      const listen = (e) => {
        const msg = e.data || {};
        if (msg.type === "status") onStatus(msg.text);
        else if (msg.type === "ready") { w.removeEventListener("message", listen); resolve(); }
        else if (msg.type === "failed") {
          w.removeEventListener("message", listen);
          booted = null;
          reject(new Error(msg.message));
        }
      };
      w.addEventListener("message", listen);
      w.postMessage({ cmd: "boot" });
    });
    return booted;
  },

  analyze(buffer, fileName, opts, onEvent) {
    const w = spawn();
    return new Promise((resolve, reject) => {
      const listen = (e) => {
        const msg = e.data || {};
        if (msg.type === "event") {
          onEvent(JSON.parse(msg.line));
        } else if (msg.type === "finished") {
          w.removeEventListener("message", listen);
          resolve();
        } else if (msg.type === "failed") {
          w.removeEventListener("message", listen);
          reject(new Error(msg.message));
        }
      };
      w.addEventListener("message", listen);
      // The buffer is copied rather than transferred: the page still needs it
      // for the font preview and for recalculating with new thresholds.
      w.postMessage({ cmd: "analyze", buffer, fileName, opts });
    });
  },
};
