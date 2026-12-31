/* 水上行走 — China Footprint
 * 中国省份足迹地图：省份轮廓 / 青绿光点 / 年份筛选 / 城市排行 / 点击看照片。
 * 零第三方依赖，可离线；地图范围锁定中国，不展示境外区域。
 */
(function () {
  "use strict";

  var SVG_NS = "http://www.w3.org/2000/svg";
  var data = window.MAP_DATA || {
    points: [], years: {}, total_photos: 0, total_places: 0, top_cameras: []
  };
  var LON0 = 73.0, LON1 = 135.5, LAT0 = 17.5, LAT1 = 54.5;
  var BASE_W = 1000, BASE_H = 820;

  var activeYear = "all";
  var flatPoints = [];
  var visiblePoints = [];
  var selectedName = null;
  var hoveredIndex = -1;
  var flatView = { x: 0, y: 0, w: BASE_W, h: BASE_H };
  var flatDragging = false, flatMoved = false, flatLastX = 0, flatLastY = 0;

  function el(tag, attrs) {
    var node = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (k) {
        node.setAttribute(k, String(attrs[k]));
      });
    }
    return node;
  }

  function project(lon, lat) {
    return {
      x: (lon - LON0) / (LON1 - LON0) * BASE_W,
      y: (LAT1 - lat) / (LAT1 - LAT0) * BASE_H
    };
  }

  function getSvg() { return document.getElementById("globe-flat-map"); }
  function getLayer(id) { return document.getElementById(id); }
  function clearNode(node) {
    if (!node) return;
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  /* ---------- 省份轮廓 ---------- */
  function loadProvinces() {
    var group = getLayer("globe-flat-provinces");
    var inset = getLayer("globe-inset-provinces");
    fetch("assets/china-provinces.json")
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (!group || !Array.isArray(d.provinces)) return;
        d.provinces.forEach(function (p) {
          if (!p.path) return;
          var path = el("path", { "class": "globe-flat-province", d: p.path });
          if (p.name) path.setAttribute("data-name", p.name);
          group.appendChild(path);
          // 海南省与南海诸岛放入右下角小图
          if (!p.name || p.name === "海南省") {
            if (inset) inset.appendChild(path.cloneNode(true));
          }
        });
      })
      .catch(function () {});

    var china = getLayer("globe-flat-china");
    fetch("assets/china-path.json")
      .then(function (r) { return r.json(); })
      .then(function (d) { if (china) china.setAttribute("d", d.path || ""); })
      .catch(function () {});
  }

  /* ---------- 视图缩放与平移 ---------- */
  function applyFlatView() {
    var svg = getSvg();
    if (!svg) return;
    svg.setAttribute(
      "viewBox",
      flatView.x.toFixed(2) + " " + flatView.y.toFixed(2) + " " +
      flatView.w.toFixed(2) + " " + flatView.h.toFixed(2)
    );
  }

  function clampFlatView() {
    flatView.w = Math.max(160, Math.min(BASE_W, flatView.w));
    flatView.h = flatView.w * BASE_H / BASE_W;
    flatView.x = Math.max(0, Math.min(BASE_W - flatView.w, flatView.x));
    flatView.y = Math.max(0, Math.min(BASE_H - flatView.h, flatView.y));
  }

  function resetFlatView() {
    flatView = { x: 0, y: 0, w: BASE_W, h: BASE_H };
    applyFlatView();
  }

  function focusPoint(x, y) {
    var targetW = 520;
    flatView.w = targetW;
    flatView.h = targetW * BASE_H / BASE_W;
    flatView.x = x - flatView.w / 2;
    flatView.y = y - flatView.h / 2;
    clampFlatView();
    applyFlatView();
  }

  function clientToFlat(clientX, clientY) {
    var svg = getSvg();
    var pt = svg.createSVGPoint();
    pt.x = clientX;
    pt.y = clientY;
    return pt.matrixTransform(svg.getScreenCTM().inverse());
  }

  function zoomFlatAt(factor, clientX, clientY) {
    var svg = getSvg();
    if (!svg) return;
    var rect = svg.getBoundingClientRect();
    if (clientX == null) {
      clientX = rect.left + rect.width / 2;
      clientY = rect.top + rect.height / 2;
    }
    var p = clientToFlat(clientX, clientY);
    var nw = Math.max(160, Math.min(BASE_W, flatView.w * factor));
    var scale = nw / flatView.w;
    flatView.x = p.x - (p.x - flatView.x) * scale;
    flatView.y = p.y - (p.y - flatView.y) * scale;
    flatView.w = nw;
    flatView.h = flatView.h * scale;
    clampFlatView();
    applyFlatView();
  }

  /* ---------- 光点与标签 ---------- */
  function renderCallout(f) {
    var box = getLayer("globe-flat-callout");
    if (!box) return;
    clearNode(box);
    if (!f) return;
    var label = f.pt.name + " · " + f.pt.count + " 张";
    var tw = Math.max(76, label.length * 12 + 20);
    var toLeft = f.x > 640;
    var bx = toLeft ? f.x - 28 - tw : f.x + 28;
    var by = f.y - 14;
    var g = el("g", { "class": "globe-flat-callout" });
    g.appendChild(el("path", {
      "class": "callout-line",
      d: "M" + f.x.toFixed(1) + "," + f.y.toFixed(1) +
         " L" + (toLeft ? bx + tw : bx).toFixed(1) + "," + (by + 13).toFixed(1)
    }));
    g.appendChild(el("rect", {
      "class": "callout-box",
      x: bx.toFixed(1), y: by.toFixed(1), width: tw.toFixed(1), height: 26, rx: 4
    }));
    var text = el("text", {
      "class": "callout-text",
      x: (bx + tw / 2).toFixed(1), y: (by + 17).toFixed(1),
      "text-anchor": "middle"
    });
    text.textContent = label;
    g.appendChild(text);
    box.appendChild(g);
  }

  function setSelected(name) {
    selectedName = name;
    var found = null;
    for (var i = 0; i < flatPoints.length; i++) {
      var f = flatPoints[i];
      var on = f.pt.name === name;
      f.g.classList.toggle("is-selected", on);
      if (on) found = f;
    }
    renderCallout(found);
    updateCityCard(found);
    renderRankActive();
  }

  function updateCityCard(f) {
    var nameEl = document.getElementById("city-card-name");
    var metaEl = document.getElementById("city-card-meta");
    var thumbEl = document.getElementById("city-card-thumb");
    if (!nameEl || !metaEl || !thumbEl) return;
    if (!f) {
      nameEl.textContent = "—";
      metaEl.textContent = "当前筛选下暂无地点";
      thumbEl.style.backgroundImage = "";
      return;
    }
    var pt = f.pt;
    nameEl.textContent = pt.name;
    metaEl.textContent = (pt.span ? pt.span + " · " : "") + pt.count + " 张照片";
    thumbEl.style.backgroundImage = pt.cover
      ? 'url("' + String(pt.cover).replace(/"/g, "%22") + '")'
      : "";
  }

  function renderPoints() {
    var layer = getLayer("globe-flat-points");
    if (!layer) return;
    clearNode(layer);
    flatPoints = [];
    visiblePoints = data.points.filter(function (pt) {
      return activeYear === "all" || pt.years.indexOf(activeYear) !== -1;
    });

    visiblePoints.forEach(function (pt) {
      var pos = project(pt.lon, pt.lat);
      var x = pos.x, y = pos.y;
      var r = 3.2 + Math.sqrt(pt.count) * 0.55;
      var g = el("g", {
        "class": "globe-flat-point",
        "transform": "translate(" + x.toFixed(1) + "," + y.toFixed(1) + ")",
        "data-name": pt.name
      });
      g.appendChild(el("circle", { "class": "globe-flat-halo", r: (r * 2.7).toFixed(1) }));
      g.appendChild(el("circle", { "class": "globe-flat-pulse", r: (r * 1.8).toFixed(1) }));
      g.appendChild(el("circle", { "class": "globe-flat-ring", r: (r + 3.5).toFixed(1) }));
      g.appendChild(el("circle", { "class": "globe-flat-dot", r: r.toFixed(1) }));
      g.appendChild(el("circle", { "class": "globe-flat-core", r: Math.max(1.4, r * 0.32).toFixed(1) }));
      g.appendChild(el("circle", { "class": "globe-flat-hit", r: Math.max(r + 10, 18).toFixed(1) }));
      layer.appendChild(g);
      flatPoints.push({ x: x, y: y, r: r, pt: pt, g: g });
    });

    var keep = selectedName && visiblePoints.some(function (p) { return p.name === selectedName; });
    setSelected(keep ? selectedName : (visiblePoints[0] ? visiblePoints[0].name : null));
    renderRanking();
    renderOverview();
    var countEl = document.getElementById("globe-map-count");
    if (countEl) countEl.textContent = visiblePoints.length + " / " + data.points.length;
  }

  /* ---------- 右侧排行与概况 ---------- */
  function renderRankActive() {
    var items = document.querySelectorAll("#globe-rank-list .rank-item");
    Array.prototype.forEach.call(items, function (item) {
      item.classList.toggle("is-active", item.getAttribute("data-name") === selectedName);
    });
  }

  function renderRanking() {
    var list = document.getElementById("globe-rank-list");
    if (!list) return;
    clearNode(list);
    var top = visiblePoints.slice(0, 6);
    var max = top.length ? top[0].count : 1;
    top.forEach(function (pt, i) {
      var item = document.createElement("div");
      item.className = "rank-item";
      item.setAttribute("data-name", pt.name);
      item.setAttribute("role", "button");
      item.setAttribute("tabindex", "0");
      var no = document.createElement("span");
      no.className = "rank-no";
      no.textContent = String(i + 1).padStart(2, "0");
      var name = document.createElement("span");
      name.className = "rank-name";
      name.textContent = pt.name;
      var count = document.createElement("span");
      count.className = "rank-count";
      count.textContent = pt.count + " 张";
      var bar = document.createElement("span");
      bar.className = "rank-bar";
      var fill = document.createElement("i");
      fill.style.width = (pt.count / max * 100).toFixed(1) + "%";
      bar.appendChild(fill);
      item.appendChild(no);
      item.appendChild(name);
      item.appendChild(count);
      item.appendChild(bar);
      item.addEventListener("click", function () {
        var f = flatPoints.filter(function (v) { return v.pt.name === pt.name; })[0];
        if (f) {
          setSelected(pt.name);
          focusPoint(f.x, f.y);
        }
      });
      item.addEventListener("keydown", function (e) {
        if (e.key === "Enter" || e.key === " ") { e.preventDefault(); item.click(); }
      });
      list.appendChild(item);
    });
    renderRankActive();
  }

  function renderOverview() {
    var years = Object.keys(data.years || {}).sort();
    var spanEl = document.getElementById("globe-overview-span");
    var topEl = document.getElementById("globe-overview-top");
    var camEl = document.getElementById("globe-overview-camera");
    var ringEl = document.getElementById("globe-ring-fg");
    var valEl = document.getElementById("globe-ring-value");
    if (spanEl) spanEl.textContent = years.length ? years[0] + "–" + years[years.length - 1] : "—";
    if (topEl) topEl.textContent = visiblePoints.length
      ? visiblePoints[0].name + " " + visiblePoints[0].count + " 张" : "—";
    if (camEl) camEl.textContent = data.top_cameras && data.top_cameras.length
      ? data.top_cameras[0].name : "—";
    var ratio = data.points.length ? visiblePoints.length / data.points.length : 0;
    if (valEl) valEl.textContent = Math.round(ratio * 100) + "%";
    if (ringEl) {
      var circ = 2 * Math.PI * 40;
      ringEl.style.strokeDasharray = circ.toFixed(1);
      ringEl.style.strokeDashoffset = (circ * (1 - ratio)).toFixed(1);
    }
  }

  /* ---------- 命中与悬停 ---------- */
  function findFlatPoint(clientX, clientY) {
    var svg = getSvg();
    if (!svg) return -1;
    var p = clientToFlat(clientX, clientY);
    var ctm = svg.getScreenCTM();
    var scale = ctm && ctm.a ? ctm.a : 1;
    var tol = Math.max(10, 18 / scale);
    var best = -1, bestScore = 1e9, bestCount = -1;
    for (var i = 0; i < flatPoints.length; i++) {
      var f = flatPoints[i];
      var d = Math.hypot(p.x - f.x, p.y - f.y);
      if (d <= f.r + tol && d < bestScore) {
        bestScore = d;
        bestCount = f.pt.count;
        best = i;
      } else if (d <= f.r + tol && d === bestScore && f.pt.count > bestCount) {
        bestCount = f.pt.count;
        best = i;
      }
    }
    return best;
  }

  function setFlatHover(idx) {
    if (hoveredIndex === idx) return;
    if (hoveredIndex >= 0 && flatPoints[hoveredIndex]) {
      flatPoints[hoveredIndex].g.classList.remove("is-hover");
    }
    hoveredIndex = idx;
    if (idx >= 0 && flatPoints[idx]) flatPoints[idx].g.classList.add("is-hover");
    var svg = getSvg();
    if (svg) svg.style.cursor = idx >= 0 ? "pointer" : (flatView.w < BASE_W - 1 ? "grab" : "default");
  }

  /* ---------- 画廊 ---------- */
  function openGallery(pt) {
    var box = document.getElementById("globe-gallery");
    if (!box || !pt) return;
    document.getElementById("globe-gallery-name").textContent = pt.name;
    document.getElementById("globe-gallery-span").textContent = pt.span || "年份未记录";
    document.getElementById("globe-gallery-count").textContent = "共 " + pt.count + " 张照片 · 以下为精选";
    var track = document.getElementById("globe-gallery-track");
    clearNode(track);
    var photos = pt.photos || [];
    if (!photos.length) {
      var p = document.createElement("p");
      p.className = "globe-gallery-empty";
      p.textContent = "这里还没有可展示的照片缩略图。";
      track.appendChild(p);
    } else {
      photos.forEach(function (ph) {
        var fig = document.createElement("figure");
        fig.className = "globe-gallery-item";
        var img = document.createElement("img");
        img.src = ph.path;
        img.alt = ph.desc || pt.name;
        img.loading = "lazy";
        var cap = document.createElement("figcaption");
        if (ph.date) {
          var d = document.createElement("span");
          d.className = "gi-date";
          d.textContent = ph.date;
          cap.appendChild(d);
        }
        cap.appendChild(document.createTextNode(ph.desc || ph.album || ""));
        fig.appendChild(img);
        fig.appendChild(cap);
        track.appendChild(fig);
      });
    }
    box.hidden = false;
  }

  function closeGallery() {
    var box = document.getElementById("globe-gallery");
    if (box) box.hidden = true;
  }

  /* ---------- 交互绑定 ---------- */
  function bind() {
    var svg = getSvg();
    if (svg) {
      svg.addEventListener("pointerdown", function (e) {
        if (e.button !== undefined && e.button !== 0) return;
        flatDragging = true;
        flatMoved = false;
        flatLastX = e.clientX;
        flatLastY = e.clientY;
        try { svg.setPointerCapture(e.pointerId); } catch (err) {}
      });
      svg.addEventListener("pointermove", function (e) {
        if (flatDragging) {
          var dx = e.clientX - flatLastX, dy = e.clientY - flatLastY;
          if (Math.abs(dx) + Math.abs(dy) > 2) flatMoved = true;
          if (flatMoved && flatView.w < BASE_W - 1) {
            var ctm = svg.getScreenCTM();
            var sx = ctm && ctm.a ? ctm.a : 1;
            var sy = ctm && ctm.d ? ctm.d : 1;
            flatView.x -= dx / sx;
            flatView.y -= dy / sy;
            clampFlatView();
            applyFlatView();
            setFlatHover(-1);
          }
          flatLastX = e.clientX;
          flatLastY = e.clientY;
          return;
        }
        setFlatHover(findFlatPoint(e.clientX, e.clientY));
      });
      svg.addEventListener("pointerup", function (e) {
        if (!flatDragging) return;
        flatDragging = false;
        if (!flatMoved) {
          var idx = findFlatPoint(e.clientX, e.clientY);
          if (idx >= 0) {
            setSelected(flatPoints[idx].pt.name);
            openGallery(flatPoints[idx].pt);
          }
        }
      });
      svg.addEventListener("pointercancel", function () { flatDragging = false; });
      svg.addEventListener("pointerleave", function () {
        if (!flatDragging) setFlatHover(-1);
      });
      svg.addEventListener("wheel", function (e) {
        e.preventDefault();
        zoomFlatAt(e.deltaY > 0 ? 1.18 : 0.85, e.clientX, e.clientY);
        setFlatHover(findFlatPoint(e.clientX, e.clientY));
      }, { passive: false });
    }

    var zoomIn = document.getElementById("globe-zoom-in");
    if (zoomIn) zoomIn.addEventListener("click", function () {
      zoomFlatAt(0.8); setFlatHover(-1);
    });
    var zoomOut = document.getElementById("globe-zoom-out");
    if (zoomOut) zoomOut.addEventListener("click", function () {
      zoomFlatAt(1.25); setFlatHover(-1);
    });
    var reset = document.getElementById("globe-reset");
    if (reset) reset.addEventListener("click", function () {
      resetFlatView(); setFlatHover(-1);
    });
    var close = document.getElementById("globe-gallery-close");
    if (close) close.addEventListener("click", closeGallery);
    var cardBtn = document.getElementById("city-card-btn");
    if (cardBtn) cardBtn.addEventListener("click", function () {
      var f = flatPoints.filter(function (v) { return v.pt.name === selectedName; })[0];
      if (f) openGallery(f.pt);
    });

    var years = document.getElementById("globe-years");
    if (years) years.addEventListener("click", function (e) {
      var btn = e.target.closest(".globe-year");
      if (!btn) return;
      activeYear = btn.getAttribute("data-year") || "all";
      Array.prototype.forEach.call(years.querySelectorAll(".globe-year"), function (b) {
        var on = b === btn;
        b.classList.toggle("is-active", on);
        b.setAttribute("aria-pressed", on ? "true" : "false");
      });
      renderPoints();
    });

    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape") closeGallery();
    });
  }

  /* ---------- 启动 ---------- */
  bind();
  loadProvinces();
  renderPoints();
  applyFlatView();
})();
