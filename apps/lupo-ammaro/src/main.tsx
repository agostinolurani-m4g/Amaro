// tema e stili per primi: il tema va applicato prima del primo disegno, i CSS di pagina vengono dopo
import "./lib/theme";
import "./styles/global.css";
import "./styles/training.css";
import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import { isTauri } from "./lib/runtime";

ReactDOM.createRoot(document.getElementById("root") as HTMLElement).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);

// Solo sul web: nell'app desktop i file sono già dentro il programma e, dopo un aggiornamento,
// la cache offline mostrerebbe la pagina vecchia (finestra nera, vedi src-tauri/src/web_cache.rs).
if (import.meta.env.PROD && !isTauri() && "serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    void navigator.serviceWorker.register(`${import.meta.env.BASE_URL}sw.js`).catch(() => undefined);
  });
}
