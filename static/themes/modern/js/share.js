/* @license magnet:?xt=urn:btih:0b31508aeb0634b347b8270c7bee4d411b5d4109&dn=agpl-3.0.txt AGPL-3.0 */

(function () {
  "use strict";

  function parseTimestamp(raw) {
    if (raw == null) return null;
    var str = String(raw).trim();
    if (!str) return null;
    if (/^\d+$/.test(str)) {
      var n = parseInt(str, 10);
      return Number.isFinite(n) && n >= 0 ? n : null;
    }
    if (/^\d+:\d{1,2}(?::\d{1,2})?$/.test(str)) {
      var parts = str.split(":").map(function (p) {
        return parseInt(p, 10);
      });
      if (parts.length === 2) {
        return parts[0] * 60 + parts[1];
      }
      if (parts.length === 3) {
        return parts[0] * 3600 + parts[1] * 60 + parts[2];
      }
    }
    var unitMatch = /^(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?$/i.exec(str);
    if (unitMatch && (unitMatch[1] || unitMatch[2] || unitMatch[3])) {
      var h = unitMatch[1] ? parseInt(unitMatch[1], 10) : 0;
      var m = unitMatch[2] ? parseInt(unitMatch[2], 10) : 0;
      var s = unitMatch[3] ? parseInt(unitMatch[3], 10) : 0;
      return h * 3600 + m * 60 + s;
    }
    return null;
  }

  function buildShareUrl(opts) {
    var destination = opts.destination === "bilibili" ? "bilibili" : "miku";
    var vid = String(opts.vid || "");
    var idx = Number.isInteger(opts.idx) && opts.idx > 0 ? opts.idx : 0;
    var isLive = Boolean(opts.isLive);
    var isAudio = Boolean(opts.isAudio);
    var isProgressiveAudio = Boolean(opts.isProgressiveAudio);
    var epId = String(opts.epId || "");
    var pathname = String(opts.pathname || "");
    var origin = String(opts.origin || "");
    var includeStart = !isLive && Boolean(opts.includeStart);
    var startSeconds =
      includeStart && Number.isInteger(opts.startSeconds) && opts.startSeconds >= 0
        ? opts.startSeconds
        : null;

    var url;
    if (destination === "bilibili") {
      if (isLive) {
        url = new URL("https://live.bilibili.com/" + encodeURIComponent(vid));
      } else if (isProgressiveAudio) {
        url = new URL("https://www.bilibili.com/audio/" + encodeURIComponent(vid));
      } else if (epId) {
        url = new URL("https://www.bilibili.com/bangumi/play/ep" + encodeURIComponent(epId));
      } else {
        url = new URL("https://www.bilibili.com/video/" + encodeURIComponent(vid));
        if (idx > 0) {
          url.searchParams.set("p", String(idx + 1));
        }
      }
      if (startSeconds !== null) {
        url.searchParams.set("t", String(startSeconds));
      }
      return url.toString();
    }

    var basePath;
    if (isLive) {
      basePath = "/live/" + encodeURIComponent(vid);
    } else if (isProgressiveAudio) {
      if (vid.indexOf("am") === 0) {
        basePath = "/audio_list/" + encodeURIComponent(vid) + (idx > 0 ? ":" + idx : "");
      } else {
        basePath = "/audio/" + encodeURIComponent(vid);
      }
    } else if (epId && pathname.indexOf("/bangumi/play/") === 0) {
      basePath = "/bangumi/play/ep" + encodeURIComponent(epId);
    } else {
      basePath = "/video/" + encodeURIComponent(vid) + (idx > 0 ? ":" + idx : "");
    }

    url = new URL(basePath, origin || "http://localhost");
    if (isAudio && !isProgressiveAudio && !isLive) {
      url.searchParams.set("listen", "1");
    }
    if (startSeconds !== null) {
      url.searchParams.set("t", String(startSeconds));
    }
    return url.toString();
  }

  function createShareModal() {
    var isLive = Boolean(window.is_live);
    var destination = "miku";
    var triggerEl = null;
    var copyBtnTimer = null;

    var backdrop = document.createElement("div");
    backdrop.id = "miku-share-backdrop";
    backdrop.className =
      "fixed inset-0 z-[100] hidden items-center justify-center bg-black/70 backdrop-blur-[2px] p-4 sm:p-6";

    var dialog = document.createElement("div");
    dialog.id = "miku-share-dialog";
    dialog.setAttribute("role", "dialog");
    dialog.setAttribute("aria-modal", "true");
    dialog.setAttribute("aria-labelledby", "miku-share-title");
    dialog.setAttribute("tabindex", "-1");
    dialog.className =
      "w-full max-w-[460px] max-h-full overflow-y-auto custom-scrollbar rounded-[28px] bg-surface-container-high border border-outline-variant/60 text-on-surface p-4 sm:p-6 flex flex-col gap-5 shadow-2xl";

    var header = document.createElement("div");
    header.className = "shrink-0 flex items-center justify-between gap-4";

    var title = document.createElement("h2");
    title.id = "miku-share-title";
    title.className = "text-lg font-semibold text-on-surface m-0";
    title.textContent = I18n.t("Share video");

    var closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.id = "miku-share-close";
    closeBtn.setAttribute("aria-label", I18n.t("Close"));
    closeBtn.className =
      "w-9 h-9 rounded-full bg-surface-container text-on-surface-variant hover:bg-surface-variant hover:text-on-surface flex items-center justify-center transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-primary shrink-0";
    var closeIcon = document.createElement("i");
    closeIcon.className = "icon ion-md-close text-xl";
    closeIcon.setAttribute("aria-hidden", "true");
    closeBtn.appendChild(closeIcon);

    header.append(title, closeBtn);

    var toggleGroup = document.createElement("div");
    toggleGroup.setAttribute("role", "group");
    toggleGroup.setAttribute("aria-label", I18n.t("Share destination"));
    toggleGroup.className =
      "shrink-0 bg-surface-container-lowest p-1 rounded-full border border-outline-variant/60 grid grid-cols-2 gap-1";

    var activeSegmentCls =
      "bg-primary text-on-primary font-medium text-sm py-2 rounded-full transition-all focus:outline-none focus-visible:ring-2 focus-visible:ring-primary";
    var inactiveSegmentCls =
      "text-on-surface-variant hover:text-on-surface font-medium text-sm py-2 rounded-full transition-all focus:outline-none focus-visible:ring-2 focus-visible:ring-primary";

    var mikuBtn = document.createElement("button");
    mikuBtn.type = "button";
    mikuBtn.id = "miku-share-dest-miku";
    mikuBtn.dataset.shareDest = "miku";
    mikuBtn.setAttribute("aria-pressed", "true");
    mikuBtn.className = activeSegmentCls;
    mikuBtn.textContent = "MikuInvidious";

    var biliBtn = document.createElement("button");
    biliBtn.type = "button";
    biliBtn.id = "miku-share-dest-bilibili";
    biliBtn.dataset.shareDest = "bilibili";
    biliBtn.setAttribute("aria-pressed", "false");
    biliBtn.className = inactiveSegmentCls;
    biliBtn.textContent = "Bilibili";

    toggleGroup.append(mikuBtn, biliBtn);

    var urlRow = document.createElement("div");
    urlRow.className = "shrink-0 flex flex-wrap items-center gap-2.5";

    var urlWrap = document.createElement("div");
    urlWrap.className =
      "w-full sm:w-auto sm:flex-1 min-w-0 bg-surface-container-lowest border border-outline-variant/60 rounded-xl px-3.5 py-2.5 overflow-hidden";

    var urlInput = document.createElement("input");
    urlInput.id = "miku-share-url";
    urlInput.type = "text";
    urlInput.readOnly = true;
    urlInput.setAttribute("aria-label", I18n.t("Share link"));
    urlInput.className =
      "w-full bg-transparent border-none p-0 font-mono text-xs text-on-surface focus:outline-none truncate";

    urlWrap.appendChild(urlInput);

    var copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.id = "miku-share-copy";
    copyBtn.className =
      "bg-primary text-on-primary font-medium text-sm px-5 py-2.5 rounded-full hover:opacity-90 active:scale-95 transition-all shrink-0 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary";
    copyBtn.textContent = I18n.t("Copy");

    var nativeShareBtn = null;
    if (typeof navigator !== "undefined" && typeof navigator.share === "function") {
      nativeShareBtn = document.createElement("button");
      nativeShareBtn.type = "button";
      nativeShareBtn.id = "miku-share-native";
      nativeShareBtn.className =
        "bg-secondary-container text-on-secondary-container font-medium text-sm px-4 py-2.5 rounded-full hover:opacity-90 active:scale-95 transition-all shrink-0 inline-flex items-center gap-1.5 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary";
      var nativeShareIcon = document.createElement("i");
      nativeShareIcon.className = "icon ion-md-share text-base";
      nativeShareIcon.setAttribute("aria-hidden", "true");
      var nativeShareLabel = document.createElement("span");
      nativeShareLabel.textContent = I18n.t("Share");
      nativeShareBtn.append(nativeShareIcon, nativeShareLabel);
      urlRow.append(urlWrap, nativeShareBtn, copyBtn);
    } else {
      urlRow.append(urlWrap, copyBtn);
    }

    dialog.append(header, toggleGroup, urlRow);

    var startCheckbox = null;
    var startInput = null;
    var checkIcon = null;

    if (!isLive) {
      var tsRow = document.createElement("div");
      tsRow.id = "miku-share-timestamp-row";
      tsRow.className = "shrink-0 flex flex-wrap items-center gap-3 pt-1";

      var tsLabel = document.createElement("label");
      tsLabel.setAttribute("for", "miku-share-start-toggle");
      tsLabel.className = "flex items-center gap-2.5 cursor-pointer select-none";

      startCheckbox = document.createElement("input");
      startCheckbox.id = "miku-share-start-toggle";
      startCheckbox.type = "checkbox";
      startCheckbox.className = "sr-only peer";

      var checkBoxVisual = document.createElement("span");
      checkBoxVisual.setAttribute("aria-hidden", "true");
      checkBoxVisual.className =
        "w-5 h-5 rounded border border-outline-variant bg-surface-container-lowest peer-checked:bg-primary peer-checked:border-primary peer-checked:text-on-primary peer-focus-visible:ring-2 peer-focus-visible:ring-primary flex items-center justify-center transition-colors";

      checkIcon = document.createElement("i");
      checkIcon.className = "icon ion-md-checkmark text-sm opacity-0 transition-opacity";
      checkBoxVisual.appendChild(checkIcon);

      var tsText = document.createElement("span");
      tsText.className = "text-sm text-on-surface";
      tsText.textContent = I18n.t("Start at");

      tsLabel.append(startCheckbox, checkBoxVisual, tsText);

      startInput = document.createElement("input");
      startInput.id = "miku-share-start-input";
      startInput.type = "text";
      startInput.inputMode = "text";
      startInput.setAttribute("autocomplete", "off");
      startInput.setAttribute("spellcheck", "false");
      startInput.setAttribute("aria-label", I18n.t("Start time"));
      startInput.placeholder = "00:00";
      startInput.className =
        "w-24 bg-surface-container-lowest border border-outline-variant/60 focus:border-primary rounded-lg px-2.5 py-1 text-center font-mono text-xs text-on-surface focus:outline-none transition-colors";

      tsRow.append(tsLabel, startInput);
      dialog.appendChild(tsRow);
    }

    backdrop.appendChild(dialog);
    document.body.appendChild(backdrop);

    function syncCheckVisual() {
      if (!startCheckbox || !checkIcon) return;
      checkIcon.classList.toggle("opacity-100", startCheckbox.checked);
      checkIcon.classList.toggle("opacity-0", !startCheckbox.checked);
    }

    function updatePreview() {
      var includeStart = Boolean(startCheckbox && startCheckbox.checked);
      var parsed = startInput ? parseTimestamp(startInput.value) : null;
      if (startInput) {
        var invalid = includeStart && parsed === null;
        startInput.setAttribute("aria-invalid", invalid ? "true" : "false");
        startInput.classList.toggle("border-red-500", invalid);
      }
      urlInput.value = buildShareUrl({
        destination: destination,
        vid: window.current_vid || "",
        idx: Number(window.idx) || 0,
        isLive: isLive,
        isAudio: Boolean(window.is_audio),
        isProgressiveAudio: Boolean(window.is_progressive_audio),
        epId: window.ep_id || "",
        pathname: window.location ? window.location.pathname : "",
        origin: window.location ? window.location.origin : "",
        includeStart: includeStart && parsed !== null,
        startSeconds: parsed,
      });
    }

    function setDestination(nextDest) {
      destination = nextDest === "bilibili" ? "bilibili" : "miku";
      var isMiku = destination === "miku";
      mikuBtn.className = isMiku ? activeSegmentCls : inactiveSegmentCls;
      biliBtn.className = isMiku ? inactiveSegmentCls : activeSegmentCls;
      mikuBtn.setAttribute("aria-pressed", isMiku ? "true" : "false");
      biliBtn.setAttribute("aria-pressed", isMiku ? "false" : "true");
      updatePreview();
    }

    var modalBinding = null;

    function isOpen() {
      return !backdrop.classList.contains("hidden");
    }

    function close() {
      if (!isOpen()) return;
      backdrop.classList.add("hidden");
      backdrop.classList.remove("flex");
      modalBinding?.notifyClose?.();
      if (triggerEl && typeof triggerEl.focus === "function") {
        triggerEl.focus();
      }
    }

    function open(trigger) {
      triggerEl = trigger || document.activeElement;
      if (!isLive && startCheckbox && startInput) {
        var video = document.getElementById("player");
        var rawTime =
          video && Number.isFinite(video.currentTime) ? Math.floor(video.currentTime) : 0;
        var currentSec = rawTime > 0 ? rawTime : 0;
        startInput.value = window.helpers.formatDuration(currentSec, {
          padHours: true,
          padMinutes: true,
          invalidFallback: "00:00",
        });
        startCheckbox.checked = currentSec > 0;
        syncCheckVisual();
      }
      updatePreview();
      backdrop.classList.remove("hidden");
      backdrop.classList.add("flex");
      modalBinding?.notifyOpen?.();
      copyBtn.focus();
    }

    mikuBtn.addEventListener("click", function () {
      setDestination("miku");
    });

    biliBtn.addEventListener("click", function () {
      setDestination("bilibili");
    });

    urlInput.addEventListener("click", function () {
      urlInput.select();
    });

    if (nativeShareBtn) {
      nativeShareBtn.addEventListener("click", function () {
        var link = urlInput.value;
        var shareTitle =
          (window.video_meta && window.video_meta.title) || document.title || "MikuInvidious";
        Promise.resolve()
          .then(function () {
            return navigator.share({ title: shareTitle, url: link });
          })
          .catch(function (err) {
            if (err && err.name === "AbortError") return;
            if (window.helpers && typeof window.helpers.showSnackbar === "function") {
              window.helpers.showSnackbar(I18n.t("Failed to share link"), {
                tone: "error",
                duration: 2500,
              });
            }
          });
      });
    }

    copyBtn.addEventListener("click", function () {
      var link = urlInput.value;
      window.helpers.copyToClipboard(link).then(function (ok) {
        if (ok) {
          copyBtn.textContent = I18n.t("Copied");
          if (copyBtnTimer) clearTimeout(copyBtnTimer);
          copyBtnTimer = setTimeout(function () {
            copyBtn.textContent = I18n.t("Copy");
          }, 2000);
          if (window.helpers && typeof window.helpers.showSnackbar === "function") {
            window.helpers.showSnackbar(I18n.t("Link copied to clipboard"), { duration: 2500 });
          }
        } else if (window.helpers && typeof window.helpers.showSnackbar === "function") {
          window.helpers.showSnackbar(I18n.t("Failed to copy link"), {
            tone: "error",
            duration: 2500,
          });
        }
      });
    });

    if (startCheckbox && startInput) {
      startCheckbox.addEventListener("change", function () {
        syncCheckVisual();
        updatePreview();
      });

      startInput.addEventListener("input", function () {
        if (!startCheckbox.checked && startInput.value.trim() !== "") {
          startCheckbox.checked = true;
          syncCheckVisual();
        }
        updatePreview();
      });
    }

    closeBtn.addEventListener("click", close);

    modalBinding = window.helpers.bindModalDialog({
      backdrop: backdrop,
      dialog: dialog,
      isOpen: isOpen,
      onClose: close,
      stopKeydownPropagation: true,
    });

    return {
      open: open,
      close: close,
      isOpen: isOpen,
      setDestination: setDestination,
      updatePreview: updatePreview,
      elements: {
        backdrop: backdrop,
        dialog: dialog,
        closeBtn: closeBtn,
        mikuBtn: mikuBtn,
        biliBtn: biliBtn,
        urlInput: urlInput,
        nativeShareBtn: nativeShareBtn,
        copyBtn: copyBtn,
        startCheckbox: startCheckbox,
        startInput: startInput,
      },
    };
  }

  function initShareModal() {
    var shareBtn = document.getElementById("share-btn");
    if (!shareBtn || shareBtn.dataset.shareInit === "1") return null;
    shareBtn.dataset.shareInit = "1";
    var modal = null;
    function ensureModal() {
      if (!modal) {
        modal = createShareModal();
      }
      return modal;
    }
    var controller = {
      open: function (trigger) {
        ensureModal().open(trigger);
      },
      close: function () {
        if (modal) modal.close();
      },
      isOpen: function () {
        return Boolean(modal && modal.isOpen());
      },
      setDestination: function (nextDest) {
        ensureModal().setDestination(nextDest);
      },
      updatePreview: function () {
        ensureModal().updatePreview();
      },
    };
    Object.defineProperty(controller, "elements", {
      get: function () {
        return modal ? modal.elements : null;
      },
    });
    shareBtn.addEventListener("click", function () {
      controller.open(shareBtn);
    });
    return controller;
  }

  window.MikuShare = {
    formatTimestamp: function (totalSeconds) {
      return window.helpers.formatDuration(totalSeconds, {
        padHours: true,
        padMinutes: true,
        invalidFallback: "00:00",
      });
    },
    parseTimestamp: parseTimestamp,
    buildShareUrl: buildShareUrl,
    copyToClipboard: function (text) {
      return window.helpers.copyToClipboard(text);
    },
    initShareModal: initShareModal,
  };

  if (typeof document !== "undefined") {
    document.addEventListener("DOMContentLoaded", initShareModal);
  }
})();

/* @license-end */
