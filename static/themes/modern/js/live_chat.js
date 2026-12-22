/* @license magnet:?xt=urn:btih:0b31508aeb0634b347b8270c7bee4d411b5d4109&dn=agpl-3.0.txt AGPL-3.0 */

(function () {
  var chatContainer = document.getElementById("live-chat-container");
  if (!chatContainer || !chatContainer.dataset.vid) return;

  var toggleBtn = document.getElementById("live-chat-toggle");
  var indicator = document.getElementById("live-chat-indicator");
  var vid = chatContainer.dataset.vid;
  var BASE_DELAY_MS = 2000;
  var MAX_DELAY_MS = 60000;
  var eventSource = null;
  var reconnectTimer = null;
  var reconnectAttempt = 0;
  var isUnloading = false;
  var isPaused = false;

  if (toggleBtn) {
    toggleBtn.addEventListener("click", function () {
      isPaused = !isPaused;
      toggleBtn.setAttribute("aria-pressed", isPaused ? "true" : "false");
      toggleBtn.textContent = isPaused ? I18n.t("Resume") : I18n.t("Pause");
      if (indicator) {
        indicator.classList.toggle("animate-ping", !isPaused);
        indicator.classList.toggle("opacity-40", isPaused);
      }
      if (window.helpers && typeof window.helpers.announce === "function") {
        window.helpers.announce(
          isPaused ? I18n.t("Live chat paused") : I18n.t("Live chat resumed"),
          "polite"
        );
      }
    });
  }

  function clearReconnectTimer() {
    if (reconnectTimer) {
      clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
  }

  function cleanup() {
    isUnloading = true;
    clearReconnectTimer();
    if (eventSource) {
      eventSource.close();
      eventSource = null;
    }
  }

  function connectChat() {
    if (isUnloading) return;
    clearReconnectTimer();
    if (eventSource) {
      eventSource.close();
      eventSource = null;
    }
    eventSource = new EventSource("/live/chat/" + encodeURIComponent(vid));

    eventSource.onopen = function () {
      reconnectAttempt = 0;
    };

    eventSource.onmessage = function (event) {
      if (isPaused) return;
      var data;
      try {
        data = JSON.parse(event.data);
      } catch {
        return;
      }
      if (!data || typeof data !== "object") return;

      var loadingMsg = chatContainer.querySelector(".text-center");
      if (loadingMsg) chatContainer.innerHTML = "";

      var isAtBottom =
        chatContainer.scrollHeight - chatContainer.clientHeight <= chatContainer.scrollTop + 50;

      var msgEl = document.createElement("div");
      msgEl.className =
        "py-1 px-2 hover:bg-surface-variant/10 transition-colors rounded break-words break-all";

      var userSpan = document.createElement("span");
      userSpan.className = "font-bold text-primary mr-1 whitespace-nowrap";
      userSpan.textContent = data.user + ":";

      var textSpan = document.createElement("span");
      textSpan.className = "text-on-surface opacity-90";
      textSpan.textContent = data.text;

      msgEl.appendChild(userSpan);
      msgEl.appendChild(textSpan);
      chatContainer.appendChild(msgEl);

      if (window.dm && window.dm_status) {
        var commentObj = {
          text: "\n" + data.text,
          mode: "rtl",
          style: {
            fontSize: "25px",
            color: "#ffffff",
            textShadow: "-1px -1px #000, -1px 1px #000, 1px -1px #000, 1px 1px #000",
            font: "25px sans-serif",
            whiteSpace: "pre",
          },
        };
        if (
          !window.MikuPlayerUI ||
          typeof window.MikuPlayerUI.shouldShowDanmakuComment !== "function" ||
          window.MikuPlayerUI.shouldShowDanmakuComment(commentObj)
        ) {
          window.dm.emit(commentObj);
        }
      }

      if (isAtBottom) {
        chatContainer.scrollTop = chatContainer.scrollHeight;
      }

      if (chatContainer.children.length > 200) {
        chatContainer.removeChild(chatContainer.firstChild);
      }
    };

    eventSource.onerror = function () {
      if (eventSource) {
        eventSource.close();
        eventSource = null;
      }
      if (isUnloading) return;
      clearReconnectTimer();
      var delay =
        Math.min(MAX_DELAY_MS, BASE_DELAY_MS * Math.pow(2, reconnectAttempt)) +
        Math.floor(Math.random() * 500);
      reconnectAttempt++;
      reconnectTimer = setTimeout(connectChat, delay);
    };
  }

  window.addEventListener("beforeunload", cleanup);
  window.addEventListener("pagehide", cleanup);
  window.addEventListener("pageshow", function (event) {
    if (event.persisted) {
      isUnloading = false;
      connectChat();
    }
  });
  connectChat();
})();

/* @license-end */
