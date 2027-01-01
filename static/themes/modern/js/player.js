/* @license magnet:?xt=urn:btih:0b31508aeb0634b347b8270c7bee4d411b5d4109&dn=agpl-3.0.txt AGPL-3.0 */

"use strict";

const DANMAKU_STORAGE_KEY = "miku_player_danmaku";
const QUALITY_STORAGE_KEY = "miku_player_quality";
const AUTOPLAY_STORAGE_KEY = "miku_player_autoplay";
const STREAMING_SCRIPT_PATHS = {
  dash: "/static/vjs/dash.min.js",
  hls: "/static/vjs/hls.min.js",
  mpegts: "/static/vjs/mpegts.js",
};
function getStreamingScriptUrl(kind) {
  const basePath = STREAMING_SCRIPT_PATHS[kind];
  if (!basePath) return "";
  return window.helpers.versionedUrl(basePath);
}

function isStreamingLibraryLoaded(kind) {
  if (kind === "dash") return typeof dashjs !== "undefined";
  if (kind === "hls") return typeof Hls !== "undefined";
  if (kind === "mpegts") return typeof mpegts !== "undefined";
  return false;
}

function loadStreamingScript(kind) {
  const url = getStreamingScriptUrl(kind);
  if (!url) {
    return Promise.reject(new Error(`Cannot load streaming library: ${kind}`));
  }
  return window.helpers.loadScript(kind, url, {
    async: true,
    isReady: () => isStreamingLibraryLoaded(kind),
    notReadyMessage: `Streaming library ${kind} loaded without registering global`,
    loadErrorMessage: `Failed to load ${url}`,
  });
}
if (typeof window !== "undefined") {
  window.loadStreamingScript = loadStreamingScript;
}

function playerStorageGet(key) {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function playerStorageSet(key, value) {
  try {
    localStorage.setItem(key, value);
  } catch {
    /* ignore */
  }
}

function playerStorageRemove(key) {
  try {
    localStorage.removeItem(key);
  } catch {
    /* ignore */
  }
}

function getSavedQualityQn() {
  const raw = playerStorageGet(QUALITY_STORAGE_KEY);
  if (raw == null || raw === "") return null;
  const qn = parseInt(raw, 10);
  return Number.isFinite(qn) && qn > 0 ? qn : null;
}

function selectSavedSource(sources, savedQn) {
  if (!Array.isArray(sources) || !sources.length || savedQn == null) return null;
  let best = null;
  for (const src of sources) {
    const qn = parseInt(src?.quality, 10);
    if (!Number.isFinite(qn) || qn > savedQn) continue;
    if (!best || qn > parseInt(best.quality, 10)) {
      best = src;
    }
  }
  return best;
}

function hasMediaSourceSupport() {
  return (
    typeof window !== "undefined" &&
    (typeof window.ManagedMediaSource !== "undefined" ||
      typeof window.WebKitMediaSource !== "undefined" ||
      typeof window.MediaSource !== "undefined")
  );
}

function canPlayFlvProgressive() {
  if (typeof mpegts !== "undefined") {
    return Boolean(typeof mpegts.isSupported === "function" && mpegts.isSupported());
  }
  return hasMediaSourceSupport();
}

function isFlvSource(srcOrUrl) {
  if (!srcOrUrl) return false;
  if (typeof srcOrUrl === "string") return /\.flv(?:[?#]|$)/i.test(srcOrUrl);
  const ext = String(srcOrUrl.ext || "").toLowerCase();
  if (ext === ".flv") return true;
  return typeof srcOrUrl.url === "string" && /\.flv(?:[?#]|$)/i.test(srcOrUrl.url);
}

function buildProgressiveSourceUrl(src) {
  if (!src) return "";
  if (typeof src.url === "string" && src.url) return src.url;
  const qn = src.quality;
  if (qn == null || !window.current_vid || window.idx == null || window.idx === "") return "";
  const ext = src.ext || "";
  return `/proxy/video/${window.current_vid}_${window.idx}_${qn}${ext}`;
}

function selectBestSource(sources) {
  if (!Array.isArray(sources) || !sources.length) return null;
  let best = sources[0];
  let bestQn = parseInt(best?.quality, 10);
  if (!Number.isFinite(bestQn)) bestQn = -1;
  for (let i = 1; i < sources.length; i++) {
    const qn = parseInt(sources[i]?.quality, 10);
    if (Number.isFinite(qn) && qn > bestQn) {
      best = sources[i];
      bestQn = qn;
    }
  }
  return best;
}

function filterPlayableProgressiveSources(sources) {
  if (!Array.isArray(sources) || !sources.length) return [];
  if (canPlayFlvProgressive()) return sources.slice();
  return sources.filter((s) => !isFlvSource(s));
}

function selectProgressiveSource(sources, options = {}) {
  const { preferSaved = true, fallbackUrl = "" } = options;
  const playable = filterPlayableProgressiveSources(sources);
  if (playable.length > 0) {
    if (preferSaved && !window.is_audio) {
      const savedQn = typeof getSavedQualityQn === "function" ? getSavedQualityQn() : null;
      if (savedQn != null) {
        const savedMatch = selectSavedSource(playable, savedQn);
        if (savedMatch) {
          return {
            source: savedMatch,
            url: buildProgressiveSourceUrl(savedMatch),
            isFlv: isFlvSource(savedMatch),
            fromSaved: true,
          };
        }
      }
    }
    const chosen = canPlayFlvProgressive() ? playable[0] : selectBestSource(playable);
    const chosenUrl = buildProgressiveSourceUrl(chosen);
    if (chosenUrl) {
      return {
        source: chosen,
        url: chosenUrl,
        isFlv: isFlvSource(chosen),
        fromSaved: false,
      };
    }
  }
  if (fallbackUrl && (!isFlvSource(fallbackUrl) || canPlayFlvProgressive())) {
    return {
      source: null,
      url: fallbackUrl,
      isFlv: isFlvSource(fallbackUrl),
      fromSaved: false,
    };
  }
  return null;
}

function launchProgressivePlayback(video, selection, options = {}) {
  const {
    sources = window.supported_src || [],
    initGen,
    resumeTime = 0,
    autoplay = true,
    loadMedia = true,
    onBeforeFlvInit,
    onNativeStart,
    onFail,
  } = options;
  if (!video || !selection || !selection.url) {
    if (typeof onFail === "function") onFail();
    return false;
  }

  const startNative = (url) => {
    if (!url || isFlvSource(url)) {
      if (typeof onFail === "function") onFail();
      return false;
    }
    if (!video.src || !video.src.endsWith(url)) {
      video.src = url;
    }
    if (loadMedia && typeof video.load === "function") {
      video.load();
    }
    if (resumeTime > 0 && typeof scheduleInitialSeek === "function") {
      scheduleInitialSeek(video, resumeTime);
    }
    if (typeof onNativeStart === "function") {
      onNativeStart(url);
    } else if (typeof attachNativeErrorRecovery === "function") {
      attachNativeErrorRecovery(video);
    }
    if (autoplay && typeof video.play === "function") {
      video.play().catch((error) => {
        if (error && error.name === "NotAllowedError") {
          showAutoplayOverlay(video);
        }
      });
    }
    return true;
  };

  if (selection.isFlv) {
    const mp4Fallback = selectBestSource(
      Array.isArray(sources) ? sources.filter((s) => !isFlvSource(s)) : []
    );
    const mp4Url = mp4Fallback ? buildProgressiveSourceUrl(mp4Fallback) : "";
    bootstrapVodMpegts(video, selection.url, {
      initGen,
      autoplay,
      onBeforeInit: (mgr) => {
        if (typeof onBeforeFlvInit === "function") onBeforeFlvInit(mgr, selection.url);
      },
      onReady: () => {
        if (resumeTime > 0 && typeof scheduleInitialSeek === "function") {
          scheduleInitialSeek(video, resumeTime);
        }
      },
      onFallback: () => {
        if (mp4Url) {
          startNative(mp4Url);
        } else if (typeof onFail === "function") {
          onFail();
        } else if (typeof attachNativeErrorRecovery === "function") {
          attachNativeErrorRecovery(video);
        }
      },
    });
    return true;
  }

  return startNative(selection.url);
}

function formatDiagnosticsBitrate(bps) {
  const num = Number(bps);
  if (!Number.isFinite(num) || num <= 0) return "";
  if (num >= 1000000) {
    return `${(num / 1000000).toFixed(1)} Mbps`;
  }
  return `${Math.round(num / 1000)} kbps`;
}

function formatDiagnosticsVideoCodec(raw) {
  if (!raw) return "";
  const lower = String(raw).toLowerCase();
  if (lower.includes("av01")) return "AV1";
  if (lower.includes("hev") || lower.includes("hvc")) return "HEVC";
  if (lower.includes("avc") || lower.includes("h264")) return "AVC";
  if (lower.includes("vp09") || lower.includes("vp9")) return "VP9";
  const token = String(raw).split(/[.,\s]/)[0];
  return token ? token.toUpperCase() : "";
}

function formatDiagnosticsAudioCodec(raw) {
  if (!raw) return "";
  const lower = String(raw).toLowerCase();
  if (lower.includes("opus")) return "Opus";
  if (lower.includes("40.5")) return "HE-AAC";
  if (lower.includes("ec-3")) return "Dolby";
  if (lower.includes("flac")) return "FLAC";
  if (lower.includes("mp4a") || lower.includes("aac")) return "AAC";
  const token = String(raw).split(/[.,\s]/)[0];
  return token ? token.toUpperCase() : "";
}

function formatDiagnosticsCodecWithBitrate(codec, bps) {
  if (!codec) return "";
  const br = formatDiagnosticsBitrate(bps);
  return br ? `${codec} (${br})` : codec;
}

function collectHlsDiagnostics(hls) {
  const levelIndex = hls.currentLevel >= 0 ? hls.currentLevel : hls.loadLevel;
  const level = Array.isArray(hls.levels) && levelIndex >= 0 ? hls.levels[levelIndex] : null;
  const videoCodecRaw = level?.videoCodec || (level?.codecSet ? level.codecSet.split(",")[0] : "");
  const audioCodecRaw = level?.audioCodec || (level?.codecSet ? level.codecSet.split(",")[1] : "");
  return {
    engine: "HLS",
    videoCodec: formatDiagnosticsCodecWithBitrate(
      formatDiagnosticsVideoCodec(videoCodecRaw),
      level?.bitrate
    ),
    audioCodec: formatDiagnosticsAudioCodec(audioCodecRaw),
    width: Number(level?.width || 0) || null,
    height: Number(level?.height || 0) || null,
    fps: Number(level?.frameRate || 0) || null,
    reconnects: Number(hls._mikuReconnectCount || 0),
  };
}

function collectPlayerDiagnostics(video) {
  if (window.dashManager && typeof window.dashManager.getDiagnostics === "function") {
    return window.dashManager.getDiagnostics();
  }
  if (window.hls) {
    return collectHlsDiagnostics(window.hls);
  }
  if (window.liveManager && typeof window.liveManager.getDiagnostics === "function") {
    return window.liveManager.getDiagnostics();
  }
  if (window.vodManager && typeof window.vodManager.getDiagnostics === "function") {
    return window.vodManager.getDiagnostics();
  }
  const src = String(video?.currentSrc || video?.src || "");
  const isNativeHls =
    window.is_live && (window.live_format === "hls" || src.includes("format=hls"));
  return {
    engine: isNativeHls ? "Native HLS" : "Native MP4",
    videoCodec: "",
    audioCodec: "",
    width: Number(video?.videoWidth || 0) || null,
    height: Number(video?.videoHeight || 0) || null,
    fps: null,
    reconnects: Number(window._mikuNativeReconnectCount || 0),
  };
}

function _dataAttrToDatasetKey(attr) {
  return attr.replace(/^data-/, "").replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
}

function mountRetryOverlay({
  container,
  overlayAttr,
  zIndexClass = "z-40",
  bgClass = "bg-black/80",
  message,
  onRetry,
  fallbackUrl = null,
  replaceExisting = false,
}) {
  if (
    !container ||
    typeof document === "undefined" ||
    typeof document.createElement !== "function"
  ) {
    return null;
  }

  const existing =
    typeof container.querySelector === "function"
      ? container.querySelector(`[${overlayAttr}]`)
      : null;
  if (existing) {
    if (!replaceExisting) {
      return null;
    }
    existing.remove();
  }

  const overlay = document.createElement("div");
  overlay.setAttribute(overlayAttr, "1");
  if (overlay.dataset) {
    overlay.dataset[_dataAttrToDatasetKey(overlayAttr)] = "1";
  }
  overlay.setAttribute("role", "alert");
  overlay.setAttribute("aria-live", "off");
  overlay.className = `absolute inset-0 ${zIndexClass} flex flex-col items-center justify-center gap-3 ${bgClass} px-6 text-center`;

  const stopProp = (e) => {
    if (e && typeof e.stopPropagation === "function") {
      e.stopPropagation();
    }
  };
  overlay.addEventListener("click", stopProp);
  overlay.addEventListener("pointerdown", stopProp);

  const iconWrap = document.createElement("div");
  iconWrap.className =
    "w-12 h-12 rounded-full bg-red-900/30 text-red-400 flex items-center justify-center";
  const warnIcon = document.createElement("i");
  warnIcon.className = "icon ion-ios-warning text-2xl";
  warnIcon.setAttribute("aria-hidden", "true");
  iconWrap.append(warnIcon);

  const msg = document.createElement("p");
  msg.className = "text-sm font-medium text-white/90 max-w-sm";
  msg.textContent = message;

  const actions = document.createElement("div");
  actions.className = "flex flex-wrap items-center justify-center gap-3";

  const retryBtn = document.createElement("button");
  retryBtn.type = "button";
  retryBtn.setAttribute("data-recovery-retry", "1");
  if (retryBtn.dataset) {
    retryBtn.dataset.recoveryRetry = "1";
  }
  retryBtn.className = "md3-button md3-button-filled";
  const retryIcon = document.createElement("i");
  retryIcon.className = "icon ion-md-refresh";
  retryIcon.setAttribute("aria-hidden", "true");
  const retryLabel = document.createElement("span");
  retryLabel.textContent = typeof I18n !== "undefined" ? I18n.t("Retry") : "Retry";
  retryBtn.append(retryIcon, retryLabel);
  retryBtn.addEventListener("click", (e) => {
    stopProp(e);
    if (typeof onRetry === "function") {
      onRetry(overlay);
    }
  });
  actions.append(retryBtn);

  if (fallbackUrl) {
    const originLink = document.createElement("a");
    originLink.setAttribute("data-recovery-bilibili-link", "1");
    if (originLink.dataset) {
      originLink.dataset.recoveryBilibiliLink = "1";
    }
    originLink.href = fallbackUrl;
    originLink.target = "_blank";
    originLink.rel = "noopener noreferrer";
    originLink.className = "md3-button md3-button-tonal";
    const originIcon = document.createElement("i");
    originIcon.className = "icon ion-md-open";
    originIcon.setAttribute("aria-hidden", "true");
    const originLabel = document.createElement("span");
    originLabel.textContent =
      typeof I18n !== "undefined" ? I18n.t("Watch on Bilibili") : "Watch on Bilibili";
    originLink.append(originIcon, originLabel);
    actions.append(originLink);
  }

  overlay.append(iconWrap, msg, actions);
  container.appendChild(overlay);

  if (typeof window !== "undefined") {
    window.helpers?.announce?.(message, "assertive");
  }

  return overlay;
}

function getBilibiliFallbackUrl() {
  if (typeof window === "undefined" || window.is_live) return null;
  const epId = window.ep_id != null ? String(window.ep_id).trim() : "";
  if (epId) {
    return `https://www.bilibili.com/bangumi/play/ep${encodeURIComponent(epId)}`;
  }
  if (window.current_vid) {
    const originPath = window.is_progressive_audio ? "audio" : "video";
    return `https://www.bilibili.com/${originPath}/${encodeURIComponent(window.current_vid)}`;
  }
  return null;
}

class StreamRecoveryController {
  constructor(options = {}) {
    this.video = options.video || null;
    this.isLive = Boolean(options.isLive);
    this.maxAttempts = Number(options.maxAttempts) > 0 ? Number(options.maxAttempts) : 5;
    this.baseDelayMs = Number(options.baseDelayMs) > 0 ? Number(options.baseDelayMs) : 1500;
    this.maxDelayMs = Number(options.maxDelayMs) > 0 ? Number(options.maxDelayMs) : 10000;
    this.jitterMs = Number(options.jitterMs) >= 0 ? Number(options.jitterMs) : 300;
    this.overlayAttr =
      typeof options.overlayAttr === "string" && options.overlayAttr
        ? options.overlayAttr
        : "data-stream-recovery-overlay";
    this.getFallbackUrl =
      typeof options.getFallbackUrl === "function" ? options.getFallbackUrl : null;
    this.onBeforeWait = typeof options.onBeforeWait === "function" ? options.onBeforeWait : null;
    this.onRetry = typeof options.onRetry === "function" ? options.onRetry : null;
    this.onManualRetry = typeof options.onManualRetry === "function" ? options.onManualRetry : null;
    this.onExhausted = typeof options.onExhausted === "function" ? options.onExhausted : null;
    this.onRecovered = typeof options.onRecovered === "function" ? options.onRecovered : null;
    this.shouldRetry = typeof options.shouldRetry === "function" ? options.shouldRetry : null;
    this.getMinResumeTime =
      typeof options.getMinResumeTime === "function" ? options.getMinResumeTime : null;

    this.attempts = 0;
    this.isWaiting = false;
    this.timer = null;
    this.destroyed = false;
    this._pillEl = null;
    this._overlayEl = null;
    this._onPlaying = null;
    this._onTimeUpdate = null;
    this._hasPlayed = false;
    this._playStartTime = null;
  }

  getBackoffDelay(attempt = this.attempts) {
    const n = Math.max(1, Number(attempt) || 1);
    const expDelay = Math.min(this.baseDelayMs * Math.pow(2, n - 1), this.maxDelayMs);
    const jitter = this.jitterMs > 0 ? Math.floor(Math.random() * this.jitterMs) : 0;
    return expDelay + jitter;
  }

  _getContainer() {
    if (!this.video) return null;
    if (typeof this.video.closest === "function") {
      const mikuPlayer = this.video.closest("#miku-player");
      if (mikuPlayer) return mikuPlayer;
    }
    return this.video.parentElement || null;
  }

  _clearPlaybackListeners() {
    if (this.video && typeof this.video.removeEventListener === "function") {
      if (this._onPlaying) {
        this.video.removeEventListener("playing", this._onPlaying);
      }
      if (this._onTimeUpdate) {
        this.video.removeEventListener("timeupdate", this._onTimeUpdate);
      }
    }
    this._onPlaying = null;
    this._onTimeUpdate = null;
    this._hasPlayed = false;
    this._playStartTime = null;
  }

  _attachPlaybackListeners() {
    this._clearPlaybackListeners();
    if (!this.video || typeof this.video.addEventListener !== "function") return;

    const checkRecovered = () => {
      if (this.destroyed || !this.video) return;
      if (!this._hasPlayed || this.video.paused || this.video.seeking) return;
      if (typeof this.video.readyState === "number" && this.video.readyState < 3) return;
      const nowTime = Number(this.video.currentTime);
      if (!Number.isFinite(nowTime)) return;
      const minResume = this.getMinResumeTime ? Number(this.getMinResumeTime()) || 0 : 0;
      if (minResume > 0 && nowTime < Math.max(0, minResume - 1)) return;
      if (this._playStartTime === null) {
        this._playStartTime = nowTime;
        return;
      }
      if (nowTime - this._playStartTime >= 0.5) {
        this.attempts = 0;
        this._hidePill();
        this._hideOverlay();
        this._clearPlaybackListeners();
        if (this.onRecovered) this.onRecovered();
      }
    };

    this._onPlaying = () => {
      this._hasPlayed = true;
      const t = Number(this.video?.currentTime);
      if (Number.isFinite(t) && this._playStartTime === null) {
        this._playStartTime = t;
      }
      checkRecovered();
    };

    this._onTimeUpdate = () => {
      checkRecovered();
    };

    this.video.addEventListener("playing", this._onPlaying);
    this.video.addEventListener("timeupdate", this._onTimeUpdate);
  }

  _hidePill() {
    if (this._pillEl) {
      this._pillEl.remove();
      this._pillEl = null;
    }
  }

  _hideOverlay() {
    if (this._overlayEl) {
      this._overlayEl.remove();
      this._overlayEl = null;
      return;
    }
    const container = this._getContainer();
    const existing =
      container && typeof container.querySelector === "function"
        ? container.querySelector(`[${this.overlayAttr}]`)
        : null;
    if (existing) existing.remove();
  }

  _showPill(attempt) {
    const statusText =
      typeof I18n !== "undefined"
        ? I18n.t("Reconnecting (%(attempt)s/%(max)s)...", {
            attempt,
            max: this.maxAttempts,
          })
        : "Reconnecting (" + attempt + "/" + this.maxAttempts + ")...";

    this._hideOverlay();

    const container = this._getContainer();
    if (
      container &&
      typeof document !== "undefined" &&
      typeof document.createElement === "function"
    ) {
      if (!this._pillEl) {
        const existing =
          typeof container.querySelector === "function"
            ? container.querySelector("[data-stream-recovery-pill]")
            : null;
        if (existing) existing.remove();

        const pill = document.createElement("div");
        pill.dataset.streamRecoveryPill = "1";
        pill.setAttribute("role", "status");
        pill.setAttribute("aria-live", "off");
        pill.className =
          "absolute top-4 left-1/2 -translate-x-1/2 z-30 flex items-center gap-2 max-w-[calc(100%-2rem)] rounded-full bg-black/75 px-4 py-2 text-white shadow-lg";

        const stopProp = (e) => {
          e.stopPropagation();
        };
        pill.addEventListener("click", stopProp);
        pill.addEventListener("pointerdown", stopProp);

        const spinner = document.createElement("span");
        spinner.setAttribute("aria-hidden", "true");
        spinner.className =
          "size-4 shrink-0 rounded-full border-2 border-sakura border-t-transparent animate-spin motion-reduce:animate-none";

        const label = document.createElement("span");
        label.dataset.recoveryStatus = "1";
        label.className = "text-xs font-semibold text-white whitespace-nowrap tabular-nums";
        label.textContent = statusText;

        const retryBtn = document.createElement("button");
        retryBtn.type = "button";
        retryBtn.dataset.recoveryRetryNow = "1";
        retryBtn.disabled = !this.isWaiting;
        retryBtn.className =
          "ml-1 rounded-full px-1.5 py-0.5 text-xs font-semibold text-sakura-light hover:text-white active:scale-95 transition-colors whitespace-nowrap focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white";
        retryBtn.textContent = typeof I18n !== "undefined" ? I18n.t("Retry now") : "Retry now";
        retryBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          this.retryNow();
        });

        pill.append(spinner, label, retryBtn);
        container.appendChild(pill);
        this._pillEl = pill;
      } else {
        const label =
          typeof this._pillEl.querySelector === "function"
            ? this._pillEl.querySelector("[data-recovery-status]")
            : null;
        if (label) label.textContent = statusText;
        this._setRetryNowDisabled(!this.isWaiting);
      }
    }

    if (typeof window !== "undefined") {
      window.helpers?.announce?.(statusText, "polite");
    }
  }

  _setRetryNowDisabled(disabled) {
    if (!this._pillEl || typeof this._pillEl.querySelector !== "function") return;
    const retryBtn = this._pillEl.querySelector("[data-recovery-retry-now]");
    if (retryBtn) {
      retryBtn.disabled = Boolean(disabled);
    }
  }

  _hideAutoplayOverlay() {
    if (typeof document === "undefined" || typeof document.getElementById !== "function") return;
    const autoplayOverlay = document.getElementById("autoplay-overlay");
    if (!autoplayOverlay) return;
    autoplayOverlay.inert = true;
    autoplayOverlay.classList.add("hidden", "opacity-0", "pointer-events-none");
    autoplayOverlay.classList.remove(
      "flex",
      "backdrop-blur-xs",
      "opacity-100",
      "pointer-events-auto"
    );
  }

  _showTerminalOverlay() {
    const failMessage =
      typeof I18n !== "undefined"
        ? I18n.t("Playback failed. Please try again.")
        : "Playback failed. Please try again.";

    this._hidePill();
    this._hideAutoplayOverlay();

    let fallbackUrl = null;
    if (this.getFallbackUrl) {
      fallbackUrl = this.getFallbackUrl();
    } else if (this.isLive && typeof window !== "undefined" && window.current_vid) {
      fallbackUrl = `https://live.bilibili.com/${encodeURIComponent(window.current_vid)}`;
    }

    if (!this._overlayEl) {
      this._overlayEl = mountRetryOverlay({
        container: this._getContainer(),
        overlayAttr: this.overlayAttr,
        zIndexClass: "z-40",
        bgClass: "bg-black/80",
        message: failMessage,
        onRetry: () => {
          this.manualRetry();
        },
        fallbackUrl,
        replaceExisting: true,
      });
    }

    if (!this._overlayEl && typeof window !== "undefined") {
      window.helpers?.announce?.(failMessage, "assertive");
    }
  }

  _executeAttempt() {
    if (this.destroyed) return;
    if (this.shouldRetry && !this.shouldRetry()) {
      this.clear();
      return;
    }
    this._setRetryNowDisabled(true);
    this._attachPlaybackListeners();
    if (this.onRetry) {
      this.onRetry(this.attempts);
    }
  }

  scheduleRetry() {
    if (this.destroyed || this.isWaiting) return false;
    if (this.shouldRetry && !this.shouldRetry()) {
      this.clear();
      return false;
    }

    this._clearPlaybackListeners();
    if (this.onBeforeWait) {
      this.onBeforeWait();
    }

    this.attempts += 1;
    if (this.attempts > this.maxAttempts) {
      if (this.onExhausted) {
        this.onExhausted();
      }
      this._showTerminalOverlay();
      return false;
    }

    this.isWaiting = true;
    const delayMs = this.getBackoffDelay(this.attempts);
    this._showPill(this.attempts);

    if (this.timer) clearTimeout(this.timer);
    this.timer = setTimeout(() => {
      this.timer = null;
      this.isWaiting = false;
      this._executeAttempt();
    }, delayMs);

    return true;
  }

  retryNow() {
    if (this.destroyed || !this.isWaiting) return;
    if (this.timer) {
      clearTimeout(this.timer);
      this.timer = null;
    }
    this.isWaiting = false;
    this._executeAttempt();
  }

  manualRetry() {
    if (this.destroyed) return;
    if (this.timer) {
      clearTimeout(this.timer);
      this.timer = null;
    }
    this.isWaiting = false;
    this.attempts = 0;
    this._hideOverlay();
    this._hidePill();
    if (this.onManualRetry) {
      this.onManualRetry();
      return;
    }
    this._executeAttempt();
  }

  failImmediately() {
    if (this.destroyed) return;
    if (this.timer) {
      clearTimeout(this.timer);
      this.timer = null;
    }
    this.isWaiting = false;
    this._clearPlaybackListeners();
    this._showTerminalOverlay();
  }

  clear() {
    if (this.timer) {
      clearTimeout(this.timer);
      this.timer = null;
    }
    this.isWaiting = false;
    this.attempts = 0;
    this._clearPlaybackListeners();
    this._hidePill();
    this._hideOverlay();
  }

  destroy() {
    this.destroyed = true;
    this.clear();
  }
}

if (typeof window !== "undefined") {
  window.StreamRecoveryController = StreamRecoveryController;
}

class LiveStreamManager {
  constructor(videoElement, streamUrl) {
    this.video = videoElement;
    this.url = streamUrl;
    this.player = null;
    this.isReconnecting = false;
    this.monitorInterval = null;
    this.speedZeroCount = 0;
    this.pauseTime = null;
    this.RECONNECT_THRESHOLD = 5; // Seconds
    this.destroyed = false;
    this.streamEnded = false;
    this.reconnectCount = 0;
    this.mediaInfo = null;

    // CONFIGURATION CONSTANTS
    this.MAX_LATENCY_THRESHOLD = 8.0;

    // UNIQUE CLIENT ID FOR DISCONNECT PINGS (128-bit, URL-safe hex)
    const _randBytes = new Uint8Array(16);
    crypto.getRandomValues(_randBytes);
    this.clientId = Array.from(_randBytes, (b) => b.toString(16).padStart(2, "0")).join("");
    if (this.url.includes("?")) {
      this.url += "&cid=" + this.clientId;
    } else {
      this.url += "?cid=" + this.clientId;
    }

    // Ensure absolute URL for Worker context
    this.url = new URL(this.url, window.location.href).href;

    // DISCONNECT PING ON UNLOAD
    this._pingHandler = () => {
      if (this.destroyed) return;
      // Extract room_id and vqn from URL: /proxy/live/ROOMID_VQN?cid=...
      const match = this.url.match(/\/proxy\/live\/([^_?]+)_?([^?]*)/);
      if (match) {
        const roomId = match[1];
        const vqn = match[2] || "default";
        const pingParams = new URLSearchParams({ room_id: roomId, vqn: vqn, cid: this.clientId });
        const pingUrl = `/proxy/live/disconnect?${pingParams.toString()}`;
        navigator.sendBeacon(pingUrl);
      }
    };
    window.addEventListener("pagehide", this._pingHandler);

    this.recovery = new StreamRecoveryController({
      video: this.video,
      isLive: true,
      maxAttempts: 5,
      shouldRetry: () => !this.streamEnded && !this.destroyed,
      onBeforeWait: () => {
        this.destroy(false);
      },
      onRetry: () => {
        this.isReconnecting = true;
        this.reconnectCount += 1;
        this.destroyed = false;
        this.init();
        this.isReconnecting = false;
      },
      onExhausted: () => {
        this.isReconnecting = false;
      },
    });
  }

  init() {
    if (typeof mpegts === "undefined" || !mpegts.isSupported() || this.destroyed) return;
    if (this.player || this._timeUpdateHandler || this.monitorInterval) {
      this.destroy(false);
    }

    console.log("[LiveManager] Initializing stream:", this.url);
    this.streamEnded = false;
    this.initTime = Date.now();
    this.player = mpegts.createPlayer(
      {
        type: "flv",
        url: this.url,
        isLive: true,
      },
      {
        enableWorker: true,
        enableStashBuffer: false,
        fixAudioTimestampGap: false,
        autoCleanupSourceBuffer: true,
        autoCleanupMaxBackwardDuration: 60,
        autoCleanupMinBackwardDuration: 30,
        isLive: true,
        liveSync: true,
        liveSyncMaxLatency: 5.0,
        liveSyncTargetLatency: 3.0,
        liveSyncPlaybackRate: 1.05,
        liveBufferLatencyChasing: false,
      }
    );

    mountMpegtsPlayer(this.player, this.video, "[LiveManager]");

    this.startMonitoring();
    this.handleEvents();

    // Resume/Pause logic
    this.video.onpause = () => {
      this.pauseTime = Date.now();
    };
    this.video.onplay = () => {
      this.handleResume();
    };
  }

  handleResume() {
    if (!this.pauseTime) return;
    const duration = (Date.now() - this.pauseTime) / 1000;
    this.pauseTime = null;

    if (duration > this.RECONNECT_THRESHOLD) {
      console.log("[LiveManager] Long pause (" + duration.toFixed(2) + "s), reconnecting...");
      this.reconnect();
    } else {
      this.jumpToLiveEdge();
    }
  }

  jumpToLiveEdge() {
    if (this.video.buffered.length > 0) {
      const latest = this.video.buffered.end(this.video.buffered.length - 1);
      // Jump to 2 seconds before the edge to ensure smooth playback
      // but don't jump backwards if we are already ahead of that point
      const target = Math.max(this.video.currentTime, latest - 2.0);
      console.log(
        "[LiveManager] Short pause, jumping to target:",
        target.toFixed(2),
        "(buffer edge:",
        latest.toFixed(2),
        ")"
      );
      this.video.currentTime = target;
    }
  }

  startMonitoring() {
    if (this.monitorInterval) clearInterval(this.monitorInterval);
    this.monitorInterval = setInterval(() => {
      if (!this.player || !this.video.buffered.length) return;

      const bufferedEnd = this.video.buffered.end(this.video.buffered.length - 1);
      const currentTime = this.video.currentTime;
      const latency = bufferedEnd - currentTime;

      // Only log major latency for debugging, mpegts.js handles the jump now
      if (latency > this.MAX_LATENCY_THRESHOLD + 2) {
        console.warn("[LiveManager] High latency detected:", latency.toFixed(2));
      }
    }, 5000);
  }

  handleEvents() {
    this.player.on(mpegts.Events.ERROR, (errorType, errorDetail) => {
      console.error("[LiveManager] Stream Error:", errorType, errorDetail);
      if (this.streamEnded) {
        console.log("[LiveManager] Stream has ended, not reconnecting");
        this.recovery.clear();
        this._showOverlayWhenBufferDrained();
        return;
      }
      this.reconnect();
    });

    this.player.on(mpegts.Events.MEDIA_INFO, (info) => {
      this.mediaInfo = info || null;
    });

    // Detect stream ended signal from backend
    this.player.on(mpegts.Events.METADATA_RECEIVED, (metadata) => {
      if (metadata && metadata.__stream_ended__) {
        console.log("[LiveManager] Stream ended signal received");
        this.streamEnded = true;
        this.recovery.clear();
        this._showOverlayWhenBufferDrained();
      }
    });

    // STRATEGY 4: Buffer Stalled Detection
    this.player.on(mpegts.Events.STATISTICS_INFO, (info) => {
      // Give the stream at least 10 seconds to stabilize before checking for stalls
      if (Date.now() - this.initTime < 10000) return;

      if (this.streamEnded) return;

      if (info.speed === 0) {
        this.speedZeroCount++;
        if (this.speedZeroCount > 15) {
          // ~10-15s of 0 speed depending on report interval
          console.warn("[LiveManager] Stream stalled, reconnecting...");
          this.speedZeroCount = 0;
          this.reconnect();
        }
      } else {
        this.speedZeroCount = 0;
      }
    });
  }

  reconnect() {
    if (this.streamEnded || this.destroyed) return;
    this.recovery.scheduleRetry();
  }

  _showOverlayWhenBufferDrained() {
    if (this._timeUpdateHandler) {
      this.video.removeEventListener("timeupdate", this._timeUpdateHandler);
    }

    const buffered = this.video.buffered;
    if (buffered && buffered.length > 0) {
      const remaining = buffered.end(buffered.length - 1) - this.video.currentTime;
      if (remaining <= 0.5) {
        this.showStreamEndedMessage();
        return;
      }
    } else {
      this.showStreamEndedMessage();
      return;
    }

    this._timeUpdateHandler = () => {
      if (this.destroyed) {
        this.video.removeEventListener("timeupdate", this._timeUpdateHandler);
        this._timeUpdateHandler = null;
        return;
      }
      const buf = this.video.buffered;
      if (buf && buf.length > 0) {
        const rem = buf.end(buf.length - 1) - this.video.currentTime;
        if (rem <= 0.5) {
          this.video.removeEventListener("timeupdate", this._timeUpdateHandler);
          this._timeUpdateHandler = null;
          this.showStreamEndedMessage();
        }
      } else {
        this.video.removeEventListener("timeupdate", this._timeUpdateHandler);
        this._timeUpdateHandler = null;
        this.showStreamEndedMessage();
      }
    };

    this.video.addEventListener("timeupdate", this._timeUpdateHandler);
  }

  showStreamEndedMessage() {
    let overlay = document.getElementById("stream-ended-overlay");
    if (!overlay) {
      overlay = document.createElement("div");
      overlay.id = "stream-ended-overlay";
      overlay.setAttribute("role", "status");
      overlay.setAttribute("aria-live", "off");
      overlay.className = "absolute inset-0 flex items-center justify-center bg-black/80 z-10";
      // Texts assigned via textContent below through I18n.t() so translated
      // strings with quotes cannot break this markup.
      overlay.innerHTML = `
        <div class="text-center text-white">
          <div class="text-xl font-semibold mb-2"></div>
          <div class="text-sm text-white/70"></div>
        </div>
      `;
      overlay.querySelector(".text-xl").textContent = I18n.t("Stream ended");
      overlay.querySelector(".text-sm").textContent = I18n.t("Live stream has ended");
      const container = this.video.parentElement;
      if (container) {
        if (window.getComputedStyle(container).position === "static") {
          container.style.position = "relative";
        }
        container.appendChild(overlay);
      }
    }
    overlay.style.display = "flex";
    window.helpers?.announce?.(I18n.t("Live stream has ended"), "polite");
  }

  destroy(isFinal = true) {
    if (isFinal) {
      this.destroyed = true;
      if (this._pingHandler) {
        window.removeEventListener("pagehide", this._pingHandler);
      }
      if (this.recovery) {
        this.recovery.destroy();
      }
    }
    if (this.monitorInterval) {
      clearInterval(this.monitorInterval);
      this.monitorInterval = null;
    }

    // Remove stream ended overlay and timeupdate listener if present
    if (this._timeUpdateHandler) {
      this.video.removeEventListener("timeupdate", this._timeUpdateHandler);
      this._timeUpdateHandler = null;
    }
    if (isFinal) {
      const overlay = document.getElementById("stream-ended-overlay");
      if (overlay) {
        overlay.remove();
      }
    }

    this.video.onpause = null;
    this.video.onplay = null;
    this.player = destroyMpegtsPlayer(this.player, "[LiveManager]");
  }

  getDiagnostics() {
    return buildMpegtsDiagnostics(this.mediaInfo, this.reconnectCount);
  }
}

class VodStreamManager {
  constructor(videoElement, streamUrl) {
    this.video = videoElement;
    this.url = streamUrl;
    this.player = null;
    this.isReconnecting = false;
    this.destroyed = false;
    this.reconnectCount = 0;
    this.mediaInfo = null;
    this._resumeTargetTime = 0;
    this._onLoadedMetadata = null;

    this.recovery = new StreamRecoveryController({
      video: this.video,
      isLive: false,
      maxAttempts: 5,
      shouldRetry: () => !this.destroyed,
      getMinResumeTime: () => this._resumeTargetTime,
      onBeforeWait: () => {
        this.destroy(false);
      },
      onRetry: () => {
        this.isReconnecting = true;
        this.reconnectCount += 1;
        this.destroyed = false;
        this.init();

        const targetTime = this._resumeTargetTime;
        this._clearLoadedListener();
        if (targetTime > 0 && this.video && typeof this.video.addEventListener === "function") {
          this._onLoadedMetadata = () => {
            this.video.currentTime = targetTime;
            this.video.play().catch(() => {});
            this._clearLoadedListener();
          };
          this.video.addEventListener("loadedmetadata", this._onLoadedMetadata);
        }
        this.isReconnecting = false;
      },
      onRecovered: () => {
        this._resumeTargetTime = 0;
      },
      onExhausted: () => {
        this.isReconnecting = false;
      },
    });
  }

  _clearLoadedListener() {
    if (
      this._onLoadedMetadata &&
      this.video &&
      typeof this.video.removeEventListener === "function"
    ) {
      this.video.removeEventListener("loadedmetadata", this._onLoadedMetadata);
    }
    this._onLoadedMetadata = null;
  }

  init({ autoplay = true } = {}) {
    if (typeof mpegts === "undefined" || !mpegts.isSupported() || this.destroyed) return;
    if (this.player || this._onLoadedMetadata) {
      this.destroy(false);
    }

    console.log("[VodManager] Initializing VOD:", this.url);
    const absoluteUrl = new URL(this.url, window.location.href).href;
    this.player = mpegts.createPlayer(
      {
        type: "flv",
        url: absoluteUrl,
      },
      {
        enableWorker: true,
        enableStashBuffer: true,
        stashInitialSize: 1024 * 1024, // 1MB for stable buffer
        autoCleanupSourceBuffer: true,
      }
    );

    mountMpegtsPlayer(this.player, this.video, "[VodManager]", { autoplay });

    this.handleEvents();
  }

  handleEvents() {
    if (!this.player) return;

    this.player.on(mpegts.Events.MEDIA_INFO, (info) => {
      this.mediaInfo = info || null;
    });

    this.player.on(mpegts.Events.ERROR, (errorType, errorDetail) => {
      console.error("[VodManager] Stream Error:", errorType, errorDetail);
      // Attempt to recover by reloading at current time
      this.reconnect();
    });
  }

  reconnect() {
    if (this.destroyed) return;
    const nowPos = this.video ? Number(this.video.currentTime) : 0;
    if (Number.isFinite(nowPos) && nowPos > 0) {
      this._resumeTargetTime = nowPos;
    }
    this.recovery.scheduleRetry();
  }

  destroy(isFinal = true) {
    if (isFinal) {
      this.destroyed = true;
      if (this.recovery) {
        this.recovery.destroy();
      }
    }
    this._clearLoadedListener();
    this.player = destroyMpegtsPlayer(this.player, "[VodManager]");
  }

  getDiagnostics() {
    return buildMpegtsDiagnostics(this.mediaInfo, this.reconnectCount);
  }
}

function mountMpegtsPlayer(player, video, logPrefix, { autoplay = true } = {}) {
  player.attachMediaElement(video);
  player.load();

  if (!autoplay) return;
  const playPromise = player.play();
  if (playPromise !== undefined) {
    playPromise.catch((error) => {
      if (error.name === "AbortError") return;
      console.error(`${logPrefix} Play failed:`, error);
      showAutoplayOverlay(video);
    });
  }
}

function destroyMpegtsPlayer(player, logPrefix) {
  if (!player) return null;
  try {
    player.pause();
    player.unload();
    player.detachMediaElement();
    player.destroy();
  } catch (e) {
    console.error(`${logPrefix} Error during destroy:`, e);
  }
  return null;
}

function buildMpegtsDiagnostics(mediaInfo, reconnectCount) {
  const info = mediaInfo || {};
  const videoBps = Number(info.videoDataRate || 0) * 1000;
  const audioBps = Number(info.audioDataRate || 0) * 1000;
  return {
    engine: "FLV",
    videoCodec: formatDiagnosticsCodecWithBitrate(
      formatDiagnosticsVideoCodec(info.videoCodec),
      videoBps
    ),
    audioCodec: formatDiagnosticsCodecWithBitrate(
      formatDiagnosticsAudioCodec(info.audioCodec),
      audioBps
    ),
    width: Number(info.width || 0) || null,
    height: Number(info.height || 0) || null,
    fps: Number(info.fps || 0) || null,
    reconnects: reconnectCount,
  };
}

class DashPlayerManager {
  constructor(videoElement, mpdUrl, initialStartTime = null) {
    this.video = videoElement;
    this.mpdUrl = mpdUrl;
    this._initialStartTime =
      Number.isFinite(initialStartTime) && initialStartTime > 0 ? initialStartTime : null;
    this._initialSeekApplied = false;
    this.player = null;
    this.isReconnecting = false;
    this.destroyed = false;
    this.reconnectCount = 0;
    this._errorHandler = null;
    this._userAudioChoice = false;
    // Expired-signature recovery (mirrors the official player's
    // expiry-stamped segment errors + prefetchPlayUrl): consecutive segment
    // failures while playback position is frozen mean no rendition can serve
    // (all share one URL expiry window), so re-init from a freshly-fetched
    // manifest instead of leaving it to ABR.
    this._segErrStreak = 0;
    this._lastSegErrPos = 0;
    this._lastFreshMpdAt = 0;
    this._lastResignAt = 0;
    this._decodeErrorCount = 0;
    this._maxDecodeRecoveries = 1;
    this._failedVideoCodecs = new Set();
    this._activeVideoCodec = "";
    this._availableVideoCodecs = [];
    this._nativeFallbackAttempted = false;
    this._fallbackAbortController = null;
    this._resignAbortController = null;
    this._streamInitHandler = null;
    this._seekPlaybackStarted = false;
    this._pendingSeekTime = null;
    this._manualVideoLock = false;
    this._onVideoPlaying = null;
    this._onVideoSeeking = null;
    this._onVideoTimeUpdate = null;
    this._onVideoEnded = null;
    this._resumeTargetTime = 0;
    this._onLoadedMetadata = null;

    this.recovery = new StreamRecoveryController({
      video: this.video,
      isLive: false,
      maxAttempts: 5,
      maxDelayMs: 5000,
      overlayAttr: "data-dash-retry-overlay",
      shouldRetry: () => !this.destroyed,
      getMinResumeTime: () => this._resumeTargetTime,
      getFallbackUrl: () => getBilibiliFallbackUrl(),
      onBeforeWait: () => {
        this.destroy(false);
      },
      onRetry: (attempt) => {
        this.isReconnecting = true;
        this.reconnectCount += 1;
        this.destroyed = false;
        const resumeTime = this._resumeTargetTime || 0;
        console.log(
          "[DashManager] Connection lost, recovering at:",
          resumeTime.toFixed(2),
          `(attempt ${attempt}/${this.recovery.maxAttempts})`
        );
        this.init();
        this._clearLoadedListener();
        if (this.video && typeof this.video.addEventListener === "function") {
          this._onLoadedMetadata = () => {
            if (resumeTime > 0) {
              this.video.currentTime = resumeTime;
            }
            this.video.play().catch(() => {});
            this._clearLoadedListener();
          };
          this.video.addEventListener("loadedmetadata", this._onLoadedMetadata);
        }
        this.isReconnecting = false;
      },
      onManualRetry: () => {
        this._decodeErrorCount = 0;
        this._segErrStreak = 0;
        this._lastFreshMpdAt = 0;
        this._nativeFallbackAttempted = false;
        this._failedVideoCodecs.clear();
        this.isReconnecting = false;
        if (!this._hasMediaSourceSupport()) {
          this.fallbackToNative();
          return;
        }
        if (typeof dashjs === "undefined") {
          if (typeof loadStreamingScript === "function") {
            loadStreamingScript("dash")
              .then(() => {
                if (this.destroyed) return;
                this.init();
              })
              .catch((err) => {
                console.error("[DashManager] Failed to reload dash.js on retry:", err);
                this.fallbackToNative();
              });
          } else {
            this.fallbackToNative();
          }
          return;
        }
        this.reconnect();
      },
      onRecovered: () => {
        this._decodeErrorCount = 0;
        this._resumeTargetTime = 0;
      },
      onExhausted: () => {
        console.warn("[DashManager] Max reconnect attempts reached");
        this.isReconnecting = false;
      },
    });
  }

  _hasMediaSourceSupport() {
    return (
      typeof window !== "undefined" &&
      (typeof window.ManagedMediaSource !== "undefined" ||
        typeof window.WebKitMediaSource !== "undefined" ||
        typeof window.MediaSource !== "undefined")
    );
  }

  init() {
    if (this.destroyed) {
      return;
    }
    if (!this._hasMediaSourceSupport()) {
      console.warn("[DashManager] MediaSource API unsupported in this browser");
      this.fallbackToNative();
      return;
    }
    if (typeof dashjs === "undefined") {
      console.error("[DashManager] dash.js not loaded");
      this.fallbackToNative();
      return;
    }
    if (
      this.player ||
      this._onVideoPlaying ||
      this._onVideoSeeking ||
      this._onVideoTimeUpdate ||
      this._onVideoEnded ||
      this._onLoadedMetadata
    ) {
      this.destroy(false);
    }
    this._userAudioChoice = false;
    this._segErrStreak = 0;
    this._seekPlaybackStarted = false;
    this._pendingSeekTime = null;

    console.log("[DashManager] Initializing DASH:", this.mpdUrl);
    const absoluteUrl = new URL(this.mpdUrl, window.location.href).href;
    this.player = dashjs.MediaPlayer().create();
    if (typeof this.player.extend === "function") {
      this.player.extend(
        "DOMStorage",
        () => ({
          getSavedBitrateSettings: () => NaN,
          setSavedBitrateSettings: () => {},
          getSavedMediaSettings: () => null,
          setSavedMediaSettings: () => {},
        }),
        false
      );
    }
    if (typeof this.player.setCustomInitialTrackSelectionFunction === "function") {
      this.player.setCustomInitialTrackSelectionFunction((tracks) => {
        if (!Array.isArray(tracks) || !tracks.length || tracks[0]?.type !== "video") {
          return tracks;
        }
        this._availableVideoCodecs = [
          ...new Set(tracks.map((t) => this._trackCodecLabel(t)).filter(Boolean)),
        ];
        if (tracks.length <= 1) {
          this._activeVideoCodec = this._trackCodecLabel(tracks[0]);
          return tracks;
        }
        const eligible = tracks.filter((t) => {
          const label = this._trackCodecLabel(t);
          return !label || !this._failedVideoCodecs.has(label);
        });
        const pool = eligible.length > 0 ? eligible : tracks;
        const order = window.helpers.codecPriorityOrder(window.helpers.getPreferredCodec());
        let chosen = pool[0];
        for (const wanted of order) {
          const match = pool.find((t) => this._trackCodecLabel(t) === wanted);
          if (match) {
            chosen = match;
            break;
          }
        }
        this._activeVideoCodec = this._trackCodecLabel(chosen);
        return [chosen];
      });
    }
    this.player.updateSettings({
      errors: {
        recoverAttempts: {
          mediaErrorDecode: 1,
        },
      },
      streaming: {
        lastBitrateCachingInfo: { enabled: false },
        lastMediaSettingsCachingInfo: { enabled: false },
        saveLastMediaSettingsForCurrentStreamingSession: false,
        utcSynchronization: { enabled: false },
        fragmentRequestTimeout: 60000,
        // Transient home-uplink blips used to exhaust the default 3 attempts
        // on fat top-rendition segments; 5 gives them room to ride through.
        retryAttempts: {
          MediaSegment: 5,
          InitializationSegment: 5,
          IndexSegment: 5,
        },
        buffer: {
          fastSwitchEnabled: true,
          // Backward only: keep everything watched while the page is open
          bufferToKeep: 3600,
          bufferPruningInterval: 60,
        },
        gaps: {
          jumpGaps: true,
          jumpLargeGaps: false,
          smallGapLimit: 1.5,
        },
        abr: {
          autoSwitchBitrate: { video: !this._lockVideo(), audio: false },
          // Keep abandon-on-slow-fragment explicitly enabled: with the
          // computable Content-Lengths the track proxy guarantees, this
          // lets ABR drop to a lower rendition during bandwidth dips
          // instead of stalling on the top one (dash.js#4716).
          rules: { abandonRequestsRule: { active: true } },
        },
      },
    });
    this.player.initialize(this.video, absoluteUrl, false);

    this._errorHandler = (event) => {
      const err = event && event.error;
      if (!err) return;
      // Capability errors (23=MediaSource, 35=MediaKeys/capability) are permanent in this browser
      if (err.code === 23 || err.code === 35) {
        console.warn(
          "[DashManager] DASH capability error, falling back to native:",
          err.code,
          err.message
        );
        this.fallbackToNative();
        return;
      }
      // Segment-download errors (26=sidx, 27=media, 28=init) mean dash.js
      // already exhausted its own retries; its ABR drops to a lower
      // representation on its own when ABR is enabled.
      if (err.code === 26 || err.code === 27 || err.code === 28) {
        const req = (err.data && err.data.request) || {};
        const resp = (err.data && err.data.response) || {};
        const reqUrl = String(req.url || "");
        const mediaType =
          req.mediaType || err.data?.mediaType || (reqUrl.includes("/audio/") ? "audio" : "video");
        const abrOff = this._isAbrOffForMediaType(mediaType);
        console.warn(
          abrOff
            ? "[DashManager] Segment unavailable with ABR off, recovering immediately:"
            : "[DashManager] Segment unavailable, leaving it to ABR:",
          err.code,
          err.message,
          {
            mediaType,
            url: req.url,
            bytesLoaded: req.bytesLoaded,
            bytesTotal: req.bytesTotal,
            httpStatus: resp.status,
            durationMs:
              req.firstByteDate != null
                ? Math.round(performance.now() - req.firstByteDate)
                : undefined,
          }
        );
        const pos = this.video ? this.video.currentTime : 0;
        if (pos > (this._lastSegErrPos || 0) + 1) this._segErrStreak = 0;
        this._lastSegErrPos = pos;
        this._segErrStreak = (this._segErrStreak || 0) + 1;
        if (abrOff) {
          this._recoverFromSegmentError(resp.status);
          return;
        }
        if (this._segErrStreak >= 3) {
          console.warn("[DashManager] Persistent segment failures, re-initializing DASH playback");
          this._recoverFromSegmentError(resp.status);
        }
        return;
      }
      const errResp = err.data && err.data.response;
      if (errResp && errResp.status === 403) {
        const wantFresh = String(this.mpdUrl || "").includes("fresh=1");
        if (this._resignMpdUrlAndReconnect(wantFresh)) {
          return;
        }
      }
      const errMessage = String(err.message || "");
      const isDecodeError =
        err.code === 3 ||
        err.code === 4 ||
        errMessage.includes("MEDIA_ERR_DECODE") ||
        errMessage.includes("MEDIA_ERR_SRC_NOT_SUPPORTED");
      if (isDecodeError) {
        let activeCodec = this._activeVideoCodec;
        if (!activeCodec && this.player) {
          try {
            const curTrack = this.player.getCurrentTrackFor?.("video");
            activeCodec = curTrack ? this._trackCodecLabel(curTrack) : "";
          } catch {
            /* ignore */
          }
        }
        if (activeCodec) {
          this._failedVideoCodecs.add(activeCodec);
        }
        const hasUntriedCodec = this._availableVideoCodecs.some(
          (c) => c && !this._failedVideoCodecs.has(c)
        );
        if (hasUntriedCodec) {
          console.warn(
            "[DashManager] DASH decode error on codec",
            activeCodec || "unknown",
            "— excluding failed codec and reconnecting"
          );
          if (this._resignMpdUrlAndReconnect(true)) {
            return;
          }
          this.reconnect();
          return;
        }
        this._decodeErrorCount = (this._decodeErrorCount || 0) + 1;
        console.warn(
          "[DashManager] DASH decode error:",
          err.code,
          err.message,
          `(attempt ${this._decodeErrorCount}/${this._maxDecodeRecoveries})`
        );
        if (this._decodeErrorCount > this._maxDecodeRecoveries) {
          console.warn("[DashManager] Decode error circuit breaker tripped; stopping recovery");
          this.isReconnecting = false;
          this.destroy(false);
          this.recovery.video = this.video;
          this.recovery.failImmediately();
          return;
        }
        if (this._resignMpdUrlAndReconnect(true)) {
          return;
        }
        this.reconnect();
        return;
      }
      console.warn("[DashManager] DASH error:", err.code, err.message);
      this.reconnect();
    };
    this.player.on(dashjs.MediaPlayer.events.ERROR, this._errorHandler);
    this._streamInitHandler = () => {
      this._buildCodecMenu();
      this._buildVideoMenu();
      this._buildAudioMenu();
      if (this._lockVideo()) {
        this._applyLockVideo();
      } else {
        this._applySavedQuality();
      }
      this._applyTierAudio();
      this._syncQualityUI();
      this._applyInitialSeek();
    };
    this.player.on(dashjs.MediaPlayer.events.STREAM_INITIALIZED, this._streamInitHandler);

    // Keep the quality menu truthful: highlight whatever is actually
    // being rendered (ABR may start lower or drop down from the top
    // entry, e.g. when higher tracks fail). Audio follows the video tier.
    this._qualityHandler = (e) => {
      this._syncQualityUI();
      if (e && e.mediaType === "audio") {
        this._syncAudioMenu();
      }
      if (!e || e.mediaType === "video" || e.mediaType == null) this._applyTierAudio();
    };
    this.player.on(dashjs.MediaPlayer.events.QUALITY_CHANGE_RENDERED, this._qualityHandler);

    this._trackChangeHandler = (e) => {
      if (!e || e.mediaType === "video") {
        this._buildVideoMenu();
        this._syncCodecMenu();
        this._syncQualityUI();
      }
    };
    this.player.on(dashjs.MediaPlayer.events.TRACK_CHANGE_RENDERED, this._trackChangeHandler);

    this._onVideoPlaying = () => {
      this._seekPlaybackStarted = true;
    };
    this._onVideoSeeking = () => {
      if (!this.player || !Number.isFinite(this.video.currentTime)) {
        return;
      }
      this._realignBufferedSeek(this.video.currentTime);
      if (!this._seekPlaybackStarted) {
        return;
      }
      if (
        Number.isFinite(this.video.duration) &&
        this.video.duration > 0 &&
        this.video.duration - this.video.currentTime <= 1.5
      ) {
        this._restoreSeekCaps();
        return;
      }
      this._pendingSeekTime = this.video.currentTime;
      const keepLocked = this._lockVideo() || this._manualVideoLock;
      this.player.updateSettings({
        streaming: {
          buffer: {
            fastSwitchEnabled: true,
            bufferToKeep: 3600,
            bufferPruningInterval: 60,
            bufferTimeDefault: 2,
            bufferTimeAtTopQuality: 2,
            bufferTimeAtTopQualityLongForm: 2,
          },
          abr: { maxBitrate: { video: keepLocked ? -1 : 1500 } },
        },
      });
    };
    this._onVideoTimeUpdate = () => {
      if (this.video && !this.video.paused && !this.video.seeking && this.video.readyState >= 3) {
        if (this._segErrStreak > 0 && this.video.currentTime > (this._lastSegErrPos || 0) + 1) {
          this._segErrStreak = 0;
        }
        if (this._decodeErrorCount > 0 && this.video.currentTime > 0.5) {
          this._decodeErrorCount = 0;
        }
      }
      if (
        this._pendingSeekTime === null ||
        !this.player ||
        this.video.paused ||
        this.video.seeking ||
        this.video.currentTime < this._pendingSeekTime + 1.5
      ) {
        return;
      }
      this._restoreSeekCaps();
    };
    this._onVideoEnded = () => {
      this._restoreSeekCaps();
    };
    this.video.addEventListener("playing", this._onVideoPlaying);
    this.video.addEventListener("seeking", this._onVideoSeeking);
    this.video.addEventListener("timeupdate", this._onVideoTimeUpdate);
    this.video.addEventListener("ended", this._onVideoEnded);

    this.video.play().catch((error) => {
      if (error.name === "NotAllowedError") {
        showAutoplayOverlay(this.video);
      }
    });
  }

  _restoreSeekCaps() {
    if (this._pendingSeekTime === null || !this.player) {
      return;
    }
    this._pendingSeekTime = null;
    this.player.updateSettings({
      streaming: {
        buffer: {
          fastSwitchEnabled: true,
          bufferToKeep: 3600,
          bufferPruningInterval: 60,
          bufferTimeDefault: 18,
          bufferTimeAtTopQuality: 30,
          bufferTimeAtTopQualityLongForm: 60,
        },
        abr: { maxBitrate: { video: -1 } },
      },
    });
  }

  _applyInitialSeek() {
    if (this._initialSeekApplied || !this._initialStartTime || !this.video) return;
    this._initialSeekApplied = true;
    const rawDur = Number(this.video.duration);
    const playerDur =
      this.player && typeof this.player.duration === "function"
        ? Number(this.player.duration())
        : NaN;
    const dur = Number.isFinite(rawDur) && rawDur > 0 ? rawDur : playerDur;
    const target =
      typeof clampSeekTime === "function"
        ? clampSeekTime(this._initialStartTime, dur)
        : this._initialStartTime;
    if (target == null) return;
    try {
      if (this.player && typeof this.player.seek === "function") {
        this.player.seek(target);
      } else {
        this.video.currentTime = target;
      }
    } catch (e) {
      console.warn("[DashManager] Could not apply initial seek:", e);
    }
  }

  _isAbrOffForMediaType(mediaType) {
    if (mediaType === "audio") return true;
    return this._lockVideo() || this._manualVideoLock;
  }

  _recoverFromSegmentError(httpStatus) {
    this._segErrStreak = 0;
    const freshAllowed = this._freshReconnectAllowed();
    if (httpStatus === 403) {
      if (freshAllowed) this._lastFreshMpdAt = Date.now();
      if (this._resignMpdUrlAndReconnect(freshAllowed)) {
        return;
      }
    }
    if (freshAllowed) {
      this._lastFreshMpdAt = Date.now();
      try {
        const u = new URL(this.mpdUrl, window.location.href);
        u.searchParams.set("fresh", "1");
        this.mpdUrl = u.pathname + u.search + u.hash;
      } catch {
        /* keep the current manifest URL */
      }
    } else {
      try {
        const u = new URL(this.mpdUrl, window.location.href);
        u.searchParams.delete("fresh");
        this.mpdUrl = u.pathname + u.search + u.hash;
      } catch {
        /* keep the current manifest URL */
      }
    }
    this.reconnect();
  }

  _freshReconnectAllowed() {
    // Cap fresh-manifest recovery (official player maxResumeTimes equivalent):
    // at most one fresh playurl fetch per 10 minutes. Past that, failures are
    // not expiry-shaped — keep ABR-only behavior instead of hammering the
    // playurl endpoint (risk-control exposure).
    return !this._lastFreshMpdAt || Date.now() - this._lastFreshMpdAt > 10 * 60 * 1000;
  }

  _buildResignUrl() {
    if (!window.current_vid || window.idx == null || window.idx === "") {
      return window.location.href;
    }
    const vid = encodeURIComponent(window.current_vid);
    const idx = encodeURIComponent(window.idx);
    const ep = encodeURIComponent(window.ep_id || "");
    const audioParam = window.is_audio ? "&audio_only=1" : "";
    const atoParam = window.ato ? "&ato=1" : "";
    return `/api/component/player/${vid}/${idx}?ep_id=${ep}${audioParam}${atoParam}`;
  }

  _resignMpdUrlAndReconnect(wantFresh = false) {
    if (typeof fetch !== "function") {
      return false;
    }
    if (this._lastResignAt && Date.now() - this._lastResignAt < 30 * 1000) {
      return false;
    }
    this._lastResignAt = Date.now();
    if (this._resignAbortController) {
      try {
        this._resignAbortController.abort();
      } catch {
        /* ignore */
      }
      this._resignAbortController = null;
    }
    const abortCtrl = typeof AbortController !== "undefined" ? new AbortController() : null;
    this._resignAbortController = abortCtrl;
    const fetchOpts = abortCtrl
      ? { credentials: "same-origin", signal: abortCtrl.signal }
      : { credentials: "same-origin" };
    const fallbackReconnect = () => {
      if (this.destroyed) return;
      if (wantFresh) {
        try {
          const u = new URL(this.mpdUrl, window.location.href);
          u.searchParams.set("fresh", "1");
          this.mpdUrl = u.pathname + u.search + u.hash;
        } catch {
          /* keep un-modified manifest URL */
        }
      }
      this.reconnect();
    };
    fetch(this._buildResignUrl(), fetchOpts)
      .then((res) => (res.ok ? res.text() : ""))
      .then((html) => {
        if (this._resignAbortController === abortCtrl) this._resignAbortController = null;
        if (this.destroyed || abortCtrl?.signal?.aborted) return;
        if (!html) {
          fallbackReconnect();
          return;
        }
        const doc = new DOMParser().parseFromString(html, "text/html");
        const wrapper = doc.querySelector("[data-dash-url]");
        const freshUrl = wrapper ? wrapper.getAttribute("data-dash-url") : "";
        if (!freshUrl) {
          fallbackReconnect();
          return;
        }
        window.dash_url = freshUrl;
        if (this.video && typeof this.video.setAttribute === "function") {
          this.video.setAttribute("data-dash-url", freshUrl);
        }
        let targetUrl = freshUrl;
        if (wantFresh) {
          try {
            const u = new URL(freshUrl, window.location.href);
            u.searchParams.set("fresh", "1");
            targetUrl = u.pathname + u.search + u.hash;
          } catch {
            /* keep un-modified signed URL */
          }
        }
        this.mpdUrl = targetUrl;
        this.reconnect();
      })
      .catch((err) => {
        if (this._resignAbortController === abortCtrl) this._resignAbortController = null;
        if (this.destroyed || abortCtrl?.signal?.aborted || err?.name === "AbortError") return;
        fallbackReconnect();
      });
    return true;
  }

  _clearLoadedListener() {
    if (
      this._onLoadedMetadata &&
      this.video &&
      typeof this.video.removeEventListener === "function"
    ) {
      this.video.removeEventListener("loadedmetadata", this._onLoadedMetadata);
    }
    this._onLoadedMetadata = null;
  }

  reconnect() {
    if (this.isReconnecting || this.destroyed) return;
    const nowPos = this.video ? Number(this.video.currentTime) : 0;
    if (Number.isFinite(nowPos) && nowPos > 0) {
      this._resumeTargetTime = nowPos;
    }
    this.recovery.video = this.video;
    this.recovery.scheduleRetry();
  }

  _repQn(rep) {
    // MPD Representation ids are "<type>_<qn>_<codecid>".
    const m = /_(\d+)_/.exec(String((rep && rep.id) || ""));
    return m ? parseInt(m[1], 10) : null;
  }

  _tierAudioQn(videoQn) {
    // Bundle-exact tier map (core.*.js setAudioQuality).
    if (videoQn == null) return null;
    if (videoQn <= 32) return 30216;
    if (videoQn < 80) return 30232;
    return 30280;
  }

  _bestAudio(reps) {
    let best = null;
    for (const r of reps || []) {
      if (best == null || Number(r.bandwidth) > Number(best.bandwidth)) best = r;
    }
    return best;
  }

  _isAutoVideoMode() {
    return !this._manualVideoLock && !this._lockVideo();
  }

  _findNearestRep(reps, targetQn) {
    if (!Array.isArray(reps) || !reps.length || !Number.isFinite(targetQn)) return null;
    let bestLe = null;
    let bestGt = null;
    const isBetterSameTier = (cand, cur) => {
      const hDiff = Number(cand.height || 0) - Number(cur.height || 0);
      if (hDiff !== 0) return hDiff > 0;
      return Number(cand.bandwidth || 0) > Number(cur.bandwidth || 0);
    };
    for (const r of reps) {
      const qn = this._repQn(r);
      if (qn == null) continue;
      if (qn <= targetQn) {
        if (
          !bestLe ||
          qn > Number(this._repQn(bestLe) || 0) ||
          (qn === Number(this._repQn(bestLe) || 0) && isBetterSameTier(r, bestLe))
        ) {
          bestLe = r;
        }
      } else if (
        !bestGt ||
        qn < Number(this._repQn(bestGt) || 0) ||
        (qn === Number(this._repQn(bestGt) || 0) && isBetterSameTier(r, bestGt))
      ) {
        bestGt = r;
      }
    }
    return bestLe || bestGt;
  }

  _applySavedQuality() {
    if (!this.player || window.is_audio) return false;
    const savedQn = getSavedQualityQn();
    if (savedQn == null) return false;
    try {
      const vreps = this.player.getRepresentationsByType("video") || [];
      if (!vreps.length) return false;
      let target = null;
      for (const r of vreps) {
        const qn = this._repQn(r);
        if (qn == null || qn > savedQn) continue;
        if (target == null) {
          target = r;
          continue;
        }
        const qDiff = qn - Number(this._repQn(target) || 0);
        if (qDiff !== 0) {
          if (qDiff > 0) target = r;
          continue;
        }
        const hDiff = Number(r.height || 0) - Number(target.height || 0);
        if (hDiff !== 0) {
          if (hDiff > 0) target = r;
          continue;
        }
        if (Number(r.bandwidth || 0) > Number(target.bandwidth || 0)) target = r;
      }
      if (!target) return false;
      this._manualVideoLock = true;
      this.player.updateSettings({
        streaming: { abr: { autoSwitchBitrate: { video: false } } },
      });
      const cur = this.player.getCurrentRepresentationForType("video");
      if (!cur || String(cur.id) !== String(target.id)) {
        this.player.setRepresentationForTypeById("video", target.id, true);
      }
      return true;
    } catch (e) {
      console.warn("[DashManager] Could not apply saved video quality:", e);
      return false;
    }
  }

  _lockVideo() {
    // "Lock video resolution" defaults OFF: only an explicit "1" opts in
    // (fresh visitors keep ABR). Mirrors _pinBestAudio with inverted default.
    try {
      const h =
        (typeof window !== "undefined" && window.helpers) ||
        (typeof helpers !== "undefined" ? helpers : null);
      if (h && typeof h.readClientBoolPref === "function") {
        return h.readClientBoolPref("lock_video", false);
      }
      if (typeof localStorage !== "undefined") {
        const stored = localStorage.getItem("lock_video");
        if (stored === "1") return true;
        if (stored === "0") return false;
      }
      if (
        typeof document !== "undefined" &&
        /(?:^|;\s*)lock_video=1(?:;|$)/.test(document.cookie || "")
      ) {
        return true;
      }
    } catch (e) {
      console.warn("[DashManager] Could not read lock_video pref:", e);
    }
    return false;
  }

  _applyLockVideo() {
    // Pinned video (pref): stick to the best rendition with ABR off.
    // Manual quality-menu picks bypass this (sticky by design, like audio).
    if (!this.player || !this._lockVideo()) return;
    try {
      const vreps = this.player.getRepresentationsByType("video") || [];
      if (!vreps.length) return;
      let best = null;
      for (const r of vreps) {
        if (best == null) {
          best = r;
          continue;
        }
        const qDiff = Number(this._repQn(r) || 0) - Number(this._repQn(best) || 0);
        if (qDiff !== 0) {
          if (qDiff > 0) best = r;
          continue;
        }
        const hDiff = Number(r.height || 0) - Number(best.height || 0);
        if (hDiff !== 0) {
          if (hDiff > 0) best = r;
          continue;
        }
        if (Number(r.bandwidth || 0) > Number(best.bandwidth || 0)) best = r;
      }
      if (!best) return;
      const cur = this.player.getCurrentRepresentationForType("video");
      if (cur && String(cur.id) === String(best.id)) return;
      this.player.setRepresentationForTypeById("video", best.id, true);
      console.log("[DashManager] Locked video:", best.id, best.bandwidth);
    } catch (e) {
      console.warn("[DashManager] Could not lock video:", e);
    }
  }

  _pinBestAudio() {
    // "Pin best audio quality" defaults ON: only an explicit "0" opts out
    // (fresh visitors get the best track with no action needed).
    try {
      const h =
        (typeof window !== "undefined" && window.helpers) ||
        (typeof helpers !== "undefined" ? helpers : null);
      if (h && typeof h.readClientBoolPref === "function") {
        return h.readClientBoolPref("best_audio", true);
      }
      if (typeof localStorage !== "undefined") {
        const stored = localStorage.getItem("best_audio");
        if (stored === "0") return false;
        if (stored === "1") return true;
      }
      if (
        typeof document !== "undefined" &&
        /(?:^|;\s*)best_audio=0(?:;|$)/.test(document.cookie || "")
      ) {
        return false;
      }
    } catch (e) {
      console.warn("[DashManager] Could not read best_audio pref:", e);
    }
    return true;
  }

  _applyTierAudio() {
    // Audio tier follows the rendered video quality (official behavior).
    // Skipped after a manual pick (sticky until reconnect), and skipped
    // entirely when the "Pin best audio quality" pref is on — then the
    // best available track is pinned instead of tier-following.
    if (!this.player || this._userAudioChoice) return;
    try {
      const areps = this.player.getRepresentationsByType("audio") || [];
      if (!areps.length) return;
      let pick = null;
      if (!this._pinBestAudio()) {
        const target = this._tierAudioQn(
          this._repQn(this.player.getCurrentRepresentationForType("video"))
        );
        pick = target != null ? areps.find((r) => this._repQn(r) === target) : null;
      }
      if (!pick) pick = this._bestAudio(areps);
      const cur = this.player.getCurrentRepresentationForType("audio");
      this._syncAudioMenu(pick.id);
      if (cur && String(cur.id) === String(pick.id)) return;
      this.player.setRepresentationForTypeById("audio", pick.id, true);
      console.log("[DashManager] Tier audio:", pick.id, pick.bandwidth);
    } catch (e) {
      console.warn("[DashManager] Could not tier audio:", e);
    }
  }

  setAudioQuality(repId) {
    // Manual audio choice from the quality menu (freedom row). Audio ABR
    // stays off; a pinned/manual pick is stable by design.
    if (!this.player) return;
    try {
      this._userAudioChoice = true;
      this.player.setRepresentationForTypeById("audio", repId, true);
      console.log("[DashManager] Audio manually set to:", repId);
    } catch (e) {
      console.warn("[DashManager] Could not set audio quality:", e);
    }
  }

  _audioLabel(rep) {
    const kbps = Math.round(Number(rep.bandwidth) / 1000) || 0;
    const codecs = String(rep.codecs || "");
    const fmt = codecs.includes("40.5")
      ? "HE-AAC"
      : codecs.includes("ec-3")
        ? "Dolby"
        : codecs.includes("flac")
          ? "FLAC"
          : "AAC";
    return `${kbps}k ${fmt}`;
  }

  _buildAudioMenu() {
    try {
      if (!this.player) return;
      const reps = this.player.getRepresentationsByType("audio") || [];
      const sorted = [...reps].sort((a, b) => Number(b.bandwidth) - Number(a.bandwidth));
      if (!sorted.length) return;
      const cur = this.player.getCurrentRepresentationForType("audio");
      const tracks = sorted.map((r) => ({ id: r.id, label: this._audioLabel(r) }));
      window.MikuPlayerUI?.setAudioTracks(tracks, cur ? cur.id : null, (id) => {
        this.setAudioQuality(id);
      });
    } catch (e) {
      console.warn("[DashManager] Could not build audio menu:", e);
    }
  }

  _syncAudioMenu(currentId) {
    try {
      if (currentId == null) {
        const cur = this.player && this.player.getCurrentRepresentationForType("audio");
        currentId = cur ? cur.id : currentId;
      }
      window.MikuPlayerUI?.syncAudioTrack(currentId);
    } catch (e) {
      console.warn("[DashManager] Could not sync audio menu:", e);
    }
  }

  _trackKey(track, fallbackIdx) {
    return String(track?.id ?? track?.index ?? fallbackIdx);
  }

  _trackCodecLabel(track) {
    if (!track) return "VIDEO";
    const firstId = String(track?.bitrateList?.[0]?.id || "");
    const raw = String(track?.codec || track?.mimeType || "").toLowerCase();
    if (raw.includes("av01") || firstId.endsWith("_13")) return "AV1";
    if (raw.includes("hev") || raw.includes("hvc") || firstId.endsWith("_12")) return "HEVC";
    if (raw.includes("avc") || firstId.endsWith("_7")) return "AVC";
    const cleaned = raw.replace(/.*codecs="([^"]+)".*/, "$1");
    return cleaned ? cleaned.split(".")[0].toUpperCase() : "VIDEO";
  }

  _buildCodecMenu() {
    try {
      if (window.is_audio || !this.player) return;
      const tracks = this.player.getTracksFor("video") || [];
      this._availableVideoCodecs = [
        ...new Set(tracks.map((t) => this._trackCodecLabel(t)).filter(Boolean)),
      ];
      const cur = this.player.getCurrentTrackFor("video");
      if (cur) {
        this._activeVideoCodec = this._trackCodecLabel(cur);
      }
      if (tracks.length <= 1) {
        this._videoTracks = tracks;
        window.MikuPlayerUI?.setVideoCodecs([], null, null);
        return;
      }
      this._videoTracks = tracks;
      const curKey = cur ? this._trackKey(cur, Math.max(tracks.indexOf(cur), 0)) : null;
      const items = tracks.map((trk, i) => ({
        id: this._trackKey(trk, i),
        label: this._trackCodecLabel(trk),
      }));
      window.MikuPlayerUI?.setVideoCodecs(items, curKey, (id) => {
        this.setVideoCodec(id);
      });
    } catch (e) {
      console.warn("[DashManager] Could not build codec menu:", e);
    }
  }

  _syncCodecMenu() {
    try {
      if (window.is_audio || !this.player) return;
      const tracks = this._videoTracks || this.player.getTracksFor("video") || [];
      const cur = this.player.getCurrentTrackFor("video");
      if (cur) {
        this._activeVideoCodec = this._trackCodecLabel(cur);
      }
      window.MikuPlayerUI?.syncVideoCodec(
        cur ? this._trackKey(cur, Math.max(tracks.indexOf(cur), 0)) : null
      );
    } catch (e) {
      console.warn("[DashManager] Could not sync codec menu:", e);
    }
  }

  setVideoCodec(trackKey) {
    if (!this.player) return;
    try {
      const tracks = this._videoTracks || this.player.getTracksFor("video") || [];
      const target = tracks.find((t, i) => this._trackKey(t, i) === String(trackKey));
      if (!target) return;
      const cur = this.player.getCurrentTrackFor("video");
      if (cur && this._trackKey(cur, Math.max(tracks.indexOf(cur), 0)) === String(trackKey)) return;
      const qn = this._repQn(this.player.getCurrentRepresentationForType("video"));
      this._failedVideoCodecs.clear();
      this._restoreSeekCaps();
      this.player.setCurrentTrack(target);
      this._activeVideoCodec = this._trackCodecLabel(target);
      this._buildVideoMenu();
      this._syncCodecMenu();
      if (this._manualVideoLock && qn != null) {
        this.setQuality({ quality: qn, persist: false });
      } else if (this._lockVideo()) {
        this._applyLockVideo();
      }
      this._syncQualityUI();
    } catch (e) {
      console.warn("[DashManager] Could not switch video codec:", e);
    }
  }

  _videoCodecLabel(rep) {
    if (!rep) return "";
    const codecs = String(rep.codecs || "").toLowerCase();
    const id = String(rep.id || "");
    if (codecs.includes("av01") || id.endsWith("_13")) return "AV1";
    if (codecs.includes("hev") || codecs.includes("hvc") || id.endsWith("_12")) return "HEVC";
    if (codecs.includes("avc") || id.endsWith("_7")) return "AVC";
    return "";
  }

  getDiagnostics() {
    let vRep = null;
    let aRep = null;
    let vTrack = null;
    if (this.player) {
      try {
        vRep = this.player.getCurrentRepresentationForType("video");
      } catch {}
      try {
        aRep = this.player.getCurrentRepresentationForType("audio");
      } catch {}
      try {
        vTrack = this.player.getCurrentTrackFor("video");
      } catch {}
    }
    const vCodecName =
      this._videoCodecLabel(vRep) ||
      formatDiagnosticsVideoCodec(vRep?.codecs) ||
      (vTrack ? this._trackCodecLabel(vTrack) : "");
    const aCodecName = formatDiagnosticsAudioCodec(aRep?.codecs);
    const fps = this._parseFrameRate(vRep?.frameRate);
    return {
      engine: "DASH",
      videoCodec: formatDiagnosticsCodecWithBitrate(vCodecName, vRep?.bandwidth),
      audioCodec: formatDiagnosticsCodecWithBitrate(aCodecName, aRep?.bandwidth),
      width: Number(vRep?.width || 0) || null,
      height: Number(vRep?.height || 0) || null,
      fps: fps > 0 ? fps : null,
      reconnects: this.reconnectCount,
    };
  }

  _parseFrameRate(raw) {
    if (raw == null || raw === "") return 0;
    const str = String(raw).trim();
    if (str.includes("/")) {
      const [num, den] = str.split("/");
      const n = Number(num);
      const d = Number(den);
      return Number.isFinite(n) && Number.isFinite(d) && d > 0 ? n / d : 0;
    }
    const v = Number(str);
    return Number.isFinite(v) ? v : 0;
  }

  _videoRepLabel(rep) {
    if (!rep) return "";
    const qn = this._repQn(rep);
    const qnStr = qn != null ? String(qn) : "";
    const src = (window.supported_src || []).find((s) => String(s.quality) === qnStr);
    let base =
      window.helpers.formatResolutionTier(rep.height) ||
      window.helpers.cleanQualityLabel(src?.new_description) ||
      qnStr;
    const fps = this._parseFrameRate(rep.frameRate);
    if (fps > 30) base += ` ${Math.round(fps)}fps`;
    const codec = this._videoCodecLabel(rep);
    return codec ? `${base} (${codec})` : base;
  }

  _buildVideoMenu() {
    try {
      if (window.is_audio || !this.player) return;
      const reps = this.player.getRepresentationsByType("video") || [];
      if (!reps.length) return;
      const sorted = [...reps].sort((a, b) => {
        const qDiff = Number(this._repQn(b) || 0) - Number(this._repQn(a) || 0);
        if (qDiff !== 0) return qDiff;
        const hDiff = Number(b.height || 0) - Number(a.height || 0);
        if (hDiff !== 0) return hDiff;
        return Number(b.bandwidth || 0) - Number(a.bandwidth || 0);
      });
      const cur = this.player.getCurrentRepresentationForType("video");
      const autoLabel = typeof I18n !== "undefined" ? I18n.t("Auto") : "Auto";
      const tracks = [
        { id: "auto", qn: "auto", label: autoLabel },
        ...sorted.map((r) => ({
          id: r.id,
          qn: String(this._repQn(r) || ""),
          label: this._videoRepLabel(r),
        })),
      ];
      const activeId = this._isAutoVideoMode() ? "auto" : cur ? cur.id : null;
      window.MikuPlayerUI?.setVideoTracks(tracks, activeId, (trk) => {
        if (trk.id === "auto" || trk.qn === "auto") {
          this.setAutoQuality();
          return;
        }
        this.setQuality({ repId: trk.id, quality: trk.qn, new_description: trk.label });
      });
    } catch (e) {
      console.warn("[DashManager] Could not build video menu:", e);
    }
  }

  setAutoQuality() {
    playerStorageRemove(QUALITY_STORAGE_KEY);
    this._manualVideoLock = false;
    this._restoreSeekCaps();
    if (this.player) {
      const enableAbr = !this._lockVideo();
      this.player.updateSettings({
        streaming: { abr: { autoSwitchBitrate: { video: enableAbr } } },
      });
      if (!enableAbr) {
        this._applyLockVideo();
      }
    }
    this._syncQualityUI();
  }

  setQuality(source) {
    if (!this.player) return;
    if (source?.repId === "auto" || source?.quality === "auto") {
      this.setAutoQuality();
      return;
    }
    try {
      // Representations API of the vendored dash.js.
      const reps = this.player.getRepresentationsByType("video") || [];
      let target = null;
      if (source?.repId != null) {
        target = reps.find((r) => String(r.id) === String(source.repId));
      }
      if (!target && source?.bandwidth != null) {
        target = reps.find((r) => Number(r.bandwidth) === Number(source.bandwidth));
      }
      if (!target && source?.quality != null) {
        // MPD Representation ids are "video_<qn>_<codecid>"
        target = reps.find((r) => String(r.id).includes(`_${source.quality}_`));
        if (!target) {
          const targetQn = parseInt(source.quality, 10);
          if (Number.isFinite(targetQn)) {
            target = this._findNearestRep(reps, targetQn);
          }
        }
      }
      if (!target) {
        console.warn("[DashManager] DASH quality is not present in the manifest:", source?.quality);
        return;
      }
      this._manualVideoLock = true;
      this._restoreSeekCaps();
      if (source?.persist !== false) {
        const chosenQn = this._repQn(target) ?? parseInt(source?.quality, 10);
        if (Number.isFinite(chosenQn) && chosenQn > 0) {
          playerStorageSet(QUALITY_STORAGE_KEY, String(chosenQn));
        }
      }
      this.player.updateSettings({
        streaming: { abr: { autoSwitchBitrate: { video: false } } },
      });
      this.player.setRepresentationForTypeById("video", target.id, true);
    } catch (e) {
      console.warn("[DashManager] Could not set DASH quality:", e);
    }
  }

  _syncQualityUI() {
    try {
      const rep = this.player.getCurrentRepresentationForType("video");
      if (!rep) return;
      if (this._isAutoVideoMode()) {
        const height = Number(rep.height || 0);
        const autoLabel =
          height > 0
            ? typeof I18n !== "undefined"
              ? I18n.t("Auto (%(height)sp)", { height })
              : `Auto (${height}p)`
            : typeof I18n !== "undefined"
              ? I18n.t("Auto")
              : "Auto";
        window.MikuPlayerUI?.syncVideoQuality("auto", autoLabel, "auto");
        return;
      }
      const m = /_(\d+)_/.exec(String(rep.id || ""));
      const qn = m
        ? m[1]
        : String(
            (window.supported_src || []).find((s) => Number(s.bandwidth) === Number(rep.bandwidth))
              ?.quality ?? ""
          );
      if (!qn) return;
      const fullLabel = this._videoRepLabel(rep);
      window.MikuPlayerUI?.syncVideoQuality(qn, fullLabel, rep.id);
    } catch (e) {
      console.warn("[DashManager] Could not sync DASH quality UI:", e);
    }
  }

  _realignBufferedSeek(seekTime) {
    const seekId = (this._bufferedSeekId = Symbol());
    try {
      const stream = this.player?.getActiveStream?.();
      const processors = stream?.getStreamProcessors?.() || [];
      for (const sp of processors) {
        const bc = sp?.getBufferController?.();
        const sc = sp?.getScheduleController?.();
        if (!bc || typeof bc.hasBufferAtTime !== "function" || !bc.hasBufferAtTime(seekTime)) {
          continue;
        }
        const contEnd = bc.getContinuousBufferTimeForTargetTime?.(seekTime);
        if (!Number.isFinite(contEnd)) {
          continue;
        }
        const ranges = bc.getBuffer?.()?.getAllBufferRanges?.();
        const lastEnd = ranges && ranges.length > 0 ? ranges.end(ranges.length - 1) : contEnd;
        const hasDisjointFuture = lastEnd > contEnd + 0.1;
        const bufferingTime = sp.getBufferingTime?.();
        const cursorDrifted =
          Number.isFinite(bufferingTime) && Math.abs(bufferingTime - contEnd) > 0.5;
        if (hasDisjointFuture || cursorDrifted || bc.getIsBufferingCompleted?.()) {
          sp.getFragmentModel?.()?.abortRequests?.();
          const clearPromise =
            hasDisjointFuture && typeof bc.clearBuffers === "function"
              ? bc.clearBuffers([{ start: contEnd + 0.05, end: lastEnd + 1 }])
              : Promise.resolve();
          Promise.resolve(clearPromise)
            .catch(() => {})
            .then(() => {
              if (this.destroyed || !this.player || this._bufferedSeekId !== seekId) return;
              const freshEnd = bc.getContinuousBufferTimeForTargetTime?.(seekTime);
              const nextTarget = Number.isFinite(freshEnd) ? freshEnd : contEnd;
              if (nextTarget < (this.video?.duration || Infinity) - 0.5) {
                bc.setIsBufferingCompleted?.(false);
              }
              sp.setExplicitBufferingTime?.(nextTarget);
              bc.setSeekTarget?.(nextTarget);
              sc?.setInitSegmentRequired?.(true);
              sc?.startScheduleTimer?.(0);
            });
        }
      }
    } catch (e) {
      console.warn("[DashManager] Could not realign buffered seek:", e);
    }
  }

  destroy(isFinal = true) {
    if (isFinal) {
      this.destroyed = true;
      this.isReconnecting = false;
      if (this.recovery) {
        this.recovery.video = this.video;
        this.recovery.destroy();
      }
    }
    this._bufferedSeekId = null;
    if (this._resignAbortController) {
      try {
        this._resignAbortController.abort();
      } catch {
        /* ignore */
      }
      this._resignAbortController = null;
    }
    if (this._fallbackAbortController) {
      try {
        this._fallbackAbortController.abort();
      } catch {
        /* ignore */
      }
      this._fallbackAbortController = null;
    }
    this._clearLoadedListener();
    if (this.video) {
      if (this._onVideoPlaying) this.video.removeEventListener("playing", this._onVideoPlaying);
      if (this._onVideoSeeking) this.video.removeEventListener("seeking", this._onVideoSeeking);
      if (this._onVideoTimeUpdate)
        this.video.removeEventListener("timeupdate", this._onVideoTimeUpdate);
      if (this._onVideoEnded) this.video.removeEventListener("ended", this._onVideoEnded);
    }
    this._onVideoPlaying = null;
    this._onVideoSeeking = null;
    this._onVideoTimeUpdate = null;
    this._onVideoEnded = null;
    this._seekPlaybackStarted = false;
    this._pendingSeekTime = null;
    if (this.player) {
      try {
        if (this._errorHandler)
          this.player.off(dashjs.MediaPlayer.events.ERROR, this._errorHandler);
        if (this._streamInitHandler)
          this.player.off(dashjs.MediaPlayer.events.STREAM_INITIALIZED, this._streamInitHandler);
        if (this._qualityHandler)
          this.player.off(dashjs.MediaPlayer.events.QUALITY_CHANGE_RENDERED, this._qualityHandler);
        if (this._trackChangeHandler)
          this.player.off(
            dashjs.MediaPlayer.events.TRACK_CHANGE_RENDERED,
            this._trackChangeHandler
          );
        this.player.reset();
      } catch (e) {
        console.error("[DashManager] Error during destroy:", e);
      }
      this.player = null;
    }
    this._errorHandler = null;
    this._streamInitHandler = null;
    this._qualityHandler = null;
    this._trackChangeHandler = null;
    if (isFinal && this.video) {
      try {
        if (typeof this.video.pause === "function") this.video.pause();
        const rawSrc = String(this.video.src || this.video.currentSrc || "");
        if (rawSrc.startsWith("blob:")) {
          if (typeof this.video.removeAttribute === "function") this.video.removeAttribute("src");
          if (typeof this.video.load === "function") this.video.load();
        }
      } catch {
        /* ignore */
      }
    }
  }

  fallbackToNative() {
    if (this._nativeFallbackAttempted || this.destroyed) {
      if (!this.destroyed && this.recovery) {
        this.recovery.video = this.video;
        this.recovery.failImmediately();
      }
      return;
    }
    this._nativeFallbackAttempted = true;
    this.isReconnecting = false;
    const resumeTargetTime =
      this._resumeTargetTime > 0
        ? this._resumeTargetTime
        : !this._initialSeekApplied && this._initialStartTime > 0
          ? this._initialStartTime
          : 0;
    this.destroy(false);

    const failNow = () => {
      if (this.destroyed) return;
      this.recovery.video = this.video;
      this.recovery.failImmediately();
    };

    if (
      typeof fetch !== "function" ||
      !window.current_vid ||
      window.idx == null ||
      window.idx === ""
    ) {
      console.error("[DashManager] DASH playback unavailable; cannot fetch progressive fallback.");
      failNow();
      return;
    }

    const baseUrl = this._buildResignUrl();
    const progressiveUrl = baseUrl.includes("?")
      ? `${baseUrl}&progressive=1`
      : `${baseUrl}?progressive=1`;
    const abortCtrl = typeof AbortController !== "undefined" ? new AbortController() : null;
    this._fallbackAbortController = abortCtrl;
    const fetchOpts = abortCtrl
      ? { credentials: "same-origin", signal: abortCtrl.signal }
      : { credentials: "same-origin" };

    fetch(progressiveUrl, fetchOpts)
      .then((res) => (res.ok ? res.text() : ""))
      .then((html) => {
        if (this._fallbackAbortController === abortCtrl) this._fallbackAbortController = null;
        if (this.destroyed || abortCtrl?.signal?.aborted) return;
        if (!html) {
          failNow();
          return;
        }
        const doc = new DOMParser().parseFromString(html, "text/html");
        const videoEl = doc.querySelector("video[src]");
        const progressiveSrc = videoEl ? videoEl.getAttribute("src") : "";
        let parsedState = null;
        const stateEl = doc.querySelector("script[data-player-state]");
        if (stateEl && stateEl.textContent) {
          try {
            parsedState = JSON.parse(stateEl.textContent);
          } catch {
            parsedState = null;
          }
        }
        let nextSupportedSrc =
          parsedState &&
          Array.isArray(parsedState.supported_src) &&
          parsedState.supported_src.length > 0
            ? parsedState.supported_src
            : null;
        if (!nextSupportedSrc && progressiveSrc) {
          const match = /_(\d+)(\.[a-z0-9]+)?(?:[?#]|$)/i.exec(progressiveSrc);
          const parsedQn = match ? parseInt(match[1], 10) : 0;
          const parsedExt = match && match[2] ? match[2] : "";
          nextSupportedSrc = [
            {
              quality: Number.isFinite(parsedQn) ? parsedQn : 0,
              new_description: parsedQn > 0 ? String(parsedQn) : "",
              ext: parsedExt,
            },
          ];
        }
        const selected = selectProgressiveSource(nextSupportedSrc || [], {
          preferSaved: true,
          fallbackUrl: progressiveSrc,
        });
        if (!selected) {
          failNow();
          return;
        }
        if (window.dashManager === this) {
          window.dashManager = null;
        }
        window.supported_src = nextSupportedSrc || [];
        window.download_options =
          parsedState && "download_options" in parsedState ? parsedState.download_options : null;
        window.is_dash = false;
        window.dash_url = "";
        this.destroy(true);
        if (this.video) {
          const initGen = window._mikuPlayerBootstrapGen;
          const video = this.video;
          if (typeof video.removeAttribute === "function") {
            video.removeAttribute("data-dash-url");
          }
          if (typeof setupVodQuality === "function") {
            setupVodQuality(video);
          }
          if (!window.vodBufferController && typeof VodBufferController === "function") {
            window.vodBufferController = new VodBufferController(video);
            window.vodBufferController.start();
          }
          launchProgressivePlayback(video, selected, {
            sources: window.supported_src,
            initGen,
            resumeTime: resumeTargetTime,
            autoplay: true,
            loadMedia: true,
            onFail: () => {
              if (window._mikuBfcacheHidden || initGen !== window._mikuPlayerBootstrapGen) return;
              if (typeof showNativeRetryOverlay === "function") {
                showNativeRetryOverlay(video);
              }
            },
          });
        }
      })
      .catch((err) => {
        if (this._fallbackAbortController === abortCtrl) this._fallbackAbortController = null;
        if (this.destroyed || abortCtrl?.signal?.aborted || err?.name === "AbortError") return;
        console.error("[DashManager] Progressive fallback fetch failed:", err);
        failNow();
      });
  }
}

function abortVideoLoad(video) {
  return new Promise((resolve) => {
    if (!video.src && !video.currentSrc) {
      resolve();
      return;
    }
    let timer = null;
    const done = () => {
      if (timer !== null) {
        clearTimeout(timer);
        timer = null;
      }
      video.removeEventListener("emptied", done);
      resolve();
    };
    video.addEventListener("emptied", done, { once: true });
    video.pause();
    video.removeAttribute("src");
    video.load();
    timer = setTimeout(done, 400);
  });
}

function showNativeRetryOverlay(video) {
  const container =
    video && typeof video.closest === "function" ? video.closest("#miku-player") : null;
  const fallbackUrl = getBilibiliFallbackUrl();

  mountRetryOverlay({
    container,
    overlayAttr: "data-native-retry-overlay",
    zIndexClass: "z-50",
    bgClass: "bg-black",
    message: typeof I18n !== "undefined" ? I18n.t("Load failed") : "Load failed",
    onRetry: (overlay) => {
      overlay.remove();
      window.isNativeRecovering = false;
      window.lastNativeRecoveryTime = 0;
      triggerNativeRecovery(video);
    },
    fallbackUrl,
    replaceExisting: false,
  });
}

async function triggerNativeRecovery(video) {
  if (window.isNativeRecovering || window._mikuBfcacheHidden) return;

  const now = Date.now();
  if (window.lastNativeRecoveryTime && now - window.lastNativeRecoveryTime < 30000) {
    console.warn("[Player] Native recovery cooldown active, skipping to prevent rate limits.");
    showNativeRetryOverlay(video);
    return;
  }

  const sourceUrl = video.currentSrc || video.src || video.dataset.recoverySrc;
  if (!sourceUrl) {
    showNativeRetryOverlay(video);
    return;
  }

  const container = video ? video.closest("#miku-player") : null;
  const existingOverlay = container ? container.querySelector("[data-native-retry-overlay]") : null;
  if (existingOverlay) existingOverlay.remove();

  if (typeof window._mikuCancelNativeRecovery === "function") {
    try {
      window._mikuCancelNativeRecovery();
    } catch {
      /* ignore */
    }
  }

  const gen = window._mikuPlayerBootstrapGen || 0;
  window.lastNativeRecoveryTime = now;
  window.isNativeRecovering = true;
  window._mikuNativeReconnectCount = (window._mikuNativeReconnectCount || 0) + 1;

  const currentTime = Number.isFinite(video.currentTime) ? video.currentTime : 0;

  let settled = false;
  let metadataTimer = null;
  let seekTimer = null;
  let onSeeked = null;

  const isStale = () =>
    settled || window._mikuBfcacheHidden || (window._mikuPlayerBootstrapGen || 0) !== gen;

  const cleanup = () => {
    video.removeEventListener("loadedmetadata", onLoaded);
    video.removeEventListener("error", onError);
    if (onSeeked) {
      video.removeEventListener("seeked", onSeeked);
      onSeeked = null;
    }
    if (metadataTimer) {
      clearTimeout(metadataTimer);
      metadataTimer = null;
    }
    if (seekTimer) {
      clearTimeout(seekTimer);
      seekTimer = null;
    }
  };

  const cancel = () => {
    if (settled) return;
    settled = true;
    cleanup();
    if (window._mikuCancelNativeRecovery === cancel) {
      window._mikuCancelNativeRecovery = null;
    }
    window.isNativeRecovering = false;
  };

  window._mikuCancelNativeRecovery = cancel;

  const finish = (msg) => {
    if (settled) return;
    settled = true;
    cleanup();
    if (window._mikuCancelNativeRecovery === cancel) {
      window._mikuCancelNativeRecovery = null;
    }
    window.isNativeRecovering = false;
    console.log(msg);
  };

  const fail = (msg) => {
    if (settled) return;
    const hideOverlay = window._mikuBfcacheHidden || (window._mikuPlayerBootstrapGen || 0) !== gen;
    settled = true;
    cleanup();
    if (window._mikuCancelNativeRecovery === cancel) {
      window._mikuCancelNativeRecovery = null;
    }
    window.isNativeRecovering = false;
    console.warn(msg);
    if (!hideOverlay) {
      showNativeRetryOverlay(video);
    }
  };

  const onError = () => {
    if (isStale()) {
      cancel();
      return;
    }
    fail("[Player] Native recovery reload error.");
  };

  const onLoaded = () => {
    if (isStale()) {
      cancel();
      return;
    }
    video.removeEventListener("loadedmetadata", onLoaded);
    if (metadataTimer) {
      clearTimeout(metadataTimer);
      metadataTimer = null;
    }
    onSeeked = () => {
      if (isStale()) {
        cancel();
        return;
      }
      video.play().catch(() => {});
      finish("[Player] Native recovery successful.");
    };
    video.addEventListener("seeked", onSeeked, { once: true });
    try {
      video.currentTime = currentTime;
    } catch (err) {
      fail("[Player] Native recovery seek error: " + (err && err.message ? err.message : err));
      return;
    }
    seekTimer = setTimeout(() => {
      if (isStale() || !window.isNativeRecovering) {
        cancel();
        return;
      }
      video.play().catch(() => {});
      finish("[Player] Native recovery successful (seek timeout).");
    }, 2000);
  };

  try {
    const recoveryUrl = new URL(sourceUrl, window.location.href);
    recoveryUrl.searchParams.set("_r", String(now));
    video.dataset.recoverySrc = recoveryUrl.href;

    console.log("[Player] Triggering native recovery at:", currentTime.toFixed(2));

    await abortVideoLoad(video);
    if (isStale()) {
      cancel();
      return;
    }

    video.addEventListener("loadedmetadata", onLoaded, { once: true });
    video.addEventListener("error", onError, { once: true });
    metadataTimer = setTimeout(() => {
      if (isStale()) {
        cancel();
        return;
      }
      fail("[Player] Native recovery timed out waiting for metadata.");
    }, 15000);

    video.src = recoveryUrl.href;
    video.load();
  } catch (err) {
    fail("[Player] Native recovery setup error: " + (err && err.message ? err.message : err));
  }
}

class VodBufferController {
  constructor(videoElement) {
    this.video = videoElement;
    this.checkInterval = null;
    this.lastTime = 0;
    this.stuckDuration = 0;
    this.CHECK_INTERVAL_MS = 250;
  }

  start() {
    this.lastTime = this.video.currentTime;
    this.stuckDuration = 0;
    if (this.checkInterval && typeof clearInterval === "function")
      clearInterval(this.checkInterval);
    if (typeof setInterval === "function") {
      this.checkInterval = setInterval(() => this.checkBuffer(), this.CHECK_INTERVAL_MS);
    }
  }

  stop() {
    if (this.checkInterval) {
      clearInterval(this.checkInterval);
      this.checkInterval = null;
    }
  }

  checkBuffer() {
    if (this.video.readyState < 2) {
      this.stuckDuration = 0;
      return;
    }

    if (this.video.paused || this.video.ended) {
      this.stuckDuration = 0;
      this.lastTime = this.video.currentTime;
      return;
    }

    const currentTime = this.video.currentTime;

    // Detect if playhead is stuck (not advancing)
    if (Math.abs(currentTime - this.lastTime) < 0.01) {
      this.stuckDuration += this.CHECK_INTERVAL_MS;

      // If stuck for a long time, trigger recovery (skip while another recovery is active).
      if (this.stuckDuration >= 15000) {
        if (window.isNativeRecovering || this.video.error) {
          return;
        }
        console.warn(
          `[BufferControl] Playback stalled for ${this.stuckDuration / 1000}s. Triggering recovery.`
        );
        this.stuckDuration = 0;

        if (window.vodManager) {
          window.vodManager.reconnect();
        } else if (!window.hls) {
          triggerNativeRecovery(this.video);
        }
      }
    } else {
      this.stuckDuration = 0;
      this.lastTime = currentTime;
    }
  }
}

function showAutoplayOverlay(video) {
  const overlay = document.getElementById("autoplay-overlay");
  const btn = document.getElementById("autoplay-unlock-btn");
  if (!overlay || !btn) return;

  overlay.inert = false;
  overlay.classList.remove("hidden", "opacity-0", "pointer-events-none");
  overlay.classList.add("flex", "backdrop-blur-xs", "opacity-100", "pointer-events-auto");

  btn.onclick = (e) => {
    e.stopPropagation();
    overlay.inert = true;
    overlay.classList.add("hidden", "opacity-0", "pointer-events-none");
    overlay.classList.remove("flex", "backdrop-blur-xs", "opacity-100", "pointer-events-auto");
    video.play().catch((err) => console.error("[Player] Manual play failed:", err));
  };
}

function buildWatchHistoryPayload(video, completedOverride) {
  if (window.is_live || !window.current_vid || !video) return null;
  const meta = window.video_meta || {};
  const vid = String(window.current_vid);
  const idx = Number.isFinite(Number(window.idx)) ? Math.max(0, Math.floor(Number(window.idx))) : 0;
  const duration =
    Number.isFinite(video.duration) && video.duration > 0
      ? video.duration
      : Number(meta.duration) || 0;
  const position =
    Number.isFinite(video.currentTime) && video.currentTime >= 0 ? video.currentTime : 0;
  const completed = Boolean(completedOverride) || Boolean(video.ended);
  if (!completed && position < 1) return null;
  return {
    vid,
    idx,
    title: meta.title || document.title.replace(/\s*-\s*MikuInvidious\s*$/, "") || vid,
    author: meta.author || "",
    authorId: meta.authorId || "",
    partTitle: meta.partTitle || "",
    duration,
    position: completed && duration > 0 ? duration : position,
    completed,
    isLive: false,
  };
}

function saveWatchProgress(video, completedOverride) {
  const H = window.MikuWatchHistory;
  if (!H || window.is_live) return;
  const payload = buildWatchHistoryPayload(video, completedOverride);
  if (!payload) return;
  H.saveProgress(payload).catch(() => {});
}

function setupWatchHistoryAndResume(video) {
  if (typeof window._mikuHistoryCleanup === "function") {
    window._mikuHistoryCleanup();
    window._mikuHistoryCleanup = null;
  }
  const H = window.MikuWatchHistory;
  if (window.is_live || !H || !window.current_vid || !video) return;

  const flushProgress = () => {
    if (window._mikuBfcacheHidden) return;
    saveWatchProgress(video, false);
  };
  let cancelled = false;
  let onResumeMeta = null;
  window.addEventListener("pagehide", flushProgress);
  window._mikuHistoryCleanup = () => {
    cancelled = true;
    window.removeEventListener("pagehide", flushProgress);
    if (onResumeMeta) {
      video.removeEventListener("loadedmetadata", onResumeMeta);
      onResumeMeta = null;
    }
  };

  H.purgeExpired().catch(() => {});

  if (!H.isEnabled() || !H.isAutoResumeEnabled() || H.hasExplicitTimestamp()) return;

  const vid = String(window.current_vid);
  const idx = Number.isFinite(Number(window.idx)) ? Math.max(0, Math.floor(Number(window.idx))) : 0;
  const isCurrentSession = () => {
    if (cancelled) return false;
    const curVid = window.current_vid ? String(window.current_vid) : "";
    const curIdx = Number.isFinite(Number(window.idx))
      ? Math.max(0, Math.floor(Number(window.idx)))
      : 0;
    return curVid === vid && curIdx === idx;
  };

  H.getEntry(vid, idx)
    .then((entry) => {
      if (!isCurrentSession()) return;
      const initialDur =
        Number.isFinite(video.duration) && video.duration > 0
          ? video.duration
          : Number(window.video_meta?.duration) || 0;
      if (!H.shouldResume(entry, initialDur)) return;

      let applied = false;
      const applyResume = () => {
        if (applied || !isCurrentSession()) return;
        const actualDur =
          Number.isFinite(video.duration) && video.duration > 0 ? video.duration : initialDur;
        if (!H.shouldResume(entry, actualDur)) return;
        applied = true;
        try {
          video.currentTime = entry.position;
        } catch {
          return;
        }
        window.MikuPlayerUI?.showResumeToast(entry.position, () => {
          if (!isCurrentSession()) return;
          try {
            video.currentTime = 0;
          } catch {
            /* ignore */
          }
          const meta = window.video_meta || {};
          H.saveProgress({
            vid,
            idx,
            title: meta.title || entry.title,
            author: meta.author || entry.author,
            authorId: meta.authorId || entry.authorId,
            partTitle: meta.partTitle || entry.partTitle,
            duration: actualDur,
            position: 0,
            completed: false,
            isLive: false,
          }).catch(() => {});
        });
      };

      if (video.readyState >= 1) {
        applyResume();
      } else {
        onResumeMeta = () => {
          video.removeEventListener("loadedmetadata", onResumeMeta);
          onResumeMeta = null;
          applyResume();
        };
        video.addEventListener("loadedmetadata", onResumeMeta);
      }
    })
    .catch(() => {});
}

function parseStartTimeValue(raw) {
  if (raw == null) return null;
  const str = String(raw).trim();
  if (!str) return null;
  if (/^\d+$/.test(str)) {
    const n = parseInt(str, 10);
    return Number.isFinite(n) && n > 0 ? n : null;
  }
  const unitMatch = /^(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?$/i.exec(str);
  if (unitMatch && (unitMatch[1] || unitMatch[2] || unitMatch[3])) {
    const h = unitMatch[1] ? parseInt(unitMatch[1], 10) : 0;
    const m = unitMatch[2] ? parseInt(unitMatch[2], 10) : 0;
    const s = unitMatch[3] ? parseInt(unitMatch[3], 10) : 0;
    const total = h * 3600 + m * 60 + s;
    return Number.isFinite(total) && total > 0 ? total : null;
  }
  return null;
}

function getInitialStartTime(loc) {
  if (!loc) return null;
  try {
    const params = new URLSearchParams(loc.search || "");
    for (const key of ["t", "start"]) {
      if (params.has(key)) {
        const parsed = parseStartTimeValue(params.get(key));
        if (parsed !== null) return parsed;
      }
    }
    const rawHash = String(loc.hash || "").replace(/^#/, "");
    if (rawHash) {
      for (const part of rawHash.split("&")) {
        const m = /^t=(.+)$/i.exec(part);
        if (m) {
          const parsed = parseStartTimeValue(decodeURIComponent(m[1]));
          if (parsed !== null) return parsed;
        }
      }
    }
  } catch {
    return null;
  }
  return null;
}

function clampSeekTime(seconds, duration) {
  const t = Number(seconds);
  if (!Number.isFinite(t) || t <= 0) return null;
  const dur = Number(duration);
  if (Number.isFinite(dur) && dur > 0) {
    if (t >= dur) {
      return dur > 0.5 ? dur - 0.5 : 0;
    }
  }
  return t;
}

function scheduleInitialSeek(video, targetSeconds) {
  if (!video || !Number.isFinite(targetSeconds) || targetSeconds <= 0) return;
  if (video._initialStartSeekScheduled) return;
  video._initialStartSeekScheduled = true;
  let applied = false;
  const applyOnce = () => {
    if (applied) return;
    applied = true;
    const clamped = clampSeekTime(targetSeconds, video.duration);
    if (clamped == null) return;
    try {
      video.currentTime = clamped;
    } catch (e) {
      console.warn("[Player] Could not apply initial seek:", e);
    }
  };
  if (video.readyState >= 1) {
    applyOnce();
  } else {
    video.addEventListener("loadedmetadata", applyOnce, { once: true });
  }
}

async function initMikuPlayer() {
  const video = document.getElementById("player");
  const danmakuContainer = document.getElementById("danmaku-container");
  const controller = document.getElementById("miku-player");

  if (!video) return;

  destroyDanmaku();

  if (!window.is_live && !video._zeroSeekClamped) {
    try {
      const protoDesc = Object.getOwnPropertyDescriptor(HTMLMediaElement.prototype, "currentTime");
      if (protoDesc && typeof protoDesc.set === "function") {
        Object.defineProperty(video, "currentTime", {
          get() {
            return protoDesc.get.call(this);
          },
          set(v) {
            const t = Number(v);
            protoDesc.set.call(this, t <= 0 && Number(this.duration) > 1 ? 0.1 : v);
          },
          configurable: true,
        });
        video._zeroSeekClamped = true;
      }
    } catch (e) {
      console.warn("[Player] Could not install zero-seek clamp:", e);
    }
  }

  if (!window.is_live && !video._playReplayWrapped) {
    const origPlay = video.play;
    video.play = function () {
      if (this.ended || (this.duration > 1 && this.currentTime >= this.duration)) {
        this.currentTime = 0;
      }
      return origPlay.apply(this, arguments);
    };
    video._playReplayWrapped = true;
  }

  window._mikuNativeReconnectCount = 0;
  if (controller && window.MikuPlayerUI && typeof window.MikuPlayerUI.mount === "function") {
    window.MikuPlayerUI.mount(controller, video, {
      isLive: Boolean(window.is_live),
      isAudio: Boolean(window.is_audio),
      onSaveProgress: (completed) => saveWatchProgress(video, completed),
    });
    window.MikuPlayerUI.setStatsProvider?.(() => collectPlayerDiagnostics(video));
  }

  if (!window.is_live) {
    setupWatchHistoryAndResume(video);
  }

  if (window.is_audio && controller && window.media_meta) {
    const titleEl = controller.querySelector("[data-audio-title]");
    if (titleEl && !titleEl.textContent.trim() && window.media_meta.title) {
      titleEl.textContent = window.media_meta.title;
    }
    const artistEl = controller.querySelector("[data-audio-artist]");
    if (artistEl && !artistEl.textContent.trim() && window.media_meta.artist) {
      artistEl.textContent = window.media_meta.artist;
    }
    const partEl = controller.querySelector("[data-audio-part]");
    const album = String(window.media_meta.album || "").trim();
    if (partEl && !partEl.textContent.trim() && album) {
      partEl.textContent = album;
      partEl.classList.remove("hidden");
      partEl.classList.add("inline-flex");
    }
  }

  setupMediaSession(video);
  if (window.vodBufferController) {
    window.vodBufferController.stop();
    window.vodBufferController = null;
  }

  // 1. Danmaku Setup (Using DOM engine for pixel perfection)
  if (!window.is_audio) {
    initDanmaku(video, danmakuContainer, controller);
  }

  // 2. Quality Selection Logic
  if (window.is_live) {
    setupLivePlayer(video);
  } else {
    let savedProgressiveSrc = null;
    if (!window.is_dash && !window.is_audio && Array.isArray(window.supported_src)) {
      const savedQn = getSavedQualityQn();
      if (savedQn != null) {
        savedProgressiveSrc = selectSavedSource(
          filterPlayableProgressiveSources(window.supported_src),
          savedQn
        );
        if (savedProgressiveSrc) {
          const targetUrl = buildProgressiveSourceUrl(savedProgressiveSrc);
          if (targetUrl && (!video.src || !video.src.endsWith(targetUrl))) {
            video.src = targetUrl;
          }
        }
      }
    }

    setupVodQuality(video);
    setupAutoNext(video);
    if (!window.is_progressive_audio && window.current_vid && typeof fetch === "function") {
      const timelineAudioParam = window.is_audio ? "?audio_only=1" : "";
      const timelineUrl = `/api/component/timeline/${encodeURIComponent(window.current_vid)}/${window.idx || 0}${timelineAudioParam}`;
      const prefetchedTimeline = claimWatchPrefetch(
        "timeline",
        window.current_vid,
        window.idx || 0,
        timelineUrl
      );
      const timelinePromise = prefetchedTimeline
        ? prefetchedTimeline.promise
        : fetch(timelineUrl).then((r) => (r.ok ? r.json() : null));
      timelinePromise
        .then((data) => {
          if (data) window.MikuPlayerUI?.setTimelineData(data);
        })
        .catch(() => {});
    }

    const bfcacheVodUrl =
      typeof window._mikuBfcacheVodUrl === "string" && window._mikuBfcacheVodUrl
        ? window._mikuBfcacheVodUrl
        : null;
    window._mikuBfcacheVodUrl = null;
    if (bfcacheVodUrl && !video.src) {
      video.src = bfcacheVodUrl;
    }

    const currentSrc = video.src;
    const flvSrc = window.supported_src?.find((s) => s.ext === ".flv");
    const bfcacheResumeTime =
      Number.isFinite(window._mikuBfcacheResumeTime) && window._mikuBfcacheResumeTime > 0
        ? window._mikuBfcacheResumeTime
        : null;
    window._mikuBfcacheResumeTime = null;
    const initialStartTime = getInitialStartTime(window.location) ?? bfcacheResumeTime;

    if (window.dashManager) {
      try {
        window.dashManager.destroy?.();
      } catch {
        /* ignore */
      }
      window.dashManager = null;
    }
    if (window.vodManager) {
      try {
        window.vodManager.destroy?.();
      } catch {
        /* ignore */
      }
      window.vodManager = null;
    }

    const initGen = (window._mikuPlayerBootstrapGen = (window._mikuPlayerBootstrapGen || 0) + 1);
    if (window.is_dash && window.dash_url) {
      const manager = new DashPlayerManager(video, window.dash_url, initialStartTime);
      window.dashManager = manager;
      window.vodManager = null;
      if (typeof dashjs !== "undefined") {
        manager.init();
      } else {
        loadStreamingScript("dash")
          .then(() => {
            if (
              manager.destroyed ||
              window._mikuBfcacheHidden ||
              window.dashManager !== manager ||
              initGen !== window._mikuPlayerBootstrapGen
            ) {
              return;
            }
            manager.init();
          })
          .catch((err) => {
            console.error("[DashManager] Failed to load dash.js:", err);
            if (
              manager.destroyed ||
              window._mikuBfcacheHidden ||
              window.dashManager !== manager ||
              initGen !== window._mikuPlayerBootstrapGen
            ) {
              return;
            }
            manager.fallbackToNative();
          });
      }
    } else if (currentSrc.includes(".flv")) {
      if (canPlayFlvProgressive()) {
        launchProgressivePlayback(
          video,
          { source: null, url: currentSrc, isFlv: true, fromSaved: false },
          {
            sources: window.supported_src || [],
            initGen,
            resumeTime: initialStartTime || 0,
            autoplay: true,
            loadMedia: false,
          }
        );
      } else {
        const mp4Selection = selectProgressiveSource(window.supported_src || [], {
          preferSaved: true,
        });
        if (mp4Selection) {
          launchProgressivePlayback(video, mp4Selection, {
            sources: window.supported_src || [],
            initGen,
            resumeTime: initialStartTime || 0,
            autoplay: true,
            loadMedia: false,
          });
        } else {
          showNativeRetryOverlay(video);
        }
      }
    } else if (
      !savedProgressiveSrc &&
      flvSrc &&
      !video._flvFallbackTried &&
      canPlayFlvProgressive()
    ) {
      video._flvFallbackTried = true;
      const flvUrl = `/proxy/video/${window.current_vid}_${window.idx}_${flvSrc.quality}.flv`;
      const playNativeFallback = () => {
        attachNativeErrorRecovery(video);
        scheduleInitialSeek(video, initialStartTime);
        video.play().catch((error) => {
          if (error.name === "NotAllowedError") {
            showAutoplayOverlay(video);
          }
        });
      };
      bootstrapVodMpegts(video, flvUrl, {
        initGen,
        onBeforeInit: () => {
          console.log("[Player] Preferring FLV over MP4 to avoid H264 decode issues:", flvUrl);
          video.src = flvUrl;
        },
        onReady: () => {
          scheduleInitialSeek(video, initialStartTime);
        },
        onFallback: playNativeFallback,
      });
    } else {
      scheduleInitialSeek(video, initialStartTime);
      video.play().catch((error) => {
        if (error.name === "NotAllowedError") {
          showAutoplayOverlay(video);
        }
      });
    }
  }

  // 2.5. Buffer Controller for VOD (FLV, and progressive MP4). DASH manages its own buffer via dash.js.
  if (window.vodBufferController) {
    try {
      window.vodBufferController.stop?.();
    } catch {
      /* ignore */
    }
    window.vodBufferController = null;
  }
  if (!window.is_live && !window.is_dash) {
    window.vodBufferController = new VodBufferController(video);
    window.vodBufferController.start();
  }

  // 3. UI Events
  const dmBtn = document.getElementById("danmaku-toggle");
  if (dmBtn) {
    dmBtn.onclick = (e) => {
      e.stopPropagation();
      toggleDanmaku();
    };
  }

  // 4. Global Error Recovery for Native Player (MP4/Progressive)
  if (!window.is_live && !window.vodManager && !window.hls && !window.dashManager) {
    attachNativeErrorRecovery(video);
  }
}

function bootstrapVodMpegts(video, streamUrl, options = {}) {
  const { initGen, autoplay = true, onBeforeInit, onReady, onFallback } = options;
  const manager = new VodStreamManager(video, streamUrl);
  window.vodManager = manager;
  const isStale = () =>
    manager.destroyed ||
    window._mikuBfcacheHidden ||
    window.vodManager !== manager ||
    (initGen !== undefined && initGen !== window._mikuPlayerBootstrapGen);
  const startManager = () => {
    if (typeof onBeforeInit === "function") onBeforeInit(manager);
    manager.init({ autoplay });
    if (typeof onReady === "function") onReady(manager);
  };

  if (typeof mpegts !== "undefined") {
    if (mpegts.isSupported()) {
      startManager();
    } else {
      window.vodManager = null;
      if (typeof onFallback === "function") onFallback();
    }
    return manager;
  }

  loadStreamingScript("mpegts")
    .then(() => {
      if (isStale()) return;
      if (typeof mpegts === "undefined" || !mpegts.isSupported()) {
        window.vodManager = null;
        if (typeof onFallback === "function") onFallback();
        return;
      }
      startManager();
    })
    .catch((err) => {
      console.error("[VodManager] Failed to load mpegts.js:", err);
      if (window.vodManager === manager) {
        window.vodManager = null;
      }
      if (
        manager.destroyed ||
        window._mikuBfcacheHidden ||
        (initGen !== undefined && initGen !== window._mikuPlayerBootstrapGen)
      ) {
        return;
      }
      if (typeof onFallback === "function") onFallback();
    });
  return manager;
}

function attachNativeErrorRecovery(video) {
  if (!video) return;
  video.onerror = () => {
    if (window.is_live || window.vodManager || window.hls || window.dashManager) return;
    const err = video.error;
    if (!err || window.isNativeRecovering) return;

    console.warn("[Player] Native video error:", err.code, err.message);

    if (err.code === 2 || err.code === 3 || err.code === 4) {
      triggerNativeRecovery(video);
    }
  };
}

function claimWatchPrefetch(kind, vid, idx, url) {
  if (typeof window === "undefined" || !vid || !url) return null;
  const map = window._mikuWatchPrefetch?.[kind];
  if (!(map instanceof Map)) return null;
  const entryKey = `${String(vid)}:${Number(idx) || 0}:${url}`;
  const entry = map.get(entryKey);
  if (!entry) return null;
  map.delete(entryKey);
  if (entry.controller?.signal?.aborted) return null;
  return entry;
}

let danmakuFetchController = null;
let danmakuListenerController = null;
let danmakuResizeObserver = null;
let danmakuResizeScheduler = null;
let danmakuFullscreenTimer = null;
let danmakuSettingsUnsub = null;
let danmakuGeneration = 0;
let ensureDanmakuMountedFn = null;

function destroyDanmaku() {
  danmakuGeneration += 1;
  ensureDanmakuMountedFn = null;
  if (typeof danmakuSettingsUnsub === "function") {
    danmakuSettingsUnsub();
    danmakuSettingsUnsub = null;
  }
  if (danmakuFetchController) {
    danmakuFetchController.abort();
    danmakuFetchController = null;
  }
  if (danmakuListenerController) {
    danmakuListenerController.abort();
    danmakuListenerController = null;
  }
  if (danmakuFullscreenTimer) {
    clearTimeout(danmakuFullscreenTimer);
    danmakuFullscreenTimer = null;
  }
  if (danmakuResizeObserver) {
    danmakuResizeObserver.disconnect();
    danmakuResizeObserver = null;
  }
  if (danmakuResizeScheduler) {
    danmakuResizeScheduler.cancel();
    danmakuResizeScheduler = null;
  }
  if (window.dm) {
    if (typeof window.dm.destroy === "function") {
      window.dm.destroy();
    }
    window.dm = null;
  }
  window.MikuPlayerUI?.setDanmakuData?.([], []);
}

function initDanmaku(video, container, controller) {
  destroyDanmaku();
  if (!container || !video || !controller) return;

  const generation = danmakuGeneration;
  let rawDanmakuComments = [];
  let danmakuDataLoaded = false;
  let mountPromise = null;
  let listenersBound = false;
  let cachedFilteredComments = null;
  let lastHistogramDuration = null;

  const loadDanmakuScript = () => {
    if (typeof Danmaku !== "undefined") return Promise.resolve();
    const url = window.helpers.versionedUrl("/static/danmakujs/danmaku.min.js");
    return window.helpers.loadScript("danmaku", url, {
      async: true,
      isReady: () => typeof Danmaku !== "undefined",
      notReadyMessage: "Danmaku library loaded without registering global",
      loadErrorMessage: `Failed to load ${url}`,
    });
  };

  const getSettings = () =>
    window.MikuPlayerUI?.getDanmakuSettings?.() || {
      enabled: playerStorageGet(DANMAKU_STORAGE_KEY) !== "0",
      opacity: 100,
      area: 100,
      speed: "normal",
      size: "0.8",
      types: { scrolling: true, top: true, bottom: true, colored: true },
      keywords: [],
    };

  const isDanmakuEnabled = () => {
    if (typeof window.helpers?.isDanmakuEnabled === "function") {
      return window.helpers.isDanmakuEnabled();
    }
    const savedLegacy = playerStorageGet(DANMAKU_STORAGE_KEY);
    if (savedLegacy === "0") return false;
    if (savedLegacy === "1") return true;
    return getSettings().enabled !== false;
  };

  const getSpeedPx = (speedKey) => window.MikuPlayerUI?.getDanmakuSpeedPx?.(speedKey) || 144;

  const shouldShow = (comment, cfg) => {
    if (typeof window.MikuPlayerUI?.shouldShowDanmakuComment === "function") {
      return window.MikuPlayerUI.shouldShowDanmakuComment(comment, cfg);
    }
    return true;
  };

  const normalizeDanmakuMode = (mode) =>
    typeof mode === "string" && /^(ltr|top|bottom)$/i.test(mode) ? mode.toLowerCase() : "rtl";

  const prepareDanmakuComments = (rawList, cfg) => {
    const all = [];
    for (let i = 0; i < rawList.length; i++) {
      const c = rawList[i];
      all.push({
        text: c.text,
        mode: normalizeDanmakuMode(c.mode),
        time: c.time,
        style: c.style && typeof c.style === "object" ? { ...c.style } : undefined,
      });
    }
    all.sort(
      (a, b) =>
        (typeof a.time === "number" ? a.time : 0) - (typeof b.time === "number" ? b.time : 0)
    );
    const filtered = [];
    for (let i = 0; i < all.length; i++) {
      const c = all[i];
      if (shouldShow(c, cfg)) {
        filtered.push(c);
      }
    }
    return { all, filtered };
  };

  const computeDanmakuHistogram = (comments, duration) => {
    if (!Array.isArray(comments) || comments.length === 0) return [];
    let dur = Number(duration);
    if (!Number.isFinite(dur) || dur <= 0) {
      let maxT = 0;
      for (let i = 0; i < comments.length; i++) {
        const t = Number(comments[i].time) || 0;
        if (t > maxT) maxT = t;
      }
      dur = maxT > 0 ? maxT : 60;
    }
    const buckets = Math.max(60, Math.min(100, Math.round(dur / 10) || 80));
    const hist = new Array(buckets).fill(0);
    for (let i = 0; i < comments.length; i++) {
      const t = Number(comments[i].time);
      if (!Number.isFinite(t) || t < 0) continue;
      const idx = Math.min(buckets - 1, Math.max(0, Math.floor((t / dur) * buckets)));
      hist[idx]++;
    }
    return hist;
  };

  const publishDanmakuData = (cfg, prefiltered, options) => {
    if (window.is_live) return;
    const durationOnly = Boolean(options?.durationOnly);
    const rawDur = Number(video.duration);
    const durKey = Number.isFinite(rawDur) && rawDur > 0 ? rawDur : null;
    if (durationOnly && Array.isArray(cachedFilteredComments) && durKey === lastHistogramDuration) {
      return;
    }
    let filtered = prefiltered;
    if (!Array.isArray(filtered)) {
      if (durationOnly && Array.isArray(cachedFilteredComments)) {
        filtered = cachedFilteredComments;
      } else {
        const source = Array.isArray(window.dm?._mikuAllComments)
          ? window.dm._mikuAllComments
          : prepareDanmakuComments(rawDanmakuComments, cfg).all;
        filtered = source.filter((c) => shouldShow(c, cfg));
      }
    }
    cachedFilteredComments = filtered;
    lastHistogramDuration = durKey;
    const hist = computeDanmakuHistogram(filtered, video.duration);
    window.MikuPlayerUI?.setDanmakuData?.(filtered, hist);
  };

  const applyOpacity = (cfg) => {
    const nextOpacity = String(cfg.opacity / 100);
    if (container.style.opacity !== nextOpacity) {
      container.style.opacity = nextOpacity;
    }
  };

  let lastLayoutWidth = null;
  let lastLayoutHeight = null;
  let lastLayoutArea = null;

  const updateSize = () => {
    if (generation !== danmakuGeneration || !window.dm || !video || !container) return;

    const rect = controller.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return;

    const cfg = getSettings();
    const width = Math.round(rect.width);
    const height = Math.round(rect.height);
    const area = cfg.area;
    if (width === lastLayoutWidth && height === lastLayoutHeight && area === lastLayoutArea) {
      return;
    }
    lastLayoutWidth = width;
    lastLayoutHeight = height;
    lastLayoutArea = area;

    Object.assign(container.style, {
      width: "100%",
      height: area + "%",
      left: "0",
      top: "0",
    });

    window.dm.resize();
  };

  const runUpdateSize = window.helpers.createRafScheduler(updateSize);
  danmakuResizeScheduler = runUpdateSize;
  const scheduleUpdateSize = () => {
    if (generation !== danmakuGeneration) return;
    runUpdateSize();
  };

  const mountDanmakuInstance = (cfg) => {
    if (generation !== danmakuGeneration) return;
    if (window.dm && typeof window.dm.destroy === "function") {
      window.dm.destroy();
      window.dm = null;
    }
    cachedFilteredComments = null;
    lastHistogramDuration = null;

    const prepared = window.is_live
      ? { all: null, filtered: [] }
      : prepareDanmakuComments(rawDanmakuComments, cfg);
    window.dm = new Danmaku({
      container: container,
      media: video,
      comments: prepared.filtered,
      engine: "dom",
      speed: getSpeedPx(cfg.speed),
    });
    if (prepared.all) {
      window.dm._mikuAllComments = prepared.all;
      publishDanmakuData(cfg, prepared.filtered);
    }

    const danmakuEnabled =
      typeof window.dm_status === "boolean" ? window.dm_status : isDanmakuEnabled();
    window.dm_status = danmakuEnabled;
    applyOpacity(cfg);
    if (typeof window.MikuPlayerUI?.applyDanmakuPreferences === "function") {
      window.MikuPlayerUI.applyDanmakuPreferences(window.dm, cfg, "mount");
    } else {
      window.MikuPlayerUI?.applyDanmakuScale?.(window.dm);
    }
    window.MikuPlayerUI?.setDanmakuActive?.(window.dm_status);

    if (!window.dm_status) {
      window.dm.hide();
    } else if (!video.paused) {
      window.dm.show();
    }

    lastLayoutWidth = null;
    lastLayoutHeight = null;
    lastLayoutArea = null;
    updateSize();
  };

  const startDanmaku = (ds) => {
    if (generation !== danmakuGeneration || window.dm_status !== true) return;
    rawDanmakuComments = Array.isArray(ds) ? ds : [];
    const initialCfg = getSettings();
    mountDanmakuInstance(initialCfg);

    if (!listenersBound) {
      listenersBound = true;
      const listenerAc = new AbortController();
      danmakuListenerController = listenerAc;
      const { signal } = listenerAc;

      if (typeof ResizeObserver === "function") {
        const ro = new ResizeObserver(scheduleUpdateSize);
        ro.observe(controller);
        danmakuResizeObserver = ro;
      } else {
        window.addEventListener("resize", scheduleUpdateSize, { signal });
      }

      video.addEventListener(
        "loadedmetadata",
        () => {
          scheduleUpdateSize();
          publishDanmakuData(getSettings(), null, { durationOnly: true });
        },
        { signal }
      );
      video.addEventListener(
        "durationchange",
        () => {
          publishDanmakuData(getSettings(), null, { durationOnly: true });
        },
        { signal }
      );
      video.addEventListener("resize", scheduleUpdateSize, { signal });

      const onFullscreenChange = () => {
        scheduleUpdateSize();
        if (danmakuFullscreenTimer) clearTimeout(danmakuFullscreenTimer);
        danmakuFullscreenTimer = setTimeout(() => {
          danmakuFullscreenTimer = null;
          scheduleUpdateSize();
        }, 100);
      };

      ["fullscreenchange", "webkitfullscreenchange"].forEach((evt) => {
        document.addEventListener(evt, onFullscreenChange, { signal });
      });

      signal.addEventListener(
        "abort",
        () => {
          runUpdateSize.cancel();
          cachedFilteredComments = null;
          lastHistogramDuration = null;
        },
        { once: true }
      );
    }
  };

  const ensureDanmakuMounted = () => {
    if (generation !== danmakuGeneration || window.dm) {
      return Promise.resolve();
    }
    if (mountPromise) {
      return mountPromise;
    }

    const scriptPromise = loadDanmakuScript();
    let fetchAc = null;
    let dataPromise;
    const danmakuUrl = video?.dataset?.danmakuUrl;
    if (window.is_live || !danmakuUrl || danmakuDataLoaded) {
      dataPromise = Promise.resolve(rawDanmakuComments);
    } else {
      const prefetchedDanmaku = claimWatchPrefetch(
        "danmaku",
        window.current_vid,
        window.idx || 0,
        danmakuUrl
      );
      fetchAc = prefetchedDanmaku ? prefetchedDanmaku.controller || null : new AbortController();
      danmakuFetchController = fetchAc;
      const rawFetchPromise = prefetchedDanmaku
        ? prefetchedDanmaku.promise
        : fetch(danmakuUrl, { signal: fetchAc.signal }).then((r) => {
            if (!r.ok) throw new Error("Danmaku HTTP " + r.status);
            return r.json();
          });
      dataPromise = rawFetchPromise
        .then((ds) => {
          if (danmakuFetchController === fetchAc) danmakuFetchController = null;
          return Array.isArray(ds) ? ds : [];
        })
        .catch((err) => {
          if (danmakuFetchController === fetchAc) danmakuFetchController = null;
          if (
            err?.name === "AbortError" ||
            generation !== danmakuGeneration ||
            fetchAc?.signal?.aborted
          ) {
            throw err;
          }
          console.warn("Failed to load danmaku:", err);
          return [];
        });
    }

    const pending = Promise.all([scriptPromise, dataPromise])
      .then(([, ds]) => {
        if (mountPromise === pending) mountPromise = null;
        if (generation !== danmakuGeneration || fetchAc?.signal?.aborted) return;
        rawDanmakuComments = Array.isArray(ds) ? ds : [];
        danmakuDataLoaded = true;
        if (window.dm_status !== true) return;
        startDanmaku(rawDanmakuComments);
      })
      .catch((err) => {
        if (mountPromise === pending) mountPromise = null;
        if (
          err?.name === "AbortError" ||
          generation !== danmakuGeneration ||
          fetchAc?.signal?.aborted
        ) {
          return;
        }
        console.warn("Failed to load danmaku:", err);
      });
    mountPromise = pending;
    return pending;
  };

  ensureDanmakuMountedFn = ensureDanmakuMounted;

  window.dm_status = isDanmakuEnabled();
  window.MikuPlayerUI?.setDanmakuActive?.(window.dm_status);

  if (typeof danmakuSettingsUnsub === "function") {
    danmakuSettingsUnsub();
    danmakuSettingsUnsub = null;
  }
  danmakuSettingsUnsub =
    window.MikuPlayerUI?.onDanmakuSettingsChange?.((cfg, reason) => {
      if (generation !== danmakuGeneration) return;
      if (reason === "enabled") {
        if (cfg.enabled && !window.dm) {
          ensureDanmakuMounted();
        }
        return;
      }
      if (reason === "storage") {
        if (cfg.enabled !== window.dm_status) {
          window.dm_status = cfg.enabled;
          window.MikuPlayerUI?.setDanmakuActive?.(window.dm_status);
          if (window.dm_status) {
            if (window.dm) window.dm.show();
            else {
              ensureDanmakuMounted();
              return;
            }
          } else if (window.dm) {
            window.dm.hide();
          }
        }
        if (!window.dm) return;
        applyOpacity(cfg);
        window.dm.speed = getSpeedPx(cfg.speed);
        updateSize();
        publishDanmakuData(cfg);
        return;
      }
      if (!window.dm) return;
      if (reason === "opacity") {
        applyOpacity(cfg);
        return;
      }
      if (reason === "area") {
        updateSize();
        return;
      }
      if (reason === "speed") {
        window.dm.speed = getSpeedPx(cfg.speed);
        return;
      }
      if (reason === "size") {
        return;
      }
      if (reason === "filter" || reason === "reset") {
        publishDanmakuData(cfg);
        return;
      }
    }) || null;

  if (window.dm_status === true) {
    ensureDanmakuMounted();
  }
}

function mountLiveHlsPlayer(video, hlsUrl) {
  if (window._mikuHlsRecovery) {
    window._mikuHlsRecovery.destroy();
    window._mikuHlsRecovery = null;
  }
  if (typeof Hls !== "undefined" && Hls.isSupported()) {
    const hls = new Hls({
      enableWorker: true,
      lowLatencyMode: false,
      progressive: true,
      fetchSetup: (context, initParams) => {
        if (
          context.type === "manifest" ||
          context.type === "level" ||
          context.type === "audioTrack" ||
          context.type === "subtitleTrack"
        ) {
          initParams.cache = "no-store";
        }
        return new Request(context.url, initParams);
      },
      contentSteeringController: null,
      liveDurationInfinity: true,
      backBufferLength: 60,
      maxBufferLength: 30,
      maxMaxBufferLength: 60,
      liveSyncDuration: 3,
      liveMaxLatencyDuration: 6,
    });
    hls._mikuReconnectCount = 0;
    let hlsDestroyed = false;
    let pendingFatalType = null;

    const destroyHlsOnce = () => {
      if (hlsDestroyed) return;
      hlsDestroyed = true;
      try {
        hls.destroy();
      } catch {
        /* ignore */
      }
      if (window.hls === hls) {
        window.hls = null;
      }
    };

    const recovery = new StreamRecoveryController({
      video,
      isLive: true,
      maxAttempts: 5,
      shouldRetry: () => !hlsDestroyed && window.hls === hls,
      onRetry: () => {
        if (hlsDestroyed || window.hls !== hls) return;
        hls._mikuReconnectCount = (hls._mikuReconnectCount || 0) + 1;
        if (pendingFatalType === Hls.ErrorTypes.MEDIA_ERROR) {
          hls.recoverMediaError();
        } else {
          hls.startLoad();
        }
      },
      onExhausted: () => {
        destroyHlsOnce();
      },
      onManualRetry: () => {
        destroyHlsOnce();
        mountLiveHlsPlayer(video, hlsUrl);
      },
    });
    window._mikuHlsRecovery = recovery;

    hls.loadSource(hlsUrl);
    hls.attachMedia(video);
    window.hls = hls;

    hls.on(Hls.Events.MANIFEST_PARSED, () => {
      updateLiveQualityMenu(video, hls, true);
      video.play().catch(() => {});
    });

    hls.on(Hls.Events.ERROR, (event, data) => {
      if (!data || !data.fatal || hlsDestroyed) return;
      switch (data.type) {
        case Hls.ErrorTypes.NETWORK_ERROR:
          console.warn("[Player] Fatal HLS network error, attempting to recover...");
          pendingFatalType = Hls.ErrorTypes.NETWORK_ERROR;
          recovery.scheduleRetry();
          break;
        case Hls.ErrorTypes.MEDIA_ERROR:
          console.warn("[Player] Fatal HLS media error, attempting to recover...");
          pendingFatalType = Hls.ErrorTypes.MEDIA_ERROR;
          recovery.scheduleRetry();
          break;
        default:
          console.error("[Player] Unrecoverable HLS error:", data);
          destroyHlsOnce();
          recovery.failImmediately();
          break;
      }
    });

    hls.on(Hls.Events.LEVEL_SWITCHED, (event, data) => {
      if (!hls.autoLevelEnabled) return;
      if (!data || !Array.isArray(hls.levels)) return;
      const levelIdx = data.level;
      if (!Number.isInteger(levelIdx) || levelIdx < 0 || levelIdx >= hls.levels.length) return;
      const level = hls.levels[levelIdx];
      if (!level) return;
      const height = Number(level.height);
      const autoText =
        Number.isFinite(height) && height > 0
          ? I18n.t("Auto (%(height)sp)", { height })
          : I18n.t("Auto");
      window.MikuPlayerUI?.syncLiveQuality(autoText);
    });
  } else if (
    typeof video.canPlayType === "function" &&
    video.canPlayType("application/vnd.apple.mpegurl")
  ) {
    clearPendingNativeHlsLoadedHandler(video);
    video.src = hlsUrl;
    window.MikuPlayerUI?.setupLiveMenu({ items: [] });
    const onNativeHlsLoaded = () => {
      if (pendingNativeHlsLoadedHandlers.get(video) === onNativeHlsLoaded) {
        pendingNativeHlsLoadedHandlers.delete(video);
      }
      video.removeEventListener("loadedmetadata", onNativeHlsLoaded);
      if (window._mikuBfcacheHidden) return;
      video.play().catch(() => {});
    };
    pendingNativeHlsLoadedHandlers.set(video, onNativeHlsLoaded);
    video.addEventListener("loadedmetadata", onNativeHlsLoaded, { once: true });
  }
}

const pendingNativeHlsLoadedHandlers = new WeakMap();

function clearPendingNativeHlsLoadedHandler(video) {
  if (!video) return;
  const prev = pendingNativeHlsLoadedHandlers.get(video);
  if (prev) {
    video.removeEventListener("loadedmetadata", prev);
    pendingNativeHlsLoadedHandlers.delete(video);
  }
}

function setupLivePlayer(video) {
  if (window.isSettingUp) return;
  window.isSettingUp = true;
  try {
    const setupGen = (window._mikuLiveSetupGen = (window._mikuLiveSetupGen || 0) + 1);

    // Get the first supported source to check format. The server owns the
    // format decision (window.live_format); URL sniffing is only a fallback
    // for Bilibili master URLs, which don't always carry an .m3u8 suffix.
    const firstSrc = window.supported_src && window.supported_src[0];
    const liveUrl = firstSrc
      ? `/proxy/live/${window.current_vid}_${firstSrc.quality}`
      : `/proxy/live/${window.current_vid}`;
    const isHls =
      window.live_format === "hls" || (firstSrc && firstSrc.url && firstSrc.url.includes(".m3u8"));

    // Clean up any existing players
    if (window._mikuHlsRecovery) {
      try {
        window._mikuHlsRecovery.destroy?.();
      } catch {
        /* ignore */
      }
      window._mikuHlsRecovery = null;
    }
    if (window.hls) {
      try {
        window.hls.destroy?.();
      } catch {
        /* ignore */
      }
      window.hls = null;
    }
    if (window.liveManager) {
      try {
        window.liveManager.destroy?.();
      } catch {
        /* ignore */
      }
      window.liveManager = null;
    }

    if (isHls) {
      const hlsUrl = `${liveUrl}${liveUrl.includes("?") ? "&" : "?"}format=hls`;
      if (typeof Hls !== "undefined") {
        mountLiveHlsPlayer(video, hlsUrl);
      } else {
        loadStreamingScript("hls")
          .then(() => {
            const activeVideo =
              typeof document !== "undefined" ? document.getElementById("player") : null;
            if (
              window._mikuBfcacheHidden ||
              setupGen !== window._mikuLiveSetupGen ||
              !window.is_live ||
              video.isConnected === false ||
              (activeVideo && activeVideo !== video)
            ) {
              return;
            }
            mountLiveHlsPlayer(video, hlsUrl);
          })
          .catch((err) => {
            console.error("[Player] Failed to load hls.js:", err);
            const activeVideo =
              typeof document !== "undefined" ? document.getElementById("player") : null;
            if (
              window._mikuBfcacheHidden ||
              setupGen !== window._mikuLiveSetupGen ||
              !window.is_live ||
              video.isConnected === false ||
              (activeVideo && activeVideo !== video)
            ) {
              return;
            }
            mountLiveHlsPlayer(video, hlsUrl);
          });
      }
    } else {
      const flvUrl = `${liveUrl}${liveUrl.includes("?") ? "&" : "?"}format=flv`;
      if (typeof mpegts !== "undefined") {
        mountLiveFlvPlayer(video, flvUrl);
      } else if (hasMediaSourceSupport()) {
        loadStreamingScript("mpegts")
          .then(() => {
            const activeVideo =
              typeof document !== "undefined" ? document.getElementById("player") : null;
            if (
              window._mikuBfcacheHidden ||
              setupGen !== window._mikuLiveSetupGen ||
              !window.is_live ||
              video.isConnected === false ||
              (activeVideo && activeVideo !== video)
            ) {
              return;
            }
            mountLiveFlvPlayer(video, flvUrl);
          })
          .catch((err) => {
            console.error("[Player] Failed to load mpegts.js:", err);
          });
      }
    }
  } finally {
    window.isSettingUp = false;
  }
}

function mountLiveFlvPlayer(video, flvUrl) {
  if (typeof mpegts === "undefined" || !mpegts.isSupported()) return;
  window.liveManager = new LiveStreamManager(video, flvUrl);
  window.liveManager.init();
  updateLiveQualityMenu(video, null, false);
}

function formatHlsLiveLevelLabel(level) {
  const parts = [];
  if (level.height) parts.push(`${level.height}p`);
  const display = level.attrs && level.attrs["BILI-DISPLAY"];
  if (display) {
    parts.push(display);
  } else if (level.bitrate) {
    parts.push(`${(level.bitrate / 1e6).toFixed(1)}M`);
  }
  const rawPathway =
    level.pathwayId ||
    (level.attrs && level.attrs["PATHWAY-ID"]) ||
    (Array.isArray(level.url) ? level.url[0] : level.url) ||
    "";
  let pathwayLabel = "";
  if (rawPathway) {
    try {
      const host = new URL(rawPathway).hostname;
      pathwayLabel = host.split(".")[0] || host;
    } catch {
      pathwayLabel = rawPathway;
    }
  }
  const base = parts.join(" ") || `${level.height || 0}p`;
  return pathwayLabel ? `${base} · ${pathwayLabel}` : base;
}

function updateLiveQualityMenu(video, hls, isHls) {
  if (!window.supported_src) return;

  if (isHls && hls) {
    const items = [
      {
        label: I18n.t("Auto"),
        value: -1,
        active: hls.currentLevel === -1,
      },
      ...hls.levels
        .map((level, index) => ({ level, index }))
        .reverse()
        .map(({ level, index }) => ({
          label: formatHlsLiveLevelLabel(level),
          value: index,
          active: hls.currentLevel === index,
        })),
    ];
    window.MikuPlayerUI?.setupLiveMenu({
      items,
      onSelect: (item) => {
        if (window._mikuHlsRecovery) {
          window._mikuHlsRecovery.clear();
        }
        hls.currentLevel = Number(item.value);
      },
    });
  } else {
    const firstSrc = window.supported_src[0];
    const items = window.supported_src.map((src) => {
      const active = Boolean(
        (window.liveManager && window.liveManager.url.includes(`_${src.quality}`)) ||
        (!window.liveManager &&
          (video.src.includes(`_${src.quality}`) ||
            (firstSrc && src.quality === firstSrc.quality && !video.src.includes("_"))))
      );
      return {
        label: src.new_description,
        value: src.quality,
        active,
        src,
      };
    });
    window.MikuPlayerUI?.setupLiveMenu({
      items,
      onSelect: (item) => {
        const src = item.src;
        if (!src) return;
        const newUrl = `/proxy/live/${window.current_vid}_${src.quality}?format=flv`;
        if (window.liveManager) {
          console.log("[Player] Switching live quality to:", src.new_description);
          window.liveManager.destroy();
          window.liveManager = new LiveStreamManager(video, newUrl);
          window.liveManager.init();
        } else {
          video.src = newUrl;
          video.load();
          video.play().catch(() => {});
        }
      },
    });
  }
}

const pendingVodQualityLoadedHandlers = new WeakMap();

function clearPendingVodQualityLoadedHandler(video) {
  if (!video) return;
  const prevOnLoaded = pendingVodQualityLoadedHandlers.get(video);
  if (prevOnLoaded) {
    video.removeEventListener("loadedmetadata", prevOnLoaded);
    pendingVodQualityLoadedHandlers.delete(video);
  }
}

function setupVodQuality(video) {
  if (!window.supported_src) return;
  clearPendingVodQualityLoadedHandler(video);
  const menuSources = window.is_dash
    ? window.supported_src
    : filterPlayableProgressiveSources(window.supported_src);
  window.MikuPlayerUI?.setupVodMenu({
    sources: menuSources,
    isDash: Boolean(window.is_dash),
    isAudio: Boolean(window.is_audio),
    onSelectVideo: (src) => {
      if (window.is_dash) {
        window.dashManager?.setQuality(src);
        return;
      }
      clearPendingVodQualityLoadedHandler(video);
      const chosenQn = parseInt(src?.quality, 10);
      if (Number.isFinite(chosenQn) && chosenQn > 0) {
        playerStorageSet(QUALITY_STORAGE_KEY, String(chosenQn));
      }
      const time = video.currentTime;
      const paused = video.paused;
      const ext = src.ext || "";
      const newUrl = buildProgressiveSourceUrl(src);
      if (window.vodManager) {
        window.vodManager.destroy();
        window.vodManager = null;
      }
      if (ext === ".flv") {
        launchProgressivePlayback(
          video,
          { source: src, url: newUrl, isFlv: true, fromSaved: false },
          {
            sources: window.supported_src || [],
            autoplay: !paused,
            loadMedia: false,
            onBeforeFlvInit: () => {
              video.src = newUrl;
            },
          }
        );
      } else {
        video.src = newUrl;
        attachNativeErrorRecovery(video);
      }
      const switchGen = window._mikuPlayerBootstrapGen || 0;
      const onLoaded = () => {
        if (pendingVodQualityLoadedHandlers.get(video) === onLoaded) {
          pendingVodQualityLoadedHandlers.delete(video);
        }
        video.removeEventListener("loadedmetadata", onLoaded);
        if (window._mikuBfcacheHidden || (window._mikuPlayerBootstrapGen || 0) !== switchGen) {
          return;
        }
        video.currentTime = time;
        if (!paused) video.play().catch(() => {});
      };
      pendingVodQualityLoadedHandlers.set(video, onLoaded);
      video.addEventListener("loadedmetadata", onLoaded);
    },
  });
}

function toggleDanmaku(forceEnabled) {
  const nextEnabled = typeof forceEnabled === "boolean" ? forceEnabled : !window.dm_status;
  window.dm_status = nextEnabled;
  if (window.dm) {
    if (nextEnabled) {
      window.dm.show();
    } else {
      window.dm.hide();
    }
  } else if (nextEnabled && typeof ensureDanmakuMountedFn === "function") {
    ensureDanmakuMountedFn();
  }
  playerStorageSet(DANMAKU_STORAGE_KEY, nextEnabled ? "1" : "0");
  if (typeof window.MikuPlayerUI?.setDanmakuEnabled === "function") {
    window.MikuPlayerUI.setDanmakuEnabled(nextEnabled, false);
  } else {
    window.MikuPlayerUI?.updateDanmakuSettings?.({ enabled: nextEnabled }, "enabled");
    window.MikuPlayerUI?.setDanmakuActive?.(nextEnabled);
  }
}

function getAdjacentTrackUrls() {
  const vid = String(window.current_vid || "");
  const isAudio = Boolean(window.is_audio);
  const queueAutoplayBtn = document.getElementById("watch-queue-autoplay");
  const colPanel = document.querySelector('[data-playlist-panel="collection"]');
  const atoEnabled = queueAutoplayBtn
    ? queueAutoplayBtn.getAttribute("aria-checked") === "true"
    : Boolean(window.ato);

  const buildQuery = (includeListen) => {
    const params = [];
    if (includeListen && isAudio) params.push("listen=1");
    if (atoEnabled) params.push("ato=1");
    return params.length ? `?${params.join("&")}` : "";
  };

  const totalPages = Number(window.total_pages) || 0;
  const idx = Number(window.idx) || 0;
  if (totalPages > 1 && vid) {
    const buildPartUrl = (targetIdx) => {
      if (vid.startsWith("am")) {
        return `/audio_list/${vid}:${targetIdx}${buildQuery(false)}`;
      }
      return `/video/${vid}:${targetIdx}${buildQuery(true)}`;
    };
    return {
      prevUrl: idx > 0 ? buildPartUrl(idx - 1) : null,
      nextUrl: idx + 1 < totalPages ? buildPartUrl(idx + 1) : null,
    };
  }

  const prevUrlBase = colPanel?.dataset?.prevUrl || "";
  const nextUrlBase = colPanel?.dataset?.nextUrl || "";
  if (prevUrlBase || nextUrlBase) {
    const qs = buildQuery(true);
    return {
      prevUrl: prevUrlBase ? `${prevUrlBase}${qs}` : null,
      nextUrl: nextUrlBase ? `${nextUrlBase}${qs}` : null,
    };
  }

  const prevBvid = colPanel?.dataset?.prevBvid || "";
  const nextBvid = colPanel?.dataset?.nextBvid || "";
  if (prevBvid || nextBvid) {
    const qs = buildQuery(true);
    return {
      prevUrl: prevBvid ? `/video/${prevBvid}${qs}` : null,
      nextUrl: nextBvid ? `/video/${nextBvid}${qs}` : null,
    };
  }

  return { prevUrl: null, nextUrl: null };
}

function setupMediaSession(video) {
  if (
    typeof navigator === "undefined" ||
    !("mediaSession" in navigator) ||
    !navigator.mediaSession
  ) {
    return;
  }
  const session = navigator.mediaSession;
  const isLive = Boolean(window.is_live);

  if (typeof window.MediaMetadata === "function") {
    const meta = window.media_meta || {};
    const title = meta.title || document.title || "";
    const artist = meta.artist || "";
    const album = meta.album || "";
    const artwork = [];
    if (meta.artwork) {
      try {
        const resolved = new URL(meta.artwork, window.location.origin).href;
        artwork.push({ src: resolved });
      } catch {
        artwork.push({ src: meta.artwork });
      }
    }
    try {
      session.metadata = new window.MediaMetadata({
        title,
        artist,
        album,
        artwork,
      });
    } catch {
      /* ignore unsupported metadata fields */
    }
  }

  const updatePositionState = () => {
    if (window.is_live || typeof session.setPositionState !== "function") return;
    const duration = video.duration;
    const position = video.currentTime;
    if (
      !Number.isFinite(duration) ||
      duration <= 0 ||
      !Number.isFinite(position) ||
      position < 0 ||
      position > duration
    ) {
      return;
    }
    const playbackRate =
      Number.isFinite(video.playbackRate) && video.playbackRate > 0 ? video.playbackRate : 1;
    try {
      session.setPositionState({ duration, playbackRate, position });
    } catch {
      /* ignore unsupported or out-of-range position state */
    }
  };

  const updatePlaybackState = () => {
    try {
      session.playbackState = video.paused ? "paused" : "playing";
    } catch {
      /* ignore */
    }
  };

  const setHandler = (action, handler) => {
    if (typeof session.setActionHandler !== "function") return;
    try {
      session.setActionHandler(action, handler);
    } catch {
      /* ignore unsupported action */
    }
  };

  setHandler("play", () => {
    const p = video.play();
    if (p && typeof p.catch === "function") p.catch(() => {});
  });
  setHandler("pause", () => {
    video.pause();
  });

  if (!isLive) {
    const seekByDelta = (delta) => {
      const duration = video.duration;
      if (!Number.isFinite(duration) || duration <= 0) return;
      const target = Math.min(duration, Math.max(0, (video.currentTime || 0) + delta));
      video.currentTime = target;
      updatePositionState();
    };
    setHandler("seekbackward", (details) => {
      const offset = Number(details?.seekOffset) || 10;
      seekByDelta(-offset);
    });
    setHandler("seekforward", (details) => {
      const offset = Number(details?.seekOffset) || 10;
      seekByDelta(offset);
    });
    setHandler("seekto", (details) => {
      if (!details || !Number.isFinite(details.seekTime)) return;
      const duration = video.duration;
      const target =
        Number.isFinite(duration) && duration > 0
          ? Math.min(duration, Math.max(0, details.seekTime))
          : Math.max(0, details.seekTime);
      if (details.fastSeek && typeof video.fastSeek === "function") {
        video.fastSeek(target);
      } else {
        video.currentTime = target;
      }
      updatePositionState();
    });
  } else {
    setHandler("seekbackward", null);
    setHandler("seekforward", null);
    setHandler("seekto", null);
  }

  const adjacent = getAdjacentTrackUrls();
  setHandler(
    "previoustrack",
    adjacent.prevUrl
      ? () => {
          const { prevUrl } = getAdjacentTrackUrls();
          if (prevUrl) window.location.href = prevUrl;
        }
      : null
  );
  setHandler(
    "nexttrack",
    adjacent.nextUrl
      ? () => {
          const { nextUrl } = getAdjacentTrackUrls();
          if (nextUrl) window.location.href = nextUrl;
        }
      : null
  );

  if (!video._mediaSessionBound) {
    video._mediaSessionBound = true;
    const syncAll = () => {
      updatePlaybackState();
      updatePositionState();
    };
    video.addEventListener("play", syncAll);
    video.addEventListener("pause", syncAll);
    video.addEventListener("loadedmetadata", updatePositionState);
    video.addEventListener("ratechange", updatePositionState);
    video.addEventListener("durationchange", updatePositionState);
    video.addEventListener("seeked", updatePositionState);
  }

  updatePlaybackState();
  updatePositionState();
}

function setupAutoNext(video) {
  const queueAutoplayBtn = document.getElementById("watch-queue-autoplay");
  const syncQueueSwitch = (checked) => {
    if (!queueAutoplayBtn) return;
    queueAutoplayBtn.setAttribute("aria-checked", checked ? "true" : "false");
    if (queueAutoplayBtn.classList) {
      queueAutoplayBtn.classList.toggle("bg-primary", checked);
      queueAutoplayBtn.classList.toggle("bg-surface-container-highest", !checked);
      queueAutoplayBtn.classList.toggle("justify-end", checked);
      queueAutoplayBtn.classList.toggle("justify-start", !checked);
    }
    const thumb =
      typeof queueAutoplayBtn.querySelector === "function"
        ? queueAutoplayBtn.querySelector("[data-switch-thumb]")
        : null;
    if (thumb && thumb.classList) {
      thumb.classList.toggle("bg-on-primary", checked);
      thumb.classList.toggle("bg-on-surface-variant", !checked);
    }
  };
  const avSwitchEl = document.getElementById("avswitch");
  if (
    avSwitchEl &&
    typeof avSwitchEl.addEventListener === "function" &&
    !avSwitchEl._mikuAvswitchBound
  ) {
    avSwitchEl._mikuAvswitchBound = true;
    avSwitchEl.addEventListener("click", () => {
      try {
        if (
          !window.is_live &&
          video &&
          Number.isFinite(video.currentTime) &&
          video.currentTime > 0
        ) {
          const href = avSwitchEl.getAttribute("href");
          if (href) {
            const u = new URL(href, window.location.origin);
            u.searchParams.set("t", String(Math.floor(video.currentTime)));
            avSwitchEl.setAttribute("href", u.pathname + u.search + u.hash);
          }
        }
        if (
          window.MikuWatchHistory &&
          typeof window.MikuWatchHistory.isEnabled === "function" &&
          window.MikuWatchHistory.isEnabled()
        ) {
          saveWatchProgress(video, false);
        }
      } catch {
        /* ignore */
      }
    });
  }
  const syncAutoplayLinks = (checked) => {
    const partLinks =
      typeof document.querySelectorAll === "function"
        ? document.querySelectorAll("[data-prev-part], [data-next-part]")
        : [];
    const links = [document.getElementById("avswitch"), ...partLinks].filter(Boolean);
    links.forEach((link) => {
      try {
        const u = new URL(link.getAttribute("href"), window.location.origin);
        if (checked) u.searchParams.set("ato", "1");
        else u.searchParams.delete("ato");
        link.setAttribute("href", u.pathname + u.search);
      } catch {
        /* ignore */
      }
    });
  };
  let atoParam;
  try {
    atoParam = new URLSearchParams(window.location.search).get("ato");
  } catch {
    atoParam = null;
  }
  let initialAutoplay;
  if (atoParam === "1") {
    initialAutoplay = true;
  } else if (atoParam === "0") {
    initialAutoplay = false;
  } else {
    const storedAutoplay =
      typeof playerStorageGet === "function" ? playerStorageGet(AUTOPLAY_STORAGE_KEY) : null;
    if (storedAutoplay === "1") {
      initialAutoplay = true;
    } else if (storedAutoplay === "0") {
      initialAutoplay = false;
    } else {
      initialAutoplay = Boolean(window.ato);
    }
  }
  const autoNextState = video._autoNextState || (video._autoNextState = { enabled: false });
  autoNextState.enabled = initialAutoplay;
  const onAutoplayChange = (checked) => {
    autoNextState.enabled = Boolean(checked);
    if (typeof playerStorageSet === "function") {
      playerStorageSet(AUTOPLAY_STORAGE_KEY, autoNextState.enabled ? "1" : "0");
    }
    syncQueueSwitch(autoNextState.enabled);
    syncAutoplayLinks(autoNextState.enabled);
  };
  if (queueAutoplayBtn) {
    queueAutoplayBtn._autoNextState = autoNextState;
    queueAutoplayBtn._onAutoplayChange = onAutoplayChange;
    if (!queueAutoplayBtn.dataset.atoInit) {
      queueAutoplayBtn.dataset.atoInit = "1";
      queueAutoplayBtn.addEventListener("click", () => {
        const state = queueAutoplayBtn._autoNextState;
        const handler = queueAutoplayBtn._onAutoplayChange;
        if (state && typeof handler === "function") {
          handler(!state.enabled);
        }
      });
    }
  }
  syncQueueSwitch(autoNextState.enabled);
  syncAutoplayLinks(autoNextState.enabled);

  const resolveNextTarget = () => {
    const vid = String(window.current_vid || "");
    const isAudio = Boolean(window.is_audio && !window.is_progressive_audio);

    if (window.MikuWatchQueue && typeof window.MikuWatchQueue.peekNext === "function") {
      const queued = window.MikuWatchQueue.peekNext(vid);
      if (queued && queued.bvid) {
        const url =
          typeof window.MikuWatchQueue.buildWatchUrl === "function"
            ? window.MikuWatchQueue.buildWatchUrl(queued.bvid, { isAudio, ato: true })
            : window.helpers.buildWatchUrl(queued.bvid, {
                isAudio,
                ato: true,
                invalidFallback: "/",
              });
        return {
          source: "queue",
          bvid: queued.bvid,
          title: queued.title || queued.bvid,
          author: queued.author || "",
          duration: queued.duration || "",
          pic: queued.pic || "",
          url,
        };
      }
    }

    const readPlaylistItemMeta = (el, fallbackTitle, fallbackPic = "") => {
      let title = fallbackTitle;
      let pic = fallbackPic;
      let duration = "";
      if (el) {
        const pEl = el.querySelector ? el.querySelector("p") : null;
        if (pEl && pEl.textContent) title = pEl.textContent.trim();
        const imgEl = el.querySelector ? el.querySelector("img") : null;
        const imgSrc = imgEl ? imgEl.getAttribute("src") : "";
        if (imgSrc && imgSrc.startsWith("/proxy/pic/")) pic = imgSrc;
        const spanEl = el.querySelector ? el.querySelector("span") : null;
        if (spanEl && spanEl.textContent) duration = spanEl.textContent.trim();
      }
      return { title, pic, duration };
    };

    if (window.idx + 1 < window.total_pages) {
      const nextIdx = window.idx + 1;
      const url =
        window.helpers.buildWatchUrl(vid, { idx: nextIdx, isAudio, ato: true }) ||
        (vid.startsWith("am")
          ? `/audio_list/${vid}:${nextIdx}?ato=1`
          : `/video/${vid}:${nextIdx}${isAudio ? "?listen=1&ato=1" : "?ato=1"}`);
      const nextEl =
        typeof document.querySelectorAll === "function"
          ? document.querySelectorAll('[data-playlist-panel="parts"] a[data-playlist-item]')[
              nextIdx
            ]
          : null;
      const { title, pic, duration } = readPlaylistItemMeta(
        nextEl,
        window.media_meta?.title || vid,
        window.media_meta?.artwork || ""
      );
      return {
        source: "part",
        bvid: vid,
        title,
        author: window.media_meta?.artist || "",
        duration,
        pic,
        url,
      };
    }

    const colPanel =
      typeof document.querySelector === "function"
        ? document.querySelector('[data-playlist-panel="collection"]')
        : null;
    const findCollectionItem = (predicate) => {
      if (!colPanel || typeof colPanel.querySelectorAll !== "function") return null;
      return Array.from(colPanel.querySelectorAll("a[data-playlist-item]")).find(predicate) || null;
    };
    const nextColUrlBase = colPanel?.dataset?.nextUrl || "";
    const nextColEpId = colPanel?.dataset?.nextEpId || "";
    if (nextColUrlBase) {
      const targetId = nextColEpId ? `ep${nextColEpId}` : nextColUrlBase;
      const match = findCollectionItem((a) => {
        const href = a.getAttribute("href") || "";
        return href === nextColUrlBase || href.startsWith(`${nextColUrlBase}?`);
      });
      const { title, pic, duration } = readPlaylistItemMeta(match, targetId);
      const suffix = isAudio ? "?listen=1&ato=1" : "?ato=1";
      return {
        source: "collection",
        bvid: targetId,
        title,
        author: window.media_meta?.artist || "",
        duration,
        pic,
        url: `${nextColUrlBase}${suffix}`,
      };
    }

    const nextColBvid = colPanel?.dataset?.nextBvid || "";
    if (nextColBvid) {
      const match = findCollectionItem((a) => {
        const href = a.getAttribute("href") || "";
        return href.includes("/video/" + nextColBvid);
      });
      const { title, pic, duration } = readPlaylistItemMeta(match, nextColBvid);
      return {
        source: "collection",
        bvid: nextColBvid,
        title,
        author: window.media_meta?.artist || "",
        duration,
        pic,
        url: window.helpers.buildWatchUrl(nextColBvid, {
          isAudio,
          ato: true,
          invalidFallback: "/",
        }),
      };
    }

    if (typeof document.querySelectorAll === "function") {
      const recItems = Array.from(document.querySelectorAll("[data-recommended-item]"));
      const firstRec = recItems.find((el) => el.dataset?.bvid && el.dataset.bvid !== vid);
      if (firstRec) {
        const recBvid = firstRec.dataset.bvid;
        return {
          source: "recommended",
          bvid: recBvid,
          title: firstRec.dataset.title || recBvid,
          author: firstRec.dataset.author || "",
          duration: firstRec.dataset.duration || "",
          pic: firstRec.dataset.pic || "",
          url: window.helpers.buildWatchUrl(recBvid, {
            isAudio,
            ato: true,
            invalidFallback: "/",
          }),
        };
      }
    }

    return null;
  };

  if (!video._autoNextBound) {
    video._autoNextBound = true;
    video.addEventListener("ended", function (event) {
      if (window.MikuPlayerUI?.consumeSleepTimerEnd?.(event)) {
        return;
      }
      if (window.MikuPlayerUI?.hasAbLoop?.()) {
        return;
      }
      if (video.loop) {
        video.currentTime = 0;
        const p = video.play();
        if (p && typeof p.catch === "function") p.catch(() => {});
        return;
      }
      if (!video._autoNextState?.enabled) return;
      const target = resolveNextTarget();
      if (!target || !target.url) return;

      const navigateToTarget = () => {
        if (
          target.source === "queue" &&
          window.MikuWatchQueue &&
          typeof window.MikuWatchQueue.consume === "function"
        ) {
          window.MikuWatchQueue.consume(target.bvid);
        }
        window.location.href = target.url;
      };

      if (window.MikuPlayerUI && typeof window.MikuPlayerUI.showUpNext === "function") {
        const shown = window.MikuPlayerUI.showUpNext(target, {
          onPlayNow: navigateToTarget,
          onCancel: () => {},
          onReplay: () => {
            video.currentTime = 0;
            const p = video.play();
            if (p && typeof p.catch === "function") p.catch(() => {});
          },
        });
        if (!shown) navigateToTarget();
        return;
      }
      navigateToTarget();
    });
  }
}

function teardownMikuPlayerForBfcache() {
  const video = typeof document !== "undefined" ? document.getElementById("player") : null;
  if (video && !window.is_live) {
    try {
      saveWatchProgress(video, false);
    } catch {
      /* ignore */
    }
    const pos = Number(video.currentTime);
    window._mikuBfcacheResumeTime = Number.isFinite(pos) && pos > 0 ? pos : null;
    delete video._initialStartSeekScheduled;
  } else {
    window._mikuBfcacheResumeTime = null;
  }
  if (video) {
    delete video._flvFallbackTried;
  }
  window._mikuPlayerBootstrapGen = (window._mikuPlayerBootstrapGen || 0) + 1;
  window._mikuLiveSetupGen = (window._mikuLiveSetupGen || 0) + 1;
  window._mikuBfcacheHidden = true;
  if (typeof window._mikuCancelNativeRecovery === "function") {
    try {
      window._mikuCancelNativeRecovery();
    } catch {
      /* ignore */
    }
    window._mikuCancelNativeRecovery = null;
  }
  clearPendingVodQualityLoadedHandler(video);
  clearPendingNativeHlsLoadedHandler(video);
  window.isNativeRecovering = false;
  window.isSettingUp = false;
  if (window.dashManager) {
    try {
      window.dashManager.destroy?.(true);
    } catch {
      /* ignore */
    }
    window.dashManager = null;
  }
  window._mikuBfcacheVodUrl =
    window.vodManager && typeof window.vodManager.url === "string" && window.vodManager.url
      ? window.vodManager.url
      : null;
  if (window.vodManager) {
    try {
      window.vodManager.destroy?.(true);
    } catch {
      /* ignore */
    }
    window.vodManager = null;
  }
  if (window._mikuHlsRecovery) {
    try {
      window._mikuHlsRecovery.destroy?.();
    } catch {
      /* ignore */
    }
    window._mikuHlsRecovery = null;
  }
  if (window.hls) {
    try {
      window.hls.destroy?.();
    } catch {
      /* ignore */
    }
    window.hls = null;
  }
  if (window.liveManager) {
    try {
      window.liveManager._pingHandler?.();
      window.liveManager.destroy?.();
    } catch {
      /* ignore */
    }
    window.liveManager = null;
  }
  if (window.vodBufferController) {
    try {
      window.vodBufferController.stop?.();
    } catch {
      /* ignore */
    }
    window.vodBufferController = null;
  }
  destroyDanmaku();
  window.MikuPlayerUI?.setSleepTimer?.("off", false);
  window.MikuPlayerUI?.setVolumeBoost?.(1, false);
  if (video) {
    try {
      if (typeof video.pause === "function") video.pause();
      const rawSrc = String(video.src || video.currentSrc || "");
      if (rawSrc.startsWith("blob:")) {
        if (typeof video.removeAttribute === "function") video.removeAttribute("src");
        if (typeof video.load === "function") video.load();
      }
    } catch {
      /* ignore */
    }
  }
  if (typeof window._mikuHistoryCleanup === "function") {
    try {
      window._mikuHistoryCleanup();
    } catch {
      /* ignore */
    }
    window._mikuHistoryCleanup = null;
  }
}

function restoreMikuPlayerFromBfcache(event) {
  if (!event || !event.persisted || !window._mikuBfcacheHidden) return;
  window._mikuBfcacheHidden = false;
  const video = typeof document !== "undefined" ? document.getElementById("player") : null;
  if (video) {
    initMikuPlayer();
  }
}

window.initMikuPlayer = initMikuPlayer;
window.destroyDanmaku = destroyDanmaku;
window.toggleDanmaku = toggleDanmaku;
window.teardownMikuPlayerForBfcache = teardownMikuPlayerForBfcache;
window.restoreMikuPlayerFromBfcache = restoreMikuPlayerFromBfcache;
window.MikuTimestamp = {
  parseStartTimeValue,
  getInitialStartTime,
  clampSeekTime,
  scheduleInitialSeek,
};
document.addEventListener("DOMContentLoaded", initMikuPlayer);
if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
  window.addEventListener("pagehide", teardownMikuPlayerForBfcache);
  window.addEventListener("pageshow", restoreMikuPlayerFromBfcache);
}

/* @license-end */
