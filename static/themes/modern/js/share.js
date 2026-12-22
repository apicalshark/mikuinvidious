/* @license magnet:?xt=urn:btih:0b31508aeb0634b347b8270c7bee4d411b5d4109&dn=agpl-3.0.txt AGPL-3.0 */

(function () {
  "use strict";

  function formatTimestamp(totalSeconds) {
    var sec = Math.floor(Number(totalSeconds));
    if (!Number.isFinite(sec) || sec < 0) sec = 0;
    var hours = Math.floor(sec / 3600);
    var minutes = Math.floor((sec % 3600) / 60);
    var seconds = sec % 60;
    var mm = String(minutes).padStart(2, "0");
    var ss = String(seconds).padStart(2, "0");
    if (hours > 0) {
      return String(hours).padStart(2, "0") + ":" + mm + ":" + ss;
    }
    return mm + ":" + ss;
  }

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
      } else if (epId && !vid) {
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

  function copyToClipboard(text) {
    if (
      typeof navigator !== "undefined" &&
      navigator.clipboard &&
      typeof navigator.clipboard.writeText === "function" &&
      (typeof window === "undefined" || window.isSecureContext !== false)
    ) {
      return navigator.clipboard.writeText(text).then(
        function () {
          return true;
        },
        function () {
          return fallbackCopy(text);
        }
      );
    }
    return Promise.resolve(fallbackCopy(text));
  }

  function fallbackCopy(text) {
    try {
      var ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.top = "-9999px";
      ta.style.left = "-9999px";
      document.body.appendChild(ta);
      ta.focus();
      ta.select();
      var ok = typeof document.execCommand === "function" && document.execCommand("copy");
      document.body.removeChild(ta);
      return Boolean(ok);
    } catch (e) {
      return false;
    }
  }

  function getFocusableElements(container) {
    var nodes = container.querySelectorAll(
      'button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex="-1"])'
    );
    return Array.prototype.filter.call(nodes, function (el) {
      return !el.hidden && el.offsetParent !== null;
    });
  }

  function createShareModal() {
    var isLive = Boolean(window.is_live);
    var destination = "miku";
    var triggerEl = null;
    var toastTimer = null;
    var copyBtnTimer = null;

    var backdrop = document.createElement("div");
    backdrop.id = "miku-share-backdrop";
    backdrop.className =
      "fixed inset-0 z-[100] hidden items-center justify-center bg-black/70 backdrop-blur-[2px] p-6";

    var dialog = document.createElement("div");
    dialog.id = "miku-share-dialog";
    dialog.setAttribute("role", "dialog");
    dialog.setAttribute("aria-modal", "true");
    dialog.setAttribute("aria-labelledby", "miku-share-title");
    dialog.setAttribute("tabindex", "-1");
    dialog.className =
      "w-full max-w-[460px] rounded-[28px] bg-surface-container-high border border-outline-variant/60 text-on-surface p-6 flex flex-col gap-5 shadow-2xl";

    var header = document.createElement("div");
    header.className = "flex items-center justify-between gap-4";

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
      "bg-surface-container-lowest p-1 rounded-full border border-outline-variant/60 grid grid-cols-2 gap-1";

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
    urlRow.className = "flex items-center gap-2.5";

    var urlWrap = document.createElement("div");
    urlWrap.className =
      "flex-1 min-w-0 bg-surface-container-lowest border border-outline-variant/60 rounded-xl px-3.5 py-2.5 overflow-hidden";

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

    urlRow.append(urlWrap, copyBtn);

    dialog.append(header, toggleGroup, urlRow);

    var startCheckbox = null;
    var startInput = null;
    var checkIcon = null;
    var checkBoxVisual = null;

    if (!isLive) {
      var tsRow = document.createElement("div");
      tsRow.id = "miku-share-timestamp-row";
      tsRow.className = "flex items-center gap-3 pt-1";

      var tsLabel = document.createElement("label");
      tsLabel.setAttribute("for", "miku-share-start-toggle");
      tsLabel.className = "flex items-center gap-2.5 cursor-pointer select-none";

      startCheckbox = document.createElement("input");
      startCheckbox.id = "miku-share-start-toggle";
      startCheckbox.type = "checkbox";
      startCheckbox.className = "sr-only peer";

      checkBoxVisual = document.createElement("span");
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
      startInput.inputMode = "numeric";
      startInput.setAttribute("aria-label", I18n.t("Start time"));
      startInput.placeholder = "00:00";
      startInput.className =
        "w-24 bg-surface-container-lowest border border-outline-variant/60 focus:border-primary rounded-lg px-2.5 py-1 text-center font-mono text-xs text-on-surface focus:outline-none transition-colors";

      tsRow.append(tsLabel, startInput);
      dialog.appendChild(tsRow);
    }

    backdrop.appendChild(dialog);

    var toast = document.createElement("div");
    toast.id = "miku-share-toast";
    toast.setAttribute("role", "status");
    toast.setAttribute("aria-live", "polite");
    toast.className =
      "fixed bottom-6 left-1/2 -translate-x-1/2 z-[110] bg-surface-container-highest border border-outline-variant/60 text-on-surface font-medium text-sm px-5 py-2.5 rounded-full shadow-lg flex items-center gap-2 transition-all duration-200 opacity-0 pointer-events-none translate-y-2";

    var toastIcon = document.createElement("i");
    toastIcon.className = "icon ion-md-checkmark-circle-outline text-primary text-lg";
    toastIcon.setAttribute("aria-hidden", "true");
    var toastText = document.createElement("span");
    toastText.textContent = I18n.t("Link copied to clipboard");
    toast.append(toastIcon, toastText);

    document.body.append(backdrop, toast);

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

    function showToast(message, isError) {
      toastIcon.className = isError
        ? "icon ion-md-alert text-red-400 text-lg"
        : "icon ion-md-checkmark-circle-outline text-primary text-lg";
      toastText.textContent = message;
      toast.classList.remove("opacity-0", "translate-y-2");
      toast.classList.add("opacity-100", "translate-y-0");
      if (toastTimer) clearTimeout(toastTimer);
      toastTimer = setTimeout(function () {
        toast.classList.add("opacity-0", "translate-y-2");
        toast.classList.remove("opacity-100", "translate-y-0");
      }, 2500);
    }

    function isOpen() {
      return !backdrop.classList.contains("hidden");
    }

    function close() {
      if (!isOpen()) return;
      backdrop.classList.add("hidden");
      backdrop.classList.remove("flex");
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
        startInput.value = formatTimestamp(currentSec);
        startCheckbox.checked = currentSec > 0;
        syncCheckVisual();
      }
      updatePreview();
      backdrop.classList.remove("hidden");
      backdrop.classList.add("flex");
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

    copyBtn.addEventListener("click", function () {
      var link = urlInput.value;
      copyToClipboard(link).then(function (ok) {
        if (ok) {
          copyBtn.textContent = I18n.t("Copied");
          if (copyBtnTimer) clearTimeout(copyBtnTimer);
          copyBtnTimer = setTimeout(function () {
            copyBtn.textContent = I18n.t("Copy");
          }, 2000);
          showToast(I18n.t("Link copied to clipboard"));
        } else {
          showToast(I18n.t("Failed to copy link"), true);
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

    backdrop.addEventListener("click", function (e) {
      if (e.target === backdrop) {
        close();
      }
    });

    dialog.addEventListener("keydown", function (e) {
      e.stopPropagation();
      if (e.key === "Escape") {
        e.preventDefault();
        close();
        return;
      }
      if (e.key === "Tab") {
        var focusables = getFocusableElements(dialog);
        if (!focusables.length) return;
        var first = focusables[0];
        var last = focusables[focusables.length - 1];
        if (e.shiftKey) {
          if (document.activeElement === first || !dialog.contains(document.activeElement)) {
            e.preventDefault();
            last.focus();
          }
        } else {
          if (document.activeElement === last || !dialog.contains(document.activeElement)) {
            e.preventDefault();
            first.focus();
          }
        }
      }
    });

    document.addEventListener("keydown", function (e) {
      if (isOpen() && e.key === "Escape") {
        e.preventDefault();
        close();
      }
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
        copyBtn: copyBtn,
        startCheckbox: startCheckbox,
        startInput: startInput,
        toast: toast,
      },
    };
  }

  function initShareModal() {
    var shareBtn = document.getElementById("share-btn");
    if (!shareBtn || shareBtn.dataset.shareInit === "1") return null;
    shareBtn.dataset.shareInit = "1";
    var modal = createShareModal();
    shareBtn.addEventListener("click", function () {
      modal.open(shareBtn);
    });
    return modal;
  }

  window.MikuShare = {
    formatTimestamp: formatTimestamp,
    parseTimestamp: parseTimestamp,
    buildShareUrl: buildShareUrl,
    copyToClipboard: copyToClipboard,
    initShareModal: initShareModal,
  };

  if (typeof document !== "undefined") {
    document.addEventListener("DOMContentLoaded", initShareModal);
  }
})();

/* @license-end */
