// Gestionale: foto (caricamento, copia link, eliminazione).
(function () {
  "use strict";
  var choice = document.querySelector("[data-album-choice]");
  var newFields = document.querySelectorAll("[data-new-album]");
  var newTitle = document.getElementById("f-new_album_title");
  function syncNew() {
    var isNew = choice && choice.value === "new";
    newFields.forEach(function (el) { el.hidden = !isNew; });
    if (newTitle) newTitle.required = !!isNew;
  }
  if (choice) { choice.addEventListener("change", syncNew); syncNew(); }

  var drop = document.querySelector("[data-drop]");
  var files = document.querySelector("[data-files]");
  var label = document.querySelector("[data-drop-label]");
  function showCount() {
    if (files && label && files.files.length) {
      label.textContent = files.files.length === 1 ? "1 foto pronta da caricare" : files.files.length + " foto pronte da caricare";
    }
  }
  if (drop && files) {
    ["dragenter", "dragover"].forEach(function (n) {
      drop.addEventListener(n, function (e) { e.preventDefault(); drop.classList.add("is-over"); });
    });
    ["dragleave", "drop"].forEach(function (n) {
      drop.addEventListener(n, function () { drop.classList.remove("is-over"); });
    });
    drop.addEventListener("drop", function (e) {
      e.preventDefault();
      if (e.dataTransfer && e.dataTransfer.files.length) { files.files = e.dataTransfer.files; showCount(); }
    });
    files.addEventListener("change", showCount);
  }

  var form = document.querySelector("[data-upload-form]");
  var submit = document.querySelector("[data-upload-submit]");
  if (form && submit) {
    form.addEventListener("submit", function () {
      submit.disabled = true;
      submit.textContent = "Caricamento in corso…";
    });
  }

  document.querySelectorAll("[data-delete-toggle]").forEach(function (box) {
    box.addEventListener("change", function () {
      var tile = box.closest("[data-photo-tile]");
      if (tile) tile.classList.toggle("is-deleting", box.checked);
    });
  });

  document.querySelectorAll("[data-copy-url]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var url = window.location.origin + btn.getAttribute("data-copy-url");
      var done = function () {
        var old = btn.textContent;
        btn.textContent = "Copiato";
        setTimeout(function () { btn.textContent = old; }, 1500);
      };
      if (navigator.clipboard) navigator.clipboard.writeText(url).then(done, function () { window.prompt("Copia il link:", url); });
      else window.prompt("Copia il link:", url);
    });
  });
})();
