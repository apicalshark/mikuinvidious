/* @license magnet:?xt=urn:btih:0b31508aeb0634b347b8270c7bee4d411b5d4109&dn=agpl-3.0.txt AGPL-3.0 */

(function () {
  var chatContainer = document.getElementById("live-chat-container");
  if (!chatContainer || !chatContainer.dataset.vid) return;

  var toggleBtn = document.getElementById("live-chat-toggle");
  var indicator = document.getElementById("live-chat-indicator");
  var statusBar = document.getElementById("live-chat-status");
  var statusText = document.getElementById("live-chat-status-text");
  var reconnectBtn = document.getElementById("live-chat-reconnect");
  var vid = chatContainer.dataset.vid;
  var BASE_DELAY_MS = 2000;
  var MAX_DELAY_MS = 60000;
  var MAX_AUTO_RECONNECT_ATTEMPTS = 5;
  var RECONNECT_COOLDOWN_MS = 2000;
  var INDICATOR_BASE_CLASS = "w-2 h-2 rounded-full shrink-0 motion-reduce:animate-none";

  var eventSource = null;
  var reconnectTimer = null;
  var countdownTimer = null;
  var reconnectCooldownTimer = null;
  var reconnectCooldownUntil = 0;
  var reconnectDeadline = 0;
  var reconnectAttempt = 0;
  var isUnloading = false;
  var isPaused = false;
  var pendingRetryOnVisible = false;
  var state = "connecting";

  function announcePolite(message) {
    if (window.helpers && typeof window.helpers.announce === "function" && message) {
      window.helpers.announce(message, "polite");
    }
  }

  function isBrowserOffline() {
    return typeof navigator !== "undefined" && navigator.onLine === false;
  }

  function clearReconnectTimers() {
    if (reconnectTimer) {
      clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
    if (countdownTimer) {
      clearInterval(countdownTimer);
      countdownTimer = null;
    }
    reconnectDeadline = 0;
  }

  function clearCooldownTimer() {
    if (reconnectCooldownTimer) {
      clearTimeout(reconnectCooldownTimer);
      reconnectCooldownTimer = null;
    }
  }

  function syncReconnectButton() {
    if (!reconnectBtn) return;
    var coolingDown = Date.now() < reconnectCooldownUntil;
    reconnectBtn.disabled = state === "connecting" || coolingDown;
  }

  function updateIndicator() {
    if (!indicator) return;
    var stateClass = "bg-on-surface-variant/50";
    if (state === "connected" && !isPaused) {
      stateClass = "bg-red-500 animate-ping";
    } else if (state === "paused") {
      stateClass = "bg-on-surface-variant opacity-40";
    } else if (state === "reconnecting" || state === "disconnected") {
      stateClass = "bg-amber-500";
    }
    indicator.className = INDICATOR_BASE_CLASS + " " + stateClass;
    indicator.dataset.state = state;
  }

  function updateCountdownText() {
    if (!statusText || state !== "reconnecting") return;
    if (reconnectDeadline > 0) {
      var remaining = Math.max(1, Math.ceil((reconnectDeadline - Date.now()) / 1000));
      statusText.textContent = I18n.t("Connection lost. Reconnecting in %(seconds)ss...", {
        seconds: remaining,
      });
    } else {
      statusText.textContent = I18n.t("Reconnecting...");
    }
  }

  function updateStatusBar() {
    if (!statusBar) return;
    var showBar = state === "reconnecting" || state === "disconnected" || state === "offline";
    statusBar.classList.toggle("hidden", !showBar);
    if (!showBar || !statusText) {
      syncReconnectButton();
      return;
    }
    if (state === "reconnecting") {
      updateCountdownText();
    } else if (state === "disconnected") {
      statusText.textContent = I18n.t("Chat disconnected");
    } else if (state === "offline") {
      statusText.textContent = I18n.t("You are offline");
    }
    syncReconnectButton();
  }

  function setState(nextState, options) {
    var prevState = state;
    state = nextState;
    updateIndicator();
    updateStatusBar();
    if (options && options.silent) return;
    if (nextState === "connected" && prevState !== "connected" && prevState !== "paused") {
      announcePolite(I18n.t("Live chat connected"));
    } else if (nextState === "reconnecting" && prevState !== "reconnecting") {
      announcePolite(I18n.t("Live chat reconnecting"));
    } else if (nextState === "disconnected" && prevState !== "disconnected") {
      announcePolite(I18n.t("Chat disconnected"));
    }
  }

  function getPlaceholderNode() {
    return (
      document.getElementById("live-chat-placeholder") ||
      chatContainer.querySelector(".text-center")
    );
  }

  if (toggleBtn) {
    toggleBtn.addEventListener("click", function () {
      isPaused = !isPaused;
      toggleBtn.setAttribute("aria-pressed", isPaused ? "true" : "false");
      toggleBtn.textContent = isPaused ? I18n.t("Resume") : I18n.t("Pause");
      if (state === "connected" && isPaused) {
        setState("paused", { silent: true });
      } else if (state === "paused" && !isPaused) {
        setState("connected", { silent: true });
      } else {
        updateIndicator();
      }
      announcePolite(isPaused ? I18n.t("Live chat paused") : I18n.t("Live chat resumed"));
    });
  }

  if (reconnectBtn) {
    reconnectBtn.addEventListener("click", function () {
      if (isUnloading) return;
      if (state === "connecting" || Date.now() < reconnectCooldownUntil) return;
      reconnectAttempt = 0;
      pendingRetryOnVisible = false;
      clearReconnectTimers();
      reconnectCooldownUntil = Date.now() + RECONNECT_COOLDOWN_MS;
      clearCooldownTimer();
      reconnectCooldownTimer = setTimeout(function () {
        reconnectCooldownTimer = null;
        syncReconnectButton();
      }, RECONNECT_COOLDOWN_MS);
      if (isBrowserOffline()) {
        setState("offline");
        syncReconnectButton();
        return;
      }
      connectChat();
      syncReconnectButton();
    });
  }

  function cleanup() {
    isUnloading = true;
    clearReconnectTimers();
    clearCooldownTimer();
    if (eventSource) {
      eventSource.close();
      eventSource = null;
    }
  }

  function scheduleReconnect() {
    clearReconnectTimers();
    if (isUnloading) return;
    if (isBrowserOffline()) {
      pendingRetryOnVisible = false;
      setState("offline");
      return;
    }
    if (reconnectAttempt >= MAX_AUTO_RECONNECT_ATTEMPTS) {
      pendingRetryOnVisible = false;
      setState("disconnected");
      return;
    }
    var delay =
      Math.min(MAX_DELAY_MS, BASE_DELAY_MS * Math.pow(2, reconnectAttempt)) +
      Math.floor(Math.random() * 500);
    reconnectAttempt++;
    if (document.hidden) {
      pendingRetryOnVisible = true;
      setState("reconnecting");
      return;
    }
    reconnectDeadline = Date.now() + delay;
    setState("reconnecting");
    countdownTimer = setInterval(updateCountdownText, 1000);
    reconnectTimer = setTimeout(connectChat, delay);
  }

  function connectChat() {
    if (isUnloading) return;
    clearReconnectTimers();
    if (eventSource) {
      eventSource.close();
      eventSource = null;
    }
    if (isBrowserOffline()) {
      setState("offline");
      return;
    }
    setState("connecting");
    eventSource = new EventSource("/live/chat/" + encodeURIComponent(vid));

    eventSource.onopen = function () {
      reconnectAttempt = 0;
      pendingRetryOnVisible = false;
      clearReconnectTimers();
      var placeholder = getPlaceholderNode();
      if (placeholder && placeholder.parentNode === chatContainer) {
        placeholder.textContent = I18n.t("Connected. Waiting for messages...");
      }
      setState(isPaused ? "paused" : "connected");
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

      var placeholder = getPlaceholderNode();
      if (placeholder && placeholder.parentNode === chatContainer) {
        chatContainer.removeChild(placeholder);
      }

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
      scheduleReconnect();
    };
  }

  document.addEventListener("visibilitychange", function () {
    if (isUnloading) return;
    if (document.hidden) {
      if (state === "reconnecting" && reconnectTimer) {
        clearReconnectTimers();
        pendingRetryOnVisible = true;
        updateCountdownText();
      }
      return;
    }
    if (pendingRetryOnVisible && !isBrowserOffline()) {
      pendingRetryOnVisible = false;
      connectChat();
    }
  });

  window.addEventListener("offline", function () {
    if (isUnloading) return;
    clearReconnectTimers();
    pendingRetryOnVisible = false;
    if (eventSource) {
      eventSource.close();
      eventSource = null;
    }
    setState("offline");
  });

  window.addEventListener("online", function () {
    if (isUnloading) return;
    if (state === "offline" || state === "disconnected" || state === "reconnecting") {
      reconnectAttempt = 0;
      clearReconnectTimers();
      if (document.hidden) {
        pendingRetryOnVisible = true;
        setState("reconnecting");
        return;
      }
      pendingRetryOnVisible = false;
      connectChat();
    }
  });

  window.addEventListener("beforeunload", cleanup);
  window.addEventListener("pagehide", cleanup);
  window.addEventListener("pageshow", function (event) {
    if (event.persisted) {
      isUnloading = false;
      reconnectAttempt = 0;
      connectChat();
    }
  });
  connectChat();
})();

/* @license-end */
