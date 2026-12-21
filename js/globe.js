/* 水上行走 — Photo Globe
 * 纯 Canvas 3D 地球（正交投影），零第三方依赖，可离线。
 * 交互：拖拽旋转、滚轮缩放、点击光点看照片画廊、年份筛选、2D 切换。
 */
(function () {
  "use strict";

  var data = window.MAP_DATA || { points: [], years: {}, total_photos: 0, total_places: 0 };
  var canvas = document.getElementById("globe-canvas");
  var ctx = canvas ? canvas.getContext("2d") : null;
  var loading = document.getElementById("globe-loading");
  var landData = null;

  var W = 0, H = 0, DPR = 1;
  var lon = 104, lat = 32;        // 初始视角对准中国
  var zoom = 1;
  var dragging = false, moved = false;
  var lastX = 0, lastY = 0;
  var R = 0;                       // 地球半径（像素）
  var activeYear = "all";
  var projectedPoints = [];        // 当前帧可见点，用于命中检测
  var autoSpin = true;

  function resize() {
    if (!canvas) return;
    DPR = Math.min(window.devicePixelRatio || 1, 2);
    W = canvas.clientWidth;
    H = canvas.clientHeight;
    canvas.width = W * DPR;
    canvas.height = H * DPR;
    ctx.setTransform(DPR, 0, 0, DPR, 0, 0);
    R = Math.min(W, H) * 0.36 * zoom;
  }

  function loadLand() {
    fetch("assets/globe-land.json")
      .then(function (r) { return r.json(); })
      .then(function (d) { landData = d.lines || []; })
      .catch(function () { landData = []; });
  }

  // 经纬度 -> 球面单位向量。lon/lat 为度数，视角旋转也用同样的转换。
  function toVec(lonDeg, latDeg) {
    var la = latDeg * Math.PI / 180;
    var lo = lonDeg * Math.PI / 180;
    return {
      x: Math.cos(la) * Math.sin(lo),
      y: Math.sin(la),
      z: Math.cos(la) * Math.cos(lo)
    };
  }

  // 把球面点按当前视角旋转，返回投影后的屏幕坐标与可见性。
  function project(v) {
    // 先绕 Y 轴旋转视角经度：把点的经度减去视角中心经度
    var c = Math.cos(lon * Math.PI / 180), s = Math.sin(lon * Math.PI / 180);
    var x1 = v.x * c - v.z * s;
    var z1 = v.x * s + v.z * c;
    // 再绕 X 轴旋转视角纬度
    var la = lat * Math.PI / 180, cl = Math.cos(la), sl = Math.sin(la);
    var y2 = v.y * cl - z1 * sl;
    var z2 = v.y * sl + z1 * cl;
    // z2 > 0 表示朝向观察者
    return {
      x: W / 2 + x1 * R,
      y: H / 2 - y2 * R,
      z: z2,
      vis: z2 > 0
    };
  }

  function drawGlobe() {
    if (!ctx) return;
    ctx.clearRect(0, 0, W, H);

    // 星球本体：径向渐变模拟球面光影
    var cx = W / 2, cy = H / 2;
    var g = ctx.createRadialGradient(cx - R * 0.35, cy - R * 0.35, R * 0.05, cx, cy, R);
    g.addColorStop(0, "#2a2418");
    g.addColorStop(0.55, "#191611");
    g.addColorStop(1, "#0c0b09");
    ctx.beginPath();
    ctx.arc(cx, cy, R, 0, Math.PI * 2);
    ctx.fillStyle = g;
    ctx.fill();

    // 大气光晕
    ctx.save();
    ctx.beginPath();
    ctx.arc(cx, cy, R, 0, Math.PI * 2);
    ctx.strokeStyle = "rgba(198,170,124,0.32)";
    ctx.lineWidth = 1.2;
    ctx.shadowColor = "rgba(198,170,124,0.42)";
    ctx.shadowBlur = 22;
    ctx.stroke();
    ctx.restore();

    // 经纬网格
    ctx.save();
    ctx.strokeStyle = "rgba(198,170,124,0.10)";
    ctx.lineWidth = 1;
    drawGraticule();
    ctx.restore();

    // 大陆轮廓
    if (landData) {
      ctx.save();
      ctx.strokeStyle = "rgba(214,193,161,0.52)";
      ctx.lineWidth = 1.1;
      ctx.lineJoin = "round";
      drawLand();
      ctx.restore();
    }

    // 城市光点
    drawPoints();

    // 边缘暗化（球体 terminator）
    ctx.save();
    ctx.beginPath();
    ctx.arc(cx, cy, R, 0, Math.PI * 2);
    var shade = ctx.createRadialGradient(cx - R * 0.4, cy - R * 0.4, R * 0.1, cx, cy, R);
    shade.addColorStop(0, "rgba(0,0,0,0)");
    shade.addColorStop(0.7, "rgba(0,0,0,0.05)");
    shade.addColorStop(1, "rgba(0,0,0,0.55)");
    ctx.fillStyle = shade;
    ctx.fill();
    ctx.restore();
  }

  function drawGraticule() {
    // 纬线
    for (var la = -60; la <= 60; la += 30) {
      strokeParallel(la);
    }
    // 经线
    for (var lo = -180; lo < 180; lo += 30) {
      strokeMeridian(lo);
    }
  }

  function strokeParallel(la) {
    ctx.beginPath();
    var started = false;
    for (var lo = -180; lo <= 180; lo += 3) {
      var p = project(toVec(lo, la));
      if (p.vis) {
        if (!started) { ctx.moveTo(p.x, p.y); started = true; }
        else ctx.lineTo(p.x, p.y);
      } else {
        started = false;
      }
    }
    ctx.stroke();
  }

  function strokeMeridian(lo) {
    ctx.beginPath();
    var started = false;
    for (var la = -85; la <= 85; la += 3) {
      var p = project(toVec(lo, la));
      if (p.vis) {
        if (!started) { ctx.moveTo(p.x, p.y); started = true; }
        else ctx.lineTo(p.x, p.y);
      } else {
        started = false;
      }
    }
    ctx.stroke();
  }

  function drawLand() {
    for (var i = 0; i < landData.length; i++) {
      var ring = landData[i];
      ctx.beginPath();
      var started = false;
      for (var j = 0; j < ring.length; j++) {
        var p = project(toVec(ring[j][0], ring[j][1]));
        if (p.vis) {
          if (!started) { ctx.moveTo(p.x, p.y); started = true; }
          else ctx.lineTo(p.x, p.y);
        } else {
          started = false;
        }
      }
      ctx.stroke();
    }
  }

  function drawPoints() {
    projectedPoints = [];
    var visible = [];
    for (var i = 0; i < data.points.length; i++) {
      var pt = data.points[i];
      if (activeYear !== "all" && pt.years.indexOf(activeYear) === -1) continue;
      var p = project(toVec(pt.lon, pt.lat));
      if (!p.vis) continue;
      visible.push({ pt: pt, p: p });
    }
    // 按深度排序，远的先画
    visible.sort(function (a, b) { return a.p.z - b.p.z; });
    for (var k = 0; k < visible.length; k++) {
      var item = visible[k];
      var p = item.p, pt = item.pt;
      var r = 3 + Math.sqrt(pt.count) * 0.6;
      var depth = 0.45 + p.z * 0.55;
      // 光晕
      ctx.beginPath();
      ctx.arc(p.x, p.y, r * 3.2, 0, Math.PI * 2);
      ctx.fillStyle = "rgba(198,170,124," + (0.08 * depth) + ")";
      ctx.fill();
      ctx.beginPath();
      ctx.arc(p.x, p.y, r * 1.9, 0, Math.PI * 2);
      ctx.fillStyle = "rgba(198,170,124," + (0.20 * depth) + ")";
      ctx.fill();
      // 点
      ctx.beginPath();
      ctx.arc(p.x, p.y, r, 0, Math.PI * 2);
      ctx.fillStyle = "rgba(241,236,223," + (0.72 + p.z * 0.28) + ")";
      ctx.shadowColor = "rgba(198,170,124,0.85)";
      ctx.shadowBlur = 10;
      ctx.fill();
      ctx.shadowBlur = 0;
      // 名称（正面且够大时显示）
      if (p.z > 0.45) {
        ctx.font = "12px 'Source Han Serif SC', 'Noto Serif CJK SC', 'Songti SC', serif";
        ctx.fillStyle = "rgba(241,236,223," + (0.55 + p.z * 0.4) + ")";
        ctx.fillText(pt.name, p.x + r + 5, p.y + 4);
      }
      projectedPoints.push({ x: p.x, y: p.y, index: data.points.indexOf(pt) });
    }
  }

  function tick() {
    if (autoSpin && !dragging) {
      lon += 0.06;
      if (lon > 180) lon -= 360;
    }
    drawGlobe();
    requestAnimationFrame(tick);
  }

  // ---------- 2D 地图 ----------
  var flatMode = false;
  function initFlat() {
    if (!document.getElementById("globe-flat-map")) return;
    var chinaPath = document.getElementById("globe-flat-china");
    var layer = document.getElementById("globe-flat-points");
    fetch("assets/china-path.json")
      .then(function (r) { return r.json(); })
      .then(function (d) { if (chinaPath) chinaPath.setAttribute("d", d.path || ""); })
      .catch(function () {});
    var LON0 = 73.0, LON1 = 135.5, LAT0 = 17.5, LAT1 = 54.5;
    data.points.forEach(function (pt, idx) {
      var x = (pt.lon - LON0) / (LON1 - LON0) * 1000;
      var y = (LAT1 - pt.lat) / (LAT1 - LAT0) * 820;
      var g = document.createElementNS("http://www.w3.org/2000/svg", "g");
      g.setAttribute("class", "globe-flat-point");
      g.setAttribute("transform", "translate(" + x.toFixed(1) + "," + y.toFixed(1) + ")");
      var r = 4 + Math.sqrt(pt.count) * 0.9;
      var c = document.createElementNS("http://www.w3.org/2000/svg", "circle");
      c.setAttribute("r", r.toFixed(1));
      var t = document.createElementNS("http://www.w3.org/2000/svg", "text");
      t.setAttribute("x", (r + 5).toFixed(1));
      t.setAttribute("y", "4");
      t.textContent = pt.name;
      g.appendChild(c);
      g.appendChild(t);
      g.addEventListener("click", function () { openGallery(pt); });
      layer.appendChild(g);
    });
  }

  // ---------- 画廊 ----------
  function openGallery(pt) {
    var box = document.getElementById("globe-gallery");
    if (!box) return;
    document.getElementById("globe-gallery-name").textContent = pt.name;
    document.getElementById("globe-gallery-span").textContent = pt.span || "年份未记录";
    document.getElementById("globe-gallery-count").textContent = "共 " + pt.count + " 张照片 · 以下为精选";
    var track = document.getElementById("globe-gallery-track");
    track.innerHTML = "";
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

  // ---------- 交互 ----------
  function bind() {
    if (canvas) {
      canvas.addEventListener("pointerdown", function (e) {
        dragging = true; moved = false;
        lastX = e.clientX; lastY = e.clientY;
        autoSpin = false;
        canvas.setPointerCapture(e.pointerId);
      });
      canvas.addEventListener("pointermove", function (e) {
        if (!dragging) return;
        var dx = e.clientX - lastX, dy = e.clientY - lastY;
        if (Math.abs(dx) + Math.abs(dy) > 3) moved = true;
        lon -= dx * 0.35;
        lat += dy * 0.25;
        lat = Math.max(-80, Math.min(80, lat));
        lastX = e.clientX; lastY = e.clientY;
      });
      canvas.addEventListener("pointerup", function (e) {
        dragging = false;
        if (!moved) {
          var rect = canvas.getBoundingClientRect();
          var mx = e.clientX - rect.left, my = e.clientY - rect.top;
          var best = null, bestD = 26;
          for (var i = 0; i < projectedPoints.length; i++) {
            var p = projectedPoints[i];
            var d = Math.hypot(p.x - mx, p.y - my);
            if (d < bestD) { bestD = d; best = p; }
          }
          if (best) openGallery(data.points[best.index]);
        }
      });
      canvas.addEventListener("wheel", function (e) {
        e.preventDefault();
        zoom = Math.max(0.55, Math.min(2.6, zoom - e.deltaY * 0.001));
        R = Math.min(W, H) * 0.36 * zoom;
      }, { passive: false });
    }

    document.getElementById("globe-zoom-in").addEventListener("click", function () {
      zoom = Math.min(2.6, zoom + 0.2); R = Math.min(W, H) * 0.36 * zoom;
    });
    document.getElementById("globe-zoom-out").addEventListener("click", function () {
      zoom = Math.max(0.55, zoom - 0.2); R = Math.min(W, H) * 0.36 * zoom;
    });
    document.getElementById("globe-reset").addEventListener("click", function () {
      lon = 104; lat = 32; zoom = 1; R = Math.min(W, H) * 0.36; autoSpin = true;
    });
    document.getElementById("globe-toggle").addEventListener("click", function () {
      flatMode = !flatMode;
      var flat = document.getElementById("globe-flat");
      flat.hidden = !flatMode;
      this.textContent = flatMode ? "3D" : "2D";
      this.title = flatMode ? "切换 3D 地球" : "切换 2D 地图";
    });
    document.getElementById("globe-gallery-close").addEventListener("click", closeGallery);

    var years = document.getElementById("globe-years");
    years.addEventListener("click", function (e) {
      var btn = e.target.closest(".globe-year");
      if (!btn) return;
      activeYear = btn.getAttribute("data-year") || "all";
      Array.prototype.forEach.call(years.querySelectorAll(".globe-year"), function (b) {
        var on = b === btn;
        b.classList.toggle("is-active", on);
        b.setAttribute("aria-pressed", on ? "true" : "false");
      });
    });

    window.addEventListener("resize", resize);
  }

  // ---------- 启动 ----------
  resize();
  bind();
  initFlat();
  loadLand();
  if (loading) loading.hidden = true;
  tick();
})();
