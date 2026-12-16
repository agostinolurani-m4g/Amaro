/* Giornata evento: totale dinamico, stepper e certificato medico nel modulo d'iscrizione. */
(function () {
  function init() {
    var root = document.getElementById("gi-options");
    if (!root) return;
    var base = parseInt(root.dataset.base || "0", 10) || 0;
    var totalEl = document.getElementById("gi-total");
    var inputs = root.querySelectorAll("input[data-price]");

    function euro(c) {
      return "€ " + (c / 100).toFixed(2).replace(".", ",");
    }

    function selected() {
      var out = [];
      inputs.forEach(function (el) {
        var qty = 0;
        if (el.type === "number") qty = parseInt(el.value || "0", 10) || 0;
        else if (el.checked) qty = 1;
        if (qty > 0) out.push({ el: el, qty: qty });
      });
      return out;
    }

    function needsMedical(sel) {
      return sel.some(function (s) { return s.el.dataset.medical === "1"; });
    }

    function applyMedical(sel) {
      var need = needsMedical(sel);
      var own = document.getElementById("gi-medical-row");
      if (own) {
        own.hidden = !need;
        var f = own.querySelector("input");
        if (f) f.required = need;
      }
      var std = document.getElementById("medical_cert_row");
      var stdInput = document.getElementById("medical_certificate");
      if (std && stdInput && need) {
        std.removeAttribute("hidden");
        stdInput.required = true;
      }
    }

    function refresh() {
      var sel = selected();
      var sum = base;
      sel.forEach(function (s) {
        sum += (parseInt(s.el.dataset.price || "0", 10) || 0) * s.qty;
      });
      if (totalEl) totalEl.textContent = euro(sum);
      applyMedical(sel);
    }

    root.addEventListener("change", refresh);
    root.addEventListener("input", refresh);
    root.addEventListener("click", function (ev) {
      var btn = ev.target.closest && ev.target.closest(".gi-stepper__btn");
      if (!btn) return;
      var input = btn.parentNode.querySelector("input");
      var step = parseInt(btn.dataset.step, 10) || 0;
      var min = parseInt(input.min || "0", 10);
      var max = parseInt(input.max || "99", 10);
      var next = Math.min(max, Math.max(min, (parseInt(input.value || "0", 10) || 0) + step));
      input.value = next;
      refresh();
    });

    // il certificato medico "classico" ricalcola la visibilità: dopo di lui riapplichiamo la nostra
    var orig = window.__applyMedicalCertReg;
    if (typeof orig === "function") {
      window.__applyMedicalCertReg = function () {
        orig();
        applyMedical(selected());
      };
      var routeSel = document.getElementById("route_length");
      if (routeSel) routeSel.addEventListener("change", function () { setTimeout(refresh, 0); });
    }
    refresh();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
