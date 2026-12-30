/* @license magnet:?xt=urn:btih:0b31508aeb0634b347b8270c7bee4d411b5d4109&dn=agpl-3.0.txt AGPL-3.0 */

(function () {
  const fallbackBoostAudioGraphs = new WeakMap();
  function syncBoostGraph(video, signal) {
    if (!video) return;
    const resumeIfSuspended = (resetGain) => {
      const entry = fallbackBoostAudioGraphs.get(video);
      if (!entry) return;
      if (entry.ctx?.state === "closed") {
        fallbackBoostAudioGraphs.delete(video);
        return;
      }
      if (resetGain && entry.gain?.gain) entry.gain.gain.value = 1;
      if (entry.ctx?.state === "suspended") {
        entry.ctx.resume?.().catch?.(() => {});
      }
    };
    resumeIfSuspended(true);
    if (signal && typeof video.addEventListener === "function") {
      const onPlay = () => resumeIfSuspended(false);
      video.addEventListener("play", onPlay, { signal });
      video.addEventListener("playing", onPlay, { signal });
    }
  }
  const EXTRA_MENU_ICONS = {
    captionsSettings:
      '<svg class="size-4 shrink-0 text-white/75" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l-.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33h.01a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82v.01a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>',
    copy: '<svg class="size-4 shrink-0 text-white/75" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="9" width="13" height="13" rx="2" ry="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>',
    image:
      '<svg class="size-4 shrink-0 text-white/75" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="2" ry="2"/><circle cx="8.5" cy="8.5" r="1.5"/><polyline points="21 15 16 10 5 21"/></svg>',
    download:
      '<svg class="size-4 shrink-0 text-white/75" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>',
    pip: '<svg class="size-4 shrink-0 text-white/75" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2" y="3" width="20" height="14" rx="2"/><rect x="12" y="9" width="8" height="6" rx="1" fill="currentColor" stroke="none"/></svg>',
    mirror:
      '<svg class="size-4 shrink-0 text-white/75" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3v18"/><path d="M8 7l-5 5 5 5V7z"/><path d="M16 7l5 5-5 5V7z"/></svg>',
    transcript:
      '<svg class="size-4 shrink-0 text-white/75" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg>',
  };
  const DEFAULT_SLEEP_TIMER_PRESETS = [15, 30, 45, 60];
  const DEFAULT_VOLUME_BOOST_LEVELS = [1, 1.5, 2, 3];

  function createDanmakuSettingsController(ctx) {
    const dmApi = window.helpers.danmakuSettings;
    const {
      settingsList,
      mobileDanmakuSettingsPanel,
      danmakuContainer,
      isLive,
      isAudio,
      DANMAKU_SIZES = dmApi.SIZES,
      DEFAULT_DANMAKU_SIZE_KEY = dmApi.DEFAULT_SIZE_KEY,
      clamp,
      getDanmakuScale,
      getDanmakuSizeLabel = (key) =>
        key === "0.8" ? I18n.t("Small") : key === "1.25" ? I18n.t("Large") : I18n.t("Medium"),
      getDanmakuSettings,
      normalizeDanmakuSettings = (raw, legacySize) => dmApi.normalize(raw, legacySize),
      normalizeDanmakuKeywords = (list) => dmApi.normalizeKeywordLists(list).keywords,
      persistDanmakuSettings,
      updateDanmakuSettings,
      applyDanmakuContainerStyle,
      setDanmakuEnabled,
      setDanmakuSizeByKey,
      renderScrubberHeatmap,
      makeMenuNavRow,
      makeSubmenuHeader,
      appendStatsMenuItem,
      syncStatsToggleState,
    } = ctx;

    function syncDanmakuSizeMenu() {
      if (!settingsList) return;
      const scale = getDanmakuScale();
      const key =
        DANMAKU_SIZES.find((entry) => entry.scale === scale)?.key ?? DEFAULT_DANMAKU_SIZE_KEY;
      settingsList.querySelectorAll("button[data-danmaku-size]").forEach((b) => {
        const active = b.dataset.danmakuSize === key;
        b.classList.toggle("active", active);
        b.setAttribute("aria-checked", active ? "true" : "false");
      });
      const dv = settingsList.querySelector("[data-danmaku-size-value]");
      if (dv) dv.textContent = getDanmakuSizeLabel(key);
    }

    function getDanmakuSettingsPanels() {
      const panels = [];
      if (settingsList) {
        const p = settingsList.querySelector("[data-danmaku-settings-body]");
        if (p) panels.push(p);
      }
      if (mobileDanmakuSettingsPanel) {
        const p = mobileDanmakuSettingsPanel.querySelector("[data-danmaku-settings-body]");
        if (p) panels.push(p);
      }
      return panels;
    }

    function queryDanmakuButtons(panel, attrA, attrB) {
      if (!panel) return [];
      const seen = new Set();
      const out = [];
      [attrA, attrB].forEach((sel) => {
        if (!sel) return;
        panel.querySelectorAll(sel).forEach((el) => {
          if (!seen.has(el)) {
            seen.add(el);
            out.push(el);
          }
        });
      });
      return out;
    }

    function renderDanmakuKeywordChips(container, cfg) {
      if (!container) return;
      container.innerHTML = "";
      const list = Array.isArray(cfg.keywords) ? cfg.keywords : [];
      const removeLabel = I18n.t("Remove");
      list.forEach((kw) => {
        const chip = document.createElement("span");
        chip.className =
          "inline-flex items-center gap-1 rounded-full border border-white/15 bg-white/10 px-2 py-0.5 text-[11px] text-white/90";
        const label = document.createElement("span");
        label.textContent = kw;
        const removeBtn = document.createElement("button");
        removeBtn.type = "button";
        removeBtn.setAttribute("data-danmaku-keyword-remove", kw);
        removeBtn.setAttribute("aria-label", `${removeLabel} ${kw}`);
        removeBtn.className =
          "inline-flex items-center justify-center rounded-full px-1 text-white/70 hover:text-white";
        removeBtn.textContent = "×";
        removeBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          const cur = getDanmakuSettings();
          const nextKeywords = cur.keywords.filter(
            (item) => item.toLowerCase() !== kw.toLowerCase()
          );
          updateDanmakuSettings({ keywords: nextKeywords }, "filter");
        });
        chip.appendChild(label);
        chip.appendChild(removeBtn);
        container.appendChild(chip);
      });
    }

    function syncDanmakuOpacityControls(cfgArg) {
      const cfg = cfgArg || getDanmakuSettings();
      const summaryVal = settingsList?.querySelector("[data-danmaku-settings-value]");
      if (summaryVal) {
        summaryVal.textContent = cfg.enabled === false ? I18n.t("Off") : cfg.opacity + "%";
      }
      const opacityText = cfg.opacity + "%";
      const opacityStr = String(cfg.opacity);
      getDanmakuSettingsPanels().forEach((panel) => {
        const opacitySlider = panel.querySelector("[data-danmaku-opacity-slider]");
        if (opacitySlider && opacitySlider.value !== opacityStr) {
          opacitySlider.value = opacityStr;
        }
        const opacityValue = panel.querySelector("[data-danmaku-opacity-value]");
        if (opacityValue) opacityValue.textContent = opacityText;
      });
    }

    function syncDanmakuSettingsPanels(options) {
      const cfg = getDanmakuSettings();
      if (!options?.skipContainerStyle) {
        applyDanmakuContainerStyle(cfg, danmakuContainer);
      }
      syncDanmakuOpacityControls(cfg);
      getDanmakuSettingsPanels().forEach((panel) => {
        const enabledSwitch = panel.querySelector("[data-danmaku-enabled-switch]");
        if (enabledSwitch) {
          enabledSwitch.setAttribute("aria-checked", cfg.enabled !== false ? "true" : "false");
        }
        const heatmapSwitch = panel.querySelector("[data-danmaku-heatmap-switch]");
        if (heatmapSwitch) {
          heatmapSwitch.setAttribute("aria-checked", cfg.showHeatmap !== false ? "true" : "false");
        }
        queryDanmakuButtons(panel, "button[data-dm-area]", "button[data-danmaku-area]").forEach(
          (btn) => {
            const val = Number(btn.dataset.dmArea ?? btn.dataset.danmakuArea);
            btn.setAttribute("aria-pressed", val === cfg.area ? "true" : "false");
          }
        );
        queryDanmakuButtons(panel, "button[data-dm-speed]", "button[data-danmaku-speed]").forEach(
          (btn) => {
            const val = btn.dataset.dmSpeed ?? btn.dataset.danmakuSpeed;
            btn.setAttribute("aria-pressed", val === cfg.speed ? "true" : "false");
          }
        );
        queryDanmakuButtons(panel, "button[data-dm-size]", "button[data-danmaku-size]").forEach(
          (btn) => {
            const val = btn.dataset.dmSize ?? btn.dataset.danmakuSize;
            btn.setAttribute("aria-pressed", val === cfg.size ? "true" : "false");
          }
        );
        queryDanmakuButtons(
          panel,
          "button[data-dm-font-style]",
          "button[data-danmaku-font-style]"
        ).forEach((btn) => {
          const val = btn.dataset.dmFontStyle ?? btn.dataset.danmakuFontStyle;
          btn.setAttribute("aria-pressed", val === cfg.fontStyle ? "true" : "false");
        });
        queryDanmakuButtons(panel, "button[data-dm-type]", "button[data-danmaku-type]").forEach(
          (btn) => {
            const rawKey = btn.dataset.dmType ?? btn.dataset.danmakuType;
            const key = rawKey === "scroll" ? "scrolling" : rawKey;
            const active = Boolean(cfg.types && cfg.types[key] !== false);
            btn.setAttribute("aria-pressed", active ? "true" : "false");
          }
        );
        const chipsEl = panel.querySelector("[data-danmaku-keyword-chips]");
        renderDanmakuKeywordChips(chipsEl, cfg);
      });
    }

    function buildDanmakuSettingsBody(idPrefix) {
      const body = document.createElement("div");
      body.dataset.danmakuSettingsBody = "1";
      const isPrimary = !idPrefix;
      const isMobile = idPrefix === "mobile";
      body.className = isMobile
        ? "flex min-w-0 flex-col gap-2 px-3 pt-1 pb-2.5 text-xs text-white"
        : "flex min-w-0 flex-col gap-3 px-2 py-1.5 text-xs text-white";
      const opacityId = isPrimary ? "danmaku-opacity-slider" : `${idPrefix}-danmaku-opacity-slider`;
      const opacityValId = isPrimary
        ? "danmaku-opacity-value"
        : `${idPrefix}-danmaku-opacity-value`;
      const kwInputId = isPrimary
        ? "danmaku-settings-keyword-input"
        : `${idPrefix}-danmaku-keyword-input`;

      if (isPrimary) {
        const enableRow = document.createElement("div");
        enableRow.className = "flex items-center justify-between gap-3 py-0.5";
        const enableMeta = document.createElement("div");
        enableMeta.className = "flex flex-col";
        const enableLabel = document.createElement("span");
        enableLabel.className = "text-xs font-medium text-white";
        enableLabel.textContent = I18n.t("Show danmaku");
        const enableHint = document.createElement("span");
        enableHint.className = "text-[11px] text-white/55";
        enableHint.textContent = I18n.t("Preference saved");
        enableMeta.appendChild(enableLabel);
        enableMeta.appendChild(enableHint);
        const enableSwitch = document.createElement("button");
        enableSwitch.type = "button";
        enableSwitch.setAttribute("role", "switch");
        enableSwitch.setAttribute("aria-checked", "true");
        enableSwitch.setAttribute("aria-label", I18n.t("Show danmaku"));
        enableSwitch.setAttribute("data-danmaku-enabled-switch", "");
        enableSwitch.className =
          "miku-dm-switch relative inline-flex h-6 w-11 shrink-0 cursor-pointer items-center rounded-full bg-white/20 transition-colors outline-none focus-visible:ring-2 focus-visible:ring-white/70";
        const knob = document.createElement("span");
        knob.className =
          "miku-dm-switch-knob inline-block size-4 translate-x-1 rounded-full bg-white transition-transform";
        enableSwitch.appendChild(knob);
        enableSwitch.addEventListener("click", (e) => {
          e.stopPropagation();
          const next = getDanmakuSettings().enabled === false;
          setDanmakuEnabled(next, true);
        });
        enableRow.appendChild(enableMeta);
        enableRow.appendChild(enableSwitch);
        body.appendChild(enableRow);
      }

      if (!isLive && !isAudio) {
        const heatRow = document.createElement("div");
        heatRow.className = "flex items-center justify-between gap-3 py-0.5";
        const heatLabel = document.createElement("span");
        heatLabel.className = "text-xs font-medium text-white/85";
        heatLabel.textContent = I18n.t("Show density heatmap");
        const heatSwitch = document.createElement("button");
        heatSwitch.type = "button";
        heatSwitch.setAttribute("role", "switch");
        heatSwitch.setAttribute(
          "aria-checked",
          getDanmakuSettings().showHeatmap !== false ? "true" : "false"
        );
        heatSwitch.setAttribute("aria-label", I18n.t("Show density heatmap"));
        heatSwitch.setAttribute("data-danmaku-heatmap-switch", "");
        heatSwitch.className =
          "miku-dm-switch relative inline-flex h-6 w-11 shrink-0 cursor-pointer items-center rounded-full bg-white/20 transition-colors outline-none focus-visible:ring-2 focus-visible:ring-white/70";
        const heatKnob = document.createElement("span");
        heatKnob.className =
          "miku-dm-switch-knob inline-block size-4 translate-x-1 rounded-full bg-white transition-transform";
        heatSwitch.appendChild(heatKnob);
        heatSwitch.addEventListener("click", (e) => {
          e.stopPropagation();
          const next = getDanmakuSettings().showHeatmap === false;
          updateDanmakuSettings({ showHeatmap: next }, "heatmap");
          renderScrubberHeatmap();
        });
        heatRow.appendChild(heatLabel);
        heatRow.appendChild(heatSwitch);
        body.appendChild(heatRow);
      }

      const opacityWrap = document.createElement("div");
      opacityWrap.className = "flex flex-col gap-1.5";
      const opacityHeader = document.createElement("div");
      opacityHeader.className = "flex items-center justify-between text-xs";
      const opacityLabel = document.createElement("label");
      opacityLabel.setAttribute("for", opacityId);
      opacityLabel.className = "font-medium text-white/75";
      opacityLabel.textContent = I18n.t("Opacity");
      const opacityVal = document.createElement("span");
      opacityVal.id = opacityValId;
      opacityVal.setAttribute("data-danmaku-opacity-value", "");
      opacityVal.className = "font-medium text-white tabular-nums";
      opacityVal.textContent = "100%";
      opacityHeader.appendChild(opacityLabel);
      opacityHeader.appendChild(opacityVal);
      const opacitySlider = document.createElement("input");
      opacitySlider.id = opacityId;
      opacitySlider.setAttribute("data-danmaku-opacity-slider", "");
      opacitySlider.type = "range";
      opacitySlider.min = "10";
      opacitySlider.max = "100";
      opacitySlider.step = "1";
      opacitySlider.value = "100";
      opacitySlider.setAttribute("aria-label", I18n.t("Opacity"));
      opacitySlider.className =
        "danmaku-range miku-dm-slider w-full outline-none focus-visible:ring-2 focus-visible:ring-white/70";
      let opacityDirty = false;
      opacitySlider.addEventListener("input", (e) => {
        const val = clamp(Math.round(Number(e.target.value)), 10, 100);
        opacityDirty = true;
        updateDanmakuSettings({ opacity: val }, "opacity", { persist: false });
      });
      opacitySlider.addEventListener("change", (e) => {
        const val = clamp(Math.round(Number(e.target.value)), 10, 100);
        opacityDirty = false;
        updateDanmakuSettings({ opacity: val }, "opacity", { persist: true });
      });
      opacitySlider.addEventListener("blur", () => {
        if (!opacityDirty) return;
        opacityDirty = false;
        const val = clamp(Math.round(Number(opacitySlider.value)), 10, 100);
        const cur = getDanmakuSettings();
        const normalized = normalizeDanmakuSettings({ ...cur, opacity: val }, cur.size);
        persistDanmakuSettings(normalized);
      });
      opacityWrap.appendChild(opacityHeader);
      opacityWrap.appendChild(opacitySlider);
      body.appendChild(opacityWrap);

      const makeSegGroup = (labelText, colsClass, items, onPick, radiusClass = "rounded-full") => {
        const wrap = document.createElement("div");
        wrap.className = "flex min-w-0 flex-col gap-1.5";
        const heading = document.createElement("span");
        heading.className = "text-xs font-medium text-white/75";
        heading.textContent = labelText;
        const grid = document.createElement("div");
        grid.className = `grid ${colsClass} min-w-0 gap-1 ${radiusClass} bg-black/45 dark:bg-white/[0.06] p-1 ring-1 ring-white/10`;
        grid.setAttribute("role", "group");
        grid.setAttribute("aria-label", labelText);
        items.forEach((item) => {
          const btn = document.createElement("button");
          btn.type = "button";
          Object.entries(item.attrs).forEach(([k, v]) => btn.setAttribute(k, v));
          btn.setAttribute("aria-pressed", "false");
          btn.className =
            "danmaku-seg-btn miku-dm-seg min-w-0 truncate cursor-pointer rounded-full px-1.5 py-1 text-[11px] font-medium text-white/75 hover:text-white transition-colors outline-none focus-visible:ring-2 focus-visible:ring-white/70";
          btn.textContent = item.label;
          btn.addEventListener("click", (e) => {
            e.stopPropagation();
            onPick(item.value);
          });
          grid.appendChild(btn);
        });
        wrap.appendChild(heading);
        wrap.appendChild(grid);
        return wrap;
      };

      body.appendChild(
        makeSegGroup(
          I18n.t("Display area"),
          "grid-cols-4",
          [25, 50, 75, 100].map((v) => ({
            label: `${v}%`,
            value: v,
            attrs: { "data-dm-area": String(v), "data-danmaku-area": String(v) },
          })),
          (val) => updateDanmakuSettings({ area: val }, "area")
        )
      );

      body.appendChild(
        makeSegGroup(
          I18n.t("Font size"),
          "grid-cols-3",
          [
            { label: I18n.t("Small"), value: "0.8" },
            { label: I18n.t("Medium"), value: "1" },
            { label: I18n.t("Large"), value: "1.25" },
          ].map((item) => ({
            label: item.label,
            value: item.value,
            attrs: { "data-dm-size": item.value, "data-danmaku-size": item.value },
          })),
          (val) => setDanmakuSizeByKey(val)
        )
      );

      body.appendChild(
        makeSegGroup(
          I18n.t("Font style"),
          "grid-cols-3",
          [
            { label: I18n.t("Modern"), value: "modern" },
            { label: I18n.t("Classic"), value: "classic" },
            { label: I18n.t("Soft"), value: "soft" },
            { label: I18n.t("Stroke"), value: "stroke" },
            { label: I18n.t("Bold"), value: "bold" },
          ].map((item) => ({
            label: item.label,
            value: item.value,
            attrs: { "data-dm-font-style": item.value, "data-danmaku-font-style": item.value },
          })),
          (val) => updateDanmakuSettings({ fontStyle: val }, "fontStyle"),
          "rounded-2xl"
        )
      );

      body.appendChild(
        makeSegGroup(
          I18n.t("Scroll speed"),
          "grid-cols-3",
          [
            { label: I18n.t("Slow"), value: "slow" },
            { label: I18n.t("Normal"), value: "normal" },
            { label: I18n.t("Fast"), value: "fast" },
          ].map((item) => ({
            label: item.label,
            value: item.value,
            attrs: { "data-dm-speed": item.value, "data-danmaku-speed": item.value },
          })),
          (val) => updateDanmakuSettings({ speed: val }, "speed")
        )
      );

      const sep = document.createElement("div");
      sep.className = "border-t border-white/10";
      body.appendChild(sep);

      const typesWrap = document.createElement("div");
      typesWrap.className = "flex flex-col gap-1.5";
      const typesHeading = document.createElement("span");
      typesHeading.className = "text-xs font-medium text-white/75";
      typesHeading.textContent = I18n.t("Filter types");
      const typesGroup = document.createElement("div");
      typesGroup.className = "flex flex-wrap items-center gap-1.5";
      typesGroup.setAttribute("role", "group");
      typesGroup.setAttribute("aria-label", I18n.t("Filter types"));
      [
        { key: "scrolling", legacy: "scroll", label: I18n.t("Scrolling") },
        { key: "top", legacy: "top", label: I18n.t("Top") },
        { key: "bottom", legacy: "bottom", label: I18n.t("Bottom") },
        { key: "colored", legacy: "colored", label: I18n.t("Colored") },
      ].forEach((item) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.setAttribute("data-dm-type", item.key);
        btn.setAttribute("data-danmaku-type", item.legacy);
        btn.setAttribute("aria-pressed", "true");
        btn.className =
          "danmaku-chip-btn miku-dm-pill cursor-pointer rounded-full border px-2.5 py-1 text-[11px] font-medium transition-colors outline-none focus-visible:ring-2 focus-visible:ring-white/70";
        btn.textContent = item.label;
        btn.addEventListener("click", (e) => {
          e.stopPropagation();
          const cur = getDanmakuSettings();
          const nextVal = !(cur.types && cur.types[item.key] !== false);
          updateDanmakuSettings({ types: { [item.key]: nextVal } }, "filter");
        });
        typesGroup.appendChild(btn);
      });
      typesWrap.appendChild(typesHeading);
      typesWrap.appendChild(typesGroup);
      body.appendChild(typesWrap);

      const kwWrap = document.createElement("div");
      kwWrap.className = "flex min-w-0 flex-col gap-2 pt-2 border-t border-white/10";
      const kwHeader = document.createElement("div");
      kwHeader.className = "flex min-w-0 flex-wrap items-center justify-between gap-x-2 gap-y-1";
      const kwLabel = document.createElement("label");
      kwLabel.setAttribute("for", kwInputId);
      kwLabel.className = "min-w-0 text-xs font-medium text-white/75";
      kwLabel.textContent = I18n.t("Keyword blocklist");
      const kwLink = document.createElement("a");
      kwLink.href = "/preferences#danmaku-blocklist";
      kwLink.className =
        "danmaku-pref-link shrink-0 text-[11px] font-medium hover:underline outline-none focus-visible:ring-2 focus-visible:ring-white/70 rounded";
      kwLink.textContent = I18n.t("Manage on Preferences →");
      kwHeader.appendChild(kwLabel);
      kwHeader.appendChild(kwLink);

      const kwInputRow = document.createElement("div");
      kwInputRow.className = "flex min-w-0 items-center gap-1.5";
      const kwInput = document.createElement("input");
      kwInput.id = kwInputId;
      kwInput.setAttribute("data-danmaku-keyword-input", "");
      kwInput.type = "text";
      kwInput.autocomplete = "off";
      kwInput.placeholder = I18n.t("Add keyword...");
      kwInput.className =
        "min-w-0 flex-1 rounded-lg border border-white/15 bg-black/45 dark:bg-white/[0.06] px-2.5 py-1.5 text-xs text-white placeholder:text-white/45 outline-none focus:border-white/45 focus:ring-1 focus:ring-white/45";
      const kwAddBtn = document.createElement("button");
      kwAddBtn.type = "button";
      kwAddBtn.setAttribute("data-danmaku-keyword-add", "");
      kwAddBtn.className =
        "shrink-0 cursor-pointer rounded-lg border border-white/15 bg-white/12 px-3 py-1.5 text-xs font-medium text-white hover:bg-white/20 transition-colors outline-none focus-visible:ring-2 focus-visible:ring-white/70";
      kwAddBtn.textContent = I18n.t("Add");
      const addKeyword = () => {
        const val = String(kwInput.value || "").trim();
        if (!val) return;
        const cur = getDanmakuSettings();
        const nextKeywords = normalizeDanmakuKeywords([...cur.keywords, val]);
        kwInput.value = "";
        updateDanmakuSettings({ keywords: nextKeywords }, "filter");
      };
      kwAddBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        addKeyword();
      });
      kwInput.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          e.stopPropagation();
          addKeyword();
        }
      });
      kwInputRow.appendChild(kwInput);
      kwInputRow.appendChild(kwAddBtn);

      const kwChips = document.createElement("div");
      kwChips.setAttribute("data-danmaku-keyword-chips", "");
      kwChips.className = "flex flex-wrap items-center gap-1.5";

      kwWrap.appendChild(kwHeader);
      kwWrap.appendChild(kwInputRow);
      kwWrap.appendChild(kwChips);
      body.appendChild(kwWrap);

      const resetRow = document.createElement("div");
      resetRow.className = "flex justify-end pt-1 border-t border-white/10";
      const resetBtn = document.createElement("button");
      resetBtn.type = "button";
      resetBtn.setAttribute("data-danmaku-reset", "");
      resetBtn.className =
        "cursor-pointer rounded px-2 py-1 text-xs font-medium text-white/65 hover:text-white transition-colors outline-none focus-visible:ring-2 focus-visible:ring-white/70";
      resetBtn.textContent = I18n.t("Reset defaults");
      resetBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        const defaults = normalizeDanmakuSettings({}, DEFAULT_DANMAKU_SIZE_KEY);
        updateDanmakuSettings(defaults, "reset");
        setDanmakuEnabled(true, true);
      });
      resetRow.appendChild(resetBtn);
      body.appendChild(resetRow);

      return body;
    }

    function populateDanmakuSettingsSubView(view) {
      if (!view || view.querySelector("[data-danmaku-settings-body]")) return;
      view.innerHTML = "";
      view.appendChild(makeSubmenuHeader(I18n.t("Danmaku settings"), "main"));
      view.appendChild(buildDanmakuSettingsBody(""));
    }

    function ensureDesktopDanmakuSettingsSubView() {
      if (!settingsList || isAudio) return null;
      const existing = settingsList.querySelector('[data-menu-view="danmaku-settings"]');
      if (existing) {
        populateDanmakuSettingsSubView(existing);
      }
      return existing;
    }

    function openDesktopDanmakuSettingsSubView() {
      const view = ensureDesktopDanmakuSettingsSubView();
      syncDanmakuSettingsPanels();
      return Boolean(view && !view.hidden);
    }

    function ensureMobileDanmakuSettingsBody() {
      if (!mobileDanmakuSettingsPanel) return;
      if (!mobileDanmakuSettingsPanel.querySelector("[data-danmaku-settings-body]")) {
        mobileDanmakuSettingsPanel.innerHTML = "";
        mobileDanmakuSettingsPanel.appendChild(buildDanmakuSettingsBody("mobile"));
      }
    }

    function ensureDefaultSettingsMenu() {
      if (!settingsList || isAudio || settingsList.children.length > 0) {
        ensureDesktopDanmakuSettingsSubView();
        return;
      }
      const main = document.createElement("div");
      main.dataset.menuView = "main";
      main.className = "flex flex-col gap-0.5";
      main.appendChild(
        makeMenuNavRow(
          "danmaku",
          I18n.t("Danmaku settings"),
          "data-danmaku-settings-value",
          "danmaku-settings",
          () => {
            ensureDesktopDanmakuSettingsSubView();
            syncDanmakuSettingsPanels();
          }
        )
      );
      appendStatsMenuItem(main);
      settingsList.appendChild(main);
      const view = document.createElement("div");
      view.dataset.menuView = "danmaku-settings";
      view.className = "flex flex-col gap-1";
      view.hidden = true;
      populateDanmakuSettingsSubView(view);
      settingsList.appendChild(view);
      syncStatsToggleState();
    }

    return {
      syncDanmakuSizeMenu,
      syncDanmakuOpacityControls,
      syncDanmakuSettingsPanels,
      buildDanmakuSettingsBody,
      ensureDesktopDanmakuSettingsSubView,
      openDesktopDanmakuSettingsSubView,
      ensureMobileDanmakuSettingsBody,
      ensureDefaultSettingsMenu,
    };
  }

  function createCaptionsMenuController(ctx) {
    const {
      captionsList,
      mobileCaptionsTracks,
      mobileSecondaryCaptionSection,
      mobileSecondaryCaptionTracks,
      mobileCaptionSettingsPanel,
      subtitleEntries,
      MENU_ICONS: baseMenuIcons,
      CAPTION_FONT_SIZES,
      CAPTION_BG_OPACITIES,
      CAPTION_POSITIONS,
      CAPTION_OFFSET_STEP = 0.5,
      getCaptionOffsetSec,
      formatCaptionOffset,
      getCaptionPositionLabel = (key) =>
        key === "raised" ? I18n.t("Raised") : key === "high" ? I18n.t("High") : I18n.t("Default"),
      updateCaptionStyle,
      applyCaptionOffset,
      resetCaptionStyle,
      selectSubtitleTrack,
      selectSecondarySubtitleTrack,
      closeCaptions,
      closeMobileSheet,
      makeOptionButton,
      makeSubmenuHeader,
      syncCaptionsState,
      syncCaptionStyleUI,
      syncCaptionOffsetUI,
      switchCaptionsView,
      setCaptionsMenuInvoker,
      openTranscriptPanel,
    } = ctx;
    const MENU_ICONS = { ...baseMenuIcons, ...EXTRA_MENU_ICONS };

    function buildCaptionStyleControls(bodyClass) {
      const wrap = document.createDocumentFragment();
      const body = document.createElement("div");
      body.className = bodyClass || "px-2.5 py-2 space-y-3";

      function makeStyleSection(titleText, groupName, gridCls, optionsList, onPick) {
        const section = document.createElement("div");
        const heading = document.createElement("div");
        heading.className = "text-[11px] font-medium text-white/65 mb-1.5";
        heading.textContent = titleText;
        section.appendChild(heading);

        const group = document.createElement("div");
        group.dataset.captionStyleGroup = groupName;
        group.className = gridCls;
        optionsList.forEach(({ label, dataset }) => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.setAttribute("role", "menuitemradio");
          btn.className =
            "text-xs font-medium transition-colors outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-white/70";
          Object.keys(dataset).forEach((k) => {
            btn.dataset[k] = String(dataset[k]);
          });
          btn.textContent = label;
          btn.addEventListener("click", (e) => {
            e.stopPropagation();
            onPick(btn);
          });
          group.appendChild(btn);
        });
        section.appendChild(group);
        return section;
      }

      body.appendChild(
        makeStyleSection(
          I18n.t("Font size"),
          "font-size",
          "grid grid-cols-4 gap-1.5",
          CAPTION_FONT_SIZES.map((size) => ({
            label: size,
            dataset: { captionFontSize: size },
          })),
          (btn) => updateCaptionStyle({ fontSize: btn.dataset.captionFontSize })
        )
      );

      body.appendChild(
        makeStyleSection(
          I18n.t("Background opacity"),
          "bg-opacity",
          "grid grid-cols-4 gap-1.5",
          CAPTION_BG_OPACITIES.map((item) => ({
            label: item.key,
            dataset: { captionBgOpacity: item.key },
          })),
          (btn) => updateCaptionStyle({ bgOpacity: btn.dataset.captionBgOpacity })
        )
      );

      body.appendChild(
        makeStyleSection(
          I18n.t("Position"),
          "position",
          "grid grid-cols-3 gap-1.5",
          CAPTION_POSITIONS.map((item) => ({
            label: getCaptionPositionLabel(item.key),
            dataset: { captionPosition: item.key },
          })),
          (btn) => updateCaptionStyle({ position: btn.dataset.captionPosition })
        )
      );

      const offsetSection = document.createElement("div");
      const offsetHeading = document.createElement("div");
      offsetHeading.className = "text-[11px] font-medium text-white/65 mb-1.5";
      offsetHeading.textContent = I18n.t("Timing offset");
      offsetSection.appendChild(offsetHeading);
      const offsetControls = document.createElement("div");
      offsetControls.className = "flex items-center gap-1.5";
      const makeOffsetBtn = (labelText, delta, extraAttr) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.setAttribute("role", "menuitem");
        if (delta !== null) {
          btn.dataset.captionOffsetStep = String(delta);
        } else if (extraAttr) {
          btn.dataset[extraAttr] = "1";
        }
        btn.className =
          "rounded-lg border border-white/15 bg-white/8 px-2 py-1 text-xs font-medium text-white/90 hover:bg-white/16 transition-colors outline-none focus-visible:ring-2 focus-visible:ring-white/70";
        btn.textContent = labelText;
        btn.addEventListener("click", (e) => {
          e.stopPropagation();
          applyCaptionOffset(delta === null ? 0 : getCaptionOffsetSec() + delta);
        });
        return btn;
      };
      const offsetVal = document.createElement("span");
      offsetVal.dataset.captionOffsetValue = "1";
      offsetVal.className = "flex-1 text-center text-xs font-medium text-white tabular-nums";
      offsetVal.textContent = formatCaptionOffset(getCaptionOffsetSec());
      offsetControls.appendChild(makeOffsetBtn("-0.5s", -CAPTION_OFFSET_STEP));
      offsetControls.appendChild(offsetVal);
      offsetControls.appendChild(makeOffsetBtn("+0.5s", CAPTION_OFFSET_STEP));
      offsetControls.appendChild(makeOffsetBtn(I18n.t("Reset"), null, "captionOffsetReset"));
      offsetSection.appendChild(offsetControls);
      body.appendChild(offsetSection);

      wrap.appendChild(body);

      const footerSep = document.createElement("div");
      footerSep.className = "my-1 h-px bg-white/10";
      wrap.appendChild(footerSep);

      const resetBtn = document.createElement("button");
      resetBtn.type = "button";
      resetBtn.setAttribute("role", "menuitem");
      resetBtn.dataset.captionReset = "1";
      resetBtn.className =
        "w-full rounded-xl px-3 py-2 text-xs transition-colors outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-white/70";
      resetBtn.textContent = I18n.t("Reset to defaults");
      resetBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        resetCaptionStyle();
      });
      wrap.appendChild(resetBtn);

      return wrap;
    }

    const CAPTION_SUBMENU_HEADER_OPTS = {
      buttonClass:
        "w-full flex items-center gap-2 rounded-xl px-3 py-2 text-xs font-semibold text-white/80 hover:bg-white/12 transition-colors outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-white/70",
    };

    function appendSubtitleTrackRows(container, { datasetKey, makeRow, onSelect }) {
      container.appendChild(makeRow(I18n.t("Off"), { [datasetKey]: "off" }, () => onSelect(null)));
      subtitleEntries.forEach((entry, idx) => {
        container.appendChild(
          makeRow(
            entry.label || entry.srclang,
            { [datasetKey]: idx, captionLang: entry.srclang },
            () => onSelect(entry.track)
          )
        );
      });
    }

    function makeCaptionNavRow({
      datasetKey,
      iconHtml,
      labelText,
      valueDatasetKey,
      valueText,
      showChevron,
      onClick,
    }) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.setAttribute("role", "menuitem");
      btn.dataset[datasetKey] = "1";
      btn.className =
        "w-full flex items-center justify-between gap-4 rounded-xl px-3 py-2.5 text-xs font-medium text-white/90 hover:bg-white/12 transition-colors outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-white/70";
      const left = document.createElement("span");
      left.className = "flex items-center gap-2.5";
      if (iconHtml) {
        const icon = document.createElement("span");
        icon.className = "inline-flex items-center justify-center";
        icon.innerHTML = iconHtml;
        left.appendChild(icon);
      }
      const label = document.createElement("span");
      label.textContent = labelText;
      left.appendChild(label);
      btn.appendChild(left);
      if (valueDatasetKey) {
        const right = document.createElement("span");
        right.className = "ml-auto inline-flex items-center gap-1 text-white/55";
        const val = document.createElement("span");
        val.dataset[valueDatasetKey] = "1";
        val.className = "text-[11px] max-w-20 truncate";
        val.textContent = valueText || "";
        right.appendChild(val);
        if (showChevron) {
          const chev = document.createElement("span");
          chev.className = "inline-flex items-center justify-center";
          chev.innerHTML = MENU_ICONS.chevronRight;
          right.appendChild(chev);
        }
        btn.appendChild(right);
      } else if (showChevron) {
        const chev = document.createElement("span");
        chev.className = "ml-auto inline-flex items-center justify-center text-white/55";
        chev.innerHTML = MENU_ICONS.chevronRight;
        btn.appendChild(chev);
      }
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        onClick(btn);
      });
      return btn;
    }

    function buildMobileCaptionsContent() {
      if (mobileCaptionsTracks) {
        mobileCaptionsTracks.innerHTML = "";
        const makeTrackRow = (labelText, datasetMap, onPick) => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.setAttribute("role", "menuitemradio");
          btn.setAttribute("aria-checked", "false");
          btn.className =
            "group flex min-h-10 w-full min-w-0 items-center justify-between gap-2 px-3 py-2 text-left text-[13px] font-medium text-white/90 transition-colors hover:bg-white/[0.06]";
          Object.keys(datasetMap).forEach((k) => {
            btn.dataset[k] = String(datasetMap[k]);
          });
          const labelSpan = document.createElement("span");
          labelSpan.className = "min-w-0 truncate";
          labelSpan.textContent = labelText;
          btn.appendChild(labelSpan);
          const checkWrap = document.createElement("span");
          checkWrap.className = "inline-flex shrink-0 items-center justify-center";
          checkWrap.innerHTML = MENU_ICONS.check;
          btn.appendChild(checkWrap);
          btn.addEventListener("click", (e) => {
            e.stopPropagation();
            onPick();
          });
          return btn;
        };

        appendSubtitleTrackRows(mobileCaptionsTracks, {
          datasetKey: "captionTrack",
          makeRow: makeTrackRow,
          onSelect: (track) => {
            selectSubtitleTrack(track, true);
            closeMobileSheet();
          },
        });

        if (mobileSecondaryCaptionSection && mobileSecondaryCaptionTracks) {
          if (subtitleEntries.length > 1) {
            mobileSecondaryCaptionSection.classList.remove("hidden");
            mobileSecondaryCaptionTracks.innerHTML = "";
            appendSubtitleTrackRows(mobileSecondaryCaptionTracks, {
              datasetKey: "secondaryCaptionTrack",
              makeRow: makeTrackRow,
              onSelect: (track) => {
                selectSecondarySubtitleTrack(track, true);
              },
            });
          } else {
            mobileSecondaryCaptionSection.classList.add("hidden");
          }
        }
      }

      if (mobileCaptionSettingsPanel && mobileCaptionSettingsPanel.children.length === 0) {
        mobileCaptionSettingsPanel.appendChild(
          buildCaptionStyleControls("px-3 pt-1 pb-2.5 space-y-3")
        );
      }
    }

    function buildCaptionsMenu() {
      if (!captionsList || subtitleEntries.length === 0) return;
      if (captionsList.children.length > 0) return;
      captionsList.innerHTML = "";

      const main = document.createElement("div");
      main.dataset.menuView = "main";
      main.className = "flex flex-col gap-0.5";

      appendSubtitleTrackRows(main, {
        datasetKey: "captionTrack",
        makeRow: makeOptionButton,
        onSelect: (track) => {
          selectSubtitleTrack(track, true);
          closeCaptions();
        },
      });

      const sep = document.createElement("div");
      sep.className = "my-1 h-px bg-white/10";
      main.appendChild(sep);

      if (subtitleEntries.length > 1) {
        main.appendChild(
          makeCaptionNavRow({
            datasetKey: "captionSecondaryNav",
            labelText: I18n.t("Secondary track"),
            valueDatasetKey: "captionSecondaryValue",
            valueText: I18n.t("Off"),
            showChevron: true,
            onClick: (btn) => {
              syncCaptionsState();
              setCaptionsMenuInvoker(btn);
              switchCaptionsView("secondary", "forward");
            },
          })
        );
      }

      if (document.getElementById("transcript-card")) {
        main.appendChild(
          makeCaptionNavRow({
            datasetKey: "captionTranscriptNav",
            iconHtml: MENU_ICONS.transcript,
            labelText: I18n.t("Transcript"),
            onClick: () => {
              closeCaptions();
              openTranscriptPanel();
            },
          })
        );
      }

      main.appendChild(
        makeCaptionNavRow({
          datasetKey: "captionSettingsNav",
          iconHtml: MENU_ICONS.captionsSettings,
          labelText: I18n.t("Caption settings"),
          showChevron: true,
          onClick: (btn) => {
            syncCaptionStyleUI();
            setCaptionsMenuInvoker(btn);
            switchCaptionsView("settings", "forward");
          },
        })
      );
      captionsList.appendChild(main);

      const settingsView = document.createElement("div");
      settingsView.dataset.menuView = "settings";
      settingsView.className = "flex flex-col gap-0.5 w-64";
      settingsView.hidden = true;
      settingsView.appendChild(
        makeSubmenuHeader(
          I18n.t("Caption settings"),
          () => switchCaptionsView("main", "back"),
          CAPTION_SUBMENU_HEADER_OPTS
        )
      );
      settingsView.appendChild(buildCaptionStyleControls("px-2.5 py-2 space-y-3"));

      captionsList.appendChild(settingsView);

      if (subtitleEntries.length > 1) {
        const secondaryView = document.createElement("div");
        secondaryView.dataset.menuView = "secondary";
        secondaryView.className = "flex flex-col gap-0.5";
        secondaryView.hidden = true;
        secondaryView.appendChild(
          makeSubmenuHeader(
            I18n.t("Secondary track"),
            () => switchCaptionsView("main", "back"),
            CAPTION_SUBMENU_HEADER_OPTS
          )
        );
        appendSubtitleTrackRows(secondaryView, {
          datasetKey: "secondaryCaptionTrack",
          makeRow: makeOptionButton,
          onSelect: (track) => {
            selectSecondarySubtitleTrack(track, true);
            closeCaptions();
          },
        });
        captionsList.appendChild(secondaryView);
      }

      buildMobileCaptionsContent();
      syncCaptionStyleUI();
      syncCaptionOffsetUI();
    }

    return {
      buildCaptionStyleControls,
      buildMobileCaptionsContent,
      buildCaptionsMenu,
    };
  }

  function createContextMenuController(ctx) {
    const {
      root,
      video,
      contextMenuEl,
      isLive,
      isAudio,
      MENU_ICONS: baseMenuIcons,
      clamp,
      toggleLoop,
      toggleStats,
      showHud,
      isSettingsOpen,
      closeSettings,
      isCaptionsOpen,
      closeCaptions,
      isChaptersOpen,
      closeChapters,
      signal,
      onClose,
    } = ctx;
    const MENU_ICONS = { ...baseMenuIcons, ...EXTRA_MENU_ICONS };

    let contextMenuOpen = false;
    let contextMenuInvoker = null;

    function buildShareableVideoUrl(withTime) {
      const effectiveIsLive = Boolean(isLive || window.is_live);
      const effectiveIsAudio = Boolean(isAudio || window.is_audio);
      const isProgressiveAudio = Boolean(window.is_progressive_audio);
      const vid = String(window.current_vid || "");
      const rawIdx = Number(window.idx) || 0;
      const idx = Number.isInteger(rawIdx) && rawIdx > 0 ? rawIdx : 0;
      const epId = String(window.ep_id || "");
      const origin = String(window.location?.origin || "");
      const pathname = String(window.location?.pathname || "");
      const curTime = !effectiveIsLive && withTime ? Math.floor(Number(video.currentTime) || 0) : 0;
      const includeStart = !effectiveIsLive && Boolean(withTime && curTime > 0);

      if (
        (vid || epId) &&
        window.MikuShare &&
        typeof window.MikuShare.buildShareUrl === "function"
      ) {
        return window.MikuShare.buildShareUrl({
          destination: "miku",
          vid,
          idx,
          isLive: effectiveIsLive,
          isAudio: effectiveIsAudio,
          isProgressiveAudio,
          epId,
          pathname,
          origin,
          includeStart,
          startSeconds: includeStart ? curTime : null,
        });
      }

      let basePath;
      if (effectiveIsLive && vid) {
        basePath = "/live/" + encodeURIComponent(vid);
      } else if (isProgressiveAudio && vid) {
        if (vid.indexOf("am") === 0) {
          basePath = "/audio_list/" + encodeURIComponent(vid) + (idx > 0 ? ":" + idx : "");
        } else {
          basePath = "/audio/" + encodeURIComponent(vid);
        }
      } else if (epId && pathname.indexOf("/bangumi/play/") === 0) {
        basePath = "/bangumi/play/ep" + encodeURIComponent(epId);
      } else if (vid) {
        basePath = "/video/" + encodeURIComponent(vid) + (idx > 0 ? ":" + idx : "");
      } else if (epId) {
        basePath = "/bangumi/play/ep" + encodeURIComponent(epId);
      } else {
        basePath = pathname || "/";
      }

      try {
        const url = new URL(basePath, origin || "http://localhost");
        url.search = "";
        url.hash = "";
        if (effectiveIsAudio && !isProgressiveAudio && !effectiveIsLive) {
          url.searchParams.set("listen", "1");
        }
        if (includeStart) {
          url.searchParams.set("t", String(curTime));
        }
        return url.toString();
      } catch {
        const params = new URLSearchParams();
        if (effectiveIsAudio && !isProgressiveAudio && !effectiveIsLive) {
          params.set("listen", "1");
        }
        if (includeStart) {
          params.set("t", String(curTime));
        }
        const qs = params.toString();
        return origin + basePath + (qs ? "?" + qs : "");
      }
    }

    async function copyVideoUrlFromMenu(withTime) {
      const url = buildShareableVideoUrl(withTime);
      const copied =
        typeof window.helpers?.copyToClipboard === "function"
          ? await window.helpers.copyToClipboard(url)
          : false;
      showHud(
        "copy",
        copied
          ? withTime
            ? I18n.t("Copied URL at current time")
            : I18n.t("Copied video URL")
          : I18n.t("Failed to copy")
      );
    }

    function captureVideoFrameBlob() {
      return new Promise((resolve, reject) => {
        if (!video || video.readyState < 2 || !video.videoWidth || !video.videoHeight) {
          reject(new Error("frame_unavailable"));
          return;
        }
        try {
          const canvas = document.createElement("canvas");
          canvas.width = video.videoWidth;
          canvas.height = video.videoHeight;
          const ctx2d = canvas.getContext("2d");
          if (!ctx2d) {
            reject(new Error("canvas_unavailable"));
            return;
          }
          if (root?.dataset?.mirrored === "true") {
            ctx2d.save();
            ctx2d.translate(canvas.width, 0);
            ctx2d.scale(-1, 1);
            ctx2d.drawImage(video, 0, 0, canvas.width, canvas.height);
            ctx2d.restore();
          } else {
            ctx2d.drawImage(video, 0, 0, canvas.width, canvas.height);
          }
          canvas.toBlob((blob) => {
            if (blob) resolve(blob);
            else reject(new Error("blob_failed"));
          }, "image/png");
        } catch (err) {
          reject(err);
        }
      });
    }

    async function copyVideoFrameFromMenu() {
      if (
        !navigator.clipboard ||
        typeof navigator.clipboard.write !== "function" ||
        typeof ClipboardItem === "undefined"
      ) {
        showHud("copy", I18n.t("Clipboard image copy not supported"));
        return;
      }
      try {
        const blob = await captureVideoFrameBlob();
        await navigator.clipboard.write([new ClipboardItem({ "image/png": blob })]);
        showHud("copy", I18n.t("Frame copied"));
      } catch {
        showHud("copy", I18n.t("Unable to copy video frame"));
      }
    }

    async function saveVideoFrameFromMenu() {
      try {
        const blob = await captureVideoFrameBlob();
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        const vid = String(window.current_vid || "video").replace(/[^a-zA-Z0-9_-]/g, "");
        const ts = Math.floor(Number(video.currentTime) || 0);
        a.href = url;
        a.download = `${vid}_${ts}s.png`;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
        showHud("copy", I18n.t("Frame saved"));
      } catch {
        showHud("copy", I18n.t("Unable to save video frame"));
      }
    }

    function close(restoreFocus) {
      if (!contextMenuEl || !contextMenuOpen) return;
      contextMenuOpen = false;
      contextMenuEl.hidden = true;
      contextMenuEl.inert = true;
      contextMenuEl.classList.add("hidden");
      if (restoreFocus && contextMenuInvoker && typeof contextMenuInvoker.focus === "function") {
        contextMenuInvoker.focus();
      }
      contextMenuInvoker = null;
      onClose?.();
    }

    function open(clientX, clientY, invoker) {
      if (!contextMenuEl || !root) return;
      if (isSettingsOpen()) closeSettings();
      if (isCaptionsOpen()) closeCaptions();
      if (isChaptersOpen()) closeChapters(false);
      contextMenuInvoker = invoker || null;
      contextMenuEl.innerHTML = "";

      const addItem = (opts) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.setAttribute("role", opts.role || "menuitem");
        if (opts.role === "menuitemcheckbox") {
          btn.setAttribute("aria-checked", opts.checked ? "true" : "false");
          if (opts.checked) btn.classList.add("active");
        }
        if (opts.action) btn.dataset.contextAction = opts.action;
        btn.className =
          "group w-full flex items-center justify-between gap-3 rounded-xl px-3 py-2 text-left text-xs font-medium text-white/90 hover:bg-white/12 transition-colors outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-white/70 cursor-pointer";
        const left = document.createElement("span");
        left.className = "flex items-center gap-2.5 min-w-0";
        if (opts.icon) {
          const ic = document.createElement("span");
          ic.className = "inline-flex items-center justify-center shrink-0";
          ic.innerHTML = opts.icon;
          left.appendChild(ic);
        }
        const txt = document.createElement("span");
        txt.className = "truncate";
        txt.textContent = opts.label;
        left.appendChild(txt);
        btn.appendChild(left);
        if (opts.role === "menuitemcheckbox") {
          const chk = document.createElement("span");
          chk.className = "inline-flex shrink-0 items-center justify-center";
          chk.innerHTML = MENU_ICONS.check;
          btn.appendChild(chk);
        }
        btn.addEventListener("click", (e) => {
          e.stopPropagation();
          close(false);
          opts.onSelect();
        });
        contextMenuEl.appendChild(btn);
      };

      if (!isLive) {
        addItem({
          action: "loop",
          role: "menuitemcheckbox",
          checked:
            typeof ctx.isLoopEnabled === "function"
              ? Boolean(ctx.isLoopEnabled())
              : Boolean(video.loop),
          icon: MENU_ICONS.loop,
          label: I18n.t("Loop"),
          onSelect: () => toggleLoop(true),
        });
        addItem({
          action: "ab-set-a",
          icon: MENU_ICONS.loop,
          label: I18n.t("Set loop start (A)"),
          onSelect: () => ctx.setAbPoint?.("a", video.currentTime, true),
        });
        addItem({
          action: "ab-set-b",
          icon: MENU_ICONS.loop,
          label: I18n.t("Set loop end (B)"),
          onSelect: () => ctx.setAbPoint?.("b", video.currentTime, true),
        });
        if (ctx.hasAbLoop?.()) {
          addItem({
            action: "ab-clear",
            icon: MENU_ICONS.loop,
            label: I18n.t("Clear A-B loop"),
            onSelect: () => ctx.clearAbLoop?.(true),
          });
        }
      }
      addItem({
        action: "copy-url",
        icon: MENU_ICONS.copy,
        label: I18n.t("Copy video URL"),
        onSelect: () => copyVideoUrlFromMenu(false),
      });
      if (!isLive) {
        addItem({
          action: "copy-url-time",
          icon: MENU_ICONS.copy,
          label: I18n.t("Copy video URL at current time"),
          onSelect: () => copyVideoUrlFromMenu(true),
        });
      }
      if (!isAudio) {
        addItem({
          action: "mirror",
          role: "menuitemcheckbox",
          checked: Boolean(ctx.isMirrored?.()),
          icon: EXTRA_MENU_ICONS.mirror,
          label: I18n.t("Mirror video"),
          onSelect: () => ctx.toggleMirror?.(true),
        });
        const canCopyFrame =
          typeof navigator !== "undefined" &&
          Boolean(navigator.clipboard) &&
          typeof navigator.clipboard.write === "function" &&
          typeof ClipboardItem !== "undefined";
        if (canCopyFrame) {
          addItem({
            action: "copy-frame",
            icon: MENU_ICONS.image,
            label: I18n.t("Copy video frame"),
            onSelect: () => copyVideoFrameFromMenu(),
          });
        }
        addItem({
          action: "save-frame",
          icon: MENU_ICONS.download,
          label: I18n.t("Save video frame"),
          onSelect: () => saveVideoFrameFromMenu(),
        });
        const pipSupported =
          typeof ctx.isPipSupported === "function"
            ? ctx.isPipSupported()
            : typeof document !== "undefined" &&
              document.pictureInPictureEnabled &&
              !video.disablePictureInPicture &&
              typeof video.requestPictureInPicture === "function";
        if (pipSupported) {
          addItem({
            action: "pip",
            icon: MENU_ICONS.pip,
            label: I18n.t("Picture-in-Picture"),
            onSelect: () => ctx.togglePip(),
          });
        }
      }
      addItem({
        action: "stats",
        icon: MENU_ICONS.stats,
        label: I18n.t("Stats for nerds"),
        onSelect: () => toggleStats(),
      });

      contextMenuEl.hidden = false;
      contextMenuEl.inert = false;
      contextMenuEl.classList.remove("hidden");
      contextMenuEl.scrollTop = 0;
      contextMenuOpen = true;

      const rootRect = root.getBoundingClientRect();
      const rootW = rootRect.width || 320;
      const rootH = rootRect.height || 240;
      const maxMenuW = Math.max(0, rootW - 16);
      const maxMenuH = Math.max(0, rootH - 16);
      const rawMenuW = contextMenuEl.offsetWidth || 224;
      const rawMenuH = contextMenuEl.offsetHeight || 220;
      const menuW = maxMenuW > 0 ? Math.min(rawMenuW, maxMenuW) : rawMenuW;
      const menuH = maxMenuH > 0 ? Math.min(rawMenuH, maxMenuH) : rawMenuH;
      const relX = clientX - rootRect.left;
      const relY = clientY - rootRect.top;
      const maxX = Math.max(8, rootW - menuW - 8);
      const maxY = Math.max(8, rootH - menuH - 8);
      const clampedX = clamp(relX, 8, maxX);
      const clampedY = clamp(relY, 8, maxY);
      contextMenuEl.style.left = clampedX + "px";
      contextMenuEl.style.top = clampedY + "px";

      const firstItem = contextMenuEl.querySelector("button");
      firstItem?.focus?.({ preventScroll: true });
    }

    if (contextMenuEl) {
      contextMenuEl.addEventListener("click", (e) => e.stopPropagation(), { signal });
      contextMenuEl.addEventListener("pointerdown", (e) => e.stopPropagation(), { signal });
      contextMenuEl.addEventListener(
        "keydown",
        (e) => {
          if (!contextMenuOpen) return;
          const items = Array.from(contextMenuEl.querySelectorAll("button:not(:disabled)"));
          if (!items.length) return;
          const idx = items.indexOf(document.activeElement);
          if (e.key === "ArrowDown") {
            e.preventDefault();
            items[(idx + 1) % items.length].focus();
          } else if (e.key === "ArrowUp") {
            e.preventDefault();
            items[(idx - 1 + items.length) % items.length].focus();
          } else if (e.key === "Home") {
            e.preventDefault();
            items[0].focus();
          } else if (e.key === "End") {
            e.preventDefault();
            items[items.length - 1].focus();
          } else if (e.key === "Escape") {
            e.preventDefault();
            close(true);
          }
        },
        { signal }
      );
    }

    return {
      open,
      close,
      isOpen: () => contextMenuOpen,
      copyVideoUrl: copyVideoUrlFromMenu,
      copyVideoFrame: copyVideoFrameFromMenu,
      saveVideoFrame: saveVideoFrameFromMenu,
      captureVideoFrameBlob,
    };
  }

  function createExtraSettingsSubViews(ctx) {
    const {
      video,
      isLive,
      isAudio,
      PLAYBACK_SPEEDS,
      VOLUME_BOOST_LEVELS = DEFAULT_VOLUME_BOOST_LEVELS,
      getSleepTimerPresets,
      makeSubmenuHeader,
      makeOptionButton,
      makeMenuToggleRow,
      setPlaybackRate,
      clampPlaybackRate,
      formatPlaybackRate,
      toggleLoop,
      setAbPoint,
      nudgeAbPoint,
      clearAbLoop,
      setSleepTimer,
      setVolumeBoost,
      togglePip,
      isPipSupported,
      isPipActive,
      runMenuAction,
      closeSettings,
    } = ctx;

    function buildSpeedSubView() {
      const view = document.createElement("div");
      view.dataset.menuView = "speed";
      view.className = "flex flex-col gap-0.5";
      view.hidden = true;
      view.appendChild(makeSubmenuHeader(I18n.t("Playback speed"), "main"));

      const customWrap = document.createElement("div");
      customWrap.className = "flex flex-col gap-1.5 px-2.5 py-2 border-b border-white/10 mb-0.5";
      const headerRow = document.createElement("div");
      headerRow.className = "flex items-center justify-between text-[11px] text-white/75";
      const customLbl = document.createElement("span");
      customLbl.textContent = I18n.t("Custom speed");
      const readout = document.createElement("span");
      readout.setAttribute("data-speed-readout", "");
      readout.className = "font-semibold text-white tabular-nums";
      readout.textContent = formatPlaybackRate(video.playbackRate || 1);
      headerRow.appendChild(customLbl);
      headerRow.appendChild(readout);

      const ctrlRow = document.createElement("div");
      ctrlRow.className = "flex items-center gap-1.5 min-w-0";
      const decBtn = document.createElement("button");
      decBtn.type = "button";
      decBtn.setAttribute("data-speed-dec", "");
      decBtn.setAttribute("aria-label", I18n.t("Decrease speed by 0.05x"));
      decBtn.className =
        "inline-flex size-6 shrink-0 items-center justify-center rounded-md bg-white/10 text-xs font-semibold text-white hover:bg-white/20 cursor-pointer";
      decBtn.textContent = "−";
      decBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        setPlaybackRate(clampPlaybackRate((video.playbackRate || 1) - 0.05), false);
      });

      const slider = document.createElement("input");
      slider.type = "range";
      slider.min = "0.25";
      slider.max = "3";
      slider.step = "0.05";
      slider.value = String(clampPlaybackRate(video.playbackRate || 1));
      slider.setAttribute("data-speed-slider", "");
      slider.setAttribute("aria-label", I18n.t("Custom playback speed"));
      slider.className =
        "danmaku-range miku-dm-slider w-full min-w-0 flex-1 outline-none focus-visible:ring-2 focus-visible:ring-white/70";
      slider.addEventListener("input", (e) => {
        e.stopPropagation();
        setPlaybackRate(clampPlaybackRate(Number(slider.value)), false);
      });

      const incBtn = document.createElement("button");
      incBtn.type = "button";
      incBtn.setAttribute("data-speed-inc", "");
      incBtn.setAttribute("aria-label", I18n.t("Increase speed by 0.05x"));
      incBtn.className =
        "inline-flex size-6 shrink-0 items-center justify-center rounded-md bg-white/10 text-xs font-semibold text-white hover:bg-white/20 cursor-pointer";
      incBtn.textContent = "+";
      incBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        setPlaybackRate(clampPlaybackRate((video.playbackRate || 1) + 0.05), false);
      });

      ctrlRow.appendChild(decBtn);
      ctrlRow.appendChild(slider);
      ctrlRow.appendChild(incBtn);
      customWrap.appendChild(headerRow);
      customWrap.appendChild(ctrlRow);
      view.appendChild(customWrap);

      for (const rate of [...PLAYBACK_SPEEDS].reverse()) {
        const btn = makeOptionButton(rate + "x", { speedRate: rate }, () => {
          setPlaybackRate(rate, false);
          closeSettings();
        });
        view.appendChild(btn);
      }
      return view;
    }

    function buildLoopSubView() {
      const view = document.createElement("div");
      view.dataset.menuView = "loop";
      view.className = "flex flex-col gap-1";
      view.hidden = true;
      view.appendChild(makeSubmenuHeader(I18n.t("Loop"), "main"));

      const wholeRow = makeMenuToggleRow(
        "loop",
        I18n.t("Loop video"),
        "data-loop-toggle",
        "data-loop-whole-value",
        () => {
          toggleLoop(false);
        }
      );
      view.appendChild(wholeRow);

      const sep = document.createElement("div");
      sep.setAttribute("role", "separator");
      sep.className = "my-0.5 h-px bg-white/10";
      view.appendChild(sep);

      const abWrap = document.createElement("div");
      abWrap.className = "flex flex-col gap-2 px-2 py-1 text-xs text-white";

      const makePointRow = (which, labelText, setAttr, valAttr, decAttr, incAttr) => {
        const row = document.createElement("div");
        row.className = "flex items-center justify-between gap-1.5";
        const setBtn = document.createElement("button");
        setBtn.type = "button";
        setBtn.setAttribute(setAttr, "");
        setBtn.className =
          "flex-1 min-w-0 truncate rounded-lg bg-white/10 hover:bg-white/20 px-2 py-1 text-left text-xs font-medium text-white cursor-pointer";
        setBtn.textContent = labelText;
        setBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          setAbPoint(which, video.currentTime, false);
        });

        const valEl = document.createElement("span");
        valEl.setAttribute(valAttr, "");
        valEl.className = "text-[11px] text-white/70 tabular-nums shrink-0";
        valEl.textContent = "—";

        const dec = document.createElement("button");
        dec.type = "button";
        dec.setAttribute(decAttr, "");
        dec.disabled = true;
        dec.className =
          "rounded-md bg-white/10 hover:bg-white/20 disabled:opacity-35 px-1.5 py-0.5 text-[11px] tabular-nums text-white cursor-pointer";
        dec.textContent = "-1s";
        dec.addEventListener("click", (e) => {
          e.stopPropagation();
          nudgeAbPoint(which, -1);
        });

        const inc = document.createElement("button");
        inc.type = "button";
        inc.setAttribute(incAttr, "");
        inc.disabled = true;
        inc.className =
          "rounded-md bg-white/10 hover:bg-white/20 disabled:opacity-35 px-1.5 py-0.5 text-[11px] tabular-nums text-white cursor-pointer";
        inc.textContent = "+1s";
        inc.addEventListener("click", (e) => {
          e.stopPropagation();
          nudgeAbPoint(which, 1);
        });

        row.appendChild(setBtn);
        row.appendChild(valEl);
        row.appendChild(dec);
        row.appendChild(inc);
        return row;
      };

      abWrap.appendChild(
        makePointRow(
          "a",
          I18n.t("Set A"),
          "data-ab-set-a",
          "data-ab-a-value",
          "data-ab-a-dec",
          "data-ab-a-inc"
        )
      );
      abWrap.appendChild(
        makePointRow(
          "b",
          I18n.t("Set B"),
          "data-ab-set-b",
          "data-ab-b-value",
          "data-ab-b-dec",
          "data-ab-b-inc"
        )
      );

      const clearBtn = document.createElement("button");
      clearBtn.type = "button";
      clearBtn.setAttribute("data-ab-clear", "");
      clearBtn.disabled = true;
      clearBtn.className =
        "w-full rounded-lg bg-white/[0.08] hover:bg-white/15 disabled:opacity-35 px-2.5 py-1.5 text-xs font-medium text-white/90 cursor-pointer";
      clearBtn.textContent = I18n.t("Clear A-B");
      clearBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        clearAbLoop(false);
      });
      abWrap.appendChild(clearBtn);
      view.appendChild(abWrap);
      return view;
    }

    function buildToolsSubView() {
      const view = document.createElement("div");
      view.dataset.menuView = "tools";
      view.className = "flex flex-col gap-0.5";
      view.hidden = true;
      view.appendChild(makeSubmenuHeader(I18n.t("Tools"), "main"));

      const makeToolBtn = (label, iconHtml, attrName, onSelect, extraAttrs) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.setAttribute("role", "menuitem");
        btn.setAttribute(attrName, "");
        if (extraAttrs) {
          Object.entries(extraAttrs).forEach(([k, v]) => btn.setAttribute(k, v));
        }
        btn.className =
          "w-full flex items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-xs font-medium text-white/90 hover:bg-white/12 transition-colors outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-white/70 cursor-pointer";
        if (iconHtml) {
          const ic = document.createElement("span");
          ic.className = "inline-flex items-center justify-center shrink-0";
          ic.innerHTML = iconHtml;
          btn.appendChild(ic);
        }
        const txt = document.createElement("span");
        txt.className = "truncate";
        txt.textContent = label;
        btn.appendChild(txt);
        btn.addEventListener("click", (e) => {
          e.stopPropagation();
          closeSettings();
          onSelect();
        });
        return btn;
      };

      if (!isAudio && isPipSupported()) {
        view.appendChild(
          makeToolBtn(
            I18n.t("Picture-in-Picture"),
            EXTRA_MENU_ICONS.pip,
            "data-tools-pip",
            () => togglePip(),
            { "aria-pressed": isPipActive() ? "true" : "false" }
          )
        );
      }
      if (!isAudio) {
        view.appendChild(
          makeToolBtn(
            I18n.t("Save video frame"),
            EXTRA_MENU_ICONS.download,
            "data-tools-save-frame",
            () => runMenuAction("saveVideoFrame")
          )
        );
        const canCopyFrame =
          typeof navigator !== "undefined" &&
          Boolean(navigator.clipboard) &&
          typeof navigator.clipboard.write === "function" &&
          typeof ClipboardItem !== "undefined";
        if (canCopyFrame) {
          view.appendChild(
            makeToolBtn(
              I18n.t("Copy video frame"),
              EXTRA_MENU_ICONS.image,
              "data-tools-copy-frame",
              () => runMenuAction("copyVideoFrame")
            )
          );
        }
      }
      if (!isLive) {
        view.appendChild(
          makeToolBtn(
            I18n.t("Copy video URL at current time"),
            EXTRA_MENU_ICONS.copy,
            "data-tools-copy-url-time",
            () => runMenuAction("copyVideoUrl", true)
          )
        );
      }
      return view;
    }

    function buildSleepSubView() {
      const view = document.createElement("div");
      view.dataset.menuView = "sleep";
      view.className = "flex flex-col gap-0.5";
      view.hidden = true;
      view.appendChild(makeSubmenuHeader(I18n.t("Sleep timer"), "main"));
      getSleepTimerPresets().forEach((p) => {
        const btn = makeOptionButton(p.label, { sleepPreset: p.key }, () => {
          setSleepTimer(p.key, true);
          closeSettings();
        });
        view.appendChild(btn);
      });
      return view;
    }

    function buildBoostSubView() {
      const view = document.createElement("div");
      view.dataset.menuView = "boost";
      view.className = "flex flex-col gap-0.5";
      view.hidden = true;
      view.appendChild(makeSubmenuHeader(I18n.t("Volume boost"), "main"));
      VOLUME_BOOST_LEVELS.forEach((lvl) => {
        const label = lvl === 1 ? I18n.t("Off (100%)") : Math.round(lvl * 100) + "%";
        const btn = makeOptionButton(label, { boostLevel: lvl }, () => {
          setVolumeBoost(lvl, true);
          closeSettings();
        });
        view.appendChild(btn);
      });
      return view;
    }

    return {
      buildSpeedSubView,
      buildLoopSubView,
      buildToolsSubView,
      buildSleepSubView,
      buildBoostSubView,
    };
  }

  function createStatsController(ctx) {
    const {
      root,
      video,
      statsOverlay,
      statsCopyBtn,
      getStatsProvider,
      syncStatsToggleState,
      onStatsStateChange,
    } = ctx;
    const qs = (k) => (statsOverlay || root)?.querySelector?.(`[data-${k}]`) || null;
    const statsEngineEl = ctx.statsEngineEl || qs("stats-engine");
    const statsVideoCodecEl = ctx.statsVideoCodecEl || qs("stats-video-codec");
    const statsAudioCodecEl = ctx.statsAudioCodecEl || qs("stats-audio-codec");
    const statsResolutionEl = ctx.statsResolutionEl || qs("stats-resolution");
    const statsViewportEl = ctx.statsViewportEl || qs("stats-viewport");
    const statsDroppedFramesEl = ctx.statsDroppedFramesEl || qs("stats-dropped-frames");
    const statsBufferAheadEl = ctx.statsBufferAheadEl || qs("stats-buffer-ahead");
    const statsReconnectsEl = ctx.statsReconnectsEl || qs("stats-reconnects");

    let statsOpen = false;
    let statsTimer = null;
    let statsCopyTimer = null;

    function sanitizeStatsValue(value, fallback) {
      if (value == null) return fallback;
      const text = String(value).trim();
      if (!text) return fallback;
      if (/\b(?:https?|blob|data):\/\//i.test(text) || /^blob:/i.test(text)) {
        return fallback;
      }
      return text;
    }

    function computeBufferAheadSeconds() {
      try {
        const buffered = video.buffered;
        const currentTime = Number(video.currentTime);
        if (!buffered || buffered.length === 0 || !Number.isFinite(currentTime)) {
          return 0;
        }
        for (let i = 0; i < buffered.length; i++) {
          const start = buffered.start(i);
          const end = buffered.end(i);
          if (start <= currentTime + 0.5 && end >= currentTime) {
            return Math.max(0, end - currentTime);
          }
        }
        return 0;
      } catch {
        return null;
      }
    }

    function formatDroppedFrames(naLabel) {
      if (typeof video.getVideoPlaybackQuality !== "function") {
        return naLabel;
      }
      try {
        const quality = video.getVideoPlaybackQuality();
        if (!quality) return naLabel;
        const dropped = Number(quality.droppedVideoFrames);
        const total = Number(quality.totalVideoFrames);
        if (!Number.isFinite(dropped) || !Number.isFinite(total) || dropped < 0 || total < 0) {
          return naLabel;
        }
        const pct = total > 0 ? ((dropped / total) * 100).toFixed(2) : "0.00";
        return `${dropped.toLocaleString()} / ${total.toLocaleString()} (${pct}%)`;
      } catch {
        return naLabel;
      }
    }

    function formatViewportSize(naLabel) {
      try {
        const rect =
          typeof video.getBoundingClientRect === "function" ? video.getBoundingClientRect() : null;
        const width = Math.round(rect?.width || video.clientWidth || 0);
        const height = Math.round(rect?.height || video.clientHeight || 0);
        if (width > 0 && height > 0) {
          return `${width}x${height}`;
        }
      } catch {}
      return naLabel;
    }

    function getStatsSnapshot() {
      const naLabel = I18n.t("N/A");
      let raw = null;
      const provider = getStatsProvider();
      if (typeof provider === "function") {
        try {
          raw = provider();
        } catch {
          raw = null;
        }
      }
      const engine = sanitizeStatsValue(raw?.engine, naLabel);
      const videoCodec = sanitizeStatsValue(raw?.videoCodec, naLabel);
      const audioCodec = sanitizeStatsValue(raw?.audioCodec, naLabel);

      let resolution = sanitizeStatsValue(raw?.resolution, "");
      if (!resolution) {
        const vw = Number(video.videoWidth || raw?.width || 0);
        const vh = Number(video.videoHeight || raw?.height || 0);
        if (vw > 0 && vh > 0) {
          const fps = Number(raw?.fps || 0);
          resolution =
            Number.isFinite(fps) && fps > 0 ? `${vw}x${vh} @ ${Math.round(fps)}fps` : `${vw}x${vh}`;
        } else {
          resolution = naLabel;
        }
      }

      const viewport = formatViewportSize(naLabel);
      const droppedFrames = formatDroppedFrames(naLabel);
      const bufferAheadSec = computeBufferAheadSeconds();
      const bufferAhead =
        bufferAheadSec != null && Number.isFinite(bufferAheadSec)
          ? `${bufferAheadSec.toFixed(1)} s`
          : naLabel;
      const reconnectNum = Number(raw?.reconnects);
      const reconnects =
        Number.isFinite(reconnectNum) && reconnectNum >= 0 ? String(Math.floor(reconnectNum)) : "0";

      return {
        engine,
        videoCodec,
        audioCodec,
        resolution,
        viewport,
        droppedFrames,
        bufferAhead,
        reconnects,
      };
    }

    function refreshStats() {
      if (!statsOverlay) return;
      const snap = getStatsSnapshot();
      if (statsEngineEl) statsEngineEl.textContent = snap.engine;
      if (statsVideoCodecEl) statsVideoCodecEl.textContent = snap.videoCodec;
      if (statsAudioCodecEl) statsAudioCodecEl.textContent = snap.audioCodec;
      if (statsResolutionEl) statsResolutionEl.textContent = snap.resolution;
      if (statsViewportEl) statsViewportEl.textContent = snap.viewport;
      if (statsDroppedFramesEl) statsDroppedFramesEl.textContent = snap.droppedFrames;
      if (statsBufferAheadEl) statsBufferAheadEl.textContent = snap.bufferAhead;
      if (statsReconnectsEl) statsReconnectsEl.textContent = snap.reconnects;
    }

    function formatStatsForClipboard() {
      const snap = getStatsSnapshot();
      const engineLabel = I18n.t("Engine");
      const videoCodecLabel = I18n.t("Video codec");
      const audioCodecLabel = I18n.t("Audio codec");
      const resolutionLabel = I18n.t("Resolution");
      const viewportLabel = I18n.t("Viewport");
      const droppedFramesLabel = I18n.t("Dropped frames");
      const bufferAheadLabel = I18n.t("Buffer ahead");
      const reconnectsLabel = I18n.t("Reconnects");
      return [
        `${engineLabel}: ${snap.engine}`,
        `${videoCodecLabel}: ${snap.videoCodec}`,
        `${audioCodecLabel}: ${snap.audioCodec}`,
        `${resolutionLabel}: ${snap.resolution}`,
        `${viewportLabel}: ${snap.viewport}`,
        `${droppedFramesLabel}: ${snap.droppedFrames}`,
        `${bufferAheadLabel}: ${snap.bufferAhead}`,
        `${reconnectsLabel}: ${snap.reconnects}`,
      ].join("\n");
    }

    function open() {
      if (!statsOverlay) return;
      statsOpen = true;
      onStatsStateChange(true);
      statsOverlay.hidden = false;
      statsOverlay.inert = false;
      statsOverlay.removeAttribute("aria-hidden");
      statsOverlay.classList.remove("hidden");
      refreshStats();
      if (statsTimer) clearInterval(statsTimer);
      statsTimer = setInterval(refreshStats, 1000);
      syncStatsToggleState();
    }

    function close() {
      statsOpen = false;
      onStatsStateChange(false);
      if (statsTimer) {
        clearInterval(statsTimer);
        statsTimer = null;
      }
      if (statsCopyTimer) {
        clearTimeout(statsCopyTimer);
        statsCopyTimer = null;
      }
      if (statsCopyBtn) {
        statsCopyBtn.textContent = I18n.t("Copy");
      }
      if (statsOverlay) {
        statsOverlay.hidden = true;
        statsOverlay.inert = true;
        statsOverlay.setAttribute("aria-hidden", "true");
        statsOverlay.classList.add("hidden");
      }
      syncStatsToggleState();
    }

    function copy() {
      if (!statsCopyBtn) return;
      const text = formatStatsForClipboard();
      const showCopied = () => {
        if (statsCopyTimer) clearTimeout(statsCopyTimer);
        statsCopyBtn.textContent = I18n.t("Copied");
        statsCopyTimer = setTimeout(() => {
          statsCopyTimer = null;
          if (statsCopyBtn) statsCopyBtn.textContent = I18n.t("Copy");
        }, 1500);
      };
      const fallbackCopy = () => {
        try {
          const ta = document.createElement("textarea");
          ta.value = text;
          ta.setAttribute("readonly", "");
          ta.style.position = "fixed";
          ta.style.opacity = "0";
          document.body.appendChild(ta);
          ta.select();
          document.execCommand("copy");
          ta.remove();
          showCopied();
        } catch {}
      };
      if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
        navigator.clipboard.writeText(text).then(showCopied, fallbackCopy);
      } else {
        fallbackCopy();
      }
    }

    return {
      open,
      close,
      refresh: refreshStats,
      copy,
      isOpen: () => statsOpen,
    };
  }

  function createHelpDialog(ctx) {
    const { closeShortcuts, signal, isLive, isAudio } = ctx;
    const overlay = document.createElement("div");
    overlay.setAttribute("data-shortcuts-dialog", "");
    overlay.setAttribute("role", "dialog");
    overlay.setAttribute("aria-modal", "true");
    overlay.setAttribute("aria-label", I18n.t("Keyboard shortcuts"));
    overlay.className = "fixed inset-0 z-[70] flex items-center justify-center p-4";
    overlay.style.background = "rgba(0, 0, 0, 0.65)";

    const card = document.createElement("div");
    card.className =
      "w-full max-w-lg max-h-full overflow-y-auto rounded-2xl p-4 text-xs text-white shadow-2xl custom-scrollbar";
    card.style.background = "rgba(24, 24, 24, 0.96)";
    card.style.border = "1px solid rgba(255, 255, 255, 0.14)";

    const header = document.createElement("div");
    header.className = "flex items-center justify-between gap-2 pb-3 mb-3";
    header.style.borderBottom = "1px solid rgba(255, 255, 255, 0.12)";
    const title = document.createElement("span");
    title.className = "text-sm font-semibold text-white";
    title.textContent = I18n.t("Keyboard shortcuts");
    header.appendChild(title);

    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.setAttribute("data-shortcuts-close", "");
    closeBtn.setAttribute("aria-label", I18n.t("Close"));
    closeBtn.className =
      "inline-flex size-7 items-center justify-center rounded-lg text-white/75 hover:bg-white/12 hover:text-white transition-colors";
    closeBtn.textContent = "×";
    closeBtn.addEventListener(
      "click",
      (e) => {
        e.stopPropagation();
        closeShortcuts(true);
      },
      { signal }
    );
    header.appendChild(closeBtn);
    card.appendChild(header);

    const shortcuts = [["Space / K", I18n.t("Play / Pause")]];
    if (!isLive) {
      shortcuts.push(
        ["← / →", I18n.t("Seek ±5s")],
        ["J / L", I18n.t("Seek ±10s")],
        ["Shift+L", I18n.t("Loop")],
        ["Shift+A", I18n.t("Set loop start (A)")],
        ["Shift+B", I18n.t("Set loop end (B)")],
        ["Shift+X", I18n.t("Clear A-B loop")]
      );
      if (!isAudio) {
        shortcuts.push([", / .", I18n.t("Frame step (paused)")]);
      }
      shortcuts.push(
        ["Home / End", I18n.t("Start / End")],
        ["0 – 9", I18n.t("Jump to 0% – 90%")],
        ["< / >", I18n.t("Playback speed")]
      );
    }
    shortcuts.push(["↑ / ↓", I18n.t("Volume (focused)")], ["M", I18n.t("Mute / Unmute")]);
    if (!isAudio) {
      shortcuts.push(["F / T / I", I18n.t("Fullscreen / Theater / PiP")]);
    }
    if (!isLive && !isAudio) {
      shortcuts.push(["C / D", I18n.t("Captions / Danmaku")]);
    } else if (!isLive) {
      shortcuts.push(["C", I18n.t("Captions")]);
    } else if (!isAudio) {
      shortcuts.push(["D", I18n.t("Toggle danmaku")]);
    }
    if (!isAudio) {
      shortcuts.push(["Shift+H", I18n.t("Mirror video")]);
    }
    if (!isLive) {
      shortcuts.push(
        ["[ / Shift+P", I18n.t("Previous part / episode")],
        ["] / Shift+N", I18n.t("Next part / episode")],
        ["Shift+←", I18n.t("Previous chapter")],
        ["Shift+→", I18n.t("Next chapter")]
      );
    }
    shortcuts.push(["?", I18n.t("Toggle shortcuts")]);

    const list = document.createElement("div");
    list.className = "grid grid-cols-1 sm:grid-cols-2";
    list.style.columnGap = "1.5rem";
    list.style.rowGap = "0.5rem";
    for (const [keys, label] of shortcuts) {
      const row = document.createElement("div");
      row.className = "flex items-center justify-between gap-3";
      const desc = document.createElement("span");
      desc.className = "text-white/75 truncate";
      desc.textContent = label;
      const kbd = document.createElement("kbd");
      kbd.className = "shrink-0 rounded px-1.5 py-0.5 font-mono text-[11px] font-medium text-white";
      kbd.style.background = "rgba(255, 255, 255, 0.14)";
      kbd.textContent = keys;
      row.appendChild(desc);
      row.appendChild(kbd);
      list.appendChild(row);
    }
    card.appendChild(list);
    overlay.appendChild(card);

    overlay.addEventListener(
      "click",
      (e) => {
        e.stopPropagation();
        if (e.target === overlay) closeShortcuts(true);
      },
      { signal }
    );
    overlay.addEventListener(
      "pointerup",
      (e) => {
        e.stopPropagation();
      },
      { signal }
    );

    return overlay;
  }

  function createPlaybackExtrasController(deps) {
    const {
      root,
      video,
      isLive,
      SLEEP_TIMER_PRESETS = DEFAULT_SLEEP_TIMER_PRESETS,
      VOLUME_BOOST_LEVELS = DEFAULT_VOLUME_BOOST_LEVELS,
      settingsList,
      mobileSleepValue,
      mobileSleepOptions,
      mobileBoostPills,
      clamp,
      formatTime,
      showHud,
      syncLoopState,
    } = deps;
    const q = (sel) => root?.querySelector?.(sel) || null;
    const scrubberAbA = q("[data-scrubber-ab-a]");
    const scrubberAbB = q("[data-scrubber-ab-b]");
    const scrubberAbRange = q("[data-scrubber-ab-range]");
    const mobileAbClear = q("[data-mobile-ab-clear]");
    const mobileAbStatus = q("[data-mobile-ab-status]");
    const mobileMirrorSwitch = q("[data-mobile-mirror-switch]");
    const mobileMirrorKnob = q("[data-mobile-mirror-knob]");
    const mobileMirrorCheck = q("[data-mobile-mirror-check]");

    const boostGraphs = deps.boostAudioGraphs || fallbackBoostAudioGraphs;
    let abLoopA = null;
    let abLoopB = null;
    let mirrored = false;
    let sleepMode = "off";
    let sleepDeadline = null;
    let sleepIntervalId = null;
    let boostLevel = 1;
    let boostAudioCtx = null;
    let boostGainNode = null;
    let captionOffsetSec = 0;
    const captionCueOriginals = new Map();

    const cachedBoost = boostGraphs.get(video);
    if (cachedBoost) {
      if (cachedBoost.ctx?.state === "closed") {
        boostGraphs.delete(video);
      } else {
        boostAudioCtx = cachedBoost.ctx;
        boostGainNode = cachedBoost.gain;
        if (boostGainNode?.gain) boostGainNode.gain.value = 1;
        if (boostAudioCtx?.state === "suspended") {
          boostAudioCtx.resume?.().catch?.(() => {});
        }
      }
    }

    function syncMirrorState(isAudio, syncSwitchVisual) {
      const active = !isAudio && mirrored;
      if (root && root.dataset) {
        if (active) root.dataset.mirrored = "true";
        else delete root.dataset.mirrored;
      }
      if (settingsList) {
        const row = settingsList.querySelector("[data-mirror-toggle]");
        if (row) {
          row.setAttribute("aria-checked", active ? "true" : "false");
          row.classList.toggle("active", active);
        }
        const mv = settingsList.querySelector("[data-mirror-value]");
        if (mv) {
          mv.textContent = active ? I18n.t("On") : I18n.t("Off");
          mv.style.color = active ? "var(--player-primary, var(--theme-primary, #ff97b5))" : "";
        }
      }
      syncSwitchVisual(mobileMirrorSwitch, mobileMirrorKnob, mobileMirrorCheck, active);
    }

    function toggleMirror(withHud, isAudio, syncSwitchVisual) {
      if (isAudio) return;
      mirrored = !mirrored;
      syncMirrorState(isAudio, syncSwitchVisual);
      if (withHud) showHud("speed", mirrored ? I18n.t("Mirrored") : I18n.t("Normal"));
    }

    function formatCaptionOffset(sec) {
      const rounded = Math.round(sec * 10) / 10;
      if (Math.abs(rounded) < 0.05) return "0.0s";
      return (rounded > 0 ? "+" : "") + rounded.toFixed(1) + "s";
    }

    function getOriginalCueTiming(cue) {
      if (!cue) return { startTime: 0, endTime: 0 };
      let orig = captionCueOriginals.get(cue);
      if (!orig) {
        orig = { startTime: Number(cue.startTime) || 0, endTime: Number(cue.endTime) || 0 };
        captionCueOriginals.set(cue, orig);
      }
      return orig;
    }

    function applyOffsetToTrackCues(track) {
      if (!track || !track.cues) return;
      const cues = Array.from(track.cues);
      for (let i = 0; i < cues.length; i++) {
        const cue = cues[i];
        const orig = getOriginalCueTiming(cue);
        const rawStart = orig.startTime + captionOffsetSec;
        const rawEnd = orig.endTime + captionOffsetSec;
        let shiftedStart;
        let shiftedEnd;
        if (rawEnd <= 0) {
          shiftedStart = 0;
          shiftedEnd = 0;
        } else if (rawStart < 0) {
          shiftedStart = 0;
          shiftedEnd = rawEnd;
        } else {
          shiftedStart = rawStart;
          shiftedEnd = Math.max(shiftedStart + 0.05, rawEnd);
        }
        try {
          if (cue.endTime < shiftedStart) {
            cue.endTime = shiftedEnd;
            cue.startTime = shiftedStart;
          } else {
            cue.startTime = shiftedStart;
            cue.endTime = shiftedEnd;
          }
        } catch {}
      }
    }

    function syncCaptionOffsetUI(captionsList, mobileCaptionSettingsPanel) {
      const formatted = formatCaptionOffset(captionOffsetSec);
      [captionsList, mobileCaptionSettingsPanel].filter(Boolean).forEach((container) => {
        container.querySelectorAll("[data-caption-offset-value]").forEach((el) => {
          el.textContent = formatted;
        });
      });
    }

    function applyCaptionOffset(
      nextOffset,
      renderedSubtitles,
      captionsList,
      mobileCaptionSettingsPanel
    ) {
      captionOffsetSec = clamp(Math.round((Number(nextOffset) || 0) * 10) / 10, -60, 60);
      renderedSubtitles.forEach((track) => applyOffsetToTrackCues(track));
      syncCaptionOffsetUI(captionsList, mobileCaptionSettingsPanel);
    }

    function syncAbLoopUI() {
      const hasAny = abLoopA !== null || abLoopB !== null;
      const hasRange = abLoopA !== null && abLoopB !== null;
      const dur = Number(video.duration);
      const validDur = !isLive && Number.isFinite(dur) && dur > 0;
      if (scrubberAbA) {
        if (validDur && abLoopA !== null) {
          scrubberAbA.style.left = clamp((abLoopA / dur) * 100, 0, 100) + "%";
          scrubberAbA.classList.remove("hidden");
        } else {
          scrubberAbA.classList.add("hidden");
        }
      }
      if (scrubberAbB) {
        if (validDur && abLoopB !== null) {
          scrubberAbB.style.left = clamp((abLoopB / dur) * 100, 0, 100) + "%";
          scrubberAbB.classList.remove("hidden");
        } else {
          scrubberAbB.classList.add("hidden");
        }
      }
      if (scrubberAbRange) {
        if (validDur && hasRange) {
          const leftPct = clamp((abLoopA / dur) * 100, 0, 100);
          const rightPct = clamp((abLoopB / dur) * 100, 0, 100);
          scrubberAbRange.style.left = leftPct + "%";
          scrubberAbRange.style.width = Math.max(0, rightPct - leftPct) + "%";
          scrubberAbRange.classList.remove("hidden");
        } else {
          scrubberAbRange.classList.add("hidden");
        }
      }
      const fmtA = abLoopA !== null ? formatTime(abLoopA) : "—";
      const fmtB = abLoopB !== null ? formatTime(abLoopB) : "—";
      if (settingsList) {
        const aVal = settingsList.querySelector("[data-ab-a-value]");
        const bVal = settingsList.querySelector("[data-ab-b-value]");
        if (aVal) aVal.textContent = fmtA;
        if (bVal) bVal.textContent = fmtB;
        const aDec = settingsList.querySelector("[data-ab-a-dec]");
        const aInc = settingsList.querySelector("[data-ab-a-inc]");
        const bDec = settingsList.querySelector("[data-ab-b-dec]");
        const bInc = settingsList.querySelector("[data-ab-b-inc]");
        const clr = settingsList.querySelector("[data-ab-clear]");
        if (aDec) aDec.disabled = abLoopA === null;
        if (aInc) aInc.disabled = abLoopA === null;
        if (bDec) bDec.disabled = abLoopB === null;
        if (bInc) bInc.disabled = abLoopB === null;
        if (clr) clr.disabled = !hasAny;
      }
      if (mobileAbClear) mobileAbClear.disabled = !hasAny;
      if (mobileAbStatus) {
        if (hasAny) {
          mobileAbStatus.textContent = `A: ${fmtA} · B: ${fmtB}`;
          mobileAbStatus.classList.remove("hidden");
        } else {
          mobileAbStatus.textContent = "";
          mobileAbStatus.classList.add("hidden");
        }
      }
    }

    function setAbPoint(which, rawTime, withHud) {
      if (isLive) return;
      const dur = Number.isFinite(video.duration) && video.duration > 0 ? video.duration : Infinity;
      const t = clamp(Number.isFinite(rawTime) ? rawTime : Number(video.currentTime) || 0, 0, dur);
      if (which === "a") abLoopA = t;
      else abLoopB = t;
      if (abLoopA !== null && abLoopB !== null) {
        if (abLoopB < abLoopA) {
          const tmp = abLoopA;
          abLoopA = abLoopB;
          abLoopB = tmp;
        }
        if (abLoopB - abLoopA < 0.5) {
          if (abLoopA + 0.5 <= dur) abLoopB = abLoopA + 0.5;
          else abLoopA = Math.max(0, abLoopB - 0.5);
        }
      }
      syncLoopState();
      if (withHud) {
        const lbl = which === "a" ? `A ${formatTime(abLoopA)}` : `B ${formatTime(abLoopB)}`;
        showHud("loop", lbl);
      }
    }

    function nudgeAbPoint(which, delta) {
      if (isLive) return;
      const base = which === "a" ? abLoopA : abLoopB;
      if (base === null) return;
      setAbPoint(which, base + delta, false);
    }

    function clearAbLoop(withHud) {
      if (abLoopA === null && abLoopB === null) return;
      abLoopA = null;
      abLoopB = null;
      syncLoopState();
      if (withHud) showHud("loop", I18n.t("A-B cleared"));
    }

    const consumedSleepEndEvents = new WeakSet();

    function isSleepEndArmed() {
      return !isLive && sleepMode === "end";
    }

    function clearSleepTimer() {
      if (sleepIntervalId) {
        clearInterval(sleepIntervalId);
        sleepIntervalId = null;
      }
      sleepMode = "off";
      sleepDeadline = null;
      syncLoopState();
    }

    function getSleepTimerDisplayText() {
      if (sleepMode === "off") return I18n.t("Off");
      if (sleepMode === "end") return I18n.t("End of video");
      if (sleepDeadline) {
        const remSec = Math.max(0, Math.ceil((sleepDeadline - Date.now()) / 1000));
        return window.helpers.formatDuration(remSec);
      }
      return I18n.t("%(min)s min", { min: sleepMode });
    }

    function syncSleepUI() {
      const label = getSleepTimerDisplayText();
      if (settingsList) {
        const valEl = settingsList.querySelector("[data-sleep-value]");
        if (valEl) valEl.textContent = label;
        settingsList.querySelectorAll("button[data-sleep-preset]").forEach((btn) => {
          const active = btn.dataset.sleepPreset === sleepMode;
          btn.classList.toggle("active", active);
          btn.setAttribute("aria-checked", active ? "true" : "false");
        });
      }
      if (mobileSleepValue) mobileSleepValue.textContent = label;
      if (mobileSleepOptions) {
        mobileSleepOptions.querySelectorAll("button[data-mobile-sleep-preset]").forEach((btn) => {
          const active = btn.dataset.mobileSleepPreset === sleepMode;
          btn.setAttribute("aria-pressed", active ? "true" : "false");
          btn.classList.toggle("bg-white/[0.1]", active);
          btn.classList.toggle("font-semibold", active);
          btn.classList.toggle("text-[var(--player-primary,#ff97b5)]", active);
          btn.classList.toggle("text-white/85", !active);
          btn.classList.toggle("hover:bg-white/[0.06]", !active);
          const check = btn.querySelector("[data-sleep-check]");
          if (check) check.classList.toggle("hidden", !active);
        });
      }
    }

    function setSleepTimer(mode, withHud) {
      clearSleepTimer();
      if (!mode || mode === "off") {
        syncSleepUI();
        if (withHud) showHud("sleep", I18n.t("Sleep timer off"));
        return;
      }
      if (mode === "end" && !isLive) {
        sleepMode = "end";
        syncLoopState();
        syncSleepUI();
        if (withHud) showHud("sleep", I18n.t("Sleep timer: End of video"));
        return;
      }
      const mins = Number(mode);
      if (!Number.isFinite(mins) || mins <= 0) {
        syncSleepUI();
        return;
      }
      sleepMode = String(mins);
      sleepDeadline = Date.now() + mins * 60 * 1000;
      sleepIntervalId = setInterval(() => {
        if (!sleepDeadline) {
          clearSleepTimer();
          syncSleepUI();
          return;
        }
        if (Date.now() >= sleepDeadline) {
          clearSleepTimer();
          syncSleepUI();
          try {
            video.pause();
          } catch {}
          showHud("sleep", I18n.t("Sleep timer ended"));
          return;
        }
        syncSleepUI();
      }, 1000);
      syncSleepUI();
      if (withHud) showHud("sleep", I18n.t("Sleep timer: %(min)s min", { min: mins }));
    }

    function consumeSleepTimerEnd(event) {
      if (event && typeof event === "object" && consumedSleepEndEvents.has(event)) {
        return true;
      }
      if (sleepMode === "end") {
        if (event && typeof event === "object") {
          consumedSleepEndEvents.add(event);
        }
        clearSleepTimer();
        syncSleepUI();
        try {
          video.pause();
        } catch {}
        showHud("sleep", I18n.t("Sleep timer ended"));
        return true;
      }
      return false;
    }

    function getBoostLabel(level) {
      if (level <= 1) return I18n.t("Off");
      return Math.round(level * 100) + "%";
    }

    function syncBoostUI() {
      const label = getBoostLabel(boostLevel);
      if (settingsList) {
        const valEl = settingsList.querySelector("[data-boost-value]");
        if (valEl) valEl.textContent = label;
        settingsList.querySelectorAll("button[data-boost-level]").forEach((btn) => {
          const active = Number(btn.dataset.boostLevel) === boostLevel;
          btn.classList.toggle("active", active);
          btn.setAttribute("aria-checked", active ? "true" : "false");
        });
      }
      if (mobileBoostPills && mobileBoostPills.length > 0) {
        mobileBoostPills.forEach((btn) => {
          const active = Number(btn.dataset.mobileBoostLevel) === boostLevel;
          btn.setAttribute("aria-pressed", active ? "true" : "false");
          btn.classList.toggle("bg-white", active);
          btn.classList.toggle("text-black", active);
          btn.classList.toggle("bg-white/10", !active);
          btn.classList.toggle("text-white/85", !active);
        });
      }
    }

    function ensureBoostGraph() {
      if (boostAudioCtx && boostGainNode) {
        if (boostAudioCtx.state !== "closed") return true;
        boostAudioCtx = null;
        boostGainNode = null;
        boostGraphs.delete(video);
      }
      const cached = boostGraphs.get(video);
      if (cached) {
        if (cached.ctx && cached.ctx.state !== "closed" && cached.gain) {
          boostAudioCtx = cached.ctx;
          boostGainNode = cached.gain;
          return true;
        }
        boostGraphs.delete(video);
      }
      const AudioCtx =
        typeof window !== "undefined" && (window.AudioContext || window.webkitAudioContext);
      if (!AudioCtx) return false;
      let ctx = null;
      try {
        ctx = new AudioCtx();
        const src = ctx.createMediaElementSource(video);
        const gain = ctx.createGain();
        const comp = ctx.createDynamicsCompressor();
        comp.threshold.value = -2;
        comp.knee.value = 6;
        comp.ratio.value = 12;
        comp.attack.value = 0.003;
        comp.release.value = 0.15;
        src.connect(gain);
        gain.connect(comp);
        comp.connect(ctx.destination);
        boostGraphs.set(video, { ctx, gain });
        boostAudioCtx = ctx;
        boostGainNode = gain;
        return true;
      } catch {
        try {
          ctx?.close?.();
        } catch {}
        return false;
      }
    }

    function setVolumeBoost(level, withHud) {
      const next = VOLUME_BOOST_LEVELS.includes(Number(level)) ? Number(level) : 1;
      if (next > 1) {
        if (!ensureBoostGraph()) {
          boostLevel = 1;
          syncBoostUI();
          showHud("boost", I18n.t("Volume boost unavailable"));
          return false;
        }
        if (boostAudioCtx && boostAudioCtx.state === "suspended") {
          boostAudioCtx.resume?.().catch?.(() => {});
        }
      }
      boostLevel = next;
      if (boostGainNode) boostGainNode.gain.value = next;
      syncBoostUI();
      if (withHud) {
        showHud(
          "boost",
          next === 1
            ? I18n.t("Volume boost off")
            : I18n.t("Volume boost %(pct)s%", { pct: Math.round(next * 100) })
        );
      }
      return true;
    }

    function getSleepTimerPresets() {
      const presets = [
        { key: "off", label: I18n.t("Off") },
        ...SLEEP_TIMER_PRESETS.map((m) => ({
          key: String(m),
          label: I18n.t("%(min)s min", { min: m }),
        })),
      ];
      if (!isLive) presets.push({ key: "end", label: I18n.t("End of video") });
      return presets;
    }

    function buildMobileSleepOptions() {
      if (!mobileSleepOptions) return;
      mobileSleepOptions.innerHTML = "";
      getSleepTimerPresets().forEach((p) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.dataset.mobileSleepPreset = p.key;
        btn.setAttribute("aria-pressed", p.key === sleepMode ? "true" : "false");
        btn.className =
          "flex w-full min-w-0 items-center justify-between gap-2 rounded-xl px-3 py-2 text-left text-[13px] transition-colors cursor-pointer text-white/85 hover:bg-white/[0.06]";
        const labelSpan = document.createElement("span");
        labelSpan.className = "truncate";
        labelSpan.textContent = p.label;
        const check = document.createElement("span");
        check.dataset.sleepCheck = "1";
        check.className = "hidden shrink-0 text-xs";
        check.setAttribute("aria-hidden", "true");
        check.textContent = "✓";
        btn.appendChild(labelSpan);
        btn.appendChild(check);
        btn.addEventListener("click", (e) => {
          e.stopPropagation();
          setSleepTimer(p.key, true);
        });
        mobileSleepOptions.appendChild(btn);
      });
      syncSleepUI();
    }

    function bindMobileExtras(cfg) {
      const {
        signal,
        mobileSheetPanel,
        mobileSheetHandle,
        SHEET_DISMISS_THRESHOLD_PX,
        clampPlaybackRate,
        setPlaybackRate,
        toggleMirror,
        togglePip,
        closeMobileSheet,
        runMenuAction,
      } = cfg;
      const mobileSpeedSlider = q("[data-mobile-speed-slider]");
      const mobileSpeedDec = q("[data-mobile-speed-dec]");
      const mobileSpeedInc = q("[data-mobile-speed-inc]");
      const mobileAbSetA = q("[data-mobile-ab-set-a]");
      const mobileAbSetB = q("[data-mobile-ab-set-b]");
      const mobileActionCopyFrame = q("[data-mobile-action-copy-frame]");
      const mobileActionPip = q("[data-mobile-action-pip]");
      const mobileActionSaveFrame = q("[data-mobile-action-save-frame]");
      const mobileActionCopyUrlTime = q("[data-mobile-action-copy-url-time]");
      const onClick = (el, fn) => {
        if (!el) return;
        el.addEventListener(
          "click",
          (e) => {
            e.stopPropagation();
            fn();
          },
          { signal }
        );
      };
      if (mobileSpeedSlider) {
        mobileSpeedSlider.addEventListener(
          "input",
          (e) => {
            e.stopPropagation();
            setPlaybackRate(clampPlaybackRate(Number(mobileSpeedSlider.value)), false);
          },
          { signal }
        );
      }
      onClick(mobileSpeedDec, () =>
        setPlaybackRate(clampPlaybackRate((video.playbackRate || 1) - 0.05), false)
      );
      onClick(mobileSpeedInc, () =>
        setPlaybackRate(clampPlaybackRate((video.playbackRate || 1) + 0.05), false)
      );
      onClick(mobileAbSetA, () => setAbPoint("a", video.currentTime, false));
      onClick(mobileAbSetB, () => setAbPoint("b", video.currentTime, false));
      onClick(mobileAbClear, () => clearAbLoop(false));
      onClick(mobileMirrorSwitch, () => toggleMirror(false));
      if (mobileActionCopyFrame) {
        const canCopy =
          typeof navigator !== "undefined" &&
          Boolean(navigator.clipboard) &&
          typeof navigator.clipboard.write === "function" &&
          typeof ClipboardItem !== "undefined";
        mobileActionCopyFrame.classList.toggle("hidden", !canCopy);
        mobileActionCopyFrame.classList.toggle("inline-flex", canCopy);
        onClick(mobileActionCopyFrame, () => {
          closeMobileSheet();
          runMenuAction("copyVideoFrame");
        });
      }
      onClick(mobileActionPip, () => {
        closeMobileSheet();
        togglePip();
      });
      onClick(mobileActionSaveFrame, () => {
        closeMobileSheet();
        runMenuAction("saveVideoFrame");
      });
      onClick(mobileActionCopyUrlTime, () => {
        closeMobileSheet();
        runMenuAction("copyVideoUrl", true);
      });
      if (mobileSheetPanel) {
        const SHEET_DRAG_DEADZONE_PX = 8;
        let dragPtr = null;
        let dragStartY = 0;
        let dragDeltaY = 0;
        let dragOnHandle = false;
        let dragActive = false;
        let dragCaptured = false;
        const hasScrolledAncestor = (target) => {
          let node = target;
          while (node) {
            if (node.scrollTop > 0) return true;
            if (node === mobileSheetPanel) break;
            node = node.parentElement || node.parentNode || null;
          }
          return mobileSheetPanel.scrollTop > 0;
        };
        const captureDrag = (ptrId) => {
          if (dragCaptured || typeof mobileSheetPanel.setPointerCapture !== "function") return;
          try {
            mobileSheetPanel.setPointerCapture(ptrId);
            dragCaptured = true;
          } catch {}
        };
        const releaseDrag = (ptrId) => {
          if (!dragCaptured) return;
          dragCaptured = false;
          if (typeof mobileSheetPanel.releasePointerCapture !== "function") return;
          try {
            mobileSheetPanel.releasePointerCapture(ptrId);
          } catch {}
        };
        const cancelDrag = () => {
          const ptr = dragPtr;
          dragPtr = null;
          dragOnHandle = false;
          dragActive = false;
          dragDeltaY = 0;
          if (ptr !== null) releaseDrag(ptr);
          mobileSheetPanel.style.transform = "";
        };
        mobileSheetPanel.addEventListener(
          "pointerdown",
          (e) => {
            if (
              e.target?.closest?.(
                'input, select, textarea, [role="slider"], [data-mobile-volume-slider]'
              )
            ) {
              return;
            }
            const onHandle = Boolean(
              mobileSheetHandle &&
              (e.target === mobileSheetHandle || mobileSheetHandle.contains?.(e.target))
            );
            if (!onHandle && hasScrolledAncestor(e.target)) return;
            dragOnHandle = onHandle;
            dragActive = onHandle;
            dragPtr = e.pointerId;
            dragStartY = e.clientY;
            dragDeltaY = 0;
            if (onHandle) captureDrag(e.pointerId);
          },
          { signal }
        );
        mobileSheetPanel.addEventListener(
          "pointermove",
          (e) => {
            if (dragPtr !== e.pointerId) return;
            if (!dragOnHandle && hasScrolledAncestor(e.target)) {
              cancelDrag();
              return;
            }
            const dy = e.clientY - dragStartY;
            if (!dragOnHandle && !dragActive) {
              if (dy < -8) {
                cancelDrag();
                return;
              }
              if (dy < SHEET_DRAG_DEADZONE_PX) return;
              dragActive = true;
              captureDrag(e.pointerId);
            }
            if (dy > 0) {
              dragDeltaY = dy;
              mobileSheetPanel.style.transform = `translateY(${dy}px)`;
            } else if (!dragOnHandle && dy < -8) {
              cancelDrag();
            } else {
              dragDeltaY = 0;
              mobileSheetPanel.style.transform = "";
            }
          },
          { signal }
        );
        const endDrag = (e) => {
          if (dragPtr === null) return;
          if (e && e.pointerId !== undefined && e.pointerId !== dragPtr) return;
          const ptr = dragPtr;
          const shouldDismiss =
            dragActive &&
            e?.type !== "pointercancel" &&
            e?.type !== "blur" &&
            dragDeltaY >= SHEET_DISMISS_THRESHOLD_PX;
          dragPtr = null;
          dragOnHandle = false;
          dragActive = false;
          dragDeltaY = 0;
          releaseDrag(ptr);
          if (shouldDismiss) closeMobileSheet();
          else mobileSheetPanel.style.transform = "";
        };
        mobileSheetPanel.addEventListener("pointerup", endDrag, { signal });
        mobileSheetPanel.addEventListener("pointercancel", endDrag, { signal });
        mobileSheetPanel.addEventListener("lostpointercapture", endDrag, { signal });
        if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
          window.addEventListener("pointerup", endDrag, { signal });
          window.addEventListener("pointercancel", endDrag, { signal });
          window.addEventListener("blur", endDrag, { signal });
        }
      }
    }

    function appendSanitizedCueText(container, rawText) {
      const str = String(rawText || "").replace(/\r\n?/g, "\n");
      const tokenRe = /<(\/?)(b|i|u|br)\b[^>]*>|<[^>]+>|\n/gi;
      const stack = [container];
      let lastIndex = 0;
      let match;
      while ((match = tokenRe.exec(str)) !== null) {
        if (match.index > lastIndex) {
          stack[stack.length - 1].appendChild(
            document.createTextNode(str.slice(lastIndex, match.index))
          );
        }
        const full = match[0];
        if (full === "\n") {
          stack[stack.length - 1].appendChild(document.createElement("br"));
        } else if (match[2]) {
          const isClosing = match[1] === "/";
          const tag = match[2].toLowerCase();
          if (tag === "br") {
            if (!isClosing) {
              stack[stack.length - 1].appendChild(document.createElement("br"));
            }
          } else if (!isClosing) {
            const el = document.createElement(tag);
            stack[stack.length - 1].appendChild(el);
            stack.push(el);
          } else {
            for (let i = stack.length - 1; i >= 1; i--) {
              if (stack[i].tagName && stack[i].tagName.toLowerCase() === tag) {
                stack.length = i;
                break;
              }
            }
          }
        }
        lastIndex = tokenRe.lastIndex;
      }
      if (lastIndex < str.length) {
        stack[stack.length - 1].appendChild(document.createTextNode(str.slice(lastIndex)));
      }
    }

    function renderCaptionStage(
      captionStage,
      inPipCaptionHandoff,
      primaryCaptionTrack,
      secondaryCaptionTrack
    ) {
      if (!captionStage) return;
      if (inPipCaptionHandoff || (!primaryCaptionTrack && !secondaryCaptionTrack)) {
        captionStage.innerHTML = "";
        captionStage.classList.add("hidden");
        return;
      }
      const frag = document.createDocumentFragment();
      let count = 0;
      const appendActiveCues = (track, extraClass) => {
        if (!track || !track.activeCues) return;
        const active = Array.from(track.activeCues);
        for (let i = 0; i < active.length; i++) {
          const cue = active[i];
          if (
            !cue ||
            cue.endTime <= cue.startTime ||
            typeof cue.text !== "string" ||
            !cue.text.trim()
          ) {
            continue;
          }
          const cueEl = document.createElement("div");
          cueEl.className = extraClass ? `miku-caption-cue ${extraClass}` : "miku-caption-cue";
          appendSanitizedCueText(cueEl, cue.text);
          frag.appendChild(cueEl);
          count++;
        }
      };
      appendActiveCues(primaryCaptionTrack, "");
      if (secondaryCaptionTrack && secondaryCaptionTrack !== primaryCaptionTrack) {
        appendActiveCues(secondaryCaptionTrack, "miku-caption-secondary");
      }
      captionStage.innerHTML = "";
      if (count > 0) {
        captionStage.appendChild(frag);
        captionStage.classList.remove("hidden");
      } else {
        captionStage.classList.add("hidden");
      }
    }

    function setupLiveMenu(cfg) {
      const {
        options,
        settingsBtn,
        isAudio,
        makeMenuNavRow,
        makeSubmenuHeader,
        makeResolutionOptionButton,
        appendCommonSettingsRows,
        mountCommonSettingsSubViews,
        syncInitialActiveResolutionButton,
        syncMobileQualityOptions,
        syncStatsToggleState,
      } = cfg;
      if (!settingsList) return;
      const items = Array.isArray(options?.items) ? options.items : [];
      const onSelect = options?.onSelect;
      if (settingsBtn) settingsBtn.classList.remove("hidden");
      settingsList.innerHTML = "";
      const main = document.createElement("div");
      main.dataset.menuView = "main";
      main.className = "flex flex-col gap-0.5";
      if (items.length > 0) {
        main.appendChild(
          makeMenuNavRow("resolution", I18n.t("Resolution"), "data-resolution-value", "video")
        );
      }
      appendCommonSettingsRows(main, { includeDanmaku: !isAudio });
      settingsList.appendChild(main);
      if (items.length > 0) {
        const videoView = document.createElement("div");
        videoView.dataset.menuView = "video";
        videoView.className = "flex flex-col gap-0.5";
        videoView.hidden = true;
        videoView.appendChild(makeSubmenuHeader(I18n.t("Resolution"), "main"));
        items.forEach((item) => {
          const btn = makeResolutionOptionButton(
            item.label,
            { liveQn: item.value },
            "button[data-live-qn]",
            () => {
              if (typeof onSelect === "function") onSelect(item);
            }
          );
          if (item.active) {
            btn.classList.add("active");
            btn.setAttribute("aria-checked", "true");
          }
          videoView.appendChild(btn);
        });
        settingsList.appendChild(videoView);
      }
      mountCommonSettingsSubViews({ includeDanmaku: !isAudio });
      syncInitialActiveResolutionButton("button[data-live-qn]");
      syncMobileQualityOptions();
      syncStatsToggleState();
    }

    function destroy() {
      clearSleepTimer();
      captionCueOriginals.forEach((orig, cue) => {
        try {
          if (cue.endTime < orig.startTime) {
            cue.endTime = orig.endTime;
            cue.startTime = orig.startTime;
          } else {
            cue.startTime = orig.startTime;
            cue.endTime = orig.endTime;
          }
        } catch {}
      });
      captionOffsetSec = 0;
      captionCueOriginals.clear();
      if (boostGainNode?.gain) {
        try {
          boostGainNode.gain.value = 1;
        } catch {}
      }
      boostAudioCtx = null;
      boostGainNode = null;
    }

    return {
      getAbA: () => abLoopA,
      getAbB: () => abLoopB,
      hasAbAny: () => abLoopA !== null || abLoopB !== null,
      hasAbRange: () => abLoopA !== null && abLoopB !== null,
      isMirrored: () => mirrored,
      syncMirrorState,
      toggleMirror,
      getCaptionOffset: () => captionOffsetSec,
      getOriginalCueTiming,
      formatCaptionOffset,
      applyOffsetToTrackCues,
      syncCaptionOffsetUI,
      applyCaptionOffset,
      syncAbLoopUI,
      setAbPoint,
      nudgeAbPoint,
      clearAbLoop,
      clearSleepTimer,
      isSleepEndArmed,
      syncSleepUI,
      setSleepTimer,
      consumeSleepTimerEnd,
      getSleepTimerPresets,
      buildMobileSleepOptions,
      syncBoostUI,
      setVolumeBoost,
      bindMobileExtras,
      renderCaptionStage,
      setupLiveMenu,
      destroy,
    };
  }

  window.MikuPlayerUIMenus = {
    createDanmakuSettingsController,
    createCaptionsMenuController,
    createContextMenuController,
    createExtraSettingsSubViews,
    createPlaybackExtrasController,
    createStatsController,
    createHelpDialog,
    syncBoostGraph,
  };
})();

/* @license-end */
