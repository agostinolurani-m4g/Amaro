// Gestionale: piccoli comportamenti condivisi (nessuna dipendenza).
(function () {
  "use strict";

  // Menu laterale su telefono
  document.addEventListener("click", function (event) {
    var toggle = event.target.closest("[data-nav-toggle]");
    if (toggle) {
      document.body.classList.toggle("nav-open");
      return;
    }
    if (document.body.classList.contains("nav-open") && !event.target.closest(".g-sidebar")) {
      document.body.classList.remove("nav-open");
    }
  });

  // Conferma prima di azioni distruttive: <form data-confirm="Eliminare?"> o <button data-confirm>
  document.addEventListener("submit", function (event) {
    var form = event.target;
    var submitter = event.submitter;
    var message = (submitter && submitter.getAttribute("data-confirm")) || form.getAttribute("data-confirm");
    if (message && !window.confirm(message)) {
      event.preventDefault();
      return;
    }
    // niente doppio invio
    if (form.dataset.submitted === "1" && !form.hasAttribute("data-allow-resubmit")) {
      event.preventDefault();
      return;
    }
    if (form.method && form.method.toLowerCase() === "post") {
      form.dataset.submitted = "1";
      setTimeout(function () { form.dataset.submitted = ""; }, 4000);
    }
  });

  // Select che inviano subito il form (filtri, cambio società)
  document.addEventListener("change", function (event) {
    var el = event.target;
    if (el.matches("[data-autosubmit]")) {
      el.form && el.form.submit();
    }
    // Seleziona tutti: <input type=checkbox data-check-all="nome-campo">
    if (el.matches("[data-check-all]")) {
      var name = el.getAttribute("data-check-all");
      document.querySelectorAll('input[type=checkbox][name="' + name + '"]').forEach(function (box) {
        box.checked = el.checked;
      });
      updateSelectionCount(name);
    } else if (el.matches("input[type=checkbox][name]")) {
      updateSelectionCount(el.name);
    }
  });

  function updateSelectionCount(name) {
    var counter = document.querySelector('[data-selected-count="' + name + '"]');
    if (!counter) return;
    var n = document.querySelectorAll('input[type=checkbox][name="' + name + '"]:checked').length;
    counter.textContent = String(n);
  }

  // Copia negli appunti: <button data-copy="testo">
  document.addEventListener("click", function (event) {
    var btn = event.target.closest("[data-copy]");
    if (!btn) return;
    event.preventDefault();
    var text = btn.getAttribute("data-copy");
    if (navigator.clipboard) {
      navigator.clipboard.writeText(text).then(function () {
        var old = btn.textContent;
        btn.textContent = "Copiato";
        setTimeout(function () { btn.textContent = old; }, 1500);
      });
    }
  });

  // Mostra/nascondi blocchi in base a un checkbox: <div data-show-if="nome-checkbox">
  function syncShowIf() {
    document.querySelectorAll("[data-show-if]").forEach(function (block) {
      var box = document.querySelector('[name="' + block.getAttribute("data-show-if") + '"]');
      if (box) block.hidden = !box.checked;
    });
  }
  document.addEventListener("change", function (event) {
    if (event.target.matches("input[type=checkbox]")) syncShowIf();
  });
  syncShowIf();
})();
