/*!
 * MusicHub SDK — cárgalo con <script src="https://TU-DOMINIO/sdk.js"></script>
 * Todas las llamadas van al dominio desde el que se sirve este archivo.
 */
(function (global) {
  "use strict";

  var script = document.currentScript;
  var base = script && script.src ? new URL(script.src).origin : location.origin;
  var apiKey = null;

  function qs(params) {
    var parts = [];
    Object.keys(params).forEach(function (k) {
      if (params[k] !== undefined && params[k] !== null && params[k] !== "") {
        parts.push(encodeURIComponent(k) + "=" + encodeURIComponent(params[k]));
      }
    });
    return parts.length ? "?" + parts.join("&") : "";
  }

  function request(path, params) {
    params = Object.assign({}, params || {});
    if (apiKey) params.key = apiKey;
    return fetch(base + path + qs(params)).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (body) {
        if (!res.ok) {
          var err = new Error(body.error || body.detail || "HTTP " + res.status);
          err.status = res.status;
          throw err;
        }
        return body;
      });
    });
  }

  function sources() {
    return request("/api/sources").then(function (b) { return b.sources; });
  }

  function search(query, opts) {
    opts = opts || {};
    return request("/api/search", { q: query, source: opts.source || "all", limit: opts.limit || 50 });
  }

  // Canciones relacionadas (radio). `id` puede ser una lista separada por comas para mezclar gustos.
  function related(track, opts) {
    opts = opts || {};
    var ids = opts.seeds && opts.seeds.length ? opts.seeds.join(",") : track.id;
    return request("/api/related", {
      source: track.source, id: ids, q: [track.artist, track.title].join(" "),
      exclude: (opts.exclude || []).join(","), limit: opts.limit || 30
    });
  }

  function resolve(source, id, opts) {
    opts = opts || {};
    return request("/api/resolve", { source: source, id: id, proxy: opts.proxy });
  }

  function streamUrl(track, opts) {
    return resolve(track.source, track.id, opts).then(function (r) { return r.stream_url; });
  }

  function play(track, audioEl, opts) {
    return streamUrl(track, opts).then(function (url) {
      audioEl.src = url;
      return audioEl.play().then(function () { return url; });
    });
  }

  function fmt(sec) {
    if (!sec) return "";
    var m = Math.floor(sec / 60), s = sec % 60;
    return m + ":" + (s < 10 ? "0" : "") + s;
  }

  function injectStyles() {
    if (document.getElementById("mhw-styles")) return;
    var css = [
      ".mhw{font:14px/1.4 system-ui,sans-serif;color:#141a28;background:#f4f6fa;border:1px solid #d5dbe6;border-radius:10px;padding:12px;max-width:560px}",
      ".mhw *{box-sizing:border-box}",
      ".mhw-form{display:flex;gap:8px;margin-bottom:8px}",
      ".mhw-q{flex:1;padding:9px 11px;border:1px solid #b9c2d3;border-radius:7px;font:inherit;background:#fff}",
      ".mhw-go{padding:9px 14px;border:0;border-radius:7px;background:#2f4bff;color:#fff;font:inherit;font-weight:600;cursor:pointer}",
      ".mhw-msg{min-height:18px;color:#5b6577;font-size:13px}",
      ".mhw-list{list-style:none;margin:6px 0;padding:0;max-height:320px;overflow:auto}",
      ".mhw-item{display:flex;gap:10px;align-items:center;padding:6px;border-radius:7px;cursor:pointer}",
      ".mhw-item:hover,.mhw-item.on{background:#e3e8f5}",
      ".mhw-item img{width:40px;height:40px;border-radius:5px;object-fit:cover;background:#cfd6e6}",
      ".mhw-t{font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}",
      ".mhw-a{font-size:12px;color:#5b6577;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}",
      ".mhw-i{flex:1;min-width:0}",
      ".mhw-audio{width:100%;margin-top:6px}"
    ].join("\n");
    var tag = document.createElement("style");
    tag.id = "mhw-styles";
    tag.textContent = css;
    document.head.appendChild(tag);
  }

  function widget(target, opts) {
    opts = opts || {};
    var root = typeof target === "string" ? document.querySelector(target) : target;
    if (!root) throw new Error("MusicAPI.widget: no se encontró el contenedor");
    injectStyles();
    root.classList.add("mhw");
    root.innerHTML =
      '<form class="mhw-form"><input class="mhw-q" placeholder="Buscar música" autocomplete="off">' +
      '<button class="mhw-go" type="submit">Buscar</button></form>' +
      '<div class="mhw-msg"></div><ul class="mhw-list"></ul>' +
      '<audio class="mhw-audio" controls preload="none"></audio>';

    var form = root.querySelector(".mhw-form");
    var input = root.querySelector(".mhw-q");
    var msg = root.querySelector(".mhw-msg");
    var list = root.querySelector(".mhw-list");
    var audio = root.querySelector(".mhw-audio");
    var queue = [], played = [];

    // Al terminar una canción suena lo relacionado, no el resto de la búsqueda.
    function playNext() {
      var next = queue.shift();
      if (!next) return;
      startTrack(next, true);
    }
    function startTrack(track, fromQueue) {
      msg.textContent = "Cargando audio...";
      played.push(track.id);
      if (!fromQueue) queue = [];
      return play(track, audio).then(function () {
        msg.textContent = "Reproduciendo: " + track.title;
        if (queue.length < 5) {
          related(track, { exclude: played.slice(-60) }).then(function (r) {
            r.results.forEach(function (x) { queue.push(x); });
          }).catch(function () {});
        }
      }).catch(function (e) {
        msg.textContent = "No se pudo reproducir: " + e.message;
        if (fromQueue) setTimeout(playNext, 800);
      });
    }
    audio.addEventListener("ended", playNext);

    form.addEventListener("submit", function (ev) {
      ev.preventDefault();
      var q = input.value.trim();
      if (!q) return;
      msg.textContent = "Buscando...";
      list.innerHTML = "";
      search(q, { source: opts.source || "all", limit: opts.limit || 50 }).then(function (res) {
        var errs = Object.keys(res.errors || {});
        msg.textContent = res.results.length
          ? res.results.length + " resultados" + (errs.length ? " (sin respuesta: " + errs.join(", ") + ")" : "")
          : "Sin resultados" + (errs.length ? ": " + errs.map(function (k) { return k + " – " + res.errors[k]; }).join("; ") : "");
        res.results.forEach(function (track) {
          var li = document.createElement("li");
          li.className = "mhw-item";
          var img = document.createElement("img");
          if (track.thumbnail) img.src = track.thumbnail;
          img.alt = "";
          var box = document.createElement("div");
          box.className = "mhw-i";
          var t = document.createElement("div");
          t.className = "mhw-t";
          t.textContent = track.title;
          var a = document.createElement("div");
          a.className = "mhw-a";
          a.textContent = [track.artist, fmt(track.duration), track.full ? "" : "preview 30 s", track.source]
            .filter(Boolean).join(" · ");
          box.appendChild(t);
          box.appendChild(a);
          li.appendChild(img);
          li.appendChild(box);
          li.addEventListener("click", function () {
            Array.prototype.forEach.call(list.children, function (n) { n.classList.remove("on"); });
            li.classList.add("on");
            startTrack(track, false);
          });
          list.appendChild(li);
        });
      }).catch(function (e) { msg.textContent = "Error: " + e.message; });
    });
    return { audio: audio, input: input };
  }

  global.MusicAPI = {
    get base() { return base; },
    setBase: function (url) { base = String(url).replace(/\/+$/, ""); },
    setKey: function (key) { apiKey = key; },
    sources: sources,
    search: search,
    related: related,
    resolve: resolve,
    streamUrl: streamUrl,
    play: play,
    widget: widget
  };
})(window);
