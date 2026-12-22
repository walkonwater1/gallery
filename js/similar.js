/* 找相似：基于离线 CLIP 向量索引的纯静态以图搜图 */
(function () {
  "use strict";

  var INDEX_URL = "assets/similar-index.json";
  var TOP_N = 24;
  var indexData = null;
  var vectors = null;
  var loading = null;
  var history = [];
  var currentKey = "";
  var overlay = null;
  var preview = null;

  function ensureElements() {
    if (overlay) return;
    overlay = document.createElement("div");
    overlay.className = "similar-overlay";
    overlay.setAttribute("role", "dialog");
    overlay.setAttribute("aria-modal", "true");
    overlay.setAttribute("aria-label", "相似照片");
    overlay.setAttribute("aria-hidden", "true");
    overlay.innerHTML = [
      '<div class="similar-panel">',
      '  <div class="similar-head">',
      '    <div class="similar-title"><strong>相似照片</strong><span></span></div>',
      '    <button class="similar-close" type="button" aria-label="关闭">×</button>',
      "  </div>",
      '  <div class="similar-body"><div class="similar-status">正在加载索引…</div></div>',
      "</div>"
    ].join("");
    document.body.appendChild(overlay);

    preview = document.createElement("div");
    preview.className = "similar-preview";
    preview.setAttribute("aria-hidden", "true");
    preview.innerHTML = [
      '<button class="similar-close similar-preview-close" type="button" aria-label="关闭预览">×</button>',
      '<img alt="">',
      '<div class="similar-preview-bar">',
      '  <button type="button" data-similar-again>以这张继续找相似</button>',
      '  <button type="button" data-similar-album hidden>打开所在相册</button>',
      "</div>"
    ].join("");
    document.body.appendChild(preview);

    overlay.querySelector(".similar-close").addEventListener("click", close);
    overlay.addEventListener("click", function (e) {
      if (e.target === overlay) close();
    });
    preview.querySelector(".similar-preview-close").addEventListener("click", closePreview);
    preview.addEventListener("click", function (e) {
      if (e.target === preview) closePreview();
    });
    preview.querySelector("[data-similar-again]").addEventListener("click", function () {
      var key = preview.getAttribute("data-key");
      closePreview();
      if (key) show(key, true);
    });
    preview.querySelector("[data-similar-album]").addEventListener("click", function () {
      var slug = preview.getAttribute("data-slug");
      var url = albumUrl(slug);
      if (url) window.location.href = url;
    });
    document.addEventListener("keydown", function (e) {
      if (e.key !== "Escape") return;
      if (preview.classList.contains("is-open")) closePreview();
      else if (overlay.classList.contains("is-open")) close();
    });
  }

  function albumUrl(slug) {
    if (!slug) return "";
    var name = window.location.pathname.split("/").pop() || "";
    var m = name.match(/^(album_\d{8}_\d{6}-)/);
    if (!m) return "";
    return m[1] + slug + ".html";
  }

  function loadIndex() {
    if (indexData) return Promise.resolve(indexData);
    if (loading) return loading;
    loading = window.fetch(INDEX_URL).then(function (res) {
      if (!res.ok) throw new Error("索引加载失败 " + res.status);
      return res.json();
    }).then(function (data) {
      var raw = window.atob(data.vecs);
      var bytes = new Int8Array(raw.length);
      for (var i = 0; i < raw.length; i++) {
        var c = raw.charCodeAt(i);
        bytes[i] = c > 127 ? c - 256 : c;
      }
      vectors = bytes;
      indexData = data;
      return data;
    });
    return loading;
  }

  function queryVector(key) {
    var keys = indexData.keys;
    var idx = keys.indexOf(key);
    if (idx < 0) return null;
    var dim = indexData.dim;
    return vectors.subarray(idx * dim, (idx + 1) * dim);
  }

  function search(key) {
    var q = queryVector(key);
    if (!q) return [];
    var keys = indexData.keys;
    var dim = indexData.dim;
    var count = keys.length;
    var result = [];
    var scale = 127 * 127;
    for (var i = 0; i < count; i++) {
      if (keys[i] === key) continue;
      var off = i * dim;
      var dot = 0;
      for (var j = 0; j < dim; j++) dot += q[j] * vectors[off + j];
      var score = dot / scale;
      if (score > 1) score = 1;
      result.push({ key: keys[i], score: score });
    }
    result.sort(function (a, b) { return b.score - a.score; });
    return result.slice(0, TOP_N);
  }

  function render(key) {
    var body = overlay.querySelector(".similar-body");
    var title = overlay.querySelector(".similar-title span");
    var meta = indexData.meta[key];
    title.textContent = meta && meta[2] ? meta[2] : key;

    var hits = search(key);
    if (!hits.length) {
      body.innerHTML = '<div class="similar-status">没有找到相似照片</div>';
      return;
    }
    var html = ['<div class="similar-grid">'];
    hits.forEach(function (hit) {
      var m = indexData.meta[hit.key] || ["", "", "", "", ""];
      var pct = Math.round(hit.score * 100);
      var desc = m[2] || "未命名照片";
      html.push(
        '<button class="similar-card" type="button" data-key="' + hit.key + '" data-slug="' + (m[4] || "") + '">' +
          '<span class="similar-thumb"><img src="' + m[0] + '" alt="' + desc.replace(/"/g, "&quot;") + '" loading="lazy">' +
            '<span class="similar-score">' + pct + '%</span></span>' +
          '<span class="similar-desc">' + desc + '</span>' +
          '<span class="similar-date">' + (m[3] || "") + '</span>' +
        "</button>"
      );
    });
    html.push("</div>");
    body.innerHTML = html.join("");
    body.scrollTop = 0;
    body.querySelectorAll(".similar-card").forEach(function (card) {
      card.addEventListener("click", function () {
        openPreview(card.getAttribute("data-key"), card.getAttribute("data-slug"));
      });
    });
  }

  function openPreview(key, slug) {
    var m = indexData.meta[key] || ["", "", "", "", ""];
    var img = preview.querySelector("img");
    img.src = m[1] || m[0];
    img.alt = m[2] || "";
    preview.setAttribute("data-key", key);
    preview.setAttribute("data-slug", slug || m[4] || "");
    preview.querySelector("[data-similar-album]").hidden = !albumUrl(preview.getAttribute("data-slug"));
    preview.classList.add("is-open");
    preview.setAttribute("aria-hidden", "false");
  }

  function closePreview() {
    preview.classList.remove("is-open");
    preview.setAttribute("aria-hidden", "true");
  }

  function show(key, isContinue) {
    ensureElements();
    if (isContinue && currentKey) history.push(currentKey);
    else history = [];
    currentKey = key;
    overlay.classList.add("is-open");
    overlay.setAttribute("aria-hidden", "false");
    document.body.classList.add("similar-open");
    overlay.querySelector(".similar-body").innerHTML = '<div class="similar-status">正在加载索引…</div>';
    loadIndex().then(function () {
      if (currentKey !== key) return;
      render(key);
    }).catch(function (err) {
      overlay.querySelector(".similar-body").innerHTML =
        '<div class="similar-status">' + err.message + "</div>";
    });
  }

  function close() {
    if (!overlay) return;
    closePreview();
    overlay.classList.remove("is-open");
    overlay.setAttribute("aria-hidden", "true");
    document.body.classList.remove("similar-open");
    history = [];
  }

  window.SIMILAR = { open: show, close: close };
})();
