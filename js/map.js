/* 摄影足迹地图：在简化的中国地图上按拍摄地点打点。
 * 数据来自 window.MAP_DATA（由 build_gallery.py 生成），地图轮廓来自 assets/china-path.json。
 * 零第三方依赖，可离线运行。 */
(function () {
  "use strict";

  var data = window.MAP_DATA || { points: [], years: {}, total_photos: 0, total_places: 0 };
  var canvas = document.getElementById("map-canvas");
  var pointsLayer = document.getElementById("map-points");
  var chinaPath = document.getElementById("map-china-path");
  var loading = document.getElementById("map-loading");
  var placesList = document.getElementById("map-places");
  var placeCount = document.getElementById("map-place-count");
  var filters = document.getElementById("map-filters");
  var detail = document.getElementById("map-detail");
  var detailClose = document.getElementById("map-detail-close");

  // 与地图 path 生成时一致的投影参数
  var W = 1000, H = 820;
  var LON0 = 73.0, LON1 = 135.5, LAT0 = 17.5, LAT1 = 54.5;

  function project(lon, lat) {
    return {
      x: (lon - LON0) / (LON1 - LON0) * W,
      y: (LAT1 - lat) / (LAT1 - LAT0) * H,
    };
  }

  var maxCount = data.points.reduce(function (m, p) { return Math.max(m, p.count); }, 1);
  var activeYear = "all";

  function radiusFor(count) {
    // 半径 5..16，按数量平方根缩放，避免热点过大
    return 5 + Math.sqrt(count / maxCount) * 11;
  }

  function loadsChina() {
    fetch("assets/china-path.json")
      .then(function (r) { return r.json(); })
      .then(function (doc) {
        if (chinaPath && doc.path) chinaPath.setAttribute("d", doc.path);
        if (loading) loading.hidden = true;
      })
      .catch(function () {
        if (loading) loading.textContent = "地图轮廓加载失败";
      });
  }

  function inYear(point, year) {
    if (year === "all") return true;
    return point.years.indexOf(year) !== -1;
  }

  function renderPoints() {
    if (!pointsLayer) return;
    pointsLayer.innerHTML = "";
    var shown = 0;
    data.points.forEach(function (p, idx) {
      if (!inYear(p, activeYear)) return;
      shown++;
      var pos = project(p.lon, p.lat);
      var r = radiusFor(p.count);
      var g = document.createElementNS("http://www.w3.org/2000/svg", "g");
      g.setAttribute("class", "map-point");
      g.setAttribute("transform", "translate(" + pos.x.toFixed(1) + "," + pos.y.toFixed(1) + ")");
      g.setAttribute("data-index", String(idx));
      g.setAttribute("role", "button");
      g.setAttribute("tabindex", "0");
      g.setAttribute("aria-label", p.name + "，" + p.count + " 张照片");

      var halo = document.createElementNS("http://www.w3.org/2000/svg", "circle");
      halo.setAttribute("class", "map-point-halo");
      halo.setAttribute("r", (r + 6).toFixed(1));

      var circle = document.createElementNS("http://www.w3.org/2000/svg", "circle");
      circle.setAttribute("class", "map-point-dot");
      circle.setAttribute("r", r.toFixed(1));

      var label = document.createElementNS("http://www.w3.org/2000/svg", "text");
      label.setAttribute("class", "map-point-label");
      label.setAttribute("x", (r + 5).toFixed(1));
      label.setAttribute("y", "4");
      label.textContent = p.name;

      g.appendChild(halo);
      g.appendChild(circle);
      g.appendChild(label);
      g.addEventListener("click", function () { openDetail(p); });
      g.addEventListener("keydown", function (e) {
        if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openDetail(p); }
      });
      pointsLayer.appendChild(g);
    });
    if (placeCount) placeCount.textContent = "· " + shown + " 处";
    renderList();
  }

  function renderList() {
    if (!placesList) return;
    placesList.innerHTML = "";
    data.points.forEach(function (p, idx) {
      if (!inYear(p, activeYear)) return;
      var li = document.createElement("li");
      li.className = "map-place";
      var btn = document.createElement("button");
      btn.type = "button";
      btn.innerHTML =
        '<span class="map-place-name">' + esc(p.name) + '</span>' +
        '<span class="map-place-count">' + p.count + ' 张</span>' +
        '<span class="map-place-span">' + esc(p.span || "") + '</span>';
      btn.addEventListener("click", function () { openDetail(p); });
      li.appendChild(btn);
      placesList.appendChild(li);
    });
  }

  function esc(s) {
    return String(s || "").replace(/[&<>"]/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c];
    });
  }

  function openDetail(p) {
    if (!detail) return;
    var name = document.getElementById("map-detail-name");
    var span = document.getElementById("map-detail-span");
    var count = document.getElementById("map-detail-count");
    var albums = document.getElementById("map-detail-albums");
    var photoBox = document.getElementById("map-detail-photo");
    var img = document.getElementById("map-detail-img");
    if (name) name.textContent = p.name;
    if (span) span.textContent = p.span || "拍摄年份未记录";
    if (count) count.textContent = "共 " + p.count + " 张照片";
    if (albums) {
      albums.innerHTML = "";
      (p.albums || []).forEach(function (a) {
        var li = document.createElement("li");
        li.textContent = a;
        albums.appendChild(li);
      });
    }
    if (p.cover) {
      if (img) { img.src = p.cover; img.alt = p.name + " 的照片"; }
      if (photoBox) photoBox.hidden = false;
    } else if (photoBox) {
      photoBox.hidden = true;
    }
    detail.hidden = false;
    document.body.classList.add("map-detail-open");
  }

  function closeDetail() {
    if (detail) detail.hidden = true;
    document.body.classList.remove("map-detail-open");
  }

  if (filters) {
    filters.addEventListener("click", function (e) {
      var btn = e.target.closest(".map-filter");
      if (!btn) return;
      activeYear = btn.getAttribute("data-year") || "all";
      Array.prototype.forEach.call(filters.querySelectorAll(".map-filter"), function (b) {
        var on = b === btn;
        b.classList.toggle("is-active", on);
        b.setAttribute("aria-pressed", on ? "true" : "false");
      });
      renderPoints();
    });
  }
  if (detailClose) detailClose.addEventListener("click", closeDetail);
  if (detail) {
    detail.addEventListener("click", function (e) {
      if (e.target === detail) closeDetail();
    });
  }
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") closeDetail();
  });

  loadsChina();
  renderPoints();
})();
