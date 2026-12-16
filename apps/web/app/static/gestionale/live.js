/* Giornata evento dal vivo: postazione, ritiro cibo, cassa, cruscotto. Nessuna libreria. */
(function () {
  "use strict";
  var TIMEOUT_MS = 8000;
  var root = document.getElementById("lv") || document.getElementById("lv-home");
  if (!root) return;

  var csrfMeta = document.querySelector('meta[name="csrf-token"]');
  var CSRF = csrfMeta ? csrfMeta.content : "";
  var API = root.dataset.api || "";
  var mode = root.dataset.mode || "";

  // ------------------------------------------------------------------ utilità
  function h(tag, props) {
    var el = document.createElement(tag);
    if (props) {
      Object.keys(props).forEach(function (k) {
        var v = props[k];
        if (v === null || v === undefined || v === false) return;
        if (k === "class") el.className = v;
        else if (k === "text") el.textContent = v;
        else if (k.slice(0, 2) === "on") el.addEventListener(k.slice(2), v);
        else el.setAttribute(k, v === true ? "" : v);
      });
    }
    for (var i = 2; i < arguments.length; i++) {
      var c = arguments[i];
      if (c === null || c === undefined || c === false) continue;
      el.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
    }
    return el;
  }
  function $(id) { return document.getElementById(id); }
  function hm(iso) {
    if (!iso) return "";
    var d = new Date(iso);
    return isNaN(d) ? "" : d.toLocaleTimeString("it-IT", { hour: "2-digit", minute: "2-digit" });
  }
  function euro(cents) {
    return (cents / 100).toLocaleString("it-IT", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " €";
  }
  function vibrate(p) { try { if (navigator.vibrate) navigator.vibrate(p); } catch (e) { /* ignora */ } }
  function store(key, value) {
    try {
      if (value === undefined) return localStorage.getItem(key);
      localStorage.setItem(key, value);
    } catch (e) { /* ignora */ }
    return null;
  }

  function NetError() { this.net = true; }

  // fetch con timeout; ritorna {status, data}. Lancia NetError se la rete manca.
  async function request(method, url, params) {
    var ctrl = new AbortController();
    var timer = setTimeout(function () { ctrl.abort(); }, TIMEOUT_MS);
    try {
      var opts = { method: method, signal: ctrl.signal, credentials: "same-origin", headers: { "x-csrf-token": CSRF, Accept: "application/json" } };
      if (method === "GET" && params) {
        url += (url.indexOf("?") < 0 ? "?" : "&") + new URLSearchParams(params).toString();
      } else if (params) {
        opts.body = new URLSearchParams(params);
      }
      var res = await fetch(url, opts);
      var data = null;
      try { data = await res.json(); } catch (e) { data = null; }
      if (!data) {
        var msg = res.status === 403 ? "Non hai il permesso per questa operazione." : "Sessione scaduta o errore del server: ricarica la pagina.";
        data = { ok: false, error: msg };
      }
      return { status: res.status, data: data };
    } catch (e) {
      throw new NetError();
    } finally {
      clearTimeout(timer);
    }
  }

  var netBox = $("lv-net");
  function hideNet() { if (netBox) { netBox.hidden = true; netBox.innerHTML = ""; } }
  function showNet(retry) {
    if (!netBox) return;
    netBox.hidden = false;
    netBox.innerHTML = "";
    netBox.appendChild(h("span", { text: "Nessuna connessione — riprova" }));
    netBox.appendChild(h("button", { type: "button", class: "lv-btn", text: "Riprova", onclick: function () { hideNet(); retry(); } }));
    vibrate([200, 80, 200]);
  }

  // Esegue fn(); se la rete manca mostra l'avviso con "Riprova" (che rilancia fn).
  async function guarded(fn) {
    try {
      hideNet();
      return await fn();
    } catch (e) {
      if (e && e.net) { showNet(function () { guarded(fn); }); return null; }
      throw e;
    }
  }

  var flashEl = $("lv-flash");
  var flashTimer = null;
  function flash(kind, title, sub, ms) {
    if (!flashEl) return;
    clearTimeout(flashTimer);
    flashEl.className = "lv-flash " + kind;
    flashEl.innerHTML = "";
    flashEl.appendChild(document.createTextNode((kind === "ok" ? "✓ " : "✕ ") + title));
    if (sub) flashEl.appendChild(h("small", { text: sub }));
    flashEl.hidden = false;
    flashTimer = setTimeout(function () { flashEl.hidden = true; }, ms || (kind === "ok" ? 1000 : 1800));
  }

  // ------------------------------------------------------------------ home: ricorda l'ultima scelta
  if (root.id === "lv-home") {
    var evId = root.dataset.event;
    var lastKey = store("lv-last-" + evId);
    root.querySelectorAll(".lv-tile").forEach(function (a) {
      if (a.dataset.key === lastKey) a.classList.add("last");
      a.addEventListener("click", function () { store("lv-last-" + evId, a.dataset.key); });
    });
    return;
  }

  // ------------------------------------------------------------------ campo di ricerca comune
  var form = $("lv-form"), input = $("lv-q"), resultBox = $("lv-result"), undoBox = $("lv-undo"), histBox = $("lv-history");
  var scanner = null;
  var searchSeq = 0;
  var lastQuery = "";

  function looksLikeScan(text) {
    return /\/(pass|ordine)\/[A-Za-z0-9_-]{16,}/.test(text) || /^[A-Za-z0-9_-]{20,}$/.test(text);
  }

  function initScanner(onScanText) {
    var btn = $("lv-scan"), box = $("lv-video");
    if (!btn || !window.AmaroScanner) return;
    scanner = window.AmaroScanner.create({
      container: box,
      onScan: function (text) { vibrate(40); onScanText(text); },
      onState: function (s, msg) {
        btn.textContent = s === "on" ? "Chiudi fotocamera" : "Scansiona";
        if (s === "error") {
          box.hidden = false;
          box.innerHTML = "";
          box.appendChild(h("div", { class: "lv-video-msg", text: msg }));
        }
      },
    });
    btn.addEventListener("click", function () { scanner.toggle(); });
  }

  function focusInput() { if (input && !(scanner && scanner.isRunning())) input.focus(); }
  function resetField() { if (input) input.value = ""; lastQuery = ""; focusInput(); }

  // storico (ultime 10) in sessionStorage
  var histKey = "lv-hist-" + mode + "-" + (root.dataset.station || root.dataset.event || "");
  var history = [];
  try { history = JSON.parse(sessionStorage.getItem(histKey) || "[]"); } catch (e) { history = []; }
  function saveHist() { try { sessionStorage.setItem(histKey, JSON.stringify(history.slice(0, 10))); } catch (e) { /* ignora */ } }
  function renderHist(onUndo) {
    if (!histBox) return;
    histBox.innerHTML = "";
    if (!history.length) { histBox.appendChild(h("li", { class: "muted", text: "Ancora niente." })); return; }
    history.slice(0, 10).forEach(function (e) {
      histBox.appendChild(h("li", { class: e.undone ? "undone" : "" },
        h("span", null, h("span", { class: "when", text: hm(e.at) }), e.text),
        e.undone ? null : h("button", { type: "button", class: "lv-btn lv-btn-small", text: "Annulla", onclick: function () { onUndo(e); } })));
    });
  }
  function pushHist(entry) { history.unshift(entry); history = history.slice(0, 10); saveHist(); }

  var undoTimer = null;
  function showUndo(entry, onUndo) {
    if (!undoBox) return;
    clearTimeout(undoTimer);
    undoBox.hidden = false;
    undoBox.innerHTML = "";
    undoBox.appendChild(h("span", { text: entry.text }));
    undoBox.appendChild(h("button", { type: "button", class: "lv-btn", text: "Annulla", onclick: function () { undoBox.hidden = true; onUndo(entry); } }));
    undoTimer = setTimeout(function () { undoBox.hidden = true; }, 8000);
  }

  function wireInput(search, actOnEnter) {
    var debounce = null;
    input.addEventListener("input", function () {
      clearTimeout(debounce);
      var q = input.value.trim();
      if (q.length < 2) {
        if (!q) { resultBox.innerHTML = ""; lastQuery = ""; }
        return;
      }
      debounce = setTimeout(function () { search(q, false); }, 300);
    });
    form.addEventListener("submit", function (ev) {
      ev.preventDefault();
      clearTimeout(debounce);
      var q = input.value.trim();
      if (!q) return;
      if (q === lastQuery && actOnEnter && actOnEnter()) return; // secondo Invio = azione principale
      search(q, looksLikeScan(q));
    });
  }

  // ================================================================== POSTAZIONE
  if (mode === "station") {
    var stationId = root.dataset.station, stationKind = root.dataset.kind, stationLabel = root.dataset.label;
    var autoBox = $("lv-auto");
    var current = null; // card mostrata

    autoBox.checked = store("lv-auto") === "1";
    autoBox.addEventListener("change", function () { store("lv-auto", autoBox.checked ? "1" : "0"); focusInput(); });

    var setCounter = function (c) {
      if (!c) return;
      var box = $("lv-counter");
      box.innerHTML = "";
      box.appendChild(h("strong", { text: String(c.done) }));
      box.appendChild(document.createTextNode(" / " + c.due + (stationKind === "tempo" ? " passaggi" : " consegnati")));
    };

    var stationLine = function (s, isCur) {
      var txt, cls = "";
      if (!s.applies) { txt = "non spetta"; cls = "na"; }
      else if (s.complete) { txt = "✓ " + hm(s.at) + (s.due > 1 ? " (" + s.done + "/" + s.due + ")" : ""); cls = "done"; }
      else if (s.done > 0) { txt = s.done + "/" + s.due + " da completare"; }
      else { txt = "da fare" + (s.due > 1 ? " (" + s.due + ")" : ""); }
      return h("li", { class: cls + (isCur ? " cur" : "") }, h("span", { text: s.label }), h("span", { text: txt }));
    };

    var renderCard = function (card) {
      current = card;
      resultBox.innerHTML = "";
      var a = card.action || {};
      var tone = a.state === "ok" ? "s-ok" : (a.state === "non_pagato" ? "s-warn" : "s-bad");
      var box = h("div", { class: "lv-card " + tone });
      box.appendChild(h("div", { class: "lv-card-head" },
        h("div", { class: "lv-bib", text: card.bib || "–" }),
        h("div", null, h("div", { class: "lv-name", text: card.name }), card.team ? h("div", { class: "lv-team", text: card.team }) : null)));
      var badges = h("div", { class: "lv-badges" });
      card.choices.forEach(function (c) {
        badges.appendChild(h("span", { class: "lv-badge", text: (c.badge || c.label) + (c.group_kind === "qty" || c.qty > 1 ? " x" + c.qty : "") }));
      });
      var payTone = card.pay.tone === "ok" || card.pay.tone === "info" ? "ok" : (card.pay.tone === "bad" ? "bad" : "warn");
      badges.appendChild(h("span", { class: "lv-badge pay-" + payTone, text: card.pay.label }));
      if (card.elapsed) badges.appendChild(h("span", { class: "lv-badge", text: "Tempo " + card.elapsed }));
      box.appendChild(badges);
      if (card.intolerances) box.appendChild(h("div", { class: "lv-note", text: "Intolleranze: " + card.intolerances }));
      if (card.notes) box.appendChild(h("div", { class: "lv-note", text: "Note: " + card.notes }));

      if (card._error) box.appendChild(h("div", { class: "lv-banner bad", text: card._error }));
      else if (a.state === "gia_fatto") box.appendChild(h("div", { class: "lv-banner bad", text: "GIÀ FATTO alle " + (hm(a.at) || "?") }));
      else if (a.state === "non_spetta") box.appendChild(h("div", { class: "lv-banner muted", text: "NON SPETTA «" + stationLabel + "»" }));
      else if (a.state === "non_pagato") box.appendChild(h("div", { class: "lv-banner warn", text: "NON PAGATO — " + card.pay.label }));

      var actions = h("div", { class: "lv-actions" });
      var isTime = stationKind === "tempo";
      if (a.state === "ok") {
        var rest = a.remaining;
        if (rest > 1 && !isTime) {
          actions.appendChild(h("button", { type: "button", class: "lv-btn lv-btn-go", text: "Consegna tutti (" + rest + ")", onclick: function () { act(card, null, false); } }));
          actions.appendChild(h("button", { type: "button", class: "lv-btn", text: "+1 (" + (a.done + 1) + " di " + a.due + ")", onclick: function () { act(card, 1, false); } }));
        } else {
          actions.appendChild(h("button", { type: "button", class: "lv-btn lv-btn-go", text: isTime ? "Segna passaggio" : "Consegna " + stationLabel, onclick: function () { act(card, null, false); } }));
        }
      } else if (a.state === "non_pagato") {
        actions.appendChild(h("button", { type: "button", class: "lv-btn lv-btn-warn", text: "Consegna lo stesso", onclick: function () { act(card, null, true); } }));
      }
      if (a.done > 0 && a.state === "gia_fatto") {
        actions.appendChild(h("button", { type: "button", class: "lv-btn lv-btn-ghost", text: "Annulla consegna", onclick: function () { undo({ regId: card.id, qty: a.done, name: card.name, at: "" }); } }));
      }
      box.appendChild(actions);
      var list = h("ul", { class: "lv-stlist" });
      card.stations.forEach(function (s) { list.appendChild(stationLine(s, String(s.id) === stationId)); });
      box.appendChild(list);
      resultBox.appendChild(box);
    };

    var renderResults = function (results, q, fromScan) {
      resultBox.innerHTML = "";
      current = null;
      if (!results.length) {
        resultBox.appendChild(h("div", { class: "lv-empty", text: "Nessun iscritto trovato per «" + q + "»" }));
        if (fromScan) { flash("bad", "QR non riconosciuto", "Non è un pass di questo evento", 1500); vibrate([200, 80, 200]); }
        return;
      }
      if (results.length === 1) {
        renderCard(results[0]);
        if (autoBox.checked && fromScan && results[0].action.state === "ok") act(results[0], null, false);
        return;
      }
      var pick = h("div", { class: "lv-pick" });
      results.forEach(function (card) {
        var st = card.action ? card.action.state : "ok";
        var extra = st === "gia_fatto" ? " · già fatto" : (st === "non_spetta" ? " · non spetta" : "");
        pick.appendChild(h("button", { type: "button", class: "lv-pick-item", onclick: function () { renderCard(card); } },
          h("span", { class: "bib", text: card.bib || "–" }),
          h("span", null, h("span", { class: "nm", text: card.name }), h("br"),
            h("span", { class: "muted", text: card.choices.map(function (c) { return c.badge || c.label; }).join(" · ") + extra }))));
      });
      resultBox.appendChild(pick);
    };

    var search = async function (q, fromScan) {
      lastQuery = q;
      var seq = ++searchSeq;
      var out = await guarded(function () { return request("GET", API + "/cerca", { q: q, station: stationId }); });
      if (!out || seq !== searchSeq) return;
      if (!out.data.ok) {
        resultBox.innerHTML = "";
        resultBox.appendChild(h("div", { class: "lv-banner bad", text: out.data.error || "Errore" }));
        return;
      }
      setCounter(out.data.counter);
      renderResults(out.data.results, q, fromScan);
    };

    var act = async function (card, qty, force) {
      var expected = card.action ? card.action.done : "";
      var params = { station_id: stationId, registration_id: card.id, expected_done: expected };
      if (qty) params.quantity = qty;
      if (force) params.force = "1";
      var out = await guarded(function () { return request("POST", API + "/segna", params); });
      if (!out) return; // rete assente: nessun feedback verde
      var d = out.data;
      if (!d.ok) {
        vibrate([250, 80, 250]);
        flash("bad", d.error || "Errore", card.name, 1400);
        var c = d.card || card;
        c._error = d.error || "Errore";
        if (d.code === "gia_fatto" && d.at) c._error = "GIÀ FATTO alle " + hm(d.at);
        renderCard(c);
        return;
      }
      vibrate(90);
      var label = stationKind === "tempo" ? "Passaggio" : stationLabel + (d.added > 1 ? " x" + d.added : "");
      flash("ok", d.card.name, label + (d.forced ? " (senza pagamento)" : ""));
      setCounter(d.counter);
      var entry = { at: new Date().toISOString(), regId: d.card.id, qty: d.added, name: d.card.name, text: (d.card.bib ? "#" + d.card.bib + " " : "") + d.card.name + " · " + label, undone: false };
      pushHist(entry);
      renderHist(undo);
      showUndo(entry, undo);
      resultBox.innerHTML = "";
      current = null;
      resetField();
    };

    var undo = async function (e) {
      var out = await guarded(function () { return request("POST", API + "/annulla", { station_id: stationId, registration_id: e.regId, quantity: e.qty || "" }); });
      if (!out) return;
      if (!out.data.ok) { flash("bad", out.data.error || "Errore", "", 1500); return; }
      vibrate(60);
      setCounter(out.data.counter);
      flash("ok", "Annullato", e.name, 900);
      history.forEach(function (x) { if (x === e || (x.regId === e.regId && x.at === e.at)) x.undone = true; });
      saveHist();
      renderHist(undo);
      if (undoBox) undoBox.hidden = true;
      if (current && current.id === e.regId) search(lastQuery || input.value.trim(), false);
    };

    wireInput(search, function () {
      if (current && current.action && current.action.state === "ok") { act(current, null, false); return true; }
      return false;
    });
    initScanner(function (text) { input.value = text; search(text, true); });
    renderHist(undo);
    setInterval(function () {
      if (document.hidden) return;
      request("GET", API + "/contatore", { station: stationId }).then(function (o) { if (o.data.ok) setCounter(o.data.counter); }).catch(function () { /* silenzioso */ });
    }, 30000);
    focusInput();
    return;
  }

  // ================================================================== RITIRO CIBO
  if (mode === "cibo") {
    var curOrder = null;

    var renderOrder = function (o, errorMsg) {
      curOrder = o;
      resultBox.innerHTML = "";
      var tone = !o.paid || o.collected ? "s-bad" : "s-ok";
      var box = h("div", { class: "lv-card " + tone });
      box.appendChild(h("div", { class: "lv-card-head" },
        h("div", { class: "lv-bib", text: o.code }),
        h("div", null, h("div", { class: "lv-name", text: o.buyer || "Ordine " + (o.channel === "cassa" ? "cassa" : "online") }),
          h("div", { class: "lv-team", text: o.total + (o.method ? " · " + o.method : "") }))));
      if (errorMsg) box.appendChild(h("div", { class: "lv-banner bad", text: errorMsg }));
      else if (!o.paid) box.appendChild(h("div", { class: "lv-banner bad", text: "NON PAGATO — " + (o.status_label || o.status) }));
      else if (o.collected) box.appendChild(h("div", { class: "lv-banner bad", text: "GIÀ RITIRATO alle " + (hm(o.collected_at) || "?") }));
      var list = h("ul", { class: "lv-stlist" });
      o.items.forEach(function (i) {
        var rest = i.qty - i.delivered;
        list.appendChild(h("li", { class: i.complete ? "done" : "" },
          h("span", { text: i.qty + " × " + i.name }),
          h("span", { text: i.complete ? "✓ consegnato" : (i.delivered ? i.delivered + "/" + i.qty : "da consegnare") })));
        if (o.paid && !i.complete) {
          var row = h("div", { class: "lv-actions-row" });
          row.appendChild(h("button", { type: "button", class: "lv-btn", text: "Consegna " + (rest > 1 ? "tutti (" + rest + ")" : "riga"), onclick: function () { deliver(o, i.id, null, i.delivered); } }));
          if (rest > 1) row.appendChild(h("button", { type: "button", class: "lv-btn", text: "+1", onclick: function () { deliver(o, i.id, 1, i.delivered); } }));
          list.appendChild(h("li", { class: "na" }, row));
        }
      });
      box.appendChild(list);
      var actions = h("div", { class: "lv-actions" });
      if (o.paid && !o.collected) actions.appendChild(h("button", { type: "button", class: "lv-btn lv-btn-go", text: "Consegna tutto", onclick: function () { deliver(o, null, null, o.delivered_total); } }));
      if (o.paid && o.delivered_total > 0) actions.appendChild(h("button", { type: "button", class: "lv-btn lv-btn-ghost", text: "Annulla consegna", onclick: function () { undoOrder({ orderId: o.id, code: o.code, at: "" }); } }));
      box.appendChild(actions);
      resultBox.appendChild(box);
    };

    var searchOrder = async function (q, fromScan) {
      lastQuery = q;
      var seq = ++searchSeq;
      var out = await guarded(function () { return request("GET", API + "/ordine", { q: q }); });
      if (!out || seq !== searchSeq) return;
      if (!out.data.ok) {
        resultBox.innerHTML = "";
        resultBox.appendChild(h("div", { class: "lv-banner bad", text: out.data.error || "Errore" }));
        return;
      }
      if (!out.data.found) {
        curOrder = null;
        resultBox.innerHTML = "";
        resultBox.appendChild(h("div", { class: "lv-empty", text: "Nessun ordine con «" + q + "»" }));
        if (fromScan) { flash("bad", "QR non riconosciuto", "", 1500); vibrate([200, 80, 200]); }
        return;
      }
      renderOrder(out.data.order);
    };

    var deliver = async function (o, itemId, qty, expected) {
      var params = { order_id: o.id, expected_delivered: expected };
      if (itemId) params.item_id = itemId;
      if (qty) params.quantity = qty;
      var out = await guarded(function () { return request("POST", API + "/consegna", params); });
      if (!out) return;
      var d = out.data;
      if (!d.ok) {
        vibrate([250, 80, 250]);
        flash("bad", d.error || "Errore", "Ordine " + o.code, 1400);
        var err = d.error || "Errore";
        if (d.code === "gia_fatto" && d.at) err = "GIÀ RITIRATO alle " + hm(d.at);
        renderOrder(d.order || o, err);
        return;
      }
      vibrate(90);
      flash("ok", "Ordine " + o.code, d.added + (d.added === 1 ? " pezzo consegnato" : " pezzi consegnati"));
      var entry = { at: new Date().toISOString(), orderId: o.id, itemId: itemId || null, code: o.code, text: o.code + (o.buyer ? " · " + o.buyer : "") + " · " + d.added + " pz", undone: false };
      pushHist(entry);
      renderHist(undoOrder);
      showUndo(entry, undoOrder);
      resultBox.innerHTML = "";
      curOrder = null;
      resetField();
    };

    var undoOrder = async function (e) {
      var params = { order_id: e.orderId };
      if (e.itemId) params.item_id = e.itemId;
      var out = await guarded(function () { return request("POST", API + "/consegna-annulla", params); });
      if (!out) return;
      if (!out.data.ok) { flash("bad", out.data.error || "Errore", "", 1500); return; }
      vibrate(60);
      flash("ok", "Annullato", e.code || "", 900);
      history.forEach(function (x) { if (x === e || (x.orderId === e.orderId && x.at === e.at)) x.undone = true; });
      saveHist();
      renderHist(undoOrder);
      if (undoBox) undoBox.hidden = true;
      renderOrder(out.data.order);
    };

    wireInput(searchOrder, function () {
      if (curOrder && curOrder.paid && !curOrder.collected) { deliver(curOrder, null, null, curOrder.delivered_total); return true; }
      return false;
    });
    initScanner(function (text) { input.value = text; searchOrder(text, true); });
    renderHist(undoOrder);
    focusInput();
    return;
  }

  // ================================================================== CASSA
  if (mode === "cassa") {
    var cart = {}; // id -> {name, price, qty}
    var method = "contanti";
    var newRef = function () { return String(Date.now()) + "-" + Math.random().toString(36).slice(2, 8); };
    var clientRef = newRef();
    var methodBtns = document.querySelectorAll(".cassa-method");
    var payBtn = $("cassa-pay");
    methodBtns.forEach(function (b) { b.classList.toggle("on", b.dataset.method === method); });

    var total = function () { return Object.keys(cart).reduce(function (s, k) { return s + cart[k].price * cart[k].qty; }, 0); };

    var updateChange = function () {
      $("cassa-cash").hidden = method !== "contanti";
      var raw = $("cassa-received").value.replace(",", ".").trim();
      var got = Math.round(parseFloat(raw) * 100);
      var el = $("cassa-change");
      if (!raw || isNaN(got) || !total()) { el.textContent = ""; return; }
      el.textContent = got >= total() ? "Resto " + euro(got - total()) : "Mancano " + euro(total() - got);
      el.style.color = got >= total() ? "" : "var(--bad)";
    };

    var renderCart = function () {
      var lines = $("cassa-lines");
      lines.innerHTML = "";
      var ids = Object.keys(cart);
      if (!ids.length) lines.appendChild(h("p", { class: "muted", text: "Tocca i prodotti per comporre l'ordine." }));
      ids.forEach(function (id) {
        var l = cart[id];
        lines.appendChild(h("div", { class: "cassa-line" },
          h("span", { class: "nm", text: l.name }),
          h("button", { type: "button", class: "lv-btn", text: "−", "aria-label": "Uno in meno", onclick: function () { change(id, -1); } }),
          h("strong", { text: String(l.qty) }),
          h("button", { type: "button", class: "lv-btn", text: "+", "aria-label": "Uno in più", onclick: function () { change(id, 1); } }),
          h("span", { text: euro(l.price * l.qty) })));
      });
      document.querySelectorAll(".cassa-prod").forEach(function (b) {
        var q = cart[b.dataset.id] ? cart[b.dataset.id].qty : 0;
        var badge = b.querySelector(".cassa-qty");
        badge.hidden = !q;
        badge.textContent = q;
      });
      $("cassa-total").textContent = euro(total());
      payBtn.disabled = !ids.length;
      updateChange();
    };

    var change = function (id, delta) {
      var l = cart[id];
      if (!l) return;
      var btn = document.querySelector('.cassa-prod[data-id="' + id + '"]');
      var left = btn && btn.dataset.left !== undefined ? parseInt(btn.dataset.left, 10) : null;
      if (delta > 0 && left !== null && l.qty >= left) { flash("bad", "Scorta finita", l.name, 900); return; }
      l.qty += delta;
      if (l.qty <= 0) delete cart[id];
      renderCart();
    };

    document.querySelectorAll(".cassa-prod").forEach(function (b) {
      b.addEventListener("click", function () {
        var id = b.dataset.id;
        if (!cart[id]) cart[id] = { name: b.dataset.name, price: parseInt(b.dataset.price, 10), qty: 0 };
        change(id, 1);
        vibrate(20);
      });
    });
    $("cassa-received").addEventListener("input", updateChange);
    methodBtns.forEach(function (b) {
      b.addEventListener("click", function () {
        method = b.dataset.method;
        methodBtns.forEach(function (x) { x.classList.toggle("on", x === b); });
        updateChange();
      });
    });
    $("cassa-clear").addEventListener("click", function () { cart = {}; renderCart(); });

    var newOrder = function () {
      cart = {};
      clientRef = newRef();
      $("cassa-received").value = "";
      $("cassa-buyer").value = "";
      $("cassa-done").hidden = true;
      $("cassa-main").hidden = false;
      renderCart();
      window.scrollTo(0, 0);
    };

    payBtn.addEventListener("click", async function () {
      payBtn.disabled = true;
      var payload = {};
      Object.keys(cart).forEach(function (k) { payload[k] = cart[k].qty; });
      var params = {
        cart: JSON.stringify(payload), method: method, client_ref: clientRef,
        deliver: $("cassa-deliver").checked ? "1" : "0", buyer_name: $("cassa-buyer").value.trim(),
      };
      var out = await guarded(function () { return request("POST", API + "/cassa", params); });
      if (!out) { payBtn.disabled = false; return; } // niente verde se la rete manca
      var d = out.data;
      if (!d.ok) {
        payBtn.disabled = false;
        vibrate([250, 80, 250]);
        flash("bad", d.error || "Errore", "", 2200);
        return;
      }
      vibrate(120);
      flash("ok", "Incassato " + euro(d.total_cents), d.order.collected ? "Consegnato" : "Codice " + d.code);
      var done = $("cassa-done");
      done.innerHTML = "";
      var box = h("div", { class: "lv-card s-ok" },
        h("div", { class: "lv-name", text: "Incassato " + euro(d.total_cents) }),
        h("p", { text: d.order.items.map(function (i) { return i.qty + " × " + i.name; }).join(", ") }));
      if (d.order.collected) {
        box.appendChild(h("div", { class: "lv-banner muted", text: "Già consegnato al cliente" }));
      } else {
        box.appendChild(h("p", { text: "Da ritirare con questo codice o QR:" }));
        box.appendChild(h("div", { class: "cassa-code", text: d.code }));
        var qr = h("div", { class: "cassa-qr" });
        qr.innerHTML = d.qr || ""; // SVG generato dal nostro server
        box.appendChild(qr);
      }
      box.appendChild(h("button", { type: "button", class: "lv-btn lv-btn-go", text: "Nuovo ordine", onclick: newOrder }));
      done.appendChild(box);
      done.hidden = false;
      $("cassa-main").hidden = true;
    });
    renderCart();
    return;
  }

  // ================================================================== CRUSCOTTO
  if (mode === "cruscotto") {
    var body = $("cruscotto-body");
    var refresh = async function () {
      if (document.hidden) return;
      try {
        var ctrl = new AbortController();
        var t = setTimeout(function () { ctrl.abort(); }, TIMEOUT_MS);
        var res = await fetch(root.dataset.fragment, { credentials: "same-origin", signal: ctrl.signal });
        clearTimeout(t);
        if (!res.ok) throw new Error("http");
        body.innerHTML = await res.text();
        hideNet();
        $("lv-refresh").textContent = "Aggiornato alle " + new Date().toLocaleTimeString("it-IT");
      } catch (e) {
        showNet(refresh);
      }
    };
    setInterval(refresh, 20000);
    document.addEventListener("visibilitychange", function () { if (!document.hidden) refresh(); });
  }
})();
