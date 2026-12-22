/* @license magnet:?xt=urn:btih:0b31508aeb0634b347b8270c7bee4d411b5d4109&dn=agpl-3.0.txt AGPL-3.0 */

"use strict";
// Contains only auxiliary methods
// May be included and executed unlimited number of times without any consequences

// Polyfills for IE11
Array.prototype.find =
  Array.prototype.find ||
  function (condition) {
    return this.filter(condition)[0];
  };
Array.from =
  Array.from ||
  function (source) {
    return Array.prototype.slice.call(source);
  };
NodeList.prototype.forEach =
  NodeList.prototype.forEach ||
  function (callback) {
    Array.from(this).forEach(callback);
  };
String.prototype.includes =
  String.prototype.includes ||
  function (searchString) {
    return this.indexOf(searchString) >= 0;
  };
String.prototype.startsWith =
  String.prototype.startsWith ||
  function (prefix) {
    return this.substr(0, prefix.length) === prefix;
  };
Math.sign =
  Math.sign ||
  function (x) {
    x = +x;
    if (!x) return x; // 0 and NaN
    return x > 0 ? 1 : -1;
  };
if (
  !window.hasOwnProperty("HTMLDetailsElement") &&
  !window.hasOwnProperty("mockHTMLDetailsElement")
) {
  window.mockHTMLDetailsElement = true;
  const style = "details:not([open]) > :not(summary) {display: none}";
  document.head.appendChild(document.createElement("style")).textContent = style;

  addEventListener("click", function (e) {
    if (e.target.nodeName !== "SUMMARY") return;
    const details = e.target.parentElement;
    if (details.hasAttribute("open")) details.removeAttribute("open");
    else details.setAttribute("open", "");
  });
}

// Monstrous global variable for handy code
// Includes: clamp, xhr, storage.{get,set,remove}
window.helpers = window.helpers || {
  /**
   * https://en.wikipedia.org/wiki/Clamping_(graphics)
   * @param {Number} num Source number
   * @param {Number} min Low border
   * @param {Number} max High border
   * @returns {Number} Clamped value
   */
  clamp: function (num, min, max) {
    if (max < min) {
      var t = max;
      max = min;
      min = t; // swap max and min
    }

    if (max < num) return max;
    if (min > num) return min;
    return num;
  },

  /** @private */
  _xhr: async function (method, url, options, callbacks) {
    const fetchOptions = {
      method: method,
      headers: {},
    };

    if (method === "POST") {
      fetchOptions.headers["Content-Type"] = "application/x-www-form-urlencoded";
    }

    if (options.payload) {
      fetchOptions.body = options.payload;
    }

    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), options.timeout || 10000);
    fetchOptions.signal = controller.signal;

    try {
      const response = await fetch(url, fetchOptions);
      clearTimeout(timeoutId);

      if (response.ok) {
        if (callbacks.on200) {
          const data = await (options.responseType === "text" ? response.text() : response.json());
          callbacks.on200(data);
        }
      } else {
        if (callbacks.onNon200) {
          callbacks.onNon200({ status: response.status, statusText: response.statusText });
        }
      }
    } catch (error) {
      clearTimeout(timeoutId);
      if (error.name === "AbortError") {
        if (callbacks.onTimeout) callbacks.onTimeout(error);
      } else {
        if (callbacks.onError) callbacks.onError(error);
      }
    }
  },
  /** @private */
  _xhrRetry: function (method, url, options, callbacks) {
    if (options.retries <= 0) {
      console.warn("Failed to pull", options.entity_name);
      if (callbacks.onTotalFail) callbacks.onTotalFail();
      return;
    }
    helpers._xhr(method, url, options, callbacks);
  },
  /**
   * @callback callbackXhrOn200
   * @param {Object} response - xhr.response
   */
  /**
   * @callback callbackXhrError
   * @param {XMLHttpRequest} xhr
   */
  /**
   * @param {'GET'|'POST'} method - 'GET' or 'POST'
   * @param {String} url - URL to send request to
   * @param {Object} options - other XHR options
   * @param {XMLHttpRequestBodyInit} [options.payload=null] - payload for POST-requests
   * @param {'arraybuffer'|'blob'|'document'|'json'|'text'} [options.responseType=json]
   * @param {Number} [options.timeout=10000]
   * @param {Number} [options.retries=1]
   * @param {String} [options.entity_name='unknown'] - string to log
   * @param {Number} [options.retry_timeout=1000]
   * @param {Object} callbacks - functions to execute on events fired
   * @param {callbackXhrOn200} [callbacks.on200]
   * @param {callbackXhrError} [callbacks.onNon200]
   * @param {callbackXhrError} [callbacks.onTimeout]
   * @param {callbackXhrError} [callbacks.onError]
   * @param {callbackXhrError} [callbacks.onTotalFail] - if failed after all retries
   */
  xhr: function (method, url, options, callbacks) {
    if (!options.retries || options.retries <= 1) {
      helpers._xhr(method, url, options, callbacks);
      return;
    }

    if (!options.entity_name) options.entity_name = "unknown";
    if (!options.retry_timeout) options.retry_timeout = 1000;
    const retries_total = options.retries;
    let currentTry = 1;

    const retry = function () {
      console.warn(
        "Pulling " + options.entity_name + " failed... " + currentTry++ + "/" + retries_total
      );
      setTimeout(function () {
        options.retries--;
        helpers._xhrRetry(method, url, options, callbacks);
      }, options.retry_timeout);
    };

    // Pack retry() call into error handlers
    callbacks._onError = callbacks.onError;
    callbacks.onError = function (error) {
      if (callbacks._onError) callbacks._onError(error);
      retry();
    };
    callbacks._onTimeout = callbacks.onTimeout;
    callbacks.onTimeout = function (error) {
      if (callbacks._onTimeout) callbacks._onTimeout(error);
      retry();
    };

    helpers._xhrRetry(method, url, options, callbacks);
  },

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
    // access to localStorage throws exception in Tor Browser, so try is needed
    let localStorageIsUsable = false;
    try {
      localStorageIsUsable = !!localStorage.setItem;
    } catch (e) {}

    if (localStorageIsUsable) {
      return {
        get: function (key) {
          if (!localStorage[key]) return;
          try {
            return JSON.parse(decodeURIComponent(localStorage[key]));
          } catch (e) {
            // Erase non parsable value
            helpers.storage.remove(key);
          }
        },
        set: function (key, value) {
          localStorage[key] = encodeURIComponent(JSON.stringify(value));
        },
        remove: function (key) {
          localStorage.removeItem(key);
        },
      };
    }

    // TODO: fire 'storage' event for cookies
    console.info("Storage: localStorage is disabled or unaccessible. Cookies used as fallback");
    return {
      get: function (key) {
        const cookiePrefix = key + "=";
        function findCallback(cookie) {
          return cookie.startsWith(cookiePrefix);
        }
        const matchedCookie = document.cookie.split("; ").find(findCallback);
        if (matchedCookie) {
          const cookieBody = matchedCookie.replace(cookiePrefix, "");
          if (cookieBody.length === 0) return;
          try {
            return JSON.parse(decodeURIComponent(cookieBody));
          } catch (e) {
            // Erase non parsable value
            helpers.storage.remove(key);
          }
        }
      },
      set: function (key, value) {
        const cookie_data = encodeURIComponent(JSON.stringify(value));

        // Set expiration in 30 days
        const date = new Date();
        date.setDate(date.getDate() + 30);
        const secureFlag = location.protocol === "https:" ? "; Secure" : "";

        document.cookie =
          key +
          "=" +
          cookie_data +
          "; expires=" +
          date.toGMTString() +
          "; SameSite=Lax" +
          secureFlag;
      },
      remove: function (key) {
        document.cookie = key + "=; Max-Age=0; SameSite=Lax";
      },
    };
  })(),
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
    var s = null;
    if (Array.isArray(val) && val.length) {
      var order = (catalog.__plural && catalog.__plural.order) || ["one", "other"];
      var tag = num === 1 ? "one" : "other";
      try {
        tag = new Intl.PluralRules((window.I18N && window.I18N.locale) || "en").select(num);
      } catch (e) {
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

window.MikuPlaybackResume =
  window.MikuPlaybackResume ||
  (function () {
    var BUFFER_KEY = "miku_playback_resume_v1";
    var MODE_KEY = "miku_playback_resume_mode";
    var MAX_ENTRIES = 100;
    var MIN_RESUME_SECONDS = 5;
    var COMPLETION_RATIO = 0.9;
    var VALID_MODES = ["ask", "auto", "off"];
    var DEFAULT_MODE = "ask";

    function storageGet(key) {
      try {
        return window.localStorage.getItem(key);
      } catch (e) {
        return null;
      }
    }

    function storageSet(key, value) {
      window.localStorage.setItem(key, value);
    }

    function storageRemove(key) {
      try {
        window.localStorage.removeItem(key);
      } catch (e) {
        return;
      }
    }

    function readMap() {
      var raw = storageGet(BUFFER_KEY);
      if (!raw) return {};
      try {
        var parsed = JSON.parse(raw);
        if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
          return parsed;
        }
      } catch (e) {
        return {};
      }
      return {};
    }

    function trimToCap(map, cap) {
      var keys = Object.keys(map);
      if (keys.length <= cap) return map;
      keys.sort(function (a, b) {
        var ta = Number(map[a] && map[a].updatedAt) || 0;
        var tb = Number(map[b] && map[b].updatedAt) || 0;
        return ta - tb;
      });
      var removeCount = keys.length - cap;
      for (var i = 0; i < removeCount; i++) {
        delete map[keys[i]];
      }
      return map;
    }

    function writeMap(map) {
      trimToCap(map, MAX_ENTRIES);
      var keys = Object.keys(map);
      if (keys.length === 0) {
        storageRemove(BUFFER_KEY);
        return true;
      }
      while (keys.length > 0) {
        try {
          storageSet(BUFFER_KEY, JSON.stringify(map));
          return true;
        } catch (e) {
          if (keys.length <= 1) return false;
          var dropCount = Math.max(1, Math.floor(keys.length / 4));
          trimToCap(map, keys.length - dropCount);
          keys = Object.keys(map);
        }
      }
      return false;
    }

    function makeKey(vid, idx) {
      if (!vid) return "";
      var partIdx = Number(idx);
      if (!Number.isFinite(partIdx) || partIdx < 0) partIdx = 0;
      return String(vid) + ":" + String(Math.floor(partIdx));
    }

    function getMode() {
      var raw = (storageGet(MODE_KEY) || "").toLowerCase();
      return VALID_MODES.indexOf(raw) >= 0 ? raw : DEFAULT_MODE;
    }

    function setMode(mode) {
      var normalized = VALID_MODES.indexOf(mode) >= 0 ? mode : DEFAULT_MODE;
      try {
        storageSet(MODE_KEY, normalized);
      } catch (e) {
        return normalized;
      }
      if (normalized === "off") {
        clearAll();
      }
      return normalized;
    }

    function remove(vid, idx) {
      var key = makeKey(vid, idx);
      if (!key) return false;
      var map = readMap();
      if (!Object.prototype.hasOwnProperty.call(map, key)) return false;
      delete map[key];
      return writeMap(map);
    }

    function clearAll() {
      storageRemove(BUFFER_KEY);
    }

    function count() {
      return Object.keys(readMap()).length;
    }

    function get(vid, idx) {
      if (getMode() === "off") return null;
      var key = makeKey(vid, idx);
      if (!key) return null;
      var map = readMap();
      var entry = map[key];
      if (!entry || typeof entry !== "object") return null;
      var position = Number(entry.position);
      var duration = Number(entry.duration);
      var updatedAt = Number(entry.updatedAt) || 0;
      if (!Number.isFinite(position) || position < 0) return null;
      if (!Number.isFinite(duration) || duration < 0) duration = 0;
      return { position: position, duration: duration, updatedAt: updatedAt };
    }

    function getResumable(vid, idx, currentDuration) {
      var entry = get(vid, idx);
      if (!entry) return null;
      if (entry.position < MIN_RESUME_SECONDS) return null;
      var duration =
        Number.isFinite(currentDuration) && currentDuration > 0 ? currentDuration : entry.duration;
      if (!Number.isFinite(duration) || duration <= 0) return null;
      if (entry.position / duration >= COMPLETION_RATIO) {
        remove(vid, idx);
        return null;
      }
      return {
        position: entry.position,
        duration: duration,
        updatedAt: entry.updatedAt,
      };
    }

    function save(vid, idx, position, duration, now) {
      if (getMode() === "off") return false;
      var key = makeKey(vid, idx);
      if (!key) return false;
      var pos = Number(position);
      var dur = Number(duration);
      if (!Number.isFinite(pos) || !Number.isFinite(dur) || dur <= 0 || pos < 0) {
        return false;
      }
      if (pos / dur >= COMPLETION_RATIO) {
        remove(vid, idx);
        return false;
      }
      if (pos < MIN_RESUME_SECONDS) {
        return false;
      }
      var map = readMap();
      map[key] = {
        position: Math.round(pos * 10) / 10,
        duration: Math.round(dur * 10) / 10,
        updatedAt: Number.isFinite(now) ? now : Date.now(),
      };
      return writeMap(map);
    }

    function resetPosition(vid, idx, duration, now) {
      if (getMode() === "off") return false;
      var key = makeKey(vid, idx);
      if (!key) return false;
      var map = readMap();
      var prev = map[key];
      var dur = Number(duration);
      if (!Number.isFinite(dur) || dur <= 0) {
        dur = prev && Number.isFinite(Number(prev.duration)) ? Number(prev.duration) : 0;
      }
      map[key] = {
        position: 0,
        duration: Math.round(dur * 10) / 10,
        updatedAt: Number.isFinite(now) ? now : Date.now(),
      };
      return writeMap(map);
    }

    function parseTimestampParam(raw) {
      if (raw == null) return null;
      var str = String(raw).trim().toLowerCase();
      if (!str) return null;
      if (/^\d+(\.\d+)?$/.test(str)) {
        var num = Number(str);
        return Number.isFinite(num) && num >= 0 ? num : null;
      }
      var match = /^(?:(\d+)h)?(?:(\d+)m)?(?:(\d+(?:\.\d+)?)s)?$/.exec(str);
      if (!match || (!match[1] && !match[2] && !match[3])) return null;
      var total =
        (match[1] ? Number(match[1]) * 3600 : 0) +
        (match[2] ? Number(match[2]) * 60 : 0) +
        (match[3] ? Number(match[3]) : 0);
      return Number.isFinite(total) && total >= 0 ? total : null;
    }

    function parseExplicitStartTime(search) {
      try {
        var params = new URLSearchParams(
          typeof search === "string" ? search : window.location.search
        );
        var keys = ["t", "start", "time_continue"];
        for (var i = 0; i < keys.length; i++) {
          if (params.has(keys[i])) {
            var parsed = parseTimestampParam(params.get(keys[i]));
            if (parsed !== null) return parsed;
          }
        }
      } catch (e) {
        return null;
      }
      return null;
    }

    return {
      BUFFER_KEY: BUFFER_KEY,
      MODE_KEY: MODE_KEY,
      MAX_ENTRIES: MAX_ENTRIES,
      MIN_RESUME_SECONDS: MIN_RESUME_SECONDS,
      COMPLETION_RATIO: COMPLETION_RATIO,
      makeKey: makeKey,
      getMode: getMode,
      setMode: setMode,
      get: get,
      getResumable: getResumable,
      save: save,
      resetPosition: resetPosition,
      remove: remove,
      clearAll: clearAll,
      count: count,
      parseExplicitStartTime: parseExplicitStartTime,
    };
  })();

/* @license-end */
