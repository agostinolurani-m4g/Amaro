/* Giornata evento: pagina ordine. Ricorda l'ordine nel browser e aggiorna lo stato se in attesa. */
(function () {
  function init() {
    var root = document.getElementById("gi-order");
    if (!root) return;
    var slug = root.dataset.slug;
    var token = root.dataset.token;
    var key = "amaro_orders_" + slug;

    try {
      var list = JSON.parse(localStorage.getItem(key) || "[]").filter(function (o) { return o.token !== token; });
      list.unshift({ token: token, code: root.dataset.code, total: root.dataset.total, ts: Date.now() });
      localStorage.setItem(key, JSON.stringify(list.slice(0, 10)));
    } catch (e) {}

    if (root.dataset.status !== "pending") return;
    var url = "/eventi/" + encodeURIComponent(slug) + "/ordine/" + encodeURIComponent(token) + "/stato";
    var timer = setInterval(function () {
      fetch(url, { cache: "no-store" })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (data) {
          if (data && data.status && data.status !== "pending") {
            clearInterval(timer);
            location.href = location.pathname;
          }
        })
        .catch(function () {});
    }, 5000);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
