/* Gestionale ASD — interazioni: briefing AI, assistente chat, form helper. */
(function () {
  "use strict";

  function esc(s) {
    return String(s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function inline(s) {
    return s
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>");
  }

  // Markdown minimale e sicuro (escape prima di tutto).
  function md(text) {
    var lines = esc(text || "").split(/\r?\n/);
    var html = [], list = null, table = null;
    function closeList() { if (list) { html.push("</" + list + ">"); list = null; } }
    function closeTable() { if (table) { html.push("</tbody></table>"); table = null; } }
    lines.forEach(function (raw) {
      var line = raw.trimEnd();
      var m;
      if (/^\s*\|.*\|\s*$/.test(line)) {
        closeList();
        var cells = line.trim().slice(1, -1).split("|").map(function (c) { return inline(c.trim()); });
        if (cells.every(function (c) { return /^:?-{2,}:?$/.test(c); })) return;
        if (!table) { html.push("<table><thead><tr><th>" + cells.join("</th><th>") + "</th></tr></thead><tbody>"); table = true; return; }
        html.push("<tr><td>" + cells.join("</td><td>") + "</td></tr>");
        return;
      }
      closeTable();
      if ((m = line.match(/^(#{1,4})\s+(.*)$/))) { closeList(); html.push("<h3>" + inline(m[2]) + "</h3>"); return; }
      if ((m = line.match(/^\s*[-*•]\s+(.*)$/))) {
        if (list !== "ul") { closeList(); html.push("<ul>"); list = "ul"; }
        html.push("<li>" + inline(m[1]) + "</li>"); return;
      }
      if ((m = line.match(/^\s*\d+[.)]\s+(.*)$/))) {
        if (list !== "ol") { closeList(); html.push("<ol>"); list = "ol"; }
        html.push("<li>" + inline(m[1]) + "</li>"); return;
      }
      closeList();
      if (line.trim()) html.push("<p>" + inline(line) + "</p>");
    });
    closeList(); closeTable();
    return html.join("");
  }

  function postJSON(url, body) {
    return fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      body: JSON.stringify(body || {}),
    }).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (data) {
        if (!res.ok) throw new Error(data.error || "Errore " + res.status);
        return data;
      });
    });
  }

  // Briefing in dashboard
  var briefBtn = document.querySelector("[data-briefing]");
  if (briefBtn) {
    var out = document.querySelector("[data-briefing-out]");
    briefBtn.addEventListener("click", function () {
      briefBtn.disabled = true;
      out.innerHTML = '<p class="g-loading">Sto analizzando soci, eventi, cassa e scadenze</p>';
      postJSON("/gestionale/api/briefing")
        .then(function (d) { out.innerHTML = md(d.text); })
        .catch(function (e) { out.innerHTML = '<p class="g-out">' + esc(e.message) + "</p>"; })
        .finally(function () { briefBtn.disabled = false; });
    });
  }

  // Assistente chat
  var chat = document.querySelector("[data-chat]");
  if (chat) {
    var log = chat.querySelector("[data-chat-log]");
    var form = chat.querySelector("[data-chat-form]");
    var input = form.querySelector("textarea");
    var KEY = "gestionale-chat";
    var history = [];
    try { history = JSON.parse(sessionStorage.getItem(KEY) || "[]"); } catch (e) { history = []; }

    function add(role, content, extra) {
      var div = document.createElement("div");
      div.className = "g-msg g-msg--" + (role === "user" ? "user" : "ai") + (extra && extra.error ? " g-msg--error" : "");
      if (role === "user") div.textContent = content;
      else div.innerHTML = '<div class="g-md">' + (extra && extra.loading ? '<p class="g-loading">' + esc(content) + "</p>" : md(content)) + "</div>";
      if (extra && extra.tools && extra.tools.length) {
        var t = document.createElement("div");
        t.className = "g-msg__tools";
        t.textContent = "Dati consultati: " + Array.from(new Set(extra.tools)).join(", ").replace(/_/g, " ");
        div.appendChild(t);
      }
      log.appendChild(div);
      log.scrollTop = log.scrollHeight;
      return div;
    }
    function save() { try { sessionStorage.setItem(KEY, JSON.stringify(history.slice(-30))); } catch (e) {} }
    history.forEach(function (m) { add(m.role, m.content); });

    function send(text) {
      text = (text || "").trim();
      if (!text || chat.dataset.enabled !== "1") return;
      history.push({ role: "user", content: text });
      add("user", text);
      input.value = "";
      var wait = add("assistant", "Sto consultando i dati", { loading: true });
      form.querySelector("button").disabled = true;
      postJSON("/gestionale/api/assistente", { messages: history })
        .then(function (d) {
          wait.remove();
          history.push({ role: "assistant", content: d.reply });
          add("assistant", d.reply, { tools: d.tools });
          save();
        })
        .catch(function (e) {
          wait.remove();
          history.pop();
          add("assistant", e.message, { error: true });
        })
        .finally(function () { form.querySelector("button").disabled = false; input.focus(); });
    }

    form.addEventListener("submit", function (e) { e.preventDefault(); send(input.value); });
    input.addEventListener("keydown", function (e) {
      if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(input.value); }
    });
    chat.querySelectorAll(".g-chip").forEach(function (b) {
      b.addEventListener("click", function () { send(b.textContent); });
    });
    var reset = document.querySelector("[data-chat-reset]");
    if (reset) reset.addEventListener("click", function () {
      history = []; save();
      log.querySelectorAll(".g-msg").forEach(function (m, i) { if (i > 0) m.remove(); });
    });
    var q = new URLSearchParams(location.search).get("q");
    if (q) {
      // Precompila soltanto: un link esterno non deve far partire richieste all'AI.
      window.history.replaceState(null, "", location.pathname);
      input.value = q;
      input.focus();
    }
  }

  // Prima nota: mostra solo le categorie del tipo scelto
  var ledger = document.querySelector("[data-ledger-form]");
  if (ledger) {
    var kind = ledger.querySelector("[data-kind]");
    var cats = ledger.querySelector("[data-cats]");
    function sync() {
      cats.querySelectorAll("optgroup").forEach(function (g) {
        var on = g.dataset.for === kind.value;
        g.hidden = !on; g.disabled = !on;
      });
      var sel = cats.selectedOptions[0];
      if (sel && sel.parentElement.tagName === "OPTGROUP" && sel.parentElement.disabled) cats.value = "";
    }
    kind.addEventListener("change", sync); sync();
  }

  // Scrittura: placeholder per tipo + stato "occupato"
  var wform = document.querySelector("[data-writing-form]");
  if (wform) {
    var wk = wform.querySelector("[data-writing-kind]");
    var wb = wform.querySelector("[data-writing-brief]");
    wk.addEventListener("change", function () { wb.placeholder = wk.selectedOptions[0].dataset.placeholder || ""; });
    wform.addEventListener("submit", function () {
      var b = wform.querySelector("button[type=submit]");
      b.disabled = true; b.textContent = b.dataset.busyLabel || "Attendi…";
    });
  }

  // Copia testo
  var copyBtn = document.querySelector("[data-copy]");
  if (copyBtn) copyBtn.addEventListener("click", function () {
    var src = document.querySelector("[data-copy-source]");
    navigator.clipboard.writeText(src.value).then(function () {
      copyBtn.textContent = "Copiato ✓";
      setTimeout(function () { copyBtn.textContent = "Copia testo"; }, 1500);
    });
  });
})();
