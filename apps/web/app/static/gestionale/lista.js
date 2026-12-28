/* Lista staff da telefono: un tocco segna, un secondo tocco (con conferma) annulla. Nessuna libreria. */
(function () {
  "use strict";
  var root = document.getElementById("li");
  if (!root) return;
  var API = root.dataset.api + "/";
  var CSRF = (document.querySelector('meta[name="csrf-token"]') || {}).content || "";
  var METHODS = JSON.parse(root.dataset.methods || "[]");
  var CAN_CONFIRM = root.dataset.confirm === "1";
  var STORE = "li-" + root.dataset.event;
  var REFRESH_MS = 20000, IDLE_MS = 12000, CONFIRM_MS = 3500, TIMEOUT_MS = 10000;

  var data = { stations: [], people: [], presence: true, rev: "" };
  var byId = {};
  var view = { mode: "tutto", state: "", tag: "", q: "", only: 0 };
  var shown = [];        // id nell'ordine in cui sono a schermo
  var busy = 0, lastTouch = 0, sheetId = 0, confirming = null;

  // ---------------------------------------------------------------- utilità
  function $(id) { return document.getElementById(id); }
  function h(tag, props) {
    var el = document.createElement(tag), i, c;
    Object.keys(props || {}).forEach(function (k) {
      var v = props[k];
      if (v === null || v === undefined || v === false) return;
      if (k === "class") el.className = v;
      else if (k === "text") el.textContent = v;
      else if (k.slice(0, 2) === "on") el.addEventListener(k.slice(2), v);
      else el.setAttribute(k, v === true ? "" : v);
    });
    for (i = 2; i < arguments.length; i++) {
      c = arguments[i];
      if (c === null || c === undefined || c === false || c === "") continue;
      if (Array.isArray(c)) c.forEach(function (x) { if (x) el.appendChild(x); });
      else el.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
    }
    return el;
  }
  function euro(cents) {
    var whole = cents % 100 === 0;
    return (cents / 100).toLocaleString("it-IT", { minimumFractionDigits: whole ? 0 : 2, maximumFractionDigits: 2 }) + " €";
  }
  function plain(text) {
    return (text || "").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");
  }
  function buzz(p) { try { if (navigator.vibrate) navigator.vibrate(p); } catch (e) { /* ignora */ } }
  function km(m) { return m >= 1000 ? (m / 1000).toLocaleString("it-IT", { maximumFractionDigits: 1 }) + " km" : m + " m"; }

  async function call(method, path, params) {
    var ctrl = new AbortController();
    var timer = setTimeout(function () { ctrl.abort(); }, TIMEOUT_MS);
    var url = API + path;
    var opts = { method: method, signal: ctrl.signal, credentials: "same-origin", headers: { "x-csrf-token": CSRF, Accept: "application/json" } };
    if (method === "GET") { if (params) url += "?" + new URLSearchParams(params); }
    else opts.body = new URLSearchParams(params || {});
    var res;
    try { res = await fetch(url, opts); var body = await res.text(); }
    catch (e) { throw { net: true }; }
    finally { clearTimeout(timer); }
    try { return JSON.parse(body); }
    catch (e) { return { ok: false, error: res.status === 403 ? "Non hai il permesso per questa operazione." : "Sessione scaduta: ricarica la pagina." }; }
  }

  var netBox = $("li-net");
  function online() { netBox.hidden = true; }
  function offline(retry, reading) {
    netBox.innerHTML = "";
    netBox.appendChild(h("span", { text: reading ? "Manca la connessione." : "Non salvato: manca la connessione." }));
    netBox.appendChild(h("button", { type: "button", class: "lv-btn", text: "Riprova", onclick: function () { online(); retry(); } }));
    netBox.hidden = false;
    buzz([200, 80, 200]);
  }

  var toastTimer = null;
  function toast(text, kind) {
    var el = $("li-toast");
    clearTimeout(toastTimer);
    el.textContent = text;
    el.className = "li-toast " + (kind || "ok");
    el.hidden = false;
    toastTimer = setTimeout(function () { el.hidden = true; }, kind === "bad" ? 4000 : 1600);
  }

  // Azione verso il server: blocca il bottone, aggiorna la persona, gestisce rete ed errori.
  async function act(btn, path, params, done) {
    if (btn && btn.disabled) return null;
    if (btn) { btn.disabled = true; btn.classList.add("busy"); }
    busy++;
    lastTouch = Date.now();
    try {
      var out = await call("POST", path, params);
      online();
      if (out.row) update(out.row);
      if (out.ok) { buzz(40); if (done) done(out); }
      return out;
    } catch (e) {
      if (!e || !e.net) throw e;
      offline(function () { act(null, path, params, done); });
      return null;
    } finally {
      busy--;
      if (btn) { btn.disabled = false; btn.classList.remove("busy"); }
    }
  }

  // ---------------------------------------------------------------- dati
  function load(fresh) {
    data = fresh;
    byId = {};
    data.people.forEach(function (p) { p.key = plain(p.n + " " + p.team); byId[p.id] = p; });
  }
  function update(row) {
    row.key = plain(row.n + " " + row.team);
    var i = data.people.findIndex(function (p) { return p.id === row.id; });
    if (i >= 0) data.people[i] = row; else data.people.push(row);
    byId[row.id] = row;
    data.rev = "";
    redraw(row.id);
    drawChips();
  }
  async function refresh(first) {
    if (busy || (document.hidden && !first)) return;
    var before = lastTouch, out;
    try { out = await call("GET", "lista", data.rev ? { rev: data.rev } : null); } catch (e) {
      if (first) offline(function () { refresh(true); }, true);
      return;
    }
    if (!out.ok) { if (first) $("li-count").textContent = out.error; return; }
    if (first) online();
    if (out.same || busy || before !== lastTouch) return; // nel frattempo si è toccato qualcosa: al prossimo giro
    load(out);
    if (first) { restore(); drawModes(); }
    // sotto il dito di chi sta lavorando la lista non si sposta: si aggiornano solo le schede presenti
    if (first || Date.now() - lastTouch > IDLE_MS) draw();
    else { shown.forEach(redraw); drawChips(); }
  }

  // ---------------------------------------------------------------- modalità, filtri
  function station(id) { return data.stations.find(function (s) { return "s" + s.id === id; }); }
  function modes() {
    var list = [{ id: "tutto", label: "Tutto" }];
    if (data.presence) list.push({ id: "in", label: "Arrivato" });
    data.stations.forEach(function (s) { list.push({ id: "s" + s.id, label: s.label }); });
    list.push({ id: "soldi", label: "Pagamenti" });
    return list;
  }
  function applies(p, mode) {
    if (mode === "tutto" || mode === "soldi" || mode === "in") return true;
    return !!p.st[mode.slice(1)];
  }
  function isDone(p, mode) {
    if (mode === "in") return !!p.in;
    var s = p.st[mode.slice(1)];
    return !!s && s.done >= s.due;
  }
  function roleStation(role) { return data.stations.find(function (s) { return s.role === role; }); }
  function riding(p) {
    var a = roleStation("partenza"), b = roleStation("arrivo");
    return !!(a && b && p.st[a.id] && p.st[a.id].done && p.st[b.id] && !p.st[b.id].done);
  }
  var STATES = {
    arrivo: { label: "Non arrivati", test: function (p) { return !p.in; } },
    giro: { label: "In giro", test: riding },
    fare: { label: "Da fare", test: function (p) { return !isDone(p, view.mode); } },
    fatti: { label: "Fatti", test: function (p) { return isDone(p, view.mode); } },
    pagare: { label: "Da pagare", test: function (p) { return !p.ok; }, bad: true },
    meno: { label: "Pagato meno", test: function (p) { return p.got > 0 && p.miss > 0; }, bad: true },
    verifica: { label: "Da verificare", test: function (p) { return p.pay === "claimed"; }, bad: true },
    pagato: { label: "Pagati", test: function (p) { return p.pay === "paid"; } }
  };
  function statesFor(mode) {
    if (mode === "soldi") return ["pagare", "meno", "verifica", "pagato"];
    if (mode === "tutto") return ["arrivo", "pagare", "meno", "verifica", "giro"];
    return ["fare", "fatti", "pagare"];
  }
  function base() { // chi non è riuscito a pagare non è iscritto: si vede solo cercandolo o nei pagamenti
    return data.people.filter(function (p) { return applies(p, view.mode) && (p.pay !== "failed" || view.mode === "soldi"); });
  }
  function hasTag(p, tag) { return p.tags.some(function (t) { return t.k === tag; }); }
  function matches(p) {
    if (view.only) return p.id === view.only;
    if (view.q) {
      var words = plain(view.q).split(/\s+/).filter(Boolean);
      return p.bib === view.q.trim() || words.every(function (w) { return p.key.indexOf(w) >= 0; });
    }
    if (view.tag && !hasTag(p, view.tag)) return false;
    return !view.state || STATES[view.state].test(p);
  }

  function chip(label, count, on, cls, onclick) {
    return h("button", { type: "button", class: "li-chip" + (on ? " on" : "") + (cls ? " " + cls : ""), "aria-pressed": on ? "true" : "false", onclick: onclick },
      label, count === null ? null : h("b", { text: String(count) }));
  }
  function choose(change) {
    Object.keys(change).forEach(function (k) { view[k] = change[k]; });
    if (!("q" in change)) { view.q = ""; $("li-q").value = ""; }
    if (!("only" in change)) view.only = 0;
    lastTouch = 0;
    save();
    draw();
  }
  function drawModes() {
    var box = $("li-modes");
    box.innerHTML = "";
    modes().forEach(function (m) {
      box.appendChild(chip(m.label, null, view.mode === m.id, "mode", function () {
        choose({ mode: m.id, state: m.id === "soldi" ? "pagare" : m.id === "tutto" ? "" : "fare" });
        drawModes();
      }));
    });
    var on = box.querySelector(".on");
    if (on && box.scrollWidth > box.clientWidth) box.scrollLeft = on.offsetLeft - box.offsetLeft - 40;
  }
  function drawChips() {
    var people = base(), box = $("li-states"), tags = $("li-tags"), found = {}, order = [];
    box.innerHTML = "";
    box.appendChild(chip("Tutti", people.length, !view.state, "", function () { choose({ state: "" }); }));
    statesFor(view.mode).forEach(function (key) {
      if (key === "giro" && !(roleStation("partenza") && roleStation("arrivo"))) return;
      var n = people.filter(STATES[key].test).length;
      if (!n && view.state !== key && view.mode === "tutto") return; // filtri vuoti: solo ingombro
      box.appendChild(chip(STATES[key].label, n, view.state === key, STATES[key].bad && n ? "bad" : "", function () {
        choose({ state: view.state === key ? "" : key });
      }));
    });
    people.forEach(function (p) {
      p.tags.forEach(function (t) {
        if (!found[t.k]) { found[t.k] = { t: t.t, o: t.o, n: 0 }; order.push(t.k); }
        found[t.k].n += t.q;
      });
    });
    order.sort(function (a, b) { return found[a].o - found[b].o || found[a].t.localeCompare(found[b].t); });
    tags.innerHTML = "";
    tags.hidden = !order.length;
    order.forEach(function (k) {
      tags.appendChild(chip(found[k].t, found[k].n, view.tag === k, "tag", function () { choose({ tag: view.tag === k ? "" : k }); }));
    });
    drawCount();
  }
  function drawCount() {
    var people = base(), el = $("li-count"), text;
    if (view.mode === "tutto") {
      text = "Arrivati: " + people.filter(function (p) { return p.in; }).length + " su " + people.length;
    } else if (view.mode === "soldi") {
      var got = 0, miss = 0;
      people.forEach(function (p) { if (p.pay !== "failed") { got += p.got; miss += p.miss; } });
      text = "Incassati " + euro(got) + ", mancano " + euro(miss);
    } else if (view.mode === "in") {
      text = "Arrivati: " + people.filter(function (p) { return p.in; }).length + " su " + people.length;
    } else {
      var due = 0, done = 0, st = station(view.mode);
      people.forEach(function (p) { var s = p.st[view.mode.slice(1)]; due += s.due; done += Math.min(s.done, s.due); });
      text = (st ? st.label : "") + ": " + done + " su " + due;
    }
    el.textContent = text;
  }

  // ---------------------------------------------------------------- schede
  function actionButton(p, id, label, big) {
    var s = id === "in" ? { due: 1, done: p.in ? 1 : 0, at: p.in } : p.st[id.slice(1)];
    if (!s) return null;
    var done = s.done >= s.due, qty = s.due > 1 ? (s.done && !done ? " " + s.done + "/" + s.due : " ×" + s.due) : "";
    var btn = h("button", { type: "button", class: "li-act" + (done ? " done" : "") + (big ? " big" : ""), "aria-pressed": done ? "true" : "false" },
      h("span", { text: (done ? "✓ " : "") + label + qty }), done && s.at ? h("small", { text: s.at + (s.self ? " dal suo tel." : "") + (s.far ? ", a " + km(s.far) : "") }) : null);
    btn.addEventListener("click", function () { done ? askUndo(btn, p, id) : mark(btn, p, id, false); });
    return btn;
  }
  function askUndo(btn, p, id) {
    lastTouch = Date.now();
    if (confirming && confirming.btn === btn) {
      clearTimeout(confirming.timer);
      confirming = null;
      if (id === "in") act(btn, "presenza", { registration_id: p.id, on: 0 });
      else act(btn, "annulla", { registration_id: p.id, station_id: id.slice(1) }).then(function (out) { if (out && !out.ok) toast(out.error, "bad"); });
      return;
    }
    if (confirming) { clearTimeout(confirming.timer); redraw(confirming.pid); }
    btn.classList.add("ask");
    btn.innerHTML = "";
    btn.appendChild(h("span", { text: "Annullo?" }));
    confirming = { btn: btn, pid: p.id, timer: setTimeout(function () { confirming = null; redraw(p.id); }, CONFIRM_MS) };
  }
  function mark(btn, p, id, force) {
    if (id === "in") return act(btn, "presenza", { registration_id: p.id, on: 1 });
    var s = p.st[id.slice(1)];
    return act(btn, "segna", { registration_id: p.id, station_id: id.slice(1), expected_done: s ? s.done : 0, force: force ? 1 : 0 }).then(function (out) {
      if (!out || out.ok) return;
      if (out.can_force) openUnpaid(p.id, id);
      else { toast(out.error, "bad"); data.rev = ""; refresh(); }
    });
  }
  function payText(p) {
    if (p.pay === "claimed") return "Dice di aver pagato";
    if (p.got > 0 && p.miss > 0) return "Mancano " + euro(p.miss) + " su " + euro(p.miss + p.got);
    if (p.miss > 0 && p.pay !== "later" && p.pay !== "failed") return "Da pagare " + euro(p.miss);
    return p.payt;
  }
  function card(p) {
    var mode = view.mode, acts = [];
    if (mode === "tutto") {
      if (data.presence) acts.push(actionButton(p, "in", "Arrivato"));
      data.stations.forEach(function (s) { acts.push(actionButton(p, "s" + s.id, s.label)); });
    } else if (mode === "in") acts.push(actionButton(p, "in", "Arrivato", true));
    else if (mode !== "soldi") acts.push(actionButton(p, mode, (station(mode) || {}).label || "", true));
    var pay = h("button", { type: "button", class: "li-pay " + (p.tone || ""), text: payText(p), onclick: function () { openSheet(p.id); } });
    var sub = [p.team, p.time ? "Tempo " + p.time : ""].filter(Boolean).join(" · ");
    return h("article", { class: "li-card" + (p.ok ? "" : " due"), id: "li-p" + p.id },
      h("div", { class: "li-head" },
        h("button", { type: "button", class: "li-who", onclick: function () { openSheet(p.id); } },
          p.bib ? h("span", { class: "li-bib", text: p.bib }) : null,
          h("span", { class: "li-name" }, p.n, p.warn ? h("em", { text: "note", title: "Ci sono note o intolleranze" }) : null, sub ? h("small", { text: sub }) : null)),
        pay),
      p.tags.length ? h("div", { class: "li-tags" }, p.tags.map(function (t) { return h("span", { text: t.t + (t.q > 1 ? " ×" + t.q : "") }); })) : null,
      acts.length ? h("div", { class: "li-acts" + (acts.length === 1 ? " one" : "") }, acts) : null,
      mode === "soldi" && p.miss > 0 ? h("div", { class: "li-acts one" }, h("button", { type: "button", class: "li-act big", text: p.pay === "claimed" ? "Verifica" : "Incassa " + euro(p.miss), onclick: function () { openSheet(p.id); } })) : null
    );
  }
  function redraw(id) {
    var old = $("li-p" + id);
    if (old && byId[id]) old.replaceWith(card(byId[id]));
  }
  function draw() {
    if (confirming) { clearTimeout(confirming.timer); confirming = null; }
    var list = $("li-list"), pool = view.q || view.only ? data.people : base();
    var rows = pool.filter(matches), frag = document.createDocumentFragment();
    shown = rows.map(function (p) { return p.id; });
    if (view.only && byId[view.only]) frag.appendChild(h("button", { type: "button", class: "lv-btn lv-btn-small", text: "Torna alla lista", onclick: function () { choose({}); } }));
    rows.forEach(function (p) { frag.appendChild(card(p)); });
    if (!rows.length) frag.appendChild(h("div", { class: "lv-empty", text: view.q ? "Nessuno con questo nome." : data.people.length ? "Nessuno in questo filtro." : "Ancora nessun iscritto." }));
    list.innerHTML = "";
    list.appendChild(frag);
    drawChips();
  }

  // ---------------------------------------------------------------- pannello
  var overlay = $("li-overlay"), sheet = $("li-sheet"), opener = null;
  function showSheet() {
    if (overlay.hidden) opener = document.activeElement;
    overlay.hidden = false;
    document.body.style.overflow = "hidden";
    sheet.focus();
  }
  function closeSheet() {
    overlay.hidden = true;
    document.body.style.overflow = "";
    sheetId = 0;
    lastTouch = Date.now();
    if (opener && document.contains(opener)) opener.focus();
  }
  overlay.addEventListener("click", function (ev) { if (ev.target === overlay) closeSheet(); });
  document.addEventListener("keydown", function (ev) { if (ev.key === "Escape" && !overlay.hidden) closeSheet(); });

  function openUnpaid(id, action) {
    var p = byId[id];
    sheetId = 0;
    sheet.innerHTML = "";
    sheet.appendChild(h("h2", { text: p.n }));
    sheet.appendChild(h("p", { class: "lv-banner bad", text: p.pay === "claimed" ? "Dice di aver pagato, ma non è ancora verificato" : p.miss ? "Non ha pagato: mancano " + euro(p.miss) : "Non risulta pagato" }));
    sheet.appendChild(h("button", { type: "button", class: "lv-btn lv-btn-go", text: p.miss ? "Incassa " + euro(p.miss) : "Apri i pagamenti", onclick: function () { openSheet(id); } }));
    sheet.appendChild(h("button", { type: "button", class: "lv-btn", text: "Segna lo stesso, paga dopo", onclick: function (ev) {
      mark(ev.currentTarget, p, action, true).then(closeSheet);
    } }));
    sheet.appendChild(h("button", { type: "button", class: "lv-btn lv-btn-ghost", text: "Chiudi", onclick: closeSheet }));
    showSheet();
  }
  async function openSheet(id) {
    sheetId = id;
    sheet.innerHTML = "";
    sheet.appendChild(h("h2", { text: byId[id].n }));
    sheet.appendChild(h("p", { class: "muted", text: "Carico…" }));
    showSheet();
    try {
      var out = await call("GET", "scheda", { registration_id: id });
      online();
      if (sheetId !== id) return;
      if (out.ok) drawSheet(out.sheet); else { closeSheet(); toast(out.error, "bad"); }
    } catch (e) {
      if (!e || !e.net) throw e;
      closeSheet();
      offline(function () { openSheet(id); }, true);
    }
  }
  function payAct(btn, path, params, text) {
    act(btn, path, params, function (out) { toast(text); if (sheetId === out.sheet.id) drawSheet(out.sheet); }).then(function (out) {
      if (!out) { closeSheet(); return; }
      if (!out.ok) { toast(out.error, "bad"); if (out.sheet) drawSheet(out.sheet); }
    });
  }
  function drawSheet(s) {
    var box = document.createDocumentFragment();
    box.appendChild(h("div", { class: "li-sheet-top" }, h("h2", { text: s.name }), h("button", { type: "button", class: "lv-btn lv-btn-small", text: "Chiudi", onclick: closeSheet })));
    if (s.intolerances) box.appendChild(h("p", { class: "lv-note", text: "Intolleranze: " + s.intolerances }));
    if (s.notes) box.appendChild(h("p", { class: "lv-note", text: "Note: " + s.notes }));

    if (s.claim) {
      box.appendChild(h("div", { class: "li-claim" },
        h("p", {}, "Dice di aver pagato ", h("strong", { text: euro(s.claim.amount) }), " con " + s.claim.method + "."),
        CAN_CONFIRM ? h("p", { class: "small", text: "Controlla sul conto, poi:" }) : h("p", { class: "small", text: "Lo conferma chi vede il conto (segreteria o tesoreria)." }),
        CAN_CONFIRM ? h("div", { class: "lv-actions-row" },
          h("button", { type: "button", class: "lv-btn lv-btn-go", text: "Arrivati", onclick: function (ev) { payAct(ev.currentTarget, "pagamento-verifica", { registration_id: s.id, payment_id: s.claim.id, ok: 1 }, "Pagamento confermato"); } }),
          h("button", { type: "button", class: "lv-btn", text: "Non arrivati", onclick: function (ev) { payAct(ev.currentTarget, "pagamento-verifica", { registration_id: s.id, payment_id: s.claim.id, ok: 0 }, "Segnato come non arrivato"); } })) : null));
    }
    if (s.missing > 0) {
      var amount = h("input", { type: "text", inputmode: "decimal", id: "li-amount", value: (s.missing / 100).toLocaleString("it-IT", { useGrouping: false, minimumFractionDigits: s.missing % 100 ? 2 : 0 }), autocomplete: "off" });
      amount.addEventListener("focus", function () { amount.select(); });
      box.appendChild(h("div", { class: "li-take" },
        h("p", { class: "li-miss" }, "Mancano ", h("strong", { text: euro(s.missing) }), s.got ? " (ha già dato " + euro(s.got) + ")" : ""),
        h("label", { for: "li-amount", text: "Quanto ti dà? Cambialo se paga meno." }), h("div", { class: "li-amount" }, amount, h("span", { text: "€" })),
        h("p", { class: "li-label", text: "Tocca come paga e l'incasso è registrato" }),
        h("div", { class: "li-methods" }, METHODS.map(function (m) {
          return h("button", { type: "button", class: "lv-btn", text: m[1], onclick: function (ev) {
            payAct(ev.currentTarget, "pagamento", { registration_id: s.id, amount: amount.value, method: m[0], expected_got: s.got }, "Incasso registrato");
          } });
        }))));
    } else {
      box.appendChild(h("p", { class: "li-allpaid", text: s.total || s.got ? "Tutto pagato: " + euro(s.got || s.total) : "Niente da pagare" }));
    }
    if (s.payments.length) {
      box.appendChild(h("ul", { class: "li-pays" }, s.payments.map(function (p) {
        var undo = p.card ? null : h("button", { type: "button", class: "lv-btn lv-btn-small", text: "Annulla", onclick: function (ev) {
          var b = ev.currentTarget;
          if (!b.dataset.ask) { b.dataset.ask = "1"; b.textContent = "Sicuro?"; return; }
          payAct(b, "pagamento-annulla", { registration_id: s.id, payment_id: p.id }, "Incasso annullato");
        } });
        return h("li", {}, h("span", {}, h("strong", { text: euro(p.amount) }), " " + p.method, h("small", { text: [p.at, p.by].filter(Boolean).join(", ") })), undo);
      })));
    }
    box.appendChild(h("div", { class: "li-links" },
      s.phone ? h("a", { class: "lv-btn lv-btn-small", href: "tel:" + s.phone.replace(/\s/g, ""), text: "Chiama" }) : null,
      s.wa ? h("a", { class: "lv-btn lv-btn-small", href: s.wa, target: "_blank", rel: "noopener", text: s.wa_pay ? "WhatsApp: ricorda di pagare" : "WhatsApp" }) : null,
      root.dataset.scheda ? h("a", { class: "lv-btn lv-btn-small", href: root.dataset.scheda + s.id, text: "Scheda completa" }) : null));
    sheet.innerHTML = "";
    sheet.appendChild(box);
  }

  // ---------------------------------------------------------------- ricerca, QR, memoria
  var input = $("li-q"), typing = null;
  // la barra di ricerca resta in alto mentre si scorre: il primo risultato deve comparire subito sotto
  function toResults() {
    var gap = $("li-count").getBoundingClientRect().top - input.getBoundingClientRect().bottom - 8;
    if (gap < 0) window.scrollBy(0, gap);
  }
  input.addEventListener("input", function () {
    clearTimeout(typing);
    typing = setTimeout(function () { view.q = input.value; view.only = 0; draw(); toResults(); }, 120);
  });
  input.addEventListener("focus", function () { input.select(); });
  input.addEventListener("keydown", function (ev) { if (ev.key === "Enter") input.blur(); });

  var scanner = null, scanBtn = $("li-scan");
  async function scanned(text) {
    try {
      var out = await call("GET", "cerca", { q: text });
      if (!out.ok || !out.results.length) { toast("QR non riconosciuto per questo evento.", "bad"); buzz([200, 80, 200]); return; }
      var id = out.results[0].id;
      if (!byId[id]) load(await call("GET", "lista"));
      buzz(60);
      input.value = "";
      view.q = "";
      view.only = id;
      draw();
    } catch (e) { if (e && e.net) toast("Manca la connessione.", "bad"); else throw e; }
  }
  scanBtn.addEventListener("click", function () {
    if (!scanner) {
      scanner = window.AmaroScanner.create({
        container: $("li-video"),
        onScan: scanned,
        onState: function (state, message) {
          scanBtn.textContent = state === "on" ? "Chiudi" : "QR";
          if (state === "error") toast(message, "bad");
        }
      });
    }
    scanner.toggle();
  });

  function save() { try { localStorage.setItem(STORE, JSON.stringify({ mode: view.mode, state: view.state, tag: view.tag })); } catch (e) { /* ignora */ } }
  function restore() {
    var open = parseInt(new URLSearchParams(location.search).get("apri") || "0", 10);
    try {
      var old = JSON.parse(localStorage.getItem(STORE) || "{}");
      if (old.mode && modes().some(function (m) { return m.id === old.mode; })) {
        view.mode = old.mode;
        if (statesFor(view.mode).indexOf(old.state) >= 0) view.state = old.state;
        if (old.tag && data.people.some(function (p) { return hasTag(p, old.tag); })) view.tag = old.tag;
      }
    } catch (e) { /* ignora */ }
    if (open && byId[open]) {
      view.only = open;
      if (!applies(byId[open], view.mode)) { view.mode = "tutto"; view.state = ""; }
      history.replaceState(null, "", location.pathname);
      if (byId[open].miss) openSheet(open);
    }
  }

  document.addEventListener("touchstart", function () { lastTouch = Date.now(); }, { passive: true });
  document.addEventListener("visibilitychange", function () { if (!document.hidden) refresh(); });
  setInterval(function () { if (overlay.hidden && !confirming) refresh(); }, REFRESH_MS);
  refresh(true);
})();
