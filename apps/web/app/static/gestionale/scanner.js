/* Lettore QR con la fotocamera posteriore.
 * Usa BarcodeDetector se il browser lo ha (Chrome Android), altrimenti jsQR (caricato solo
 * quando serve, dal nostro static). window.AmaroScanner.create({container, onScan, onState}).
 */
(function () {
  "use strict";
  var JSQR_SRC = "/static/gestionale/vendor/jsQR.js?v=1";
  var DEDUP_MS = 3000;
  var jsqrPromise = null;

  function loadJsQR() {
    if (window.jsQR) return Promise.resolve(window.jsQR);
    if (!jsqrPromise) {
      jsqrPromise = new Promise(function (resolve, reject) {
        var s = document.createElement("script");
        s.src = JSQR_SRC;
        s.onload = function () { resolve(window.jsQR); };
        s.onerror = function () { jsqrPromise = null; reject(new Error("jsQR non caricato")); };
        document.head.appendChild(s);
      });
    }
    return jsqrPromise;
  }

  function create(opts) {
    var container = opts.container;
    var video = null, stream = null, running = false, timer = null;
    var detector = null, canvas = null, ctx2d = null;
    var last = { text: "", at: 0 };

    function state(s, msg) { if (opts.onState) opts.onState(s, msg || ""); }

    function emit(text) {
      var now = Date.now();
      if (!text || (text === last.text && now - last.at < DEDUP_MS)) return;
      last = { text: text, at: now };
      if (opts.onScan) opts.onScan(text);
    }

    async function tick() {
      if (!running) return;
      try {
        if (video.readyState >= 2 && video.videoWidth) {
          if (detector) {
            var codes = await detector.detect(video);
            if (codes && codes.length) emit(codes[0].rawValue);
          } else if (window.jsQR) {
            var w = video.videoWidth, h = video.videoHeight;
            var scale = Math.min(1, 640 / w);
            canvas.width = Math.round(w * scale);
            canvas.height = Math.round(h * scale);
            ctx2d.drawImage(video, 0, 0, canvas.width, canvas.height);
            var img = ctx2d.getImageData(0, 0, canvas.width, canvas.height);
            var res = window.jsQR(img.data, img.width, img.height, { inversionAttempts: "dontInvert" });
            if (res && res.data) emit(res.data);
          }
        }
      } catch (e) { /* frame saltato */ }
      if (running) timer = setTimeout(tick, detector ? 120 : 160);
    }

    async function start() {
      if (running) return;
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        state("error", "Fotocamera non disponibile (serve una connessione https).");
        return;
      }
      try {
        if ("BarcodeDetector" in window) {
          try { detector = new window.BarcodeDetector({ formats: ["qr_code"] }); } catch (e) { detector = null; }
        }
        if (!detector) {
          await loadJsQR();
          canvas = document.createElement("canvas");
          ctx2d = canvas.getContext("2d", { willReadFrequently: true });
        }
        stream = await navigator.mediaDevices.getUserMedia({
          video: { facingMode: { ideal: "environment" }, width: { ideal: 1280 } },
          audio: false,
        });
      } catch (e) {
        var denied = e && (e.name === "NotAllowedError" || e.name === "SecurityError");
        state("error", denied ? "Permesso fotocamera negato." : "Impossibile aprire la fotocamera.");
        stop();
        return;
      }
      video = document.createElement("video");
      video.setAttribute("playsinline", "");
      video.muted = true;
      video.srcObject = stream;
      container.innerHTML = "";
      container.appendChild(video);
      container.hidden = false;
      try { await video.play(); } catch (e) { /* autoplay */ }
      running = true;
      state("on");
      tick();
    }

    function stop() {
      running = false;
      clearTimeout(timer);
      if (stream) stream.getTracks().forEach(function (t) { t.stop(); });
      stream = null;
      if (video) { video.srcObject = null; video = null; }
      container.innerHTML = "";
      container.hidden = true;
      state("off");
    }

    document.addEventListener("visibilitychange", function () {
      if (document.hidden && running) stop();
    });
    window.addEventListener("pagehide", function () { if (running) stop(); });

    return {
      start: start,
      stop: stop,
      toggle: function () { return running ? stop() : start(); },
      isRunning: function () { return running; },
    };
  }

  window.AmaroScanner = { create: create };
})();
