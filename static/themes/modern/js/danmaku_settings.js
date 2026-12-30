/* @license magnet:?xt=urn:btih:0b31508aeb0634b347b8270c7bee4d411b5d4109&dn=agpl-3.0.txt AGPL-3.0 */

(function () {
  "use strict";

  window.helpers = window.helpers || {};

  window.helpers.danmakuSettings = (function () {
    var KEYS = {
      SETTINGS: "miku_danmaku_settings",
      PREFS: "miku_danmaku_prefs",
      LEGACY_SIZE: "miku_danmaku_size",
    };
    var SIZES = [
      { key: "0.8", scale: 0.8 },
      { key: "1", scale: 1 },
      { key: "1.25", scale: 1.25 },
    ];
    var AREAS = [25, 50, 75, 100];
    var SPEEDS = {
      slow: 96,
      normal: 144,
      fast: 216,
    };
    var FONT_STYLES = ["modern", "classic", "soft", "stroke", "bold"];
    var DEFAULT_SIZE_KEY = "0.8";
    var DEFAULT_FONT_STYLE = "modern";

    function storageGet(key) {
      try {
        return typeof localStorage !== "undefined" ? localStorage.getItem(key) : null;
      } catch {
        return null;
      }
    }

    function storageSet(key, value) {
      try {
        if (typeof localStorage !== "undefined") {
          localStorage.setItem(key, value);
        }
      } catch {}
    }

    function normalizeKeywordLists(list) {
      if (!Array.isArray(list)) return { keywords: [], keywordsLower: [] };
      var seen = new Set();
      var out = [];
      var lowerOut = [];
      for (var i = 0; i < list.length; i += 1) {
        if (typeof list[i] !== "string") continue;
        var trimmed = list[i].trim();
        if (!trimmed) continue;
        var lower = trimmed.toLowerCase();
        if (seen.has(lower)) continue;
        seen.add(lower);
        out.push(trimmed);
        lowerOut.push(lower);
      }
      return { keywords: out, keywordsLower: lowerOut };
    }

    function normalize(raw, legacySize) {
      var obj = raw && typeof raw === "object" ? raw : {};
      var rawSize = typeof obj.size === "string" ? obj.size : legacySize;
      var validSize = SIZES.some(function (entry) {
        return entry.key === rawSize;
      })
        ? rawSize
        : DEFAULT_SIZE_KEY;
      var rawOpacity = Number(obj.opacity);
      var opacity = Number.isFinite(rawOpacity)
        ? Math.min(100, Math.max(10, Math.round(rawOpacity)))
        : 100;
      var rawArea = Number(obj.area);
      var area = AREAS.includes(rawArea) ? rawArea : 100;
      var speed = Object.prototype.hasOwnProperty.call(SPEEDS, obj.speed) ? obj.speed : "normal";
      var fontStyle = FONT_STYLES.includes(obj.fontStyle) ? obj.fontStyle : DEFAULT_FONT_STYLE;
      var rawTypes = obj.types && typeof obj.types === "object" ? obj.types : {};
      var scrollEnabled =
        rawTypes.scrolling !== undefined ? rawTypes.scrolling !== false : rawTypes.scroll !== false;
      var kwLists = normalizeKeywordLists(
        Array.isArray(obj.keywords)
          ? obj.keywords
          : Array.isArray(obj.blockedKeywords)
            ? obj.blockedKeywords
            : []
      );
      var normalized = {
        version: 1,
        enabled: obj.enabled !== false,
        showHeatmap: obj.showHeatmap !== false,
        opacity: opacity,
        area: area,
        speed: speed,
        size: validSize,
        fontStyle: fontStyle,
        types: {
          scrolling: scrollEnabled,
          scroll: scrollEnabled,
          top: rawTypes.top !== false,
          bottom: rawTypes.bottom !== false,
          colored: rawTypes.colored !== false,
        },
        keywords: kwLists.keywords,
        blockedKeywords: kwLists.keywords.slice(),
      };
      Object.defineProperty(normalized, "keywordsLower", {
        value: kwLists.keywordsLower,
        enumerable: false,
        configurable: true,
      });
      return normalized;
    }

    function save(settings) {
      var normalized = normalize(settings, null);
      var serialized = JSON.stringify(normalized);
      storageSet(KEYS.SETTINGS, serialized);
      storageSet(KEYS.PREFS, serialized);
      return normalized;
    }

    function load() {
      var rawStr = storageGet(KEYS.SETTINGS) || storageGet(KEYS.PREFS);
      var legacySize = storageGet(KEYS.LEGACY_SIZE);
      var parsed = null;
      if (rawStr) {
        try {
          parsed = JSON.parse(rawStr);
        } catch {
          parsed = null;
        }
      }
      var normalized = normalize(parsed, legacySize);
      if (
        !parsed &&
        legacySize &&
        SIZES.some(function (entry) {
          return entry.key === legacySize;
        })
      ) {
        var serialized = JSON.stringify(normalized);
        storageSet(KEYS.SETTINGS, serialized);
        storageSet(KEYS.PREFS, serialized);
      }
      return normalized;
    }

    function isStorageKey(key) {
      return key === KEYS.SETTINGS || key === KEYS.PREFS;
    }

    var fontBaselines = new WeakMap();

    function applyContainerStyle(cfg, containerEl, options) {
      var el =
        containerEl ||
        (typeof document !== "undefined" && document.getElementById("danmaku-container"));
      if (!el || !el.style) return;
      var nextOpacity = String(cfg.opacity / 100);
      if (el.style.opacity !== nextOpacity) el.style.opacity = nextOpacity;
      if (!options?.opacityOnly) {
        var nextHeight = cfg.area + "%";
        if (el.style.height !== nextHeight) el.style.height = nextHeight;
        var nextFontStyle = cfg.fontStyle || DEFAULT_FONT_STYLE;
        if (el.dataset && el.dataset.danmakuFontStyle !== nextFontStyle) {
          el.dataset.danmakuFontStyle = nextFontStyle;
        }
      }
    }

    function isWhiteColor(color) {
      if (!color || typeof color !== "string") return true;
      var normalized = color.trim().toLowerCase().replace(/\s+/g, "");
      return (
        normalized === "" ||
        normalized === "#fff" ||
        normalized === "#ffffff" ||
        normalized === "white" ||
        normalized === "rgb(255,255,255)"
      );
    }

    function shouldShowComment(comment, cfg) {
      if (!comment || typeof comment !== "object") return false;
      var types = (cfg && cfg.types) || {};
      var rawMode = typeof comment.mode === "string" ? comment.mode : "rtl";
      var mode = /^(ltr|top|bottom)$/i.test(rawMode) ? rawMode.toLowerCase() : "rtl";
      if ((mode === "rtl" || mode === "ltr") && types.scrolling === false) return false;
      if (mode === "top" && types.top === false) return false;
      if (mode === "bottom" && types.bottom === false) return false;
      if (types.colored === false) {
        var style = comment.style && typeof comment.style === "object" ? comment.style : null;
        if (!isWhiteColor((style && (style.color || style.fillStyle)) || "#ffffff")) return false;
      }
      var keywordsLower = Array.isArray(cfg?.keywordsLower) ? cfg.keywordsLower : null;
      if (keywordsLower) {
        if (keywordsLower.length > 0) {
          var textLower = String(comment.text || "").toLowerCase();
          for (var i = 0; i < keywordsLower.length; i += 1) {
            if (keywordsLower[i] && textLower.includes(keywordsLower[i])) return false;
          }
        }
      } else {
        var keywords = Array.isArray(cfg?.keywords) ? cfg.keywords : [];
        if (keywords.length > 0) {
          var textLowerFallback = String(comment.text || "").toLowerCase();
          for (var j = 0; j < keywords.length; j += 1) {
            if (keywords[j] && textLowerFallback.includes(keywords[j].toLowerCase())) return false;
          }
        }
      }
      return true;
    }

    function scaleComment(c, scale, isRunning) {
      var style = c?.style;
      if (!style || typeof style !== "object") return false;
      var baseline = fontBaselines.get(style);
      if (!baseline) {
        if (scale === 1) return false;
        var parsed = parseFloat(style.fontSize);
        baseline = {
          size: Number.isFinite(parsed) && parsed > 0 ? parsed : 25,
          fontSize: style.fontSize,
          font: style.font,
        };
        fontBaselines.set(style, baseline);
      }
      if (scale === 1) {
        if (baseline.fontSize === undefined) delete style.fontSize;
        else style.fontSize = baseline.fontSize;
        if (baseline.font === undefined) delete style.font;
        else style.font = baseline.font;
      } else {
        var px = Math.max(12, Math.round(baseline.size * scale)) + "px";
        style.fontSize = px;
        style.font =
          typeof baseline.font === "string" && baseline.font
            ? baseline.font.replace(/\d+(?:\.\d+)?px/, px)
            : px + " sans-serif";
      }
      if (c.node && c.node.style) {
        if (c.style.font) c.node.style.font = c.style.font;
        if (c.style.fontSize) c.node.style.fontSize = c.style.fontSize;
      }
      if (isRunning) return Boolean(c.node);
      delete c.width;
      delete c.height;
      return false;
    }

    function applyScaleToInstance(dm, getScale, getSettings) {
      var target = dm || window.dm;
      var scale = getScale();
      if (!target) return scale;
      var runningList = Array.isArray(target._?.runningList) ? target._.runningList : [];
      var runningSet = new Set(runningList);
      var runningToMeasure = [];
      if (Array.isArray(target.comments)) {
        for (var i = 0; i < target.comments.length; i += 1) {
          var c = target.comments[i];
          if (scaleComment(c, scale, runningSet.has(c))) runningToMeasure.push(c);
        }
      }
      for (var j = 0; j < runningToMeasure.length; j += 1) {
        var item = runningToMeasure[j];
        var nextW = item.node.offsetWidth;
        var nextH = item.node.offsetHeight;
        if (nextW > 0) item.width = nextW;
        if (nextH > 0) item.height = nextH;
      }
      if (!target._mikuEmitWrapped && typeof target.emit === "function") {
        var origEmit = target.emit;
        target.emit = function (obj) {
          if (obj && typeof obj === "object") {
            if (!shouldShowComment(obj, getSettings())) return this;
            scaleComment(obj, getScale(), false);
          }
          return origEmit.call(this, obj);
        };
        target._mikuEmitWrapped = true;
      }
      return scale;
    }

    function invalidateCommentDimensions(target) {
      if (!target) return;
      var runningList = Array.isArray(target._?.runningList) ? target._.runningList : [];
      var runningSet = new Set(runningList);
      var allComments = Array.isArray(target._mikuAllComments)
        ? target._mikuAllComments
        : Array.isArray(target.comments)
          ? target.comments
          : [];
      for (var i = 0; i < allComments.length; i += 1) {
        var c = allComments[i];
        if (!c || typeof c !== "object" || runningSet.has(c)) continue;
        delete c.width;
        delete c.height;
      }
      for (var j = 0; j < runningList.length; j += 1) {
        var item = runningList[j];
        if (!item || !item.node) continue;
        var nextW = item.node.offsetWidth;
        var nextH = item.node.offsetHeight;
        if (nextW > 0) item.width = nextW;
        if (nextH > 0) item.height = nextH;
      }
    }

    function applyPreferencesToInstance(dm, cfg, reason, options, getScale, getSettings) {
      var target = dm || window.dm;
      if (!options?.skipContainerStyle) {
        applyContainerStyle(cfg, target && target._ && target._.container);
      }
      if (!target) return cfg;
      if (typeof target.speed === "number" || target._) {
        target.speed = SPEEDS[cfg.speed] || SPEEDS.normal;
      }
      var nextFontStyle = cfg.fontStyle || DEFAULT_FONT_STYLE;
      var fontStyleChanged =
        reason === "fontStyle" ||
        (target._mikuAppliedFontStyle !== undefined &&
          target._mikuAppliedFontStyle !== nextFontStyle);
      target._mikuAppliedFontStyle = nextFontStyle;
      var shouldRefilter =
        !reason || reason === "filter" || reason === "reset" || reason === "storage";
      var shouldScale =
        reason !== "opacity" && reason !== "speed" && reason !== "area" && reason !== "enabled";
      var shouldResize =
        reason !== "mount" && reason !== "opacity" && reason !== "speed" && reason !== "enabled";
      if (shouldRefilter && Array.isArray(target.comments)) {
        if (!Array.isArray(target._mikuAllComments)) {
          target._mikuAllComments = target.comments.slice();
        }
        var filtered = target._mikuAllComments.filter(function (c) {
          return shouldShowComment(c, cfg);
        });
        target.comments.length = 0;
        for (var i = 0; i < filtered.length; i += 1) target.comments.push(filtered[i]);
        var media = target.media || (target._ && target._.media);
        if (target._ && media && typeof media.currentTime === "number") {
          var now = media.currentTime;
          var lo = 0;
          var hi = target.comments.length;
          while (lo < hi) {
            var mid = (lo + hi) >> 1;
            var tVal =
              typeof target.comments[mid]?.time === "number" ? target.comments[mid].time : 0;
            if (tVal < now) lo = mid + 1;
            else hi = mid;
          }
          target._.position = lo;
        }
      }
      if (shouldRefilter && target._ && Array.isArray(target._.runningList)) {
        for (var k = target._.runningList.length - 1; k >= 0; k -= 1) {
          var rc = target._.runningList[k];
          if (!shouldShowComment(rc, cfg)) {
            if (rc.node && rc.node.parentNode) rc.node.parentNode.removeChild(rc.node);
            target._.runningList.splice(k, 1);
          }
        }
      }
      if (shouldScale) applyScaleToInstance(target, getScale, getSettings);
      if (fontStyleChanged) invalidateCommentDimensions(target);
      if (shouldResize && typeof target.resize === "function") {
        try {
          target.resize();
        } catch {}
      }
      return cfg;
    }

    return {
      KEYS: KEYS,
      SIZES: SIZES,
      AREAS: AREAS,
      SPEEDS: SPEEDS,
      FONT_STYLES: FONT_STYLES,
      DEFAULT_SIZE_KEY: DEFAULT_SIZE_KEY,
      DEFAULT_FONT_STYLE: DEFAULT_FONT_STYLE,
      normalizeKeywordLists: normalizeKeywordLists,
      normalize: normalize,
      load: load,
      save: save,
      isStorageKey: isStorageKey,
      applyContainerStyle: applyContainerStyle,
      shouldShowComment: shouldShowComment,
      applyScaleToInstance: applyScaleToInstance,
      applyPreferencesToInstance: applyPreferencesToInstance,
    };
  })();
})();

/* @license-end */
