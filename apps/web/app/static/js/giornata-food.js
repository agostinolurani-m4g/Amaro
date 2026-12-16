/* Giornata evento: carrello della pagina "Ordina online" e ordini recenti dal browser. */
(function () {
  function euro(c) {
    return "€ " + (c / 100).toFixed(2).replace(".", ",");
  }

  function initCart() {
    var form = document.getElementById("gi-food");
    if (!form) return;
    var inputs = form.querySelectorAll("input[data-price]");
    var totalEl = document.getElementById("gi-total");
    var submit = document.getElementById("gi-food-submit");
    function refresh() {
      var sum = 0;
      inputs.forEach(function (el) {
        sum += (parseInt(el.dataset.price, 10) || 0) * (parseInt(el.value || "0", 10) || 0);
      });
      if (totalEl) totalEl.textContent = euro(sum);
      if (submit) submit.disabled = sum <= 0;
    }
    form.addEventListener("click", function (ev) {
      var btn = ev.target.closest && ev.target.closest(".gi-stepper__btn");
      if (!btn) return;
      var input = btn.parentNode.querySelector("input");
      var step = parseInt(btn.dataset.step, 10) || 0;
      var min = parseInt(input.min || "0", 10);
      var max = parseInt(input.max || "30", 10);
      input.value = Math.min(max, Math.max(min, (parseInt(input.value || "0", 10) || 0) + step));
      refresh();
    });
    form.addEventListener("input", refresh);
    refresh();
  }

  function initOrders() {
    var box = document.getElementById("gi-myorders");
    if (!box) return;
    var slug = box.dataset.slug;
    var list = [];
    try {
      list = JSON.parse(localStorage.getItem("amaro_orders_" + slug) || "[]");
    } catch (e) {}
    if (!list.length) return;
    var ul = document.getElementById("gi-myorders-list");
    list.forEach(function (o) {
      var li = document.createElement("li");
      var a = document.createElement("a");
      a.className = "link";
      a.href = "/eventi/" + encodeURIComponent(slug) + "/ordine/" + encodeURIComponent(o.token);
      a.textContent = "Ordine " + o.code;
      li.appendChild(a);
      if (o.total) li.appendChild(document.createTextNode(" · " + o.total));
      ul.appendChild(li);
    });
    box.hidden = false;
  }

  function init() {
    initCart();
    initOrders();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
