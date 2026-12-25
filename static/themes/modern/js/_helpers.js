/* @license magnet:?xt=urn:btih:0b31508aeb0634b347b8270c7bee4d411b5d4109&dn=agpl-3.0.txt AGPL-3.0 */

"use strict";
// Contains only auxiliary methods
// May be included and executed unlimited number of times without any consequences

// Monstrous global variable for handy code
// Includes: storage.{get,set,remove}
window.helpers = window.helpers || {
  /**
   * @typedef {Object} invidiousStorage
   * @property {(key:String) => Object} get
   * @property {(key:String, value:Object)} set
   * @property {(key:String)} remove
   */

  /**
   * Universal storage, stores and returns JS objects. Uses inside localStorage or cookies
   * @type {invidiousStorage}
   */
  storage: (function () {
    const cookieStorage = {
      get: function (key) {
        let rawCookie;
        try {
          rawCookie = document.cookie || "";
        } catch {
          return;
        }
        const cookiePrefix = key + "=";
        function findCallback(cookie) {
          return cookie.startsWith(cookiePrefix);
        }
        const matchedCookie = rawCookie.split("; ").find(findCallback);
        if (matchedCookie) {
          const cookieBody = matchedCookie.slice(cookiePrefix.length);
          if (cookieBody.length === 0) return;
          try {
            return JSON.parse(decodeURIComponent(cookieBody));
          } catch {
            cookieStorage.remove(key);
          }
        }
      },
      set: function (key, value) {
        try {
          const cookie_data = encodeURIComponent(JSON.stringify(value));
          const date = new Date();
          date.setDate(date.getDate() + 30);
          const secureFlag = location.protocol === "https:" ? "; Secure" : "";

          document.cookie =
            key +
            "=" +
            cookie_data +
            "; expires=" +
            date.toUTCString() +
            "; path=/; SameSite=Lax" +
            secureFlag;
        } catch {}
      },
      remove: function (key) {
        try {
          const secureFlag = location.protocol === "https:" ? "; Secure" : "";
          document.cookie = key + "=; Max-Age=0; path=/; SameSite=Lax" + secureFlag;
        } catch {}
      },
    };

    let localStorageIsUsable = false;
    try {
      const probeKey = "__miku_storage_probe__";
      localStorage.setItem(probeKey, "1");
      localStorage.removeItem(probeKey);
      localStorageIsUsable = true;
    } catch {}

    if (localStorageIsUsable) {
      return {
        get: function (key) {
          let raw;
          try {
            raw = localStorage.getItem(key);
          } catch {
            return cookieStorage.get(key);
          }
          if (!raw) return cookieStorage.get(key);
          try {
            return JSON.parse(decodeURIComponent(raw));
          } catch {
            try {
              localStorage.removeItem(key);
            } catch {}
          }
        },
        set: function (key, value) {
          try {
            localStorage.setItem(key, encodeURIComponent(JSON.stringify(value)));
          } catch {
            cookieStorage.set(key, value);
          }
        },
        remove: function (key) {
          try {
            localStorage.removeItem(key);
          } catch {}
          cookieStorage.remove(key);
        },
      };
    }

    console.info("Storage: localStorage is disabled or unaccessible. Cookies used as fallback");
    return cookieStorage;
  })(),

  readClientBoolPref: function (key, defaultEnabled) {
    function parseBool(raw) {
      if (raw === "0" || raw === 0 || raw === false) return false;
      if (raw === "1" || raw === 1 || raw === true) return true;
      if (typeof raw === "string" && raw.length > 0) {
        try {
          const parsed = JSON.parse(decodeURIComponent(raw));
          if (parsed === "0" || parsed === 0 || parsed === false) return false;
          if (parsed === "1" || parsed === 1 || parsed === true) return true;
        } catch {}
      }
      return null;
    }

    function readLegacyCookie(cookieKey) {
      let rawCookie;
      try {
        rawCookie = document.cookie || "";
      } catch {
        return null;
      }
      if (!rawCookie) return null;
      const prefix = cookieKey + "=";
      const parts = rawCookie.split(";");
      for (let i = 0; i < parts.length; i++) {
        const part = parts[i].trim();
        if (part.startsWith(prefix)) {
          return part.slice(prefix.length);
        }
      }
      return null;
    }

    function expireLegacyCookie(cookieKey) {
      try {
        const secureFlag =
          typeof location !== "undefined" && location && location.protocol === "https:"
            ? "; Secure"
            : "";
        document.cookie = cookieKey + "=; max-age=0; path=/; SameSite=Lax" + secureFlag;
      } catch {}
    }

    let lsVal = null;
    try {
      const rawLs = localStorage.getItem(key);
      if (rawLs !== null && rawLs !== undefined) {
        lsVal = parseBool(rawLs);
      }
    } catch {}

    const legacyRaw = readLegacyCookie(key);
    if (legacyRaw !== null) {
      const legacyVal = parseBool(legacyRaw);
      let migrated = lsVal !== null;
      if (lsVal === null && legacyVal !== null) {
        try {
          localStorage.setItem(key, legacyVal ? "1" : "0");
          migrated = true;
        } catch {}
      }
      if (migrated) {
        expireLegacyCookie(key);
      }
      if (lsVal !== null) return lsVal;
      if (legacyVal !== null) return legacyVal;
      return Boolean(defaultEnabled);
    }

    return lsVal !== null ? lsVal : Boolean(defaultEnabled);
  },

  writeClientBoolPref: function (key, enabled) {
    const val = enabled ? "1" : "0";
    try {
      localStorage.setItem(key, val);
    } catch {}
    try {
      const rawCookie = document.cookie || "";
      const prefix = key + "=";
      const hasLegacy = rawCookie.split(";").some((part) => part.trim().startsWith(prefix));
      if (hasLegacy) {
        const secureFlag =
          typeof location !== "undefined" && location && location.protocol === "https:"
            ? "; Secure"
            : "";
        document.cookie = key + "=; max-age=0; path=/; SameSite=Lax" + secureFlag;
      }
    } catch {}
  },

  cleanQualityLabel: function (text) {
    if (!text) return "";
    return String(text)
      .replace(
        /\s*(?:超高清|超清|高清|清晰|流畅|流暢|标清|標清|极速|極速|高码率|高碼率|高帧率|高幀率)/g,
        ""
      )
      .replace(/(\d+)P\b/g, "$1p")
      .trim();
  },

  getPreferredCodec: function () {
    try {
      const m = (document.cookie || "").match(/(?:^|;\s*)preferred_codec=([^;]+)/);
      const cv = m ? String(m[1]).toLowerCase() : "";
      if (cv === "av1" || cv === "hevc" || cv === "avc" || cv === "auto") return cv;
    } catch (e) {
      void e;
    }
    try {
      if (window.helpers && window.helpers.storage) {
        const v = String(window.helpers.storage.get("preferred_codec") || "").toLowerCase();
        if (v === "av1" || v === "hevc" || v === "avc" || v === "auto") return v;
      }
    } catch (e) {
      void e;
    }
    return "auto";
  },

  codecPriorityOrder: function (pref) {
    if (pref === "hevc") return ["HEVC", "AVC", "AV1"];
    if (pref === "avc") return ["AVC", "HEVC", "AV1"];
    return ["AV1", "HEVC", "AVC"];
  },

  videoCodecRank: function (codecLabel, pref) {
    const order = window.helpers.codecPriorityOrder(pref);
    const idx = order.indexOf(String(codecLabel || "").toUpperCase());
    return idx >= 0 ? order.length - idx : 0;
  },

  formatResolutionTier: function (height) {
    if (height >= 4320) return "8K";
    if (height >= 2160) return "4K";
    if (height > 0) return height + "p";
    return "";
  },

  _announceTimers: {},
  _announceLastTimes: {},
  announce: function (message, politeness, options) {
    if (message === null || message === undefined) return;
    var text = String(message).trim();
    if (!text) return;

    var level = politeness === "assertive" ? "assertive" : "polite";
    var throttleMs = 0;
    var throttleKey = level;
    if (typeof options === "number") {
      throttleMs = options;
    } else if (options && typeof options === "object") {
      if (typeof options.throttleMs === "number") throttleMs = options.throttleMs;
      if (options.key) throttleKey = String(options.key);
    }

    if (throttleMs > 0) {
      var now = Date.now();
      var last = this._announceLastTimes[throttleKey] || 0;
      if (now - last < throttleMs) return;
      this._announceLastTimes[throttleKey] = now;
    }

    var regionId = level === "assertive" ? "live-announcer-assertive" : "live-announcer-polite";
    var region = document.getElementById(regionId);
    if (!region) {
      if (!document.body) return;
      region = document.createElement("div");
      region.id = regionId;
      region.className = "sr-only";
      region.setAttribute("role", level === "assertive" ? "alert" : "status");
      region.setAttribute("aria-live", level);
      region.setAttribute("aria-atomic", "true");
      document.body.appendChild(region);
    }

    if (this._announceTimers[regionId]) {
      clearTimeout(this._announceTimers[regionId]);
      this._announceTimers[regionId] = null;
    }

    region.textContent = "";
    var self = this;
    this._announceTimers[regionId] = setTimeout(function () {
      region.textContent = text;
      self._announceTimers[regionId] = null;
    }, 50);
  },

  _snackbarTimer: null,
  _snackbarOnExpire: null,

  hideSnackbar: function (invokeExpire) {
    if (this._snackbarTimer) {
      clearTimeout(this._snackbarTimer);
      this._snackbarTimer = null;
    }
    var onExpire = this._snackbarOnExpire;
    this._snackbarOnExpire = null;
    var el =
      typeof document !== "undefined" && typeof document.getElementById === "function"
        ? document.getElementById("m3-snackbar")
        : null;
    if (el) {
      el.classList.add("hidden");
      el.classList.remove("flex");
      el.textContent = "";
    }
    if (invokeExpire && typeof onExpire === "function") {
      try {
        onExpire();
      } catch {}
    }
  },

  showSnackbar: function (message, options) {
    if (message === null || message === undefined) return null;
    var text = String(message).trim();
    if (!text) return null;

    var opts = options && typeof options === "object" ? options : {};
    var tone = opts.tone === "error" ? "error" : "default";
    var actionLabel =
      typeof opts.actionLabel === "string" && opts.actionLabel.trim()
        ? opts.actionLabel.trim()
        : "";
    var onAction = typeof opts.onAction === "function" ? opts.onAction : null;
    var onExpire = typeof opts.onExpire === "function" ? opts.onExpire : null;
    var duration =
      typeof opts.duration === "number" && Number.isFinite(opts.duration)
        ? opts.duration
        : actionLabel
          ? 6000
          : 4000;
    var politeness =
      opts.politeness === "assertive" || opts.politeness === "polite"
        ? opts.politeness
        : tone === "error"
          ? "assertive"
          : "polite";

    this.hideSnackbar(true);

    if (opts.announce !== false && typeof this.announce === "function") {
      this.announce(text, politeness);
    }

    if (
      typeof document === "undefined" ||
      typeof document.createElement !== "function" ||
      !document.body
    ) {
      return null;
    }

    var el =
      typeof document.getElementById === "function" ? document.getElementById("m3-snackbar") : null;
    if (!el) {
      el = document.createElement("div");
      el.id = "m3-snackbar";
      document.body.appendChild(el);
    }

    var baseClass =
      "fixed bottom-6 left-1/2 -translate-x-1/2 z-[110] w-max max-w-[calc(100vw-2rem)] rounded-full px-5 py-3 shadow-2xl ring-1 flex items-center gap-4 sm:gap-6 transition-all duration-200";
    var toneClass =
      tone === "error"
        ? "bg-error-container text-on-error-container ring-error/40"
        : "bg-inverse-surface text-inverse-on-surface ring-outline-variant/30";
    el.className = baseClass + " " + toneClass;
    if (el.classList && typeof el.classList.remove === "function") {
      el.classList.remove("hidden");
    }
    el.setAttribute("role", tone === "error" ? "alert" : "status");
    el.setAttribute("data-tone", tone);
    el.textContent = "";

    var contentWrap = document.createElement("div");
    contentWrap.className = "flex items-center gap-2.5 min-w-0";

    if (tone === "error") {
      var icon = document.createElement("i");
      icon.className = "icon ion-md-alert text-error text-base shrink-0";
      icon.setAttribute("aria-hidden", "true");
      contentWrap.appendChild(icon);
    }

    var msgEl = document.createElement("span");
    msgEl.className = "text-sm font-medium leading-snug";
    msgEl.setAttribute("data-snackbar-message", "1");
    msgEl.textContent = text;
    contentWrap.appendChild(msgEl);
    el.appendChild(contentWrap);

    var self = this;
    this._snackbarOnExpire = onExpire;

    if (actionLabel) {
      var actionBtn = document.createElement("button");
      actionBtn.type = "button";
      actionBtn.setAttribute("data-snackbar-action", "1");
      actionBtn.className =
        tone === "error"
          ? "text-sm font-semibold text-on-error-container hover:underline whitespace-nowrap shrink-0 cursor-pointer"
          : "text-sm font-semibold text-inverse-primary hover:underline whitespace-nowrap shrink-0 cursor-pointer";
      actionBtn.textContent = actionLabel;
      actionBtn.addEventListener("click", function () {
        self.hideSnackbar(false);
        if (onAction) {
          onAction();
        }
      });
      el.appendChild(actionBtn);
    }

    if (duration > 0) {
      this._snackbarTimer = setTimeout(function () {
        self.hideSnackbar(true);
      }, duration);
    }

    return {
      element: el,
      dismiss: function () {
        self.hideSnackbar(true);
      },
    };
  },

  formatDuration: function (value, options) {
    var opts = options || {};
    var padHours = Boolean(opts.padHours);
    var padMinutes = Boolean(opts.padMinutes);
    var invalidFallback =
      typeof opts.invalidFallback === "string"
        ? opts.invalidFallback
        : padMinutes
          ? "00:00"
          : "0:00";
    if (value === null || value === undefined || value === "" || typeof value === "boolean") {
      return invalidFallback;
    }
    if (typeof value === "string" && value.indexOf(":") !== -1) {
      return value;
    }
    var num = typeof value === "number" ? value : Number(value);
    if (!Number.isFinite(num) || num < 0 || (opts.allowZero === false && num === 0)) {
      return invalidFallback;
    }
    var total = Math.floor(num);
    var hrs = Math.floor(total / 3600);
    var mins = Math.floor((total % 3600) / 60);
    var secs = total % 60;
    var paddedSecs = secs < 10 ? "0" + secs : String(secs);
    if (hrs > 0) {
      var hrsStr = padHours && hrs < 10 ? "0" + hrs : String(hrs);
      var minsStr = mins < 10 ? "0" + mins : String(mins);
      return hrsStr + ":" + minsStr + ":" + paddedSecs;
    }
    var minOut = padMinutes && mins < 10 ? "0" + mins : String(mins);
    return minOut + ":" + paddedSecs;
  },

  formatRelativeTime: function (input, options) {
    var opts = options || {};
    var ms = 0;
    if (input instanceof Date) {
      ms = input.getTime();
    } else if (typeof input === "number") {
      if (Number.isFinite(input) && input > 0) {
        if (opts.unit === "seconds") {
          ms = input * 1000;
        } else if (opts.unit === "ms") {
          ms = input;
        } else {
          ms = input < 1e11 ? input * 1000 : input;
        }
      }
    } else if (typeof input === "string" && input.trim()) {
      var parsed = Date.parse(input);
      if (Number.isFinite(parsed) && parsed > 0) {
        ms = parsed;
      }
    }
    if (!Number.isFinite(ms) || ms <= 0) return "";
    var now = typeof opts.now === "number" && Number.isFinite(opts.now) ? opts.now : Date.now();
    var diffSec = Math.max(0, Math.floor((now - ms) / 1000));
    if (diffSec < 60) return window.I18n.t("Just now");
    var diffMin = Math.floor(diffSec / 60);
    if (diffMin < 60) return window.I18n.t("%(count)s min ago", { count: diffMin });
    var diffHr = Math.floor(diffMin / 60);
    if (diffHr < 24) return window.I18n.t("%(count)s hr ago", { count: diffHr });
    var diffDay = Math.floor(diffHr / 24);
    if (diffDay === 1) return window.I18n.t("Yesterday");
    if (diffDay < 30) return window.I18n.t("%(count)s days ago", { count: diffDay });
    try {
      return new Date(ms).toLocaleDateString();
    } catch {
      return "";
    }
  },

  getInitial: function (label) {
    var trimmed = String(label || "").trim();
    if (!trimmed) return "?";
    var first = Array.from(trimmed)[0] || "?";
    return first.toUpperCase();
  },

  copyToClipboard: function (text) {
    function fallbackCopy(value) {
      var ta = null;
      try {
        ta = document.createElement("textarea");
        ta.value = value;
        ta.setAttribute("readonly", "");
        ta.style.position = "fixed";
        ta.style.top = "-9999px";
        ta.style.left = "-9999px";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.focus();
        ta.select();
        var ok = typeof document.execCommand === "function" && document.execCommand("copy");
        return Boolean(ok);
      } catch {
        return false;
      } finally {
        if (ta && ta.parentNode) {
          ta.parentNode.removeChild(ta);
        }
      }
    }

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
  },

  triggerBlobDownload: function (filename, content, mimeType) {
    var blob = new Blob([content], { type: mimeType || "application/octet-stream" });
    var url = URL.createObjectURL(blob);
    var a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () {
      URL.revokeObjectURL(url);
    }, 1000);
  },

  normalizeMediaId: function (raw) {
    var s = String(raw || "").trim();
    if (!s) return "";
    if (/^BV[0-9A-Za-z]{10}$/i.test(s)) {
      return "BV" + s.slice(2);
    }
    if (/^(?:av|au|am|ep|ss)\d{1,20}$/i.test(s)) {
      return s.slice(0, 2).toLowerCase() + s.slice(2);
    }
    return "";
  },

  buildWatchUrl: function (id, opts) {
    var options = opts && typeof opts === "object" ? opts : {};
    var fallback = typeof options.invalidFallback === "string" ? options.invalidFallback : "";
    var normalized = window.helpers.normalizeMediaId(id);
    if (!normalized) return fallback;
    var safeIdx =
      Number.isFinite(Number(options.idx)) && Number(options.idx) > 0
        ? Math.floor(Number(options.idx))
        : 0;
    var isAudio = Boolean(options.isAudio);
    var ato = Boolean(options.ato);
    if (normalized.startsWith("ss")) {
      return "/bangumi/play/" + encodeURIComponent(normalized);
    }
    var params = [];
    if (isAudio) params.push("listen=1");
    if (ato) params.push("ato=1");
    var query = params.length ? "?" + params.join("&") : "";
    if (normalized.startsWith("ep")) {
      return "/bangumi/play/" + encodeURIComponent(normalized) + query;
    }
    if (normalized.startsWith("au")) {
      return "/audio/" + encodeURIComponent(normalized) + (ato ? "?ato=1" : "");
    }
    if (normalized.startsWith("am")) {
      return (
        "/audio_list/" +
        encodeURIComponent(normalized) +
        (safeIdx > 0 ? ":" + safeIdx : "") +
        (ato ? "?ato=1" : "")
      );
    }
    return "/video/" + encodeURIComponent(normalized) + (safeIdx > 0 ? ":" + safeIdx : "") + query;
  },

  _scriptPromises: new Map(),

  getAssetVersion: function () {
    if (typeof window !== "undefined" && window.asset_version) {
      return String(window.asset_version);
    }
    if (typeof document !== "undefined" && typeof document.querySelector === "function") {
      var meta = document.querySelector('meta[name="asset-version"]');
      var content =
        meta && typeof meta.getAttribute === "function" ? meta.getAttribute("content") : "";
      if (content) return String(content);
      var script = document.querySelector('script[src*="themes.js"], script[src*="?v="]');
      if (script && script.src) {
        var match = String(script.src).match(/[?&]v=([^&#]+)/);
        if (match) {
          try {
            return decodeURIComponent(match[1]);
          } catch {
            return match[1];
          }
        }
      }
    }
    return "";
  },

  getCspNonce: function () {
    if (typeof document === "undefined" || typeof document.querySelector !== "function") {
      return "";
    }
    var meta = document.querySelector('meta[name="csp-nonce"]');
    return (
      (meta && typeof meta.getAttribute === "function" ? meta.getAttribute("content") : "") || ""
    );
  },

  versionedUrl: function (basePath) {
    if (!basePath) return "";
    var version = window.helpers.getAssetVersion();
    if (!version) return basePath;
    var sep = basePath.indexOf("?") >= 0 ? "&" : "?";
    return basePath + sep + "v=" + encodeURIComponent(version);
  },

  isDanmakuEnabled: function () {
    var savedLegacy = null;
    try {
      savedLegacy = localStorage.getItem("miku_player_danmaku");
    } catch {}
    if (savedLegacy === "0") return false;
    if (savedLegacy === "1") return true;
    if (
      window.helpers &&
      window.helpers.danmakuSettings &&
      typeof window.helpers.danmakuSettings.load === "function"
    ) {
      return window.helpers.danmakuSettings.load().enabled !== false;
    }
    return true;
  },

  loadScript: function (key, src, options) {
    var opts = options && typeof options === "object" ? options : {};
    var isReady = typeof opts.isReady === "function" ? opts.isReady : null;
    var getResult = typeof opts.getResult === "function" ? opts.getResult : null;
    if (isReady && isReady()) {
      return Promise.resolve(getResult ? getResult() : undefined);
    }
    var cacheKey = String(key || src || "");
    var promises = window.helpers._scriptPromises;
    var existing = promises.get(cacheKey);
    if (existing) {
      return existing;
    }
    if (!src || typeof document === "undefined" || typeof document.createElement !== "function") {
      return Promise.reject(
        new Error(opts.loadErrorMessage || "Cannot load script: " + (cacheKey || "unknown"))
      );
    }
    var target = document.head || document.body || document.documentElement;
    if (!target || typeof target.appendChild !== "function") {
      return Promise.reject(new Error("No DOM container to load " + src));
    }
    var script = document.createElement("script");
    script.src = src;
    if (opts.async) script.async = true;
    if (opts.defer) script.defer = true;
    var nonce = window.helpers.getCspNonce();
    if (nonce) script.nonce = nonce;

    var handleErrorRef = null;
    var promise = new Promise(function (resolve, reject) {
      var settled = false;
      function cleanup() {
        script.onload = null;
        script.onerror = null;
        if (typeof script.removeEventListener === "function") {
          script.removeEventListener("load", handleLoad);
          script.removeEventListener("error", handleError);
        }
      }
      function handleLoad() {
        if (settled) return;
        settled = true;
        cleanup();
        if (isReady && !isReady()) {
          if (promises.get(cacheKey) === promise) promises.delete(cacheKey);
          if (typeof script.remove === "function") script.remove();
          reject(
            new Error(opts.notReadyMessage || "Script " + cacheKey + " loaded without readiness")
          );
          return;
        }
        resolve(getResult ? getResult() : undefined);
      }
      function handleError(err) {
        if (settled) return;
        settled = true;
        cleanup();
        if (promises.get(cacheKey) === promise) promises.delete(cacheKey);
        if (typeof script.remove === "function") script.remove();
        reject(
          err instanceof Error ? err : new Error(opts.loadErrorMessage || "Failed to load " + src)
        );
      }
      handleErrorRef = handleError;
      script.onload = handleLoad;
      script.onerror = handleError;
      if (typeof script.addEventListener === "function") {
        script.addEventListener("load", handleLoad);
        script.addEventListener("error", handleError);
      }
    });
    promises.set(cacheKey, promise);
    try {
      target.appendChild(script);
    } catch (err) {
      if (handleErrorRef) handleErrorRef(err);
    }
    return promise;
  },

  createRafScheduler: function (callback, options) {
    const signal = options && options.signal ? options.signal : null;
    let rafId = null;

    function getRaf() {
      if (typeof requestAnimationFrame === "function") return requestAnimationFrame;
      if (typeof window !== "undefined" && typeof window.requestAnimationFrame === "function") {
        return window.requestAnimationFrame.bind(window);
      }
      if (
        typeof globalThis !== "undefined" &&
        typeof globalThis.requestAnimationFrame === "function"
      ) {
        return globalThis.requestAnimationFrame.bind(globalThis);
      }
      return null;
    }

    function getCancelRaf() {
      if (typeof cancelAnimationFrame === "function") return cancelAnimationFrame;
      if (typeof window !== "undefined" && typeof window.cancelAnimationFrame === "function") {
        return window.cancelAnimationFrame.bind(window);
      }
      if (
        typeof globalThis !== "undefined" &&
        typeof globalThis.cancelAnimationFrame === "function"
      ) {
        return globalThis.cancelAnimationFrame.bind(globalThis);
      }
      return null;
    }

    function cancel() {
      if (rafId !== null) {
        const cancelRaf = getCancelRaf();
        if (cancelRaf) cancelRaf(rafId);
        rafId = null;
      }
    }

    if (signal && typeof signal.addEventListener === "function") {
      signal.addEventListener("abort", cancel, { once: true });
    }

    function schedule() {
      if (signal && signal.aborted) return;
      const raf = getRaf();
      if (!raf) {
        callback();
        return;
      }
      if (rafId !== null) return;
      let ranSync = false;
      const id = raf(function () {
        ranSync = true;
        rafId = null;
        if (signal && signal.aborted) return;
        callback();
      });
      rafId = ranSync ? null : (id ?? null);
    }

    schedule.cancel = cancel;
    return schedule;
  },

  sanitizeText: function (value, maxLen) {
    if (value === null || value === undefined) return "";
    return String(value)
      .replace(/\p{Cc}/gu, "")
      .trim()
      .slice(0, maxLen || 120);
  },
};

// Minimal gettext-style lookup against the server-injected catalog
// (templates/themes/modern/base.html: window.I18N = {locale, msgs} from PO
// via tools/po2json.py; plain {msgid: msgstr} strings, plural entries as
// form arrays under the singular msgid, plus a __plural metadata entry).
// Reads window.I18N lazily at call time, so script order (this file loads
// BEFORE the injection) does not matter. Empty/missing msgstr falls back
// to the English msgid. No external deps. NOTE: window.I18n (helper) and
// window.I18N (catalog) are intentionally different globals — do not
// merge them.
window.I18n = window.I18n || {
  _catalog: function () {
    return (window.I18N && window.I18N.msgs) || {};
  },
  _fill: function (s, vars) {
    if (vars) {
      Object.keys(vars).forEach(function (k) {
        var v = String(vars[k]);
        s = s
          .split("%(" + k + ")s")
          .join(v)
          .split("{" + k + "}")
          .join(v);
      });
    }
    return s;
  },
  /**
   * @param {String} msgid - English source string (must match PO msgid)
   * @param {Object} [vars] - {name: value} for %(name)s / {name} placeholders
   * @returns {String} translated + substituted string, or msgid fallback
   */
  t: function (msgid, vars) {
    var catalog = this._catalog();
    var s = Object.prototype.hasOwnProperty.call(catalog, msgid) ? catalog[msgid] : msgid;
    if (Array.isArray(s)) s = s[0];
    if (typeof s !== "string" || s === "") s = msgid;
    return this._fill(s, vars);
  },
  /**
   * Plural-aware lookup (replaces inline count===1 ternaries).
   * @param {String} singular - singular English msgid (plural forms live under it)
   * @param {String} plural - plural English msgid (legacy-catalog fallback only)
   * @param {Number} n - count selecting the form
   * @param {Object} [vars] - placeholder substitutions
   * @returns {String} translated + substituted string
   */
  n: function (singular, plural, n, vars) {
    var catalog = this._catalog();
    var num = Number(n);
    var val = Object.prototype.hasOwnProperty.call(catalog, singular) ? catalog[singular] : null;
    var s;
    if (Array.isArray(val) && val.length) {
      var order = (catalog.__plural && catalog.__plural.order) || ["one", "other"];
      var tag = num === 1 ? "one" : "other";
      try {
        tag = new Intl.PluralRules((window.I18N && window.I18N.locale) || "en").select(num);
      } catch {
        /* keep English-style fallback tag */
      }
      var idx = order.indexOf(tag);
      if (idx < 0) idx = num === 1 ? 0 : val.length - 1;
      idx = Math.max(0, Math.min(idx, val.length - 1));
      s = val[idx] || val[0];
    } else {
      s = num === 1 ? (typeof val === "string" && val ? val : singular) : this.t(plural);
    }
    if (typeof s !== "string" || s === "") s = num === 1 ? singular : plural;
    return this._fill(s, vars);
  },
};

/* @license-end */
