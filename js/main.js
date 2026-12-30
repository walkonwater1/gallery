/* =========================================================
   水上行走 SHIGUANG — shared interactions
   ========================================================= */

(function () {
  "use strict";

  const prefersReducedMotion = window.matchMedia(
    "(prefers-reduced-motion: reduce)"
  ).matches;

  /* -------------------------------------------------------
     编辑模式切换：默认隐藏所有编辑功能，由相册首屏「编辑」按钮开启
     ------------------------------------------------------- */
  const editToggle = document.querySelector("[data-edit-toggle]");
  if (editToggle) {
    editToggle.addEventListener("click", function () {
      const active = document.body.classList.toggle("is-editing");
      editToggle.setAttribute("aria-pressed", active ? "true" : "false");
      editToggle.textContent = active ? "完成编辑" : "编辑";
    });
  }

  /* -------------------------------------------------------
     Progressive covers — 先显示 480 缩略图，再后台换 1100 清晰图
     ------------------------------------------------------- */
  function upgradeCover(img) {
    const hi = img.getAttribute("data-hi");
    if (!hi) return Promise.resolve();
    img.removeAttribute("data-hi");
    return new Promise(function (resolve) {
      const loader = new Image();
      loader.onload = function () {
        img.src = hi;
        img.classList.add("is-hi");
        resolve();
      };
      loader.onerror = function () {
        /* 高清图加载失败时保留已显示的缩略图 */
        resolve();
      };
      loader.src = hi;
    });
  }

  const coverImgs = Array.prototype.slice.call(
    document.querySelectorAll(".archive-visual.is-progressive img[data-hi]")
  );
  if (coverImgs.length) {
    // 后台分批升级全部封面为高清，避免视口外的封面一直停在缩略图。
    // 每批 6 张，加载完一批再下一批，既快又不把链路打满。
    let cursor = 0;
    function pump() {
      const batch = coverImgs.slice(cursor, cursor + 6);
      cursor += batch.length;
      Promise.all(batch.map(upgradeCover)).then(function () {
        if (cursor < coverImgs.length) setTimeout(pump, 0);
      });
    }
    setTimeout(pump, 200);
  }

  /* -------------------------------------------------------
     Header state
     ------------------------------------------------------- */
  const header = document.querySelector(".site-header");

  function updateHeader() {
    if (!header) return;
    header.classList.toggle("is-scrolled", window.scrollY > 28);
  }

  updateHeader();
  window.addEventListener("scroll", updateHeader, { passive: true });

  /* -------------------------------------------------------
     Print / save as PDF
     ------------------------------------------------------- */
  document.querySelectorAll("[data-print]").forEach(function (button) {
    button.addEventListener("click", function () {
      window.print();
    });
  });

  /* -------------------------------------------------------
     Mobile navigation
     ------------------------------------------------------- */
  const menuToggle = document.querySelector(".menu-toggle");
  const siteNav = document.getElementById("site-nav");

  function setMenu(open) {
    if (!menuToggle || !siteNav) return;
    menuToggle.setAttribute("aria-expanded", String(open));
    siteNav.classList.toggle("is-open", open);
    document.body.classList.toggle("menu-open", open);
  }

  if (menuToggle && siteNav) {
    menuToggle.addEventListener("click", function () {
      setMenu(menuToggle.getAttribute("aria-expanded") !== "true");
    });

    siteNav.querySelectorAll("a").forEach(function (link) {
      link.addEventListener("click", function () {
        setMenu(false);
      });
    });

    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && menuToggle.getAttribute("aria-expanded") === "true") {
        setMenu(false);
        menuToggle.focus();
      }
    });

    window.addEventListener("resize", function () {
      if (window.innerWidth > 860) setMenu(false);
    });
  }

  /* -------------------------------------------------------
     Scroll reveals
     ------------------------------------------------------- */
  const revealItems = document.querySelectorAll(".reveal");

  if (prefersReducedMotion || !("IntersectionObserver" in window)) {
    revealItems.forEach(function (item) {
      item.classList.add("is-visible");
    });
  } else {
    const revealObserver = new IntersectionObserver(
      function (entries) {
        entries.forEach(function (entry) {
          if (!entry.isIntersecting) return;
          entry.target.classList.add("is-visible");
          revealObserver.unobserve(entry.target);
        });
      },
      { threshold: 0.12, rootMargin: "0px 0px -6% 0px" }
    );

    revealItems.forEach(function (item) {
      revealObserver.observe(item);
    });
  }

  /* -------------------------------------------------------
     Reading progress (album pages)
     ------------------------------------------------------- */
  const progressBar = document.querySelector(".reading-progress span");
  const albumArticle = document.querySelector(".album");

  if (progressBar && albumArticle) {
    let ticking = false;

    function updateProgress() {
      const start = albumArticle.offsetTop;
      const distance = albumArticle.offsetHeight - window.innerHeight;
      const progress = distance > 0 ? (window.scrollY - start) / distance : 0;
      progressBar.style.width =
        Math.max(0, Math.min(1, progress)) * 100 + "%";
      ticking = false;
    }

    window.addEventListener(
      "scroll",
      function () {
        if (ticking) return;
        ticking = true;
        window.requestAnimationFrame(updateProgress);
      },
      { passive: true }
    );

    window.addEventListener("resize", updateProgress);
    updateProgress();
  }

  /* -------------------------------------------------------
     Hidden photos — local preference only, originals untouched
     ------------------------------------------------------- */
  const HIDDEN_KEY = "shiguang-hidden-photos";

  function readHidden() {
    try {
      const stored = JSON.parse(window.localStorage.getItem(HIDDEN_KEY) || "[]");
      return Array.isArray(stored) ? stored : [];
    } catch (error) {
      return [];
    }
  }

  function writeHidden(names) {
    try {
      window.localStorage.setItem(HIDDEN_KEY, JSON.stringify(names));
    } catch (error) {
      /* private mode or storage disabled */
    }
  }

  function hideLink(link) {
    const box = link.closest("figure, .book-photo") || link;
    if (box.parentNode) box.parentNode.removeChild(box);
  }

  const hiddenOnLoad = readHidden();
  if (hiddenOnLoad.length) {
    const hiddenSet = new Set(hiddenOnLoad);
    document.querySelectorAll(".photo-link[data-photo-file]").forEach(function (link) {
      if (hiddenSet.has(link.getAttribute("data-photo-file"))) hideLink(link);
    });
  }

  /* -------------------------------------------------------
     Lightbox gallery
     ------------------------------------------------------- */
  let photoLinks = Array.prototype.slice.call(
    document.querySelectorAll(".photo-link[data-caption]")
  );

  if (photoLinks.length) {
    const lightbox = document.createElement("div");
    lightbox.className = "lightbox";
    lightbox.setAttribute("role", "dialog");
    lightbox.setAttribute("aria-modal", "true");
    lightbox.setAttribute("aria-label", "照片预览");
    lightbox.setAttribute("aria-hidden", "true");
    lightbox.innerHTML = [
      '<div class="lightbox-top">',
      '  <span class="lightbox-counter" aria-live="polite"></span>',
      '  <div class="lightbox-tools" role="group" aria-label="照片工具">',
      '    <button class="lightbox-zoom-btn" type="button" data-zoom="out" aria-label="缩小">−</button>',
      '    <span class="lightbox-zoom-level" aria-live="polite">×1.0</span>',
      '    <button class="lightbox-zoom-btn" type="button" data-zoom="in" aria-label="放大">+</button>',
      '    <button class="lightbox-zoom-btn" type="button" data-zoom="native" aria-label="按原始像素查看">1:1</button>',
      '    <button class="lightbox-zoom-btn" type="button" data-zoom="reset" aria-label="适应屏幕">适应</button>',
      '    <button class="lightbox-zoom-btn lightbox-rotate-btn" type="button" data-rotate-left aria-label="把这张照片向左旋转 90 度">左转</button>',
      '    <button class="lightbox-zoom-btn lightbox-rotate-btn" type="button" data-rotate-right aria-label="把这张照片向右旋转 90 度">右转</button>',
      '    <button class="lightbox-zoom-btn lightbox-cover-btn" type="button" data-cover-set aria-label="把这张照片设为该册封面">设为封面</button>',
      '    <button class="lightbox-zoom-btn lightbox-book-btn" type="button" data-book-toggle aria-label="把这张照片加入画册" hidden>加入画册</button>',
      '    <button class="lightbox-zoom-btn lightbox-tag-btn" type="button" data-tag-set aria-label="给这张照片标注景点">标景点</button>',
      '    <button class="lightbox-zoom-btn lightbox-delete-btn" type="button" data-delete-set aria-label="从磁盘永久删除这张照片">删除照片</button>',
      "  </div>",
      '  <button class="lightbox-close" type="button" aria-label="关闭照片预览"></button>',
      "</div>",
      '<div class="lightbox-cover-hint" role="status" aria-live="polite" hidden></div>',
      '<div class="lightbox-stage">',
      '  <figure class="lightbox-figure">',
      '    <div class="lightbox-viewport">',
      '      <img class="lightbox-img" alt="">',
      "    </div>",
      '    <figcaption class="lightbox-caption"></figcaption>',
      "  </figure>",
      '  <button class="lightbox-nav lightbox-prev" type="button" aria-label="上一张照片">',
      '    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.2" aria-hidden="true"><path d="M15 5 8 12l7 7"/></svg>',
      "  </button>",
      '  <button class="lightbox-nav lightbox-next" type="button" aria-label="下一张照片">',
      '    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.2" aria-hidden="true"><path d="m9 5 7 7-7 7"/></svg>',
      "  </button>",
      "</div>",
      '<div class="lightbox-confirm" role="alertdialog" aria-modal="true" aria-labelledby="lightbox-confirm-title" hidden>',
      '  <div class="lightbox-confirm-box">',
      '    <p class="lightbox-confirm-eyebrow">Delete photo</p>',
      '    <h2 class="lightbox-confirm-title" id="lightbox-confirm-title">确定永久删除这张照片？</h2>',
      '    <p class="lightbox-confirm-file"></p>',
      '    <p class="lightbox-delete-note">警告：这张照片会从盒子磁盘上永久删除，无法恢复！请确认不再需要这张照片。</p>',
      '    <div class="lightbox-confirm-actions">',
      '      <button class="lightbox-confirm-cancel" type="button" data-confirm-cancel>取消</button>',
      '      <button class="lightbox-confirm-ok is-danger" type="button" data-confirm-ok>确认删除</button>',
      "    </div>",
      "  </div>",
      "</div>"
    ].join("");

    document.body.appendChild(lightbox);

    const lightboxImg = lightbox.querySelector(".lightbox-img");
    const caption = lightbox.querySelector(".lightbox-caption");
    const counter = lightbox.querySelector(".lightbox-counter");
    const closeButton = lightbox.querySelector(".lightbox-close");
    const prevButton = lightbox.querySelector(".lightbox-prev");
    const nextButton = lightbox.querySelector(".lightbox-next");
    const navButtons = [prevButton, nextButton];
    const viewport = lightbox.querySelector(".lightbox-viewport");
    const zoomLevel = lightbox.querySelector(".lightbox-zoom-level");
    const zoomButtons = Array.prototype.slice.call(
      lightbox.querySelectorAll(".lightbox-zoom-btn[data-zoom]")
    );
    const rotateLeftButton = lightbox.querySelector("[data-rotate-left]");
    const rotateRightButton = lightbox.querySelector("[data-rotate-right]");
    const coverButton = lightbox.querySelector("[data-cover-set]");
    const deleteButton = lightbox.querySelector("[data-delete-set]");
    const tagButton = lightbox.querySelector("[data-tag-set]");
    const bookButton = lightbox.querySelector("[data-book-toggle]");
    const coverHint = lightbox.querySelector(".lightbox-cover-hint");
    const confirmLayer = lightbox.querySelector(".lightbox-confirm");
    const confirmFile = lightbox.querySelector(".lightbox-confirm-file");
    const confirmCancel = lightbox.querySelector("[data-confirm-cancel]");
    const confirmOk = lightbox.querySelector("[data-confirm-ok]");
    let coverHintTimer = 0;
    let pendingDelete = null;
    let bookFiles = new Set();
    let bookBusy = false;
    let rotateBusy = false;

    function copyCommand(text) {
      try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
          return navigator.clipboard.writeText(text).then(
            function () { return true; },
            function () { return false; }
          );
        }
      } catch (error) {
        return Promise.resolve(false);
      }
      return new Promise(function (resolve) {
        const field = document.createElement("textarea");
        field.value = text;
        field.style.position = "fixed";
        field.style.opacity = "0";
        document.body.appendChild(field);
        field.select();
        let copied = false;
        try {
          copied = document.execCommand("copy");
        } catch (error) {
          copied = false;
        }
        document.body.removeChild(field);
        resolve(copied);
      });
    }

    function showHint(text, duration) {
      coverHint.textContent = text;
      coverHint.hidden = false;
      window.clearTimeout(coverHintTimer);
      coverHintTimer = window.setTimeout(function () {
        coverHint.hidden = true;
      }, duration || 12000);
    }

    // 整站重建要跑几分钟（4535 张照片重新生成 HTML + 拷贝资源）。
    // 后台重建是异步的，接口返回时缩略图还没好，
    // 所以必须轮询 /api/status 等这一轮 build_id 真正跑完再刷新页面。
    const BUILD_WAIT_LIMIT = 15 * 60 * 1000;

    function waitForRebuild(buildId, onDone) {
      if (!buildId) {
        onDone();
        return;
      }
      const startedAt = Date.now();
      function poll() {
        if (Date.now() - startedAt > BUILD_WAIT_LIMIT) {
          onDone();
          return;
        }
        window.fetch("/api/status", { cache: "no-store" })
          .then(function (response) { return response.json(); })
          .then(function (data) {
            if (!data || !data.ok) throw new Error("status failed");
            if (data.build_id === buildId && data.status === "done") {
              onDone();
              return;
            }
            showHint(
              "正在重新生成缩略图（整站重建约需 2-5 分钟），完成后页面自动刷新…",
              20000
            );
            window.setTimeout(poll, 3000);
          })
          .catch(function () {
            window.setTimeout(poll, 4000);
          });
      }
      window.setTimeout(poll, 2500);
    }

    function albumAction(action, payload) {
      return window.fetch("/api/" + action, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      }).then(function (response) {
        return response.json().then(function (data) {
          if (!response.ok || !data.ok) {
            throw new Error(data.message || "请求失败");
          }
          return data;
        });
      });
    }

    let albumPickerEl = null;

    function getAlbumPicker() {
      if (albumPickerEl) return albumPickerEl;
      const picker = document.createElement("div");
      picker.className = "album-picker";
      picker.hidden = true;
      picker.innerHTML = [
        '<div class="album-picker-box">',
        '  <h2>选择目标数码册</h2>',
        '  <input class="album-picker-search" type="search" placeholder="输入册名搜索" aria-label="搜索数码册">',
        '  <select class="album-picker-list" size="9" aria-label="数码册列表"></select>',
        '  <div class="album-picker-actions">',
        '    <button type="button" data-album-cancel>取消</button>',
        '    <button type="button" data-album-confirm>确定</button>',
        "  </div>",
        "</div>"
      ].join("");
      document.body.appendChild(picker);
      albumPickerEl = picker;
      return picker;
    }

    function chooseDigitalAlbum() {
      return window.fetch("/api/albums", { cache: "no-store" })
        .then(function (response) { return response.json(); })
        .then(function (data) {
          if (!data.ok || !data.albums || !data.albums.length) {
            throw new Error("没有可用的数码册集");
          }
          const albums = data.albums;
          const picker = getAlbumPicker();
          const search = picker.querySelector(".album-picker-search");
          const list = picker.querySelector(".album-picker-list");
          const confirm = picker.querySelector("[data-album-confirm]");
          const cancel = picker.querySelector("[data-album-cancel]");

          function render() {
            const keyword = search.value.trim().toLowerCase();
            const matches = albums.filter(function (album) {
              return !keyword || album.toLowerCase().indexOf(keyword) >= 0;
            });
            list.innerHTML = matches.map(function (album) {
              return '<option value="' + album.replace(/"/g, "&quot;") + '">' + album + "</option>";
            }).join("");
            if (list.options.length) list.selectedIndex = 0;
          }

          search.value = "";
          render();
          picker.hidden = false;
          search.focus();

          return new Promise(function (resolve) {
            function close(value) {
              picker.hidden = true;
              confirm.onclick = null;
              cancel.onclick = null;
              picker.onclick = null;
              search.oninput = null;
              resolve(value);
            }
            confirm.onclick = function () { close(list.value || null); };
            cancel.onclick = function () { close(null); };
            search.oninput = render;
            picker.onclick = function (event) {
              if (event.target === picker) close(null);
            };
          });
        });
    }

    function finishAction(message) {
      showHint(message + "，页面即将刷新显示最新结果…", 8000);
      window.setTimeout(function () {
        window.location.href = "index.html";
      }, 900);
    }

    function updateBookButton() {
      const link = photoLinks[currentIndex];
      const file = link && link.getAttribute("data-photo-file");
      const inside = !!file && bookFiles.has(file);
      bookButton.textContent = inside ? "移出画册" : "加入画册";
      bookButton.setAttribute(
        "aria-label",
        inside ? "把这张照片移出画册" : "把这张照片加入画册"
      );
    }

    function loadBookState() {
      return window.fetch("/api/book", { cache: "no-store" })
        .then(function (response) {
          return response.json().then(function (data) {
            if (!response.ok || !data.ok) throw new Error("book api failed");
            return data;
          });
        })
        .then(function (data) {
          bookFiles = new Set(data.photos || []);
          bookButton.hidden = false;
          updateBookButton();
        })
        .catch(function () {
          bookButton.hidden = true;
        });
    }

    bookButton.addEventListener("click", function () {
      if (bookBusy) return;
      const link = photoLinks[currentIndex];
      const file = link && link.getAttribute("data-photo-file");
      if (!file) {
        showHint("这张照片没有文件名信息，请运行一次 bash /root/start_sh/update-album.sh 重新生成。");
        return;
      }
      const action = bookFiles.has(file) ? "book-remove" : "book-add";
      bookBusy = true;
      bookButton.disabled = true;
      albumAction(action, { file: file })
        .then(function (data) {
          if (action === "book-add") bookFiles.add(file);
          else bookFiles.delete(file);
          updateBookButton();
          showHint((data.message || "画册已更新") + "。继续浏览照片，可把喜欢的逐张加入画册。", 6000);
        })
        .catch(function () {
          const command = "bash /root/start_sh/book-photo.sh " +
            (action === "book-add" ? "--add " : "--remove ") + file;
          showHint("画册管理服务暂不可用。在盒子上执行：" + command);
          copyCommand(command).then(function (copied) {
            if (copied && !coverHint.hidden && coverHint.firstChild) {
              coverHint.firstChild.textContent = "已复制命令：" + command;
            }
          });
        })
        .then(function () {
          bookBusy = false;
          bookButton.disabled = false;
        });
    });

    function fallbackCover(file) {
      const command = "bash /root/start_sh/set-cover.sh " + file;
      const config = '{"cover": "' + file + '"}';
      const suffix =
        " — 在盒子上执行一次即可；也可以把 " + config +
        " 写进该册目录的 album.json 后重新生成。";
      showHint("请在盒子上执行：" + command + suffix);
      copyCommand(command).then(function (copied) {
        if (copied && !coverHint.hidden) {
          coverHint.textContent = "已复制命令：" + command + suffix;
        }
      });
    }

    coverButton.addEventListener("click", function () {
      const link = photoLinks[currentIndex];
      const file = link && link.getAttribute("data-photo-file");
      if (!file) {
        showHint("这张照片没有文件名信息，请运行一次 bash /root/start_sh/update-album.sh 重新生成。");
        return;
      }
      showHint("正在设置封面，请稍候…");
      coverButton.disabled = true;
      albumAction("cover", { file: file })
        .then(function (data) { finishAction(data.message || "封面已设置"); })
        .catch(function () {
          coverButton.disabled = false;
          fallbackCover(file);
        });
    });

    function fallbackHide(file, link) {
      const names = readHidden();
      if (names.indexOf(file) < 0) {
        names.push(file);
        writeHidden(names);
      }
      hideLink(link);
      photoLinks.splice(currentIndex, 1);

      const command = "bash /root/start_sh/hide-photo.sh " + file;
      const showCommand = "bash /root/start_sh/hide-photo.sh --show " + file;
      const text =
        "已在本机隐藏 " + file +
        "。要在所有设备、刷新后都不再显示，请执行：" + command +
        " — 原文件不会被删除；恢复显示：" + showCommand;

      if (!photoLinks.length) {
        closeLightbox();
      } else {
        if (currentIndex >= photoLinks.length) currentIndex = photoLinks.length - 1;
        render(currentIndex);
        if (photoLinks.length < 2) {
          navButtons.forEach(function (button) { button.hidden = true; });
        }
      }

      showHint(text);
      const undo = document.createElement("button");
      undo.type = "button";
      undo.className = "lightbox-hint-undo";
      undo.textContent = "撤销本机隐藏";
      undo.addEventListener("click", function () {
        writeHidden(readHidden().filter(function (name) { return name !== file; }));
        window.location.reload();
      });
      coverHint.appendChild(undo);
      copyCommand(command).then(function (copied) {
        if (copied && !coverHint.hidden && coverHint.firstChild) {
          coverHint.firstChild.textContent = "已复制命令。" + text;
        }
      });
    }

    function openDeleteConfirm(file, path) {
      pendingDelete = { file: file, path: path || file };
      confirmFile.textContent = path || file;
      confirmLayer.hidden = false;
      confirmCancel.focus();
    }

    function closeDeleteConfirm() {
      pendingDelete = null;
      confirmLayer.hidden = true;
      deleteButton.disabled = false;
      deleteButton.focus();
    }

    function commitDelete() {
      if (!pendingDelete) return;
      const file = pendingDelete.file;
      const path = pendingDelete.path || file;
      confirmLayer.hidden = true;
      confirmFile.textContent = "";
      deleteButton.disabled = true;
      showHint("正在从盒子磁盘永久删除，请稍候…");
      albumAction("delete", { file: file, path: path })
        .then(function (data) {
          const link = photoLinks[currentIndex];
          if (link) hideLink(link);
          photoLinks.splice(currentIndex, 1);
          deleteButton.disabled = false;
          if (!photoLinks.length) {
            closeLightbox();
          } else {
            if (currentIndex >= photoLinks.length) currentIndex = photoLinks.length - 1;
            render(currentIndex);
          }
          showHint((data.message || "照片已删除") + "，已从本页移除；刷新后站点会自动更新。", 6000);
        })
        .catch(function (error) {
          deleteButton.disabled = false;
          showHint("删除失败：" + (error && error.message ? error.message : "请检查盒子 API"));
        });
      pendingDelete = null;
    }

    tagButton.addEventListener("click", function () {
      const link = photoLinks[currentIndex];
      const file = link && link.getAttribute("data-photo-file");
      if (!file) {
        showHint("这张照片没有文件名信息，请运行一次 bash /root/start_sh/update-album.sh 重新生成。");
        return;
      }
      const path = link.getAttribute("data-photo-path") || file;
      const tag = window.prompt("给这张照片标注景点（留空取消）：", "");
      if (tag === null || !tag.trim()) return;

      const isFilm = path.indexOf("胶片/") === 0;
      tagButton.disabled = true;
      const choice = isFilm ? chooseDigitalAlbum() : Promise.resolve(null);
      choice.then(function (target) {
        if (isFilm && !target) return null;
        const payload = { file: file, path: path, tag: tag.trim() };
        if (target) payload.target = target;
        return albumAction("tag", payload);
      })
        .then(function (data) {
          if (data) showHint(data.message || "已标注景点", 5000);
        })
        .catch(function (error) {
          showHint("标注失败：" + (error && error.message ? error.message : "请检查盒子 API"));
        })
        .then(function () { tagButton.disabled = false; });
    });

    function rotateCurrent(direction) {
      if (rotateBusy) return;
      const link = photoLinks[currentIndex];
      const file = link && link.getAttribute("data-photo-file");
      if (!file) {
        showHint("这张照片没有文件名信息，请刷新页面后重试。");
        return;
      }
      const path = link.getAttribute("data-photo-path") || file;
      const label = direction === "right" ? "右" : "左";
      rotateBusy = true;
      rotateLeftButton.disabled = true;
      rotateRightButton.disabled = true;
      showHint("正在向" + label + "旋转，请稍候…");
      albumAction("batch", {
        operation: "rotate",
        direction: direction,
        items: [{ file: file, path: path }]
      })
        .then(function (data) {
          // 缩略图文件名带内容指纹，旋转后指纹变了，
          // 所以旧链接指向的图不会自动变，必须等整站重建完再刷新。
          showHint("已向" + label + "旋转，正在重新生成缩略图，请稍候…", 20000);
          waitForRebuild(data && data.build_id, function () {
            window.location.reload();
          });
        })
        .catch(function (error) {
          showHint("旋转失败：" + (error && error.message ? error.message : "请检查盒子 API"));
        })
        .then(function () {
          rotateBusy = false;
          rotateLeftButton.disabled = false;
          rotateRightButton.disabled = false;
        });
    }

    rotateLeftButton.addEventListener("click", function () { rotateCurrent("left"); });
    rotateRightButton.addEventListener("click", function () { rotateCurrent("right"); });

    deleteButton.addEventListener("click", function () {
      const link = photoLinks[currentIndex];
      const file = link && link.getAttribute("data-photo-file");
      if (!file) {
        showHint("这张照片没有文件名信息，请运行一次 bash /root/start_sh/update-album.sh 重新生成。");
        return;
      }
      openDeleteConfirm(file, link.getAttribute("data-photo-path"));
    });

    confirmCancel.addEventListener("click", closeDeleteConfirm);
    confirmOk.addEventListener("click", commitDelete);
    confirmLayer.addEventListener("click", function (event) {
      if (event.target === confirmLayer) closeDeleteConfirm();
    });

    lightbox.addEventListener("click", function (event) {
      if (confirmLayer.hidden) return;
      if (!confirmLayer.contains(event.target)) {
        event.preventDefault();
        event.stopPropagation();
      }
    }, true);

    let currentIndex = 0;
    let lastFocused = null;
    let previousBodyOverflow = "";

    if (photoLinks.length < 2) {
      navButtons.forEach(function (button) {
        button.hidden = true;
      });
    }

    function pad(number) {
      return String(number).padStart(2, "0");
    }

    /* -----------------------------------------------------
       Zoom & pan — inspect the original photo up close
       ----------------------------------------------------- */
    const MIN_ZOOM = 1;
    const MAX_ZOOM = 10;
    let zoom = 1;
    let panX = 0;
    let panY = 0;
    let dragging = false;
    let dragPointerId = null;
    let dragStartX = 0;
    let dragStartY = 0;
    let panStartX = 0;
    let panStartY = 0;
    let lastPinchDistance = 0;
    let lastPinchX = 0;
    let lastPinchY = 0;
    let pinchActive = false;
    let touchPanStartX = 0;
    let touchPanStartY = 0;
    let touchMoved = false;
    let lastTapTime = 0;
    let lastTapX = 0;
    let lastTapY = 0;

    function clamp(value, min, max) {
      return Math.min(max, Math.max(min, value));
    }

    function viewportCenter() {
      const rect = viewport.getBoundingClientRect();
      return { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2 };
    }

    function nativeZoom() {
      const shown = lightboxImg.offsetWidth;
      const natural = lightboxImg.naturalWidth;
      if (!shown || !natural) return 2;
      return clamp(natural / shown, MIN_ZOOM, MAX_ZOOM);
    }

    function clampPan() {
      const rect = viewport.getBoundingClientRect();
      const maxX = Math.max(0, (rect.width * (zoom - 1)) / 2);
      const maxY = Math.max(0, (rect.height * (zoom - 1)) / 2);
      panX = clamp(panX, -maxX, maxX);
      panY = clamp(panY, -maxY, maxY);
    }

    function applyZoom() {
      clampPan();
      lightboxImg.style.transform =
        "translate(" + panX + "px, " + panY + "px) scale(" + zoom + ")";
      zoomLevel.textContent = "×" + zoom.toFixed(1);
      viewport.classList.toggle("is-zoomed", zoom > 1.001);
      const isNative = Math.abs(zoom - nativeZoom()) < 0.05;
      zoomButtons.forEach(function (button) {
        const action = button.getAttribute("data-zoom");
        if (action === "out" || action === "reset") {
          button.disabled = zoom <= MIN_ZOOM + 0.001;
        } else if (action === "in") {
          button.disabled = zoom >= MAX_ZOOM - 0.001;
        } else if (action === "native") {
          button.classList.toggle("is-active", isNative);
        }
      });
    }

    function zoomAt(nextZoom, clientX, clientY) {
      const next = clamp(nextZoom, MIN_ZOOM, MAX_ZOOM);
      if (Math.abs(next - zoom) < 0.001) return;
      const rect = viewport.getBoundingClientRect();
      const anchorX = clientX - (rect.left + rect.width / 2);
      const anchorY = clientY - (rect.top + rect.height / 2);
      const ratio = next / zoom;
      panX = anchorX - (anchorX - panX) * ratio;
      panY = anchorY - (anchorY - panY) * ratio;
      zoom = next;
      if (zoom <= MIN_ZOOM + 0.001) {
        zoom = MIN_ZOOM;
        panX = 0;
        panY = 0;
      }
      applyZoom();
    }

    function resetZoom() {
      zoom = 1;
      panX = 0;
      panY = 0;
      dragging = false;
      viewport.classList.remove("is-dragging");
      applyZoom();
    }

    zoomButtons.forEach(function (button) {
      button.addEventListener("click", function () {
        const action = button.getAttribute("data-zoom");
        const center = viewportCenter();
        if (action === "in") {
          zoomAt(zoom * 1.5, center.x, center.y);
        } else if (action === "out") {
          zoomAt(zoom / 1.5, center.x, center.y);
        } else if (action === "native") {
          const target = nativeZoom();
          zoomAt(Math.abs(zoom - target) < 0.05 ? MIN_ZOOM : target, center.x, center.y);
        } else {
          zoomAt(MIN_ZOOM, center.x, center.y);
        }
      });
    });

    viewport.addEventListener(
      "wheel",
      function (event) {
        event.preventDefault();
        const delta = event.deltaMode === 1 ? event.deltaY * 16 : event.deltaY;
        zoomAt(zoom * Math.exp(-delta * 0.0015), event.clientX, event.clientY);
      },
      { passive: false }
    );

    viewport.addEventListener("dblclick", function (event) {
      event.preventDefault();
      zoomAt(zoom > 1.05 ? MIN_ZOOM : 2.5, event.clientX, event.clientY);
    });

    viewport.addEventListener("pointerdown", function (event) {
      if (event.pointerType === "touch") return;
      if (zoom <= 1.001 || (event.pointerType === "mouse" && event.button !== 0)) return;
      dragging = true;
      dragPointerId = event.pointerId;
      dragStartX = event.clientX;
      dragStartY = event.clientY;
      panStartX = panX;
      panStartY = panY;
      viewport.classList.add("is-dragging");
      try {
        if (viewport.setPointerCapture) viewport.setPointerCapture(event.pointerId);
      } catch (error) {
        /* pointer capture is best-effort */
      }
      event.preventDefault();
    });

    viewport.addEventListener("pointermove", function (event) {
      if (!dragging || event.pointerId !== dragPointerId) return;
      panX = panStartX + (event.clientX - dragStartX);
      panY = panStartY + (event.clientY - dragStartY);
      applyZoom();
    });

    function endDrag(event) {
      if (!dragging || (event && event.pointerId !== dragPointerId)) return;
      dragging = false;
      dragPointerId = null;
      viewport.classList.remove("is-dragging");
    }

    viewport.addEventListener("pointerup", endDrag);
    viewport.addEventListener("pointercancel", endDrag);

    function touchDistance(touches) {
      const dx = touches[0].clientX - touches[1].clientX;
      const dy = touches[0].clientY - touches[1].clientY;
      return Math.sqrt(dx * dx + dy * dy);
    }

    viewport.addEventListener(
      "touchstart",
      function (event) {
        if (event.touches.length === 2) {
          pinchActive = true;
          touchMoved = true;
          lastPinchDistance = touchDistance(event.touches);
          lastPinchX = (event.touches[0].clientX + event.touches[1].clientX) / 2;
          lastPinchY = (event.touches[0].clientY + event.touches[1].clientY) / 2;
          event.preventDefault();
        } else if (event.touches.length === 1) {
          touchPanStartX = event.touches[0].clientX;
          touchPanStartY = event.touches[0].clientY;
          panStartX = panX;
          panStartY = panY;
          touchMoved = false;
        }
      },
      { passive: false }
    );

    viewport.addEventListener(
      "touchmove",
      function (event) {
        if (event.touches.length === 2) {
          const distance = touchDistance(event.touches);
          const centerX = (event.touches[0].clientX + event.touches[1].clientX) / 2;
          const centerY = (event.touches[0].clientY + event.touches[1].clientY) / 2;
          if (lastPinchDistance > 0 && distance > 0) {
            zoomAt(zoom * (distance / lastPinchDistance), centerX, centerY);
          }
          panX += centerX - lastPinchX;
          panY += centerY - lastPinchY;
          applyZoom();
          lastPinchDistance = distance;
          lastPinchX = centerX;
          lastPinchY = centerY;
          touchMoved = true;
          event.preventDefault();
          return;
        }
        if (event.touches.length === 1 && zoom > 1.001) {
          const dx = event.touches[0].clientX - touchPanStartX;
          const dy = event.touches[0].clientY - touchPanStartY;
          if (Math.abs(dx) > 4 || Math.abs(dy) > 4) touchMoved = true;
          panX = panStartX + dx;
          panY = panStartY + dy;
          applyZoom();
          event.preventDefault();
        }
      },
      { passive: false }
    );

    viewport.addEventListener("touchend", function (event) {
      if (event.touches.length === 0) {
        lastPinchDistance = 0;
        if (pinchActive) {
          pinchActive = false;
          lastTapTime = 0;
          return;
        }
      }
      if (event.touches.length !== 0 || event.changedTouches.length !== 1) return;
      if (touchMoved) {
        lastTapTime = 0;
        return;
      }
      const touch = event.changedTouches[0];
      const now = Date.now();
      const isDoubleTap =
        now - lastTapTime < 320 &&
        Math.abs(touch.clientX - lastTapX) < 32 &&
        Math.abs(touch.clientY - lastTapY) < 32;
      if (isDoubleTap) {
        zoomAt(zoom > 1.05 ? MIN_ZOOM : 2.5, touch.clientX, touch.clientY);
        lastTapTime = 0;
      } else {
        lastTapTime = now;
        lastTapX = touch.clientX;
        lastTapY = touch.clientY;
      }
    });

    viewport.addEventListener("touchcancel", function () {
      lastPinchDistance = 0;
      pinchActive = false;
    });

    lightboxImg.addEventListener("load", function () {
      applyZoom();
    });

    let originalLoadToken = 0;

    function preload(index) {
      const link = photoLinks[(index + photoLinks.length) % photoLinks.length];
      const thumb = link && link.querySelector("img");
      // 只预热缩略图：原图体积大，提前并发预取会挤占当前照片的带宽
      const source = thumb && (thumb.currentSrc || thumb.src);
      if (!source) return;
      const image = new Image();
      image.src = source;
    }

    function preloadNeighbours(index) {
      if (photoLinks.length < 2) return;
      preload(index - 1);
      preload(index + 1);
    }

    function render(index) {
      const link = photoLinks[index];
      const image = link.querySelector("img");
      const location = link.getAttribute("data-location");
      const text = link.getAttribute("data-caption") || image.alt || "";
      const total = photoLinks.length;

      currentIndex = index;
      lightbox.classList.remove("is-ready");
      resetZoom();
      coverHint.hidden = true;

      const originalSrc = link.getAttribute("href");
      const thumbSrc = image ? (image.currentSrc || image.src) : "";
      const token = ++originalLoadToken;

      // 先显示已加载的缩略图，再后台静默升级到原图，避免等待原图时黑屏
      lightboxImg.src = thumbSrc || originalSrc;
      lightboxImg.alt = image ? image.alt : text;
      caption.textContent = location ? text + " · " + location : text;
      counter.textContent = pad(index + 1) + " / " + pad(total);
      updateBookButton();
      preloadNeighbours(index);

      if (lightboxImg.complete) {
        window.requestAnimationFrame(function () {
          lightbox.classList.add("is-ready");
        });
      } else {
        lightboxImg.addEventListener(
          "load",
          function () {
            lightbox.classList.add("is-ready");
          },
          { once: true }
        );
      }

      if (originalSrc && originalSrc !== thumbSrc) {
        const loader = new Image();
        loader.onload = function () {
          if (token === originalLoadToken) lightboxImg.src = originalSrc;
        };
        loader.src = originalSrc;
      }
    }

    function openLightbox(index, trigger) {
      lastFocused = trigger || document.activeElement;
      previousBodyOverflow = document.body.style.overflow;
      lightbox.setAttribute("aria-hidden", "false");
      document.body.classList.add("lightbox-open");
      render(index);

      window.requestAnimationFrame(function () {
        lightbox.classList.add("is-open");
        closeButton.focus();
      });
    }

    function closeLightbox() {
      if (!confirmLayer.hidden) {
        confirmLayer.hidden = true;
        pendingDelete = null;
      }
      resetZoom();
      lightbox.classList.remove("is-open", "is-ready");
      lightbox.setAttribute("aria-hidden", "true");
      document.body.classList.remove("lightbox-open");
      document.body.style.overflow = previousBodyOverflow;
      if (lastFocused && typeof lastFocused.focus === "function") {
        lastFocused.focus();
      }
    }

    function showRelative(direction) {
      const nextIndex =
        (currentIndex + direction + photoLinks.length) % photoLinks.length;
      render(nextIndex);
    }

    function bindPhotoLinks() {
      photoLinks.forEach(function (link) {
        if (link.getAttribute("data-lightbox-bound") === "1") return;
        link.setAttribute("data-lightbox-bound", "1");
        link.addEventListener("click", function (event) {
          event.preventDefault();
          const index = photoLinks.indexOf(link);
          if (index >= 0) openLightbox(index, link);
        });
      });
    }

    function refreshLightbox() {
      photoLinks = Array.prototype.slice.call(
        document.querySelectorAll(".photo-link[data-caption]")
      );
      bindPhotoLinks();
      if (currentIndex >= photoLinks.length) currentIndex = 0;
      const single = photoLinks.length < 2;
      navButtons.forEach(function (button) { button.hidden = single; });
      if (lightbox.classList.contains("is-open")) closeLightbox();
    }

    window.SHIGUANG_LIGHTBOX = { refresh: refreshLightbox };
    bindPhotoLinks();
    loadBookState();

    closeButton.addEventListener("click", closeLightbox);
    prevButton.addEventListener("click", function () {
      showRelative(-1);
    });
    nextButton.addEventListener("click", function () {
      showRelative(1);
    });

    lightbox.addEventListener("click", function (event) {
      if (event.target === lightbox) closeLightbox();
    });

    /* Swipe between photos on touch devices */
    let touchStartX = 0;
    let touchStartY = 0;
    let touchStartTime = 0;
    let trackingTouch = false;

    lightbox.addEventListener(
      "touchstart",
      function (event) {
        if (!confirmLayer.hidden || event.touches.length !== 1 || photoLinks.length < 2 || zoom > 1.001) {
          trackingTouch = false;
          return;
        }
        const touch = event.touches[0];
        touchStartX = touch.clientX;
        touchStartY = touch.clientY;
        touchStartTime = Date.now();
        trackingTouch = true;
      },
      { passive: true }
    );

    lightbox.addEventListener(
      "touchend",
      function (event) {
        if (!trackingTouch) return;
        trackingTouch = false;

        const touch = event.changedTouches[0];
        if (!touch) return;

        const deltaX = touch.clientX - touchStartX;
        const deltaY = touch.clientY - touchStartY;
        const isHorizontal =
          Math.abs(deltaX) > 48 && Math.abs(deltaX) > Math.abs(deltaY) * 1.2;
        const isQuick = Date.now() - touchStartTime < 700;

        if (!isHorizontal || !isQuick) return;

        event.preventDefault();
        showRelative(deltaX < 0 ? 1 : -1);
      },
      { passive: false }
    );

    lightbox.addEventListener("touchcancel", function () {
      trackingTouch = false;
    });

    document.addEventListener("keydown", function (event) {
      if (!lightbox.classList.contains("is-open")) return;

      if (!confirmLayer.hidden) {
        event.preventDefault();
        if (event.key === "Escape") closeDeleteConfirm();
        else if (event.key === "Enter") commitDelete();
        return;
      }

      if (event.key === "Escape") {
        event.preventDefault();
        closeLightbox();
        return;
      }

      if (event.key === "ArrowLeft") {
        event.preventDefault();
        showRelative(-1);
        return;
      }

      if (event.key === "ArrowRight") {
        event.preventDefault();
        showRelative(1);
        return;
      }

      if (event.key === "Home") {
        event.preventDefault();
        render(0);
        return;
      }

      if (event.key === "End") {
        event.preventDefault();
        render(photoLinks.length - 1);
        return;
      }

      if (
        event.key === "+" ||
        event.key === "=" ||
        event.key === "-" ||
        event.key === "_" ||
        event.key === "0"
      ) {
        event.preventDefault();
        const center = viewportCenter();
        if (event.key === "0") {
          resetZoom();
        } else if (event.key === "+" || event.key === "=") {
          zoomAt(zoom * 1.5, center.x, center.y);
        } else {
          zoomAt(zoom / 1.5, center.x, center.y);
        }
        return;
      }

      if (event.key !== "Tab") return;

      const focusable = zoomButtons
        .concat([rotateLeftButton, rotateRightButton, coverButton, tagButton, deleteButton, closeButton, prevButton, nextButton])
        .filter(function (button) {
          return !button.hidden && !button.disabled && button.offsetParent !== null;
        });
      if (!focusable.length) return;

      const first = focusable[0];
      const last = focusable[focusable.length - 1];

      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    });

    const chapterRoots = Array.prototype.slice.call(document.querySelectorAll(".chapter"));
    if (chapterRoots.length) {
      const figures = chapterRoots.reduce(function (all, root) {
        return all.concat(Array.prototype.slice.call(root.querySelectorAll(".photo")));
      }, []);
      const selected = new Map();

      const batchBar = document.createElement("div");
      batchBar.className = "batch-bar";
      batchBar.hidden = true;
      batchBar.innerHTML = [
        '<span class="batch-count"></span>',
        '<button type="button" data-batch-rotate-left>向左旋转</button>',
        '<button type="button" data-batch-rotate-right>向右旋转</button>',
        '<button type="button" data-batch-tag>批量标景点</button>',
        '<button type="button" data-batch-delete>批量删除</button>',
        '<button type="button" data-batch-clear>取消选择</button>'
      ].join("");
      document.body.appendChild(batchBar);

      async function rotateSelected(direction, button) {
        const items = Array.from(selected.values());
        if (!items.length) return;
        const label = direction === "right" ? "右" : "左";
        button.disabled = true;
        let done = 0;
        let buildId = null;
        for (const item of items) {
          batchCount.textContent = "正在" + label + "转 " + (done + 1) + "/" + items.length + " 张";
          showHint("正在向" + label + "旋转：" + (done + 1) + "/" + items.length, 2500);
          try {
            const result = await albumAction("batch", { operation: "rotate", direction: direction, items: [item] });
            if (result && result.build_id) buildId = result.build_id;
            done += 1;
          } catch (error) {
            showHint("旋转失败：" + (error && error.message ? error.message : "请检查盒子 API"));
            break;
          }
        }
        const summary = "已" + label + "转 " + done + "/" + items.length + " 张";
        batchCount.textContent = summary;
        clearSelection();
        batchCount.textContent = summary;
        batchBar.hidden = false;
        window.setTimeout(updateBatchBar, 2500);
        button.disabled = false;
        if (!done) return;
        showHint(summary + "，正在重新生成缩略图，完成后页面自动刷新…", 20000);
        waitForRebuild(buildId, function () {
          window.location.reload();
        });
      }

      batchBar.querySelector("[data-batch-rotate-left]").onclick = function () {
        rotateSelected("left", this);
      };
      batchBar.querySelector("[data-batch-rotate-right]").onclick = function () {
        rotateSelected("right", this);
      };

      batchBar.querySelector("[data-batch-tag]").onclick = async function () {
        const items = Array.from(selected.values());
        if (!items.length) return;
        const tag = window.prompt("给选中的 " + items.length + " 张照片统一标注景点：", "");
        if (tag === null || !tag.trim()) return;
        const button = this;
        button.disabled = true;

        let target = null;
        const needTarget = items.some(function (item) {
          return (item.path || "").indexOf("胶片/") === 0;
        });
        if (needTarget) {
          batchCount.textContent = "正在选择目标册…";
          target = await chooseDigitalAlbum();
          if (!target) {
            button.disabled = false;
            updateBatchBar();
            return;
          }
        }

        let done = 0;
        for (const item of items) {
          batchCount.textContent = "正在处理 " + (done + 1) + "/" + items.length + " 张";
          showHint(
            (target ? "正在移动到 " + target + "：" : "正在标注：") + (done + 1) + "/" + items.length,
            2500
          );
          const payload = { file: item.file, path: item.path, tag: tag.trim() };
          if (target) payload.target = target;
          try {
            await albumAction("tag", payload);
            done += 1;
          } catch (error) {
            showHint("处理失败：" + (error && error.message ? error.message : "请检查盒子 API"));
            break;
          }
        }

        const summary = "已完成 " + done + "/" + items.length + " 张" + (target ? "，目标：" + target : "");
        batchCount.textContent = summary;
        showHint(summary + "，后台正在更新页面，稍后会自动刷新。", 8000);
        clearSelection();
        batchCount.textContent = summary;
        batchBar.hidden = false;
        window.setTimeout(updateBatchBar, 2500);
        window.setTimeout(function () { window.location.reload(); }, 8000);
        button.disabled = false;
      };

      batchBar.querySelector("[data-batch-delete]").onclick = async function () {
        const items = Array.from(selected.values());
        if (!items.length) return;
        if (!window.confirm("确定永久删除选中的 " + items.length + " 张照片？此操作不可恢复。")) return;
        const button = this;
        button.disabled = true;
        let done = 0;
        for (const item of items) {
          batchCount.textContent = "正在删除 " + (done + 1) + "/" + items.length + " 张";
          showHint("正在删除：" + (done + 1) + "/" + items.length, 2500);
          try {
            await albumAction("delete", { file: item.file, path: item.path });
            done += 1;
          } catch (error) {
            showHint("删除失败：" + (error && error.message ? error.message : "请检查盒子 API"));
            break;
          }
        }
        showHint("已删除 " + done + "/" + items.length + " 张，后台正在更新页面，稍后会自动刷新。", 8000);
        clearSelection();
        window.setTimeout(function () { window.location.reload(); }, 8000);
        button.disabled = false;
      };

      batchBar.querySelector("[data-batch-clear]").onclick = clearSelection;

      const batchCount = batchBar.querySelector(".batch-count");

      function syncChapterButtons() {
        document.querySelectorAll("[data-select-chapter]").forEach(function (button) {
          const root = button.closest(".chapter");
          if (!root) return;
          const boxes = Array.prototype.slice.call(root.querySelectorAll(".photo-select"));
          const allSelected = boxes.length > 0 && boxes.every(function (box) { return box.checked; });
          button.textContent = allSelected ? "取消全选" : "全选本章";
        });
      }

      function updateBatchBar() {
        batchCount.textContent = "已选 " + selected.size + " 张";
        batchBar.hidden = selected.size === 0;
        syncChapterButtons();
      }

      function clearSelection() {
        selected.clear();
        figures.forEach(function (figure) {
          const box = figure.querySelector(".photo-select");
          if (box) box.checked = false;
        });
        updateBatchBar();
      }

      figures.forEach(function (figure) {
        const link = figure.querySelector(".photo-link[data-photo-file]");
        if (!link) return;
        const key = link.getAttribute("data-photo-path") || link.getAttribute("data-photo-file");
        const box = document.createElement("input");
        box.type = "checkbox";
        box.className = "photo-select";
        box.setAttribute("aria-label", "选择这张照片");
        box.addEventListener("change", function () {
          if (box.checked) {
            selected.set(key, {
              file: link.getAttribute("data-photo-file"),
              path: key
            });
          } else {
            selected.delete(key);
          }
          updateBatchBar();
        });
        figure.appendChild(box);
      });

      chapterRoots.forEach(function (root) {
        const button = root.querySelector("[data-select-chapter]");
        if (!button) return;
        button.onclick = function () {
          const boxes = Array.prototype.slice.call(root.querySelectorAll(".photo-select"));
          if (!boxes.length) return;
          const allSelected = boxes.every(function (box) { return box.checked; });
          boxes.forEach(function (box) {
            if (box.checked !== allSelected) return;
            box.checked = !allSelected;
            box.dispatchEvent(new Event("change", { bubbles: true }));
          });
          syncChapterButtons();
        };
      });
    }
  }
})();
