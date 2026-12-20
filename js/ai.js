/* =========================================================
   水上行走 SHIGUANG — 问相册 (Local AI)
   H618 nginx /ai/api/ → 3090 主机 Ollama (Qwen2.5)
   ========================================================= */

(function () {
  "use strict";

  var root = document.getElementById("ai-chat");
  if (!root) return;

  var API = "/ai/api";
  var DEFAULT_MODEL = "qwen2.5:7b";
  var contextText =
    typeof window.AI_CONTEXT === "string" ? window.AI_CONTEXT : "";

  var messagesEl = document.getElementById("ai-messages");
  var form = document.getElementById("ai-form");
  var input = document.getElementById("ai-input");
  var sendBtn = document.getElementById("ai-send");
  var modelSel = document.getElementById("ai-model");
  var clearBtn = document.getElementById("ai-clear");
  var suggestEl = document.getElementById("ai-suggest");
  var statusEl = root.querySelector(".ai-status");
  var statusText = document.getElementById("ai-status-text");

  if (!messagesEl || !form || !input || !sendBtn || !modelSel) return;

  var welcomeHTML = messagesEl.innerHTML;
  var history = [];
  var busy = false;

  function systemPrompt() {
    return (
      "你是“水上行走”电子画册网站的本地中文 AI 助手，运行在公司 3090 显卡主机上的 Qwen 模型中，通过 H618 盒子提供服务。\n" +
      "用户是一名摄影爱好者，运营着名为“拾光画册”的个人相册网站。请结合下面的画册资料回答关于相册、照片、相机和旅途的问题；" +
      "资料里没有的信息请如实说明不知道，不要编造数据。\n" +
      "请直接给出简洁、自然的回答：只给一个最佳版本，不要列出多个备选，不要自我解释或加括号注释，不要重复问题；一般控制在 150 字以内，除非用户要求详细展开。\n" +
      (contextText ? "\n【画册资料】\n" + contextText : "")
    );
  }

  function setStatus(text, isBusy) {
    if (statusText) statusText.textContent = text;
    if (statusEl) statusEl.classList.toggle("is-busy", !!isBusy);
  }

  function scrollToBottom() {
    messagesEl.scrollTop = messagesEl.scrollHeight;
  }

  function addMessage(role, text) {
    var wrap = document.createElement("div");
    wrap.className = "ai-msg ai-msg--" + (role === "user" ? "user" : "bot");
    if (role !== "user") {
      var who = document.createElement("p");
      who.className = "ai-who";
      who.textContent = "画册助手";
      wrap.appendChild(who);
    }
    var body = document.createElement("p");
    body.className = "ai-body";
    body.textContent = text;
    wrap.appendChild(body);
    messagesEl.appendChild(wrap);
    scrollToBottom();
    return wrap;
  }

  function growInput() {
    input.style.height = "auto";
    input.style.height = Math.min(input.scrollHeight, 150) + "px";
  }

  function setBusy(state) {
    busy = state;
    sendBtn.disabled = state;
    input.disabled = state;
    setStatus(state ? "本地模型思考中…" : "本地模型 · 就绪", state);
  }

  function loadModels() {
    fetch(API + "/tags")
      .then(function (res) {
        if (!res.ok) throw new Error("tags failed");
        return res.json();
      })
      .then(function (data) {
        var names = (data.models || [])
          .map(function (m) {
            return m.name;
          })
          .filter(function (n) {
            return /^qwen2\.5:(7b|14b)/i.test(n);
          });
        if (!names.length) return;
        var preferred = ["qwen2.5:7b", "qwen2.5:14b-instruct-q4_K_M"];
        var ordered = preferred
          .filter(function (n) {
            return names.indexOf(n) !== -1;
          })
          .concat(
            names.filter(function (n) {
              return preferred.indexOf(n) === -1;
            })
          );
        modelSel.innerHTML = "";
        ordered.forEach(function (name) {
          var opt = document.createElement("option");
          opt.value = name;
          opt.textContent =
            name.indexOf("14b") !== -1 ? "Qwen2.5-14B" : "Qwen2.5-7B";
          modelSel.appendChild(opt);
        });
        var saved = null;
        try {
          saved = localStorage.getItem("ai-model");
        } catch (e) {}
        if (saved && ordered.indexOf(saved) !== -1) modelSel.value = saved;
        else if (ordered.indexOf(DEFAULT_MODEL) !== -1) modelSel.value = DEFAULT_MODEL;
      })
      .catch(function () {
        /* 保持默认单选项 */
      });
  }

  function failureHint(status) {
    if (status === 403) {
      return "当前网络无法调用 AI 接口（仅 Tailscale 内网开放）。请通过 http://100.93.37.5:8080/ai.html 访问。";
    }
    if (status === 502 || status === 504) {
      return "3090 主机上的本地模型暂时不可用，请稍后再试。";
    }
    return "请求失败（HTTP " + status + "），请确认 3090 主机上的 Ollama 正在运行。";
  }

  function ask(text) {
    if (busy || !text.trim()) return;
    history.push({ role: "user", content: text });
    addMessage("user", text);
    var botEl = addMessage("bot", "…");
    botEl.classList.add("ai-msg--pending");
    var bodyEl = botEl.querySelector(".ai-body");
    setBusy(true);

    var acc = "";
    var model = modelSel.value || DEFAULT_MODEL;

    fetch(API + "/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        model: model,
        stream: true,
        messages: [{ role: "system", content: systemPrompt() }].concat(history),
        options: { temperature: 0.5 }
      })
    })
      .then(function (res) {
        if (!res.ok) throw new Error(failureHint(res.status));
        var reader = res.body.getReader();
        var decoder = new TextDecoder();
        var buffer = "";

        function pump() {
          return reader.read().then(function (chunk) {
            if (chunk.done) {
              if (!acc) {
                botEl.classList.remove("ai-msg--pending");
                bodyEl.textContent = "（没有收到回复，请稍后再试）";
              } else {
                history.push({ role: "assistant", content: acc });
              }
              return;
            }
            buffer += decoder.decode(chunk.value, { stream: true });
            var idx;
            while ((idx = buffer.indexOf("\n")) >= 0) {
              var line = buffer.slice(0, idx).trim();
              buffer = buffer.slice(idx + 1);
              if (!line) continue;
              var data;
              try {
                data = JSON.parse(line);
              } catch (e) {
                continue;
              }
              if (data.error) throw new Error(data.error);
              var piece = data.message && data.message.content;
              if (piece) {
                if (botEl.classList.contains("ai-msg--pending")) {
                  botEl.classList.remove("ai-msg--pending");
                  botEl.classList.add("ai-msg--streaming");
                  acc = "";
                }
                acc += piece;
                bodyEl.textContent = acc;
                scrollToBottom();
              }
            }
            return pump();
          });
        }

        return pump();
      })
      .catch(function (err) {
        botEl.classList.remove("ai-msg--pending");
        bodyEl.textContent =
          err && err.message ? err.message : "请求失败，请稍后再试。";
        bodyEl.classList.add("ai-error");
        history.pop();
      })
      .then(function () {
        botEl.classList.remove("ai-msg--pending");
        botEl.classList.remove("ai-msg--streaming");
        setBusy(false);
        input.focus();
      });
  }

  function resetChat() {
    if (busy) return;
    history = [];
    messagesEl.innerHTML = welcomeHTML;
    if (suggestEl) suggestEl.hidden = false;
    scrollToBottom();
    input.value = "";
    growInput();
    input.focus();
  }

  form.addEventListener("submit", function (event) {
    event.preventDefault();
    var text = input.value.trim();
    if (!text) return;
    input.value = "";
    growInput();
    if (suggestEl && history.length === 0) suggestEl.hidden = true;
    ask(text);
  });

  input.addEventListener("input", growInput);

  input.addEventListener("keydown", function (event) {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      form.requestSubmit();
    }
  });

  if (suggestEl) {
    suggestEl.addEventListener("click", function (event) {
      var btn = event.target.closest("button");
      if (!btn || busy) return;
      var text = btn.getAttribute("data-prompt") ||
        (btn.querySelector(".ai-suggest-text") || btn).textContent.trim();
      suggestEl.hidden = true;
      ask(text);
    });
  }

  if (clearBtn) clearBtn.addEventListener("click", resetChat);

  modelSel.addEventListener("change", function () {
    try {
      localStorage.setItem("ai-model", modelSel.value);
    } catch (e) {}
  });

  loadModels();
  growInput();
})();
