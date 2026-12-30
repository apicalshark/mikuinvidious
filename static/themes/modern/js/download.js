/* @license magnet:?xt=urn:btih:0b31508aeb0634b347b8270c7bee4d411b5d4109&dn=agpl-3.0.txt AGPL-3.0 */

(function () {
  "use strict";

  var POLL_MS = 1000;
  var MAX_POLL_FAILURES = 8;
  var NONE_ID = "__none__";

  var sheet = null;
  var active = null;
  var activeForm = null;
  var rawOptions = null;
  var defaultBtnLabel = null;
  var selectedSubtitleUrl = "";

  var state = {
    videos: [],
    audios: [],
    progressive: [],
    selectedVideoId: "",
    selectedAudioId: "",
    selectedProgId: "",
  };

  function getDownloadButtonLabelEl() {
    var btn = document.getElementById("download-btn");
    if (!btn) return null;
    var span = btn.querySelector ? btn.querySelector("span") : null;
    return span || btn;
  }

  function setDownloadButtonStatus(text) {
    var btn = document.getElementById("download-btn");
    var labelEl = getDownloadButtonLabelEl();
    if (!btn || !labelEl) return;
    if (defaultBtnLabel === null) {
      defaultBtnLabel = labelEl.textContent || I18n.t("Download");
    }
    if (text) {
      labelEl.textContent = text;
      btn.setAttribute("data-download-active", "1");
    } else {
      labelEl.textContent = defaultBtnLabel;
      btn.removeAttribute("data-download-active");
    }
  }

  function sanitizeFilenameBase(raw) {
    var str = String(raw || window.current_vid || "video");
    var cleaned = "";
    for (var i = 0; i < str.length; i++) {
      var code = str.charCodeAt(i);
      cleaned += code < 32 ? "_" : str.charAt(i);
    }
    var base = cleaned.replace(/[\\/:*?"<>|]+/g, "_").trim();
    return (base || "video").slice(0, 80);
  }

  function isSameOriginUrl(rawUrl) {
    if (!rawUrl || typeof rawUrl !== "string") return false;
    var trimmed = rawUrl.trim();
    if (!trimmed) return false;
    if (trimmed.startsWith("/") && !trimmed.startsWith("//")) return true;
    try {
      var parsed = new URL(trimmed, window.location ? window.location.origin : "http://localhost");
      var origin = window.location ? window.location.origin : "http://localhost";
      return parsed.origin === origin;
    } catch {
      return false;
    }
  }

  function collectCompanionAssets() {
    var subtitles = [];
    var video = document.getElementById("player");
    if (video && typeof video.querySelectorAll === "function") {
      var tracks = video.querySelectorAll('track[kind="subtitles"]');
      for (var i = 0; i < tracks.length; i += 1) {
        var tr = tracks[i];
        var src = tr.getAttribute ? tr.getAttribute("src") : tr.src;
        if (!isSameOriginUrl(src)) continue;
        var srclang = (tr.getAttribute ? tr.getAttribute("srclang") : tr.srclang) || "sub";
        var label = (tr.getAttribute ? tr.getAttribute("label") : tr.label) || srclang;
        subtitles.push({ url: src, srclang: srclang, label: label });
      }
    }
    var danmakuUrl = isSameOriginUrl(window.danmaku_url) ? String(window.danmaku_url) : "";
    var coverUrl =
      window.media_meta && isSameOriginUrl(window.media_meta.artwork)
        ? String(window.media_meta.artwork)
        : "";
    return {
      subtitles: subtitles,
      danmakuUrl: danmakuUrl,
      coverUrl: coverUrl,
    };
  }

  async function downloadCompanionAsset(url, filename, buttonEl) {
    if (!isSameOriginUrl(url)) return;
    if (buttonEl) buttonEl.disabled = true;
    try {
      var resp = await fetch(url, { credentials: "same-origin" });
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      var blob = await resp.blob();
      var objectUrl =
        typeof URL !== "undefined" && typeof URL.createObjectURL === "function"
          ? URL.createObjectURL(blob)
          : "";
      if (!objectUrl) throw new Error("Blob URL unavailable");
      var a = document.createElement("a");
      a.href = objectUrl;
      a.setAttribute("download", filename);
      a.rel = "noopener";
      document.body.appendChild(a);
      a.click();
      setTimeout(function () {
        a.remove();
        if (typeof URL.revokeObjectURL === "function") {
          URL.revokeObjectURL(objectUrl);
        }
      }, 1000);
    } catch {
      if (window.helpers && typeof window.helpers.showSnackbar === "function") {
        window.helpers.showSnackbar(I18n.t("Download failed"), {
          tone: "error",
          duration: 2500,
        });
      }
    } finally {
      if (buttonEl) buttonEl.disabled = false;
    }
  }

  function fmtBytes(n) {
    if (!n || n <= 0) return "0 B";
    var units = ["B", "KB", "MB", "GB"];
    var i = Math.min(Math.floor(Math.log(n) / Math.log(1024)), units.length - 1);
    return (n / Math.pow(1024, i)).toFixed(i === 0 ? 0 : 1) + " " + units[i];
  }

  function fmtSpeed(bps) {
    if (!bps || bps <= 0) return "";
    return fmtBytes(bps) + "/s";
  }

  function fmtEta(totalBytes, doneBytes, speedBps) {
    if (!totalBytes || !speedBps || speedBps <= 0 || doneBytes >= totalBytes) return "";
    var secs = Math.max(0, Math.round((totalBytes - doneBytes) / speedBps));
    var hrs = Math.floor(secs / 3600);
    var mins = Math.floor((secs % 3600) / 60);
    var rem = secs % 60;
    if (hrs > 0) return hrs + "h " + mins + "m";
    if (mins > 0) return mins + "m " + rem + "s";
    return rem + "s";
  }

  function pinBestAudio() {
    try {
      if (typeof helpers !== "undefined" && typeof helpers.readClientBoolPref === "function") {
        return helpers.readClientBoolPref("best_audio", true);
      }
    } catch {
      return true;
    }
    return true;
  }

  function getUseTitleFilename() {
    try {
      if (typeof helpers !== "undefined" && helpers.storage) {
        var v = helpers.storage.get("download_use_title");
        if (v === "0") return false;
        if (v === "1") return true;
      } else if (typeof localStorage !== "undefined") {
        var raw = localStorage.getItem("download_use_title");
        if (raw === "0") return false;
        if (raw === "1") return true;
      }
    } catch (e) {
      void e;
    }
    return true;
  }

  function setUseTitleFilename(enabled) {
    var val = enabled ? "1" : "0";
    try {
      if (typeof helpers !== "undefined" && helpers.storage) {
        helpers.storage.set("download_use_title", val);
      } else if (typeof localStorage !== "undefined") {
        localStorage.setItem("download_use_title", val);
      }
    } catch (e) {
      void e;
    }
  }

  function buildNormalizedOptions(data) {
    var videosRaw = (data && Array.isArray(data.videos) ? data.videos : []).slice();
    var audiosRaw = (data && Array.isArray(data.audios) ? data.audios : []).slice();
    var progRaw = (data && Array.isArray(data.progressive) ? data.progressive : []).slice();
    var prefCodec = window.helpers.getPreferredCodec();

    var videos = videosRaw.map(function (v, idx) {
      var resLabel =
        window.helpers.formatResolutionTier(v.height) ||
        window.helpers.cleanQualityLabel(v.description) ||
        I18n.t("Video");
      var fpsLabel = v.fps > 30 ? " " + v.fps + "fps" : "";
      var kbps = v.bandwidth > 0 ? Math.round(v.bandwidth / 1000) + " kbps" : "";
      var codecLabel = v.codec_label || "VIDEO";
      var sizeBytes = v.size_bytes > 0 ? v.size_bytes : 0;
      return {
        id: "video-" + v.id + "-" + v.codecid + "-" + idx,
        qual: v.id,
        vCid: v.codecid,
        height: v.height || 0,
        fps: v.fps || 0,
        bandwidth: v.bandwidth || 0,
        codecLabel: codecLabel,
        label: resLabel + fpsLabel,
        detail: [codecLabel, kbps].filter(Boolean).join(" · "),
        sizeBytes: sizeBytes,
        sizeText: sizeBytes > 0 ? "~" + fmtBytes(sizeBytes) : I18n.t("Unknown size"),
        recommended: false,
      };
    });

    videos.sort(function (a, b) {
      if (b.height !== a.height) return b.height - a.height;
      if (b.qual !== a.qual) return b.qual - a.qual;
      if (b.fps !== a.fps) return b.fps - a.fps;
      var rDiff =
        window.helpers.videoCodecRank(b.codecLabel, prefCodec) -
        window.helpers.videoCodecRank(a.codecLabel, prefCodec);
      if (rDiff !== 0) return rDiff;
      return b.bandwidth - a.bandwidth;
    });

    if (videos.length > 0) {
      var recIdx = videos.findIndex(function (item) {
        return item.height === 1080;
      });
      if (recIdx < 0) {
        recIdx = videos.findIndex(function (item) {
          return item.height === 720;
        });
      }
      if (recIdx < 0) {
        recIdx = videos.findIndex(function (item) {
          return item.height < 1080;
        });
      }
      if (recIdx < 0) recIdx = videos.length - 1;
      videos[recIdx].recommended = true;
    }

    var audios = audiosRaw.map(function (a, idx) {
      var kbpsNum = a.bandwidth > 0 ? Math.round(a.bandwidth / 1000) : 0;
      var container = String(a.container || "m4a").toLowerCase();
      var codec = a.codec_label || "AAC";
      var sizeBytes = a.size_bytes > 0 ? a.size_bytes : 0;
      var label = (kbpsNum > 0 ? kbpsNum + " kbps " : "") + codec;
      return {
        id: "audio-" + a.id + "-" + a.codecid + "-" + idx,
        aQn: a.id,
        aCid: a.codecid,
        bitrate: kbpsNum,
        codecLabel: codec,
        container: container,
        label: label,
        detail: [a.codecs || codec, container.toUpperCase()].filter(Boolean).join(" · "),
        sizeBytes: sizeBytes,
        sizeText: sizeBytes > 0 ? "~" + fmtBytes(sizeBytes) : I18n.t("Unknown size"),
        recommended: false,
      };
    });

    if (audios.length > 0) {
      var recAudioIdx = audios.findIndex(function (item) {
        return item.bitrate >= 160 && item.bitrate < 256;
      });
      if (recAudioIdx < 0) recAudioIdx = 0;
      audios[recAudioIdx].recommended = true;
    }

    var progressive = progRaw.map(function (p, idx) {
      var ext = p.ext ? p.ext.replace(".", "").toLowerCase() : "mp4";
      return {
        id: "prog-" + p.quality + "-" + idx,
        qual: p.quality,
        container: ext,
        label: window.helpers.cleanQualityLabel(p.new_description) || I18n.t("Video"),
        detail: ext.toUpperCase(),
        sizeBytes: 0,
        sizeText: I18n.t("Unknown size"),
        recommended: idx === 0,
      };
    });

    return {
      videos: videos,
      audios: audios,
      progressive: progressive,
    };
  }

  function pickDefaultVideoId(videos, defaultAudioOnly) {
    if (!videos.length) return "";
    if (defaultAudioOnly) return NONE_ID;
    var rec = videos.find(function (v) {
      return v.recommended;
    });
    return (rec || videos[0]).id;
  }

  function pickDefaultAudioId(audios) {
    if (!audios.length) return "";
    if (pinBestAudio()) return audios[0].id;
    var rec = audios.find(function (a) {
      return a.recommended;
    });
    return (rec || audios[0]).id;
  }

  function buildSheet() {
    var backdrop = document.createElement("div");
    backdrop.id = "miku-dl-backdrop";
    backdrop.className =
      "fixed inset-0 z-100 hidden items-center justify-center bg-black/60 backdrop-blur-xs p-4";

    var dialog = document.createElement("div");
    dialog.setAttribute("role", "dialog");
    dialog.setAttribute("aria-modal", "true");
    dialog.setAttribute("tabindex", "-1");
    dialog.setAttribute("aria-label", I18n.t("Download"));
    dialog.className =
      "w-full max-w-md max-h-full overflow-y-auto custom-scrollbar rounded-3xl bg-surface-container-low text-on-surface p-5 md:p-6 shadow-2xl";

    var header = document.createElement("div");
    header.className = "flex items-start justify-between gap-4 mb-4";

    var titleWrap = document.createElement("div");
    titleWrap.className = "min-w-0";
    var titleEl = document.createElement("h3");
    titleEl.className = "text-base font-bold flex items-center gap-2 text-on-surface";
    var titleIcon = document.createElement("i");
    titleIcon.className = "icon ion-md-download text-primary";
    var titleText = document.createElement("span");
    titleText.textContent = I18n.t("Download");
    titleEl.append(titleIcon, titleText);

    var subtitleEl = document.createElement("p");
    subtitleEl.className = "mt-0.5 text-xs text-on-surface-variant truncate";
    titleWrap.append(titleEl, subtitleEl);

    var closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.setAttribute("aria-label", I18n.t("Close"));
    closeBtn.className =
      "rounded-full px-3 py-1.5 text-xs font-medium text-on-surface-variant hover:bg-surface-container-high hover:text-on-surface transition-colors shrink-0";
    closeBtn.textContent = I18n.t("Close");

    header.append(titleWrap, closeBtn);

    var pickerPane = document.createElement("div");
    pickerPane.className = "space-y-4";

    var fieldsWrap = document.createElement("div");
    fieldsWrap.className = "space-y-3";

    function createDropdownField(id, iconClass, labelText) {
      var wrap = document.createElement("div");
      wrap.className = "relative space-y-1.5";
      wrap.dataset.dlDropdown = "1";

      var labelId = id + "-label";
      var menuId = id + "-menu";

      var head = document.createElement("div");
      head.className = "flex items-center justify-between gap-2 px-1";
      var label = document.createElement("div");
      label.id = labelId;
      label.className = "flex items-center gap-1.5 text-xs font-semibold text-on-surface";
      var headIcon = document.createElement("i");
      headIcon.className = "icon " + iconClass + " text-primary";
      headIcon.setAttribute("aria-hidden", "true");
      var headLabel = document.createElement("span");
      headLabel.textContent = labelText;
      label.append(headIcon, headLabel);

      var countBadge = document.createElement("span");
      countBadge.className = "text-[11px] text-on-surface-variant tabular-nums";
      head.append(label, countBadge);

      var trigger = document.createElement("button");
      trigger.type = "button";
      trigger.id = id;
      trigger.setAttribute("aria-haspopup", "listbox");
      trigger.setAttribute("aria-expanded", "false");
      trigger.setAttribute("aria-controls", menuId);
      trigger.setAttribute("aria-labelledby", labelId);
      trigger.className =
        "w-full flex items-center justify-between gap-3 rounded-2xl bg-surface-container-high hover:bg-surface-container-highest text-on-surface px-4 py-3 text-left transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-primary cursor-pointer";

      var textCol = document.createElement("div");
      textCol.className = "min-w-0 flex-1";
      var primaryText = document.createElement("div");
      primaryText.className = "text-sm font-semibold truncate";
      var subText = document.createElement("div");
      subText.className = "text-xs text-on-surface-variant truncate hidden";
      textCol.append(primaryText, subText);

      var chevron = document.createElement("i");
      chevron.setAttribute("aria-hidden", "true");
      chevron.className =
        "icon ion-ios-arrow-down text-on-surface-variant transition-transform duration-200 shrink-0";
      trigger.append(textCol, chevron);

      var menu = document.createElement("div");
      menu.id = menuId;
      menu.setAttribute("role", "listbox");
      menu.setAttribute("tabindex", "-1");
      menu.setAttribute("aria-labelledby", labelId);
      menu.className =
        "hidden absolute left-0 right-0 top-full mt-2 z-30 max-w-[calc(100vw-2rem)] rounded-2xl bg-surface-container-high p-1.5 shadow-xl border border-outline-variant/20 max-h-60 overflow-y-auto custom-scrollbar space-y-0.5";

      wrap.append(head, trigger, menu);
      var field = {
        id: id,
        wrap: wrap,
        headLabel: headLabel,
        count: countBadge,
        trigger: trigger,
        primaryText: primaryText,
        subText: subText,
        chevron: chevron,
        menu: menu,
        onSelect: null,
        controller: null,
      };
      field.controller = window.helpers.initM3Dropdown({
        dropdown: wrap,
        btn: trigger,
        label: primaryText,
        chevron: chevron,
        menu: menu,
        onChange: function (value) {
          if (typeof field.onSelect === "function") {
            field.onSelect(value);
          }
        },
      });
      return field;
    }

    var videoField = createDropdownField(
      "miku-dl-video-select",
      "ion-md-videocam",
      I18n.t("Video track")
    );
    var audioField = createDropdownField(
      "miku-dl-audio-select",
      "ion-md-musical-notes",
      I18n.t("Audio track")
    );
    fieldsWrap.append(videoField.wrap, audioField.wrap);

    var emptyMsg = document.createElement("p");
    emptyMsg.className = "hidden py-6 text-center text-sm text-on-surface-variant";
    emptyMsg.textContent = I18n.t("No downloadable formats available");

    var summaryBox = document.createElement("div");
    summaryBox.className = "rounded-2xl bg-surface-container px-4 py-3 space-y-3";

    var summaryRow = document.createElement("div");
    summaryRow.className = "flex items-center justify-between gap-3";
    var summaryText = document.createElement("p");
    summaryText.className = "text-xs font-medium text-on-surface min-w-0 truncate";
    var containerBadge = document.createElement("span");
    containerBadge.className =
      "rounded-full bg-primary/15 px-2.5 py-0.5 text-[10px] font-bold uppercase text-primary shrink-0";
    summaryRow.append(summaryText, containerBadge);

    var titleToggleLabel = document.createElement("label");
    titleToggleLabel.className =
      "flex items-center gap-2 text-xs text-on-surface-variant cursor-pointer hover:text-primary transition-colors select-none";
    var titleToggle = document.createElement("input");
    titleToggle.type = "checkbox";
    titleToggle.className = "accent-primary rounded";
    titleToggle.checked = getUseTitleFilename();
    titleToggle.addEventListener("change", function () {
      setUseTitleFilename(titleToggle.checked);
    });
    var titleToggleText = document.createElement("span");
    titleToggleText.textContent = I18n.t("Use video title as filename");
    titleToggleLabel.append(titleToggle, titleToggleText);

    var startBtn = document.createElement("button");
    startBtn.type = "button";
    startBtn.className = "md3-button md3-button-filled w-full";
    startBtn.textContent = I18n.t("Start download");

    summaryBox.append(summaryRow, titleToggleLabel, startBtn);

    var companionCard = document.createElement("div");
    companionCard.id = "miku-dl-companion-card";
    companionCard.className =
      "hidden rounded-2xl bg-surface-container px-4 py-3 space-y-2.5 border border-outline-variant/20";

    var companionHeading = document.createElement("div");
    companionHeading.className = "flex items-center gap-1.5 text-xs font-semibold text-on-surface";
    var companionIcon = document.createElement("i");
    companionIcon.className = "icon ion-md-folder-open text-primary";
    companionIcon.setAttribute("aria-hidden", "true");
    var companionTitle = document.createElement("span");
    companionTitle.textContent = I18n.t("Companion assets");
    companionHeading.append(companionIcon, companionTitle);

    var companionSubRow = document.createElement("div");
    companionSubRow.className = "hidden not-[.hidden]:flex items-center gap-2";
    var subField = createDropdownField(
      "miku-dl-subtitle-select",
      "ion-ios-paper",
      I18n.t("Subtitles")
    );
    subField.wrap.className = "relative flex-1 min-w-0";
    subField.headLabel.parentNode.parentNode.classList.add("hidden");
    subField.trigger.className =
      "w-full flex items-center justify-between gap-2 rounded-xl bg-surface-container-high hover:bg-surface-container-highest text-on-surface px-3 py-2 text-left text-xs transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-primary cursor-pointer";
    subField.primaryText.className = "text-xs font-medium truncate";
    var subDownloadBtn = document.createElement("button");
    subDownloadBtn.type = "button";
    subDownloadBtn.id = "miku-dl-sub-btn";
    subDownloadBtn.className = "md3-button md3-button-tonal text-xs px-3 py-2 shrink-0";
    subDownloadBtn.textContent = I18n.t("VTT");
    companionSubRow.append(subField.wrap, subDownloadBtn);

    var companionButtonsRow = document.createElement("div");
    companionButtonsRow.className = "flex flex-wrap gap-2";

    var danmakuAssetBtn = document.createElement("button");
    danmakuAssetBtn.type = "button";
    danmakuAssetBtn.id = "miku-dl-danmaku-btn";
    danmakuAssetBtn.className = "hidden md3-button md3-button-tonal text-xs px-3 py-2 flex-1";
    danmakuAssetBtn.textContent = I18n.t("Danmaku XML");

    var coverAssetBtn = document.createElement("button");
    coverAssetBtn.type = "button";
    coverAssetBtn.id = "miku-dl-cover-btn";
    coverAssetBtn.className = "hidden md3-button md3-button-tonal text-xs px-3 py-2 flex-1";
    coverAssetBtn.textContent = I18n.t("Cover image");

    companionButtonsRow.append(danmakuAssetBtn, coverAssetBtn);
    companionCard.append(companionHeading, companionSubRow, companionButtonsRow);

    pickerPane.append(fieldsWrap, emptyMsg, summaryBox, companionCard);

    var progressPane = document.createElement("div");
    progressPane.className = "hidden space-y-4";

    var selectedBadge = document.createElement("p");
    selectedBadge.className = "text-xs font-medium text-on-surface-variant truncate";

    var statusRow = document.createElement("div");
    statusRow.className = "flex items-center justify-between gap-3";
    var statusEl = document.createElement("p");
    statusEl.setAttribute("role", "status");
    statusEl.setAttribute("aria-live", "off");
    statusEl.className = "text-sm font-medium text-on-surface";
    var percentEl = document.createElement("span");
    percentEl.className = "text-sm font-bold text-primary tabular-nums hidden";
    statusRow.append(statusEl, percentEl);

    var barTrack = document.createElement("div");
    barTrack.className = "h-2.5 rounded-full bg-surface-container-highest overflow-hidden";
    var barEl = document.createElement("div");
    barEl.setAttribute("role", "progressbar");
    barEl.setAttribute("aria-valuemin", "0");
    barEl.setAttribute("aria-valuemax", "100");
    barEl.setAttribute("aria-label", I18n.t("Download progress"));
    barEl.className = "h-full w-0 rounded-full bg-primary transition-[width] duration-300";
    barTrack.appendChild(barEl);

    var transferEl = document.createElement("p");
    transferEl.className = "text-xs font-mono text-on-surface-variant hidden";

    var stepsGrid = document.createElement("div");
    stepsGrid.className = "grid grid-cols-3 gap-2 pt-1";
    var stepItems = [I18n.t("Prepare"), I18n.t("Download"), I18n.t("Finalize")].map(
      function (stepLabel) {
        var row = document.createElement("div");
        row.className = "flex items-center gap-2 text-xs text-on-surface-variant";
        var dot = document.createElement("span");
        dot.className = "size-2 rounded-full bg-surface-container-highest shrink-0";
        var text = document.createElement("span");
        text.textContent = stepLabel;
        row.append(dot, text);
        stepsGrid.appendChild(row);
        return { row: row, dot: dot };
      }
    );

    var retryEl = document.createElement("a");
    retryEl.href = "#";
    retryEl.className = "hidden not-[.hidden]:block text-sm text-primary underline";
    retryEl.textContent = I18n.t(
      "If the download does not start automatically, click here to retry"
    );

    var actionRow = document.createElement("div");
    actionRow.className = "flex justify-end gap-2 pt-2";
    var backBtn = document.createElement("button");
    backBtn.type = "button";
    backBtn.className = "md3-button md3-button-tonal hidden";
    backBtn.textContent = I18n.t("Back");
    var cancelBtn = document.createElement("button");
    cancelBtn.type = "button";
    cancelBtn.className = "md3-button md3-button-tonal";
    cancelBtn.textContent = I18n.t("Cancel");
    var okBtn = document.createElement("button");
    okBtn.type = "button";
    okBtn.className = "md3-button md3-button-filled hidden";
    okBtn.textContent = I18n.t("Close");
    actionRow.append(backBtn, cancelBtn, okBtn);

    progressPane.append(
      selectedBadge,
      statusRow,
      barTrack,
      transferEl,
      stepsGrid,
      retryEl,
      actionRow
    );

    dialog.append(header, pickerPane, progressPane);
    backdrop.appendChild(dialog);
    document.body.appendChild(backdrop);

    var refs = {
      backdrop: backdrop,
      dialog: dialog,
      titleText: titleText,
      subtitle: subtitleEl,
      close: closeBtn,
      pickerPane: pickerPane,
      fieldsWrap: fieldsWrap,
      videoField: videoField,
      audioField: audioField,
      emptyMsg: emptyMsg,
      summaryBox: summaryBox,
      summaryText: summaryText,
      containerBadge: containerBadge,
      titleToggle: titleToggle,
      startBtn: startBtn,
      companionCard: companionCard,
      companionSubRow: companionSubRow,
      subField: subField,
      subDownloadBtn: subDownloadBtn,
      danmakuAssetBtn: danmakuAssetBtn,
      coverAssetBtn: coverAssetBtn,
      progressPane: progressPane,
      selectedBadge: selectedBadge,
      status: statusEl,
      percent: percentEl,
      bar: barEl,
      transfer: transferEl,
      stepsGrid: stepsGrid,
      stepItems: stepItems,
      retry: retryEl,
      back: backBtn,
      cancel: cancelBtn,
      ok: okBtn,
      previousFocus: null,
      lastAnnouncedState: null,
      lastAnnouncedLabel: "",
      lastAnnouncedBucket: 0,
    };

    closeBtn.addEventListener("click", onCloseButton);
    okBtn.addEventListener("click", hideDialog);
    cancelBtn.addEventListener("click", onCancelButton);
    backBtn.addEventListener("click", function () {
      showPickerPane();
    });
    startBtn.addEventListener("click", function () {
      startSelectedDownload();
    });
    subDownloadBtn.addEventListener("click", function () {
      var assets = collectCompanionAssets();
      var chosen =
        assets.subtitles.find(function (item) {
          return item.url === selectedSubtitleUrl;
        }) || assets.subtitles[0];
      if (!chosen) return;
      var base = sanitizeFilenameBase(
        (activeForm && activeForm.dataset.title) || window.current_vid
      );
      downloadCompanionAsset(chosen.url, base + "." + chosen.srclang + ".vtt", subDownloadBtn);
    });
    danmakuAssetBtn.addEventListener("click", function () {
      var assets = collectCompanionAssets();
      if (!assets.danmakuUrl) return;
      var base = sanitizeFilenameBase(
        (activeForm && activeForm.dataset.title) || window.current_vid
      );
      downloadCompanionAsset(assets.danmakuUrl, base + ".xml", danmakuAssetBtn);
    });
    coverAssetBtn.addEventListener("click", function () {
      var assets = collectCompanionAssets();
      if (!assets.coverUrl) return;
      var base = sanitizeFilenameBase(
        (activeForm && activeForm.dataset.title) || window.current_vid
      );
      downloadCompanionAsset(assets.coverUrl, base + ".jpg", coverAssetBtn);
    });
    refs.modalBinding = window.helpers.bindModalDialog({
      backdrop: backdrop,
      dialog: dialog,
      onClose: onCloseButton,
      onBeforeEscape: function () {
        if (videoField.controller && videoField.controller.isOpen()) {
          videoField.controller.close(true);
          return true;
        }
        if (audioField.controller && audioField.controller.isOpen()) {
          audioField.controller.close(true);
          return true;
        }
        if (subField.controller && subField.controller.isOpen()) {
          subField.controller.close(true);
          return true;
        }
        return false;
      },
    });

    return refs;
  }

  function ensureSheet() {
    if (!sheet) sheet = buildSheet();
    return sheet;
  }

  function resolveSelection() {
    var hasDash = state.videos.length > 0 || state.audios.length > 0;
    if (hasDash) {
      var pickedVideo =
        state.selectedVideoId && state.selectedVideoId !== NONE_ID
          ? state.videos.find(function (v) {
              return v.id === state.selectedVideoId;
            })
          : null;
      var pickedAudio =
        state.selectedAudioId && state.selectedAudioId !== NONE_ID
          ? state.audios.find(function (a) {
              return a.id === state.selectedAudioId;
            })
          : null;

      if (!pickedVideo && !pickedAudio) {
        return {
          hasDash: true,
          valid: false,
          mode: "",
          container: "",
          summaryText: I18n.t("Select at least a video or audio track"),
          payloadLabel: "",
          qual: 0,
          vCid: null,
          aQn: null,
          aCid: null,
        };
      }
      if (pickedVideo && pickedAudio) {
        var container = pickedAudio.container === "flac" ? "MKV" : "MP4";
        var totalBytes =
          pickedVideo.sizeBytes > 0 && pickedAudio.sizeBytes > 0
            ? pickedVideo.sizeBytes + pickedAudio.sizeBytes
            : 0;
        var baseLabel =
          pickedVideo.label + " " + pickedVideo.codecLabel + " + " + pickedAudio.label;
        return {
          hasDash: true,
          valid: true,
          mode: "video",
          container: container,
          summaryText: baseLabel + (totalBytes > 0 ? " · ~" + fmtBytes(totalBytes) : ""),
          payloadLabel: baseLabel + " · " + container,
          qual: pickedVideo.qual || 0,
          vCid: pickedVideo.vCid,
          aQn: pickedAudio.aQn,
          aCid: pickedAudio.aCid,
        };
      }
      if (pickedAudio) {
        var audioExt = (pickedAudio.container || "m4a").toUpperCase();
        return {
          hasDash: true,
          valid: true,
          mode: "audio",
          container: audioExt,
          summaryText:
            I18n.t("Audio only") +
            " · " +
            pickedAudio.label +
            (pickedAudio.sizeBytes > 0 ? " · ~" + fmtBytes(pickedAudio.sizeBytes) : ""),
          payloadLabel: pickedAudio.label + " · " + audioExt,
          qual: pickedAudio.aQn || 0,
          vCid: null,
          aQn: pickedAudio.aQn,
          aCid: pickedAudio.aCid,
        };
      }
      return {
        hasDash: true,
        valid: true,
        mode: "video_only",
        container: "MP4",
        summaryText:
          I18n.t("Video only (silent)") +
          " · " +
          pickedVideo.label +
          " " +
          pickedVideo.codecLabel +
          (pickedVideo.sizeBytes > 0 ? " · ~" + fmtBytes(pickedVideo.sizeBytes) : ""),
        payloadLabel: pickedVideo.label + " " + pickedVideo.codecLabel + " · MP4",
        qual: pickedVideo.qual || 0,
        vCid: pickedVideo.vCid,
        aQn: null,
        aCid: null,
      };
    }

    var pickedProg = state.progressive.find(function (p) {
      return p.id === state.selectedProgId;
    });
    if (!pickedProg) {
      return {
        hasDash: false,
        valid: false,
        mode: "",
        container: "",
        summaryText: null,
        payloadLabel: "",
        qual: 0,
        vCid: null,
        aQn: null,
        aCid: null,
      };
    }
    return {
      hasDash: false,
      valid: true,
      mode: "video",
      container: (pickedProg.container || "mp4").toUpperCase(),
      summaryText: pickedProg.label,
      payloadLabel: pickedProg.label,
      qual: pickedProg.qual || 0,
      vCid: null,
      aQn: null,
      aCid: null,
    };
  }

  function updateSummary() {
    var d = ensureSheet();
    var sel = resolveSelection();
    if (sel.summaryText !== null) {
      d.summaryText.textContent = sel.summaryText;
    }
    if (sel.valid) {
      d.containerBadge.textContent = sel.container;
      d.containerBadge.classList.remove("hidden");
      d.startBtn.disabled = false;
    } else {
      d.containerBadge.classList.add("hidden");
      d.startBtn.disabled = true;
    }
  }

  function renderDropdownOptions(field, items, selectedValue, onSelect) {
    field.onSelect = onSelect;
    var selectedItem =
      items.find(function (item) {
        return item.value === selectedValue;
      }) || items[0];

    if (selectedItem) {
      field.primaryText.textContent = selectedItem.label;
      if (selectedItem.subtext) {
        field.subText.textContent = selectedItem.subtext;
        field.subText.classList.remove("hidden");
      } else {
        field.subText.textContent = "";
        field.subText.classList.add("hidden");
      }
    }

    field.menu.innerHTML = "";
    items.forEach(function (item, idx) {
      var activeItem = Boolean(selectedItem && item.value === selectedItem.value);
      var btn = document.createElement("button");
      btn.type = "button";
      btn.id = field.id + "-opt-" + idx;
      btn.setAttribute("role", "option");
      btn.setAttribute("tabindex", "-1");
      btn.setAttribute("data-m3-option-value", item.value);
      btn.setAttribute("aria-selected", activeItem ? "true" : "false");
      btn.className =
        "w-full flex items-center justify-between gap-3 rounded-xl px-3 py-2 text-left transition-colors cursor-pointer focus:outline-none focus-visible:ring-2 focus-visible:ring-primary " +
        (activeItem
          ? "bg-primary/15 text-primary"
          : "text-on-surface hover:bg-surface-container-highest");

      var left = document.createElement("div");
      left.className = "min-w-0 flex-1";
      var top = document.createElement("div");
      top.className = "flex items-center gap-2";
      var labelSpan = document.createElement("span");
      labelSpan.setAttribute("data-m3-option-label", "");
      labelSpan.className = "text-xs font-semibold truncate";
      labelSpan.textContent = item.label;
      top.appendChild(labelSpan);

      if (item.recommended) {
        var badge = document.createElement("span");
        badge.className =
          "rounded-full bg-primary/15 px-2 py-0.5 text-[10px] font-semibold text-primary shrink-0";
        badge.textContent = I18n.t("Recommended");
        top.appendChild(badge);
      }
      left.appendChild(top);

      if (item.subtext) {
        var sub = document.createElement("div");
        sub.className =
          "mt-0.5 text-[11px] truncate " +
          (activeItem ? "text-primary/80" : "text-on-surface-variant");
        sub.textContent = item.subtext;
        left.appendChild(sub);
      }

      btn.appendChild(left);
      var check = document.createElement("i");
      check.setAttribute("aria-hidden", "true");
      check.className =
        "icon ion-md-checkmark text-primary shrink-0" + (activeItem ? "" : " hidden");
      btn.appendChild(check);

      field.menu.appendChild(btn);
    });

    if (field.controller) {
      field.controller.setValue(selectedItem ? selectedItem.value : "");
    }
  }

  function renderCompanionAssets() {
    var d = ensureSheet();
    var assets = collectCompanionAssets();
    var hasSub = assets.subtitles.length > 0;
    var hasDm = Boolean(assets.danmakuUrl);
    var hasCover = Boolean(assets.coverUrl);
    var hasAny = hasSub || hasDm || hasCover;
    d.companionCard.classList.toggle("hidden", !hasAny);
    if (!hasAny) return;

    d.companionSubRow.classList.toggle("hidden", !hasSub);
    if (hasSub) {
      if (
        !assets.subtitles.some(function (item) {
          return item.url === selectedSubtitleUrl;
        })
      ) {
        selectedSubtitleUrl = assets.subtitles[0].url;
      }
      var subItems = assets.subtitles.map(function (item) {
        return {
          value: item.url,
          label: item.label,
          subtext: "",
          recommended: false,
        };
      });
      renderDropdownOptions(d.subField, subItems, selectedSubtitleUrl, function (val) {
        selectedSubtitleUrl = val;
      });
    }
    d.danmakuAssetBtn.classList.toggle("hidden", !hasDm);
    d.coverAssetBtn.classList.toggle("hidden", !hasCover);
  }

  function renderPicker() {
    var d = ensureSheet();
    renderCompanionAssets();
    var hasVideos = state.videos.length > 0;
    var hasAudios = state.audios.length > 0;
    var hasDash = hasVideos || hasAudios;
    var hasProg = state.progressive.length > 0;

    if (!hasDash && !hasProg) {
      d.fieldsWrap.classList.add("hidden");
      d.summaryBox.classList.add("hidden");
      d.emptyMsg.classList.remove("hidden");
      d.startBtn.disabled = true;
      return;
    }

    d.emptyMsg.classList.add("hidden");
    d.fieldsWrap.classList.remove("hidden");
    d.summaryBox.classList.remove("hidden");

    if (hasDash) {
      d.videoField.wrap.classList.toggle("hidden", !hasVideos);
      d.audioField.wrap.classList.toggle("hidden", !hasAudios);
      d.videoField.headLabel.textContent = I18n.t("Video track");
      d.audioField.headLabel.textContent = I18n.t("Audio track");
      d.videoField.count.textContent = hasVideos ? String(state.videos.length) : "";
      d.audioField.count.textContent = hasAudios ? String(state.audios.length) : "";

      if (
        hasVideos &&
        state.selectedVideoId !== NONE_ID &&
        !state.videos.some(function (v) {
          return v.id === state.selectedVideoId;
        })
      ) {
        state.selectedVideoId = pickDefaultVideoId(
          state.videos,
          activeForm && activeForm.dataset.defaultMode === "audio"
        );
      } else if (!hasVideos) {
        state.selectedVideoId = "";
      }

      if (
        hasAudios &&
        state.selectedAudioId !== NONE_ID &&
        !state.audios.some(function (a) {
          return a.id === state.selectedAudioId;
        })
      ) {
        state.selectedAudioId = pickDefaultAudioId(state.audios);
      } else if (!hasAudios) {
        state.selectedAudioId = "";
      }

      if (hasVideos) {
        var videoItems = [];
        if (hasAudios) {
          videoItems.push({
            value: NONE_ID,
            label: I18n.t("No video (audio only)"),
            subtext: "",
            recommended: false,
          });
        }
        state.videos.forEach(function (opt) {
          videoItems.push({
            value: opt.id,
            label: opt.label,
            subtext: [opt.detail, opt.sizeText].filter(Boolean).join(" · "),
            recommended: opt.recommended,
          });
        });
        renderDropdownOptions(d.videoField, videoItems, state.selectedVideoId, function (val) {
          state.selectedVideoId = val;
          renderPicker();
        });
      }

      if (hasAudios) {
        var audioItems = [];
        if (hasVideos) {
          audioItems.push({
            value: NONE_ID,
            label: I18n.t("No audio (video only)"),
            subtext: "",
            recommended: false,
          });
        }
        state.audios.forEach(function (opt) {
          audioItems.push({
            value: opt.id,
            label: opt.label,
            subtext: [opt.detail, opt.sizeText].filter(Boolean).join(" · "),
            recommended: opt.recommended,
          });
        });
        renderDropdownOptions(d.audioField, audioItems, state.selectedAudioId, function (val) {
          state.selectedAudioId = val;
          renderPicker();
        });
      }

      updateSummary();
      return;
    }

    d.videoField.wrap.classList.remove("hidden");
    d.audioField.wrap.classList.add("hidden");
    d.videoField.headLabel.textContent = I18n.t("Video");
    d.videoField.count.textContent = String(state.progressive.length);

    if (
      !state.progressive.some(function (p) {
        return p.id === state.selectedProgId;
      })
    ) {
      state.selectedProgId = state.progressive[0].id;
    }

    var progItems = state.progressive.map(function (opt) {
      return {
        value: opt.id,
        label: opt.label,
        subtext: [opt.detail, opt.sizeText].filter(Boolean).join(" · "),
        recommended: opt.recommended,
      };
    });
    renderDropdownOptions(d.videoField, progItems, state.selectedProgId, function (val) {
      state.selectedProgId = val;
      renderPicker();
    });
    updateSummary();
  }

  function showPickerPane() {
    var d = ensureSheet();
    var wasInProgress =
      !d.progressPane.classList.contains("hidden") &&
      (d.progressPane.contains(document.activeElement) || document.activeElement === document.body);
    d.titleText.textContent = I18n.t("Download");
    d.pickerPane.classList.remove("hidden");
    d.progressPane.classList.add("hidden");
    renderPicker();
    if (wasInProgress && !d.backdrop.classList.contains("hidden")) {
      if (!d.startBtn.disabled && !d.startBtn.closest(".hidden")) {
        d.startBtn.focus();
      } else {
        d.close.focus();
      }
    }
  }

  function showProgressPane(mode, selectedLabel) {
    var d = ensureSheet();
    window.helpers.closeAllM3Dropdowns();
    d.lastAnnouncedState = null;
    d.lastAnnouncedLabel = "";
    d.lastAnnouncedBucket = 0;
    d.titleText.textContent =
      mode === "audio" ? I18n.t("Download audio") : I18n.t("Download video");
    d.pickerPane.classList.add("hidden");
    d.progressPane.classList.remove("hidden");
    d.selectedBadge.textContent = selectedLabel || "";
    d.retry.classList.add("hidden");
    d.back.classList.add("hidden");
    d.cancel.classList.remove("hidden");
    d.ok.classList.add("hidden");
    d.transfer.classList.add("hidden");
    d.percent.classList.add("hidden");
    d.stepsGrid.classList.remove("hidden");
    if (!d.backdrop.classList.contains("hidden")) {
      if (!d.cancel.classList.contains("hidden") && !d.cancel.disabled) {
        d.cancel.focus();
      } else {
        d.dialog.focus();
      }
    }
  }

  function applyOptionsData(sourceData, defaultAudioOnly) {
    var parsed = buildNormalizedOptions(sourceData);
    state.videos = parsed.videos;
    state.audios = parsed.audios;
    state.progressive = parsed.progressive;
    state.selectedVideoId = pickDefaultVideoId(parsed.videos, defaultAudioOnly);
    state.selectedAudioId = pickDefaultAudioId(parsed.audios);
    state.selectedProgId = parsed.progressive.length ? parsed.progressive[0].id : "";
  }

  function openSheet(form) {
    activeForm = form;
    var d = ensureSheet();
    d.subtitle.textContent = form.dataset.title || "";
    if (d.backdrop.classList.contains("hidden")) {
      d.previousFocus = document.activeElement;
    }

    var sourceData = rawOptions || window.download_options;
    applyOptionsData(sourceData, form.dataset.defaultMode === "audio");

    if (active && !active.terminal) {
      showProgressPane(active.mode, active.selectedLabel || "");
    } else {
      showPickerPane();
    }

    d.backdrop.classList.remove("hidden");
    d.backdrop.classList.add("flex");
    d.modalBinding?.notifyOpen?.();
    d.close.focus();
  }

  function hideDialog() {
    if (!sheet) return;
    window.helpers.closeAllM3Dropdowns();
    var previousFocus = sheet.previousFocus;
    sheet.previousFocus = null;
    sheet.backdrop.classList.add("hidden");
    sheet.backdrop.classList.remove("flex");
    sheet.modalBinding?.notifyClose?.();
    if (previousFocus && previousFocus.isConnected && previousFocus.focus) {
      previousFocus.focus();
    }
  }

  function setBar(percent) {
    var d = ensureSheet();
    if (percent === null || percent === undefined) {
      d.bar.style.width = "100%";
      d.bar.classList.add("animate-pulse", "motion-reduce:animate-none");
      d.bar.removeAttribute("aria-valuenow");
      d.bar.setAttribute("aria-valuetext", I18n.t("In progress"));
    } else {
      var clamped = Math.max(0, Math.min(100, percent));
      var rounded = Math.round(clamped);
      d.bar.classList.remove("animate-pulse", "motion-reduce:animate-none");
      d.bar.style.width = clamped + "%";
      d.bar.setAttribute("aria-valuenow", String(rounded));
      d.bar.setAttribute("aria-valuetext", rounded + "%");
    }
  }

  function setStepIndex(idx) {
    var d = ensureSheet();
    d.stepItems.forEach(function (item, i) {
      var activeStep = i <= idx;
      item.dot.className =
        "size-2 rounded-full shrink-0 " +
        (activeStep ? "bg-primary" : "bg-surface-container-highest");
      item.row.className =
        "flex items-center gap-2 text-xs " +
        (activeStep ? "text-on-surface font-medium" : "text-on-surface-variant");
      if (i === idx) {
        item.row.setAttribute("aria-current", "step");
      } else {
        item.row.removeAttribute("aria-current");
      }
    });
  }

  function formatResolvedBadge(resolved) {
    if (!resolved || typeof resolved !== "object") return "";
    if (resolved.mode === "video" && (resolved.height || resolved.codec)) {
      var videoPart = [resolved.height ? resolved.height + "p" : "", resolved.codec]
        .filter(Boolean)
        .join(" ");
      var audioPart = [
        resolved.audio_bitrate ? resolved.audio_bitrate + " kbps" : "",
        resolved.audio_codec,
      ]
        .filter(Boolean)
        .join(" ");
      var combo = [videoPart, audioPart].filter(Boolean).join(" + ");
      if (resolved.container) combo += " · " + String(resolved.container).toUpperCase();
      return combo;
    }
    var parts = [];
    if (resolved.height) parts.push(resolved.height + "p");
    if (resolved.bitrate) parts.push(resolved.bitrate + " kbps");
    if (resolved.codec) parts.push(resolved.codec);
    var head = parts.join(" ");
    if (resolved.container) {
      head = head
        ? head + " · " + String(resolved.container).toUpperCase()
        : String(resolved.container).toUpperCase();
    }
    return head;
  }

  function render(st) {
    var d = ensureSheet();
    var label = "";
    var stepIdx = 0;

    if (st.state === "queued") {
      label = I18n.t("Queued... (server download slots are limited)");
      setBar(null);
      stepIdx = 0;
      setDownloadButtonStatus(I18n.t("Queued..."));
    } else if (st.state === "resolving") {
      label = I18n.t("Resolving stream info...");
      setBar(null);
      stepIdx = 0;
      setDownloadButtonStatus(I18n.t("Preparing..."));
    } else if (st.state === "downloading") {
      stepIdx = 1;
      if (st.note) {
        label = st.note;
        setBar(st.percent !== null && st.percent !== undefined ? st.percent : null);
      } else if (st.percent !== null && st.percent !== undefined) {
        label = I18n.t("Downloading...");
        setBar(st.percent);
      } else {
        label = I18n.t("Downloading...");
        setBar(null);
      }
      if (st.percent !== null && st.percent !== undefined) {
        setDownloadButtonStatus(
          I18n.t("Downloading %(percent)s%", {
            percent: Math.round(Math.max(0, Math.min(100, st.percent))),
          })
        );
      } else {
        setDownloadButtonStatus(I18n.t("Downloading..."));
      }
    } else if (st.state === "muxing") {
      stepIdx = 2;
      var activeMode = st.mode || (active && active.mode);
      if (activeMode === "audio") {
        label = I18n.t("Remuxing audio, please wait...");
      } else if (activeMode === "video_only") {
        label = I18n.t("Remuxing video, please wait...");
      } else {
        label = I18n.t("Muxing... (merging audio and video, please wait)");
      }
      setBar(null);
      setDownloadButtonStatus(I18n.t("Finalizing..."));
    } else if (st.state === "ready") {
      stepIdx = 2;
      label = I18n.t("Done, download started in browser");
      setBar(100);
      setDownloadButtonStatus(null);
    } else if (st.state === "cancelled") {
      label = I18n.t("Cancelled");
      setBar(0);
      setDownloadButtonStatus(null);
    } else if (st.state === "error") {
      label = st.error
        ? I18n.t("Download failed: %(error)s", { error: st.error })
        : I18n.t("Download failed");
      setBar(0);
      setDownloadButtonStatus(null);
    }

    d.status.textContent = label;
    setStepIndex(stepIdx);

    if (window.helpers && typeof window.helpers.announce === "function" && label) {
      if (st.state === "error") {
        if (d.lastAnnouncedState !== "error" || d.lastAnnouncedLabel !== label) {
          window.helpers.announce(label, "assertive");
        }
      } else if (st.state !== d.lastAnnouncedState) {
        if (st.state === "downloading") d.lastAnnouncedBucket = 0;
        window.helpers.announce(label, "polite");
      } else if (st.state === "downloading" && st.percent !== null && st.percent !== undefined) {
        var bucket = Math.floor(Math.round(Math.max(0, Math.min(100, st.percent))) / 25) * 25;
        if (bucket >= 25 && bucket > d.lastAnnouncedBucket) {
          d.lastAnnouncedBucket = bucket;
          window.helpers.announce(
            I18n.t("Downloading %(percent)s%", { percent: bucket }),
            "polite"
          );
        }
      }
      d.lastAnnouncedState = st.state;
      d.lastAnnouncedLabel = label;
    }

    var showPct = st.state === "downloading" && st.percent !== null && st.percent !== undefined;
    d.percent.classList.toggle("hidden", !showPct);
    if (showPct) {
      d.percent.textContent = Math.round(st.percent) + "%";
    }

    if (st.state === "downloading" && st.done_bytes > 0) {
      var details = [
        fmtBytes(st.done_bytes) + (st.total_bytes > 0 ? " / " + fmtBytes(st.total_bytes) : ""),
      ];
      var speed = fmtSpeed(st.speed_bps);
      if (speed) details.push(speed);
      var eta = fmtEta(st.total_bytes, st.done_bytes, st.speed_bps);
      if (eta) details.push(eta);
      d.transfer.textContent = details.join(" · ");
      d.transfer.classList.remove("hidden");
    } else {
      d.transfer.classList.add("hidden");
    }

    var resolvedText = formatResolvedBadge(st.resolved);
    if (resolvedText) {
      d.selectedBadge.textContent = I18n.t("Selected: %(format)s", { format: resolvedText });
    }

    var terminal = st.state === "ready" || st.state === "error" || st.state === "cancelled";
    var cancelHadFocus =
      document.activeElement === d.cancel || d.cancel.contains(document.activeElement);
    d.stepsGrid.classList.toggle("hidden", st.state === "error" || st.state === "cancelled");
    d.cancel.classList.toggle("hidden", terminal);
    d.ok.classList.toggle("hidden", !terminal);
    d.back.classList.toggle("hidden", !terminal);

    if (
      terminal &&
      !d.backdrop.classList.contains("hidden") &&
      (cancelHadFocus ||
        document.activeElement === document.body ||
        !d.dialog.contains(document.activeElement))
    ) {
      if (!d.ok.classList.contains("hidden")) {
        d.ok.focus();
      } else if (!d.back.classList.contains("hidden")) {
        d.back.focus();
      } else {
        d.dialog.focus();
      }
    }

    if (st.state === "ready" && active) {
      d.retry.href = active.fileUrl;
      d.retry.classList.remove("hidden");
    } else {
      d.retry.classList.add("hidden");
    }
  }

  function stopPolling() {
    if (active && active.timer) {
      clearTimeout(active.timer);
      active.timer = null;
    }
  }

  async function pollStatus() {
    if (!active || active.terminal || active.cancelled) return;
    var current = active;
    var jobId = current.jobId;
    try {
      var resp = await fetch("/download/status/" + encodeURIComponent(jobId), {
        credentials: "same-origin",
      });
      if (active !== current || active.jobId !== jobId || current.cancelled || current.terminal) {
        return;
      }
      if (resp.status === 404) {
        current.terminal = true;
        render({ state: "error", error: I18n.t("Task expired, please download again") });
        return;
      }
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      var st = await resp.json();
      if (active !== current || active.jobId !== jobId || current.cancelled || current.terminal) {
        return;
      }
      current.failures = 0;
      render(st);
      if (st.state === "ready" || st.state === "error" || st.state === "cancelled") {
        current.terminal = true;
        if (st.state === "ready") triggerDirectDownload(current.fileUrl);
        return;
      }
    } catch {
      if (active !== current || active.jobId !== jobId || current.cancelled || current.terminal) {
        return;
      }
      current.failures += 1;
      if (current.failures >= MAX_POLL_FAILURES) {
        current.terminal = true;
        render({ state: "error", error: I18n.t("Lost connection to the server, please retry") });
        return;
      }
    }
    if (active !== current || active.jobId !== jobId || current.cancelled || current.terminal) {
      return;
    }
    current.timer = setTimeout(pollStatus, POLL_MS);
  }

  function triggerDirectDownload(url) {
    if (!url) return;
    var a = document.createElement("a");
    a.href = url;
    a.setAttribute("download", "");
    a.rel = "noopener";
    document.body.appendChild(a);
    a.click();
    setTimeout(function () {
      a.remove();
    }, 1000);
  }

  async function sendCancelRequest(jobId) {
    if (!jobId) return;
    try {
      await fetch("/download/cancel/" + encodeURIComponent(jobId), {
        method: "POST",
        credentials: "same-origin",
      });
    } catch (err) {
      void err;
    }
  }

  async function cancelActive(silent) {
    if (!active || active.terminal) return;
    var current = active;
    var jobId = current.jobId;
    stopPolling();
    current.cancelled = true;
    current.terminal = true;
    if (current.abortController && typeof current.abortController.abort === "function") {
      try {
        current.abortController.abort();
      } catch (err) {
        void err;
      }
    }
    if (jobId) {
      await sendCancelRequest(jobId);
    }
    if (active !== current || active.jobId !== jobId) return;
    if (!silent) render({ state: "cancelled" });
  }

  function onCancelButton() {
    cancelActive(false);
  }

  function onCloseButton() {
    hideDialog();
  }

  function onPageHide() {
    if (!active || active.terminal) return;
    var current = active;
    var jobId = current.jobId;
    stopPolling();
    current.cancelled = true;
    current.terminal = true;
    if (current.abortController && typeof current.abortController.abort === "function") {
      try {
        current.abortController.abort();
      } catch (err) {
        void err;
      }
    }
    if (jobId) {
      try {
        navigator.sendBeacon("/download/cancel/" + encodeURIComponent(jobId));
      } catch (err) {
        void err;
      }
    }
    setDownloadButtonStatus(null);
    if (sheet && !sheet.backdrop.classList.contains("hidden")) {
      hideDialog();
    }
  }

  function buildSelectionPayload() {
    var sel = resolveSelection();
    if (!sel.valid) return null;
    return {
      mode: sel.mode,
      qual: sel.qual,
      vCid: sel.vCid,
      aQn: sel.aQn,
      aCid: sel.aCid,
      label: sel.payloadLabel,
    };
  }

  async function startSelectedDownload() {
    if (!activeForm) return;
    var choice = buildSelectionPayload();
    if (!choice) return;

    if (active && !active.terminal) await cancelActive(true);

    var data = new FormData(activeForm);
    var useTitle = sheet && sheet.titleToggle ? sheet.titleToggle.checked : getUseTitleFilename();
    if (!useTitle) {
      data.delete("title");
    }
    data.set("mode", choice.mode);
    data.set("qual", String(choice.qual || 0));
    data.delete("v_cid");
    data.delete("a_qn");
    data.delete("a_cid");
    if (choice.vCid !== null && choice.vCid !== undefined) {
      data.set("v_cid", String(choice.vCid));
    }
    if (choice.aQn !== null && choice.aQn !== undefined) {
      data.set("a_qn", String(choice.aQn));
    }
    if (choice.aCid !== null && choice.aCid !== undefined) {
      data.set("a_cid", String(choice.aCid));
    }

    var selectedBadge = I18n.t("Selected: %(format)s", { format: choice.label });
    showProgressPane(choice.mode, selectedBadge);
    var d = ensureSheet();
    d.status.textContent = I18n.t("Creating download task...");
    setDownloadButtonStatus(I18n.t("Preparing..."));
    if (window.helpers && typeof window.helpers.announce === "function") {
      window.helpers.announce(d.status.textContent, "polite");
    }
    setBar(null);
    setStepIndex(0);

    var current = {
      jobId: null,
      mode: choice.mode,
      selectedLabel: selectedBadge,
      timer: null,
      failures: 0,
      terminal: false,
      cancelled: false,
      abortController: typeof AbortController === "function" ? new AbortController() : null,
      fileUrl: null,
    };
    active = current;

    var jobId;
    try {
      var fetchOptions = {
        method: "POST",
        body: data,
        credentials: "same-origin",
        headers: {
          "X-Requested-With": "XMLHttpRequest",
          Accept: "application/json",
        },
      };
      if (current.abortController) {
        fetchOptions.signal = current.abortController.signal;
      }
      var resp = await fetch(activeForm.action, fetchOptions);
      var payload = await resp.json().catch(function () {
        return {};
      });
      if (active !== current || current.cancelled || current.terminal) {
        if (payload && payload.job_id) {
          sendCancelRequest(payload.job_id);
        }
        return;
      }
      if (payload.direct_url) {
        triggerDirectDownload(payload.direct_url);
        current.terminal = true;
        current.fileUrl = payload.direct_url;
        render({ state: "ready" });
        return;
      }
      if (!resp.ok || !payload.job_id) {
        throw new Error(payload.error || "HTTP " + resp.status);
      }
      jobId = payload.job_id;
    } catch (err) {
      if (
        active !== current ||
        current.cancelled ||
        current.terminal ||
        (err && err.name === "AbortError")
      ) {
        return;
      }
      render({ state: "error", error: String((err && err.message) || err) });
      current.terminal = true;
      return;
    }

    current.jobId = jobId;
    current.fileUrl = "/download/file/" + encodeURIComponent(jobId);
    current.abortController = null;
    pollStatus();
  }

  window.MikuDownload = {
    setOptions: function (options) {
      rawOptions = options || null;
      if (sheet && !sheet.backdrop.classList.contains("hidden") && (!active || active.terminal)) {
        var parsed = buildNormalizedOptions(rawOptions);
        state.videos = parsed.videos;
        state.audios = parsed.audios;
        state.progressive = parsed.progressive;
        renderPicker();
      }
    },
    attach: function (form) {
      if (typeof form === "string") form = document.getElementById(form);
      if (!form || form.__mikuDlAttached) return;
      form.__mikuDlAttached = true;
      form.removeAttribute("target");
      form.addEventListener("submit", function (ev) {
        ev.preventDefault();
        if (form.dataset.directUrl) {
          triggerDirectDownload(form.dataset.directUrl);
          return;
        }
        openSheet(form);
      });
      window.addEventListener("pagehide", onPageHide);
    },
  };
})();

/* @license-end */
