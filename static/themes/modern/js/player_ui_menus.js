/* @license magnet:?xt=urn:btih:0b31508aeb0634b347b8270c7bee4d411b5d4109&dn=agpl-3.0.txt AGPL-3.0 */

(function () {
  const EXTRA_MENU_ICONS = {
    captionsSettings:
      '<svg class="size-4 shrink-0 text-white/75" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l-.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33h.01a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82v.01a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>',
    copy: '<svg class="size-4 shrink-0 text-white/75" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="9" width="13" height="13" rx="2" ry="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>',
    image:
      '<svg class="size-4 shrink-0 text-white/75" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="2" ry="2"/><circle cx="8.5" cy="8.5" r="1.5"/><polyline points="21 15 16 10 5 21"/></svg>',
    download:
      '<svg class="size-4 shrink-0 text-white/75" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>',
    pip: '<svg class="size-4 shrink-0 text-white/75" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2" y="3" width="20" height="14" rx="2"/><rect x="12" y="9" width="8" height="6" rx="1" fill="currentColor" stroke="none"/></svg>',
  };

  function createDanmakuSettingsController(ctx) {
    const {
      settingsList,
      mobileDanmakuSettingsPanel,
      danmakuContainer,
      isLive,
      isAudio,
      DANMAKU_SIZES,
      DEFAULT_DANMAKU_SIZE_KEY,
      clamp,
      getDanmakuScale,
      getDanmakuSizeLabel,
      getDanmakuSettings,
      normalizeDanmakuSettings,
      normalizeDanmakuKeywords,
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

      const makeSegGroup = (labelText, colsClass, items, onPick) => {
        const wrap = document.createElement("div");
        wrap.className = "flex min-w-0 flex-col gap-1.5";
        const heading = document.createElement("span");
        heading.className = "text-xs font-medium text-white/75";
        heading.textContent = labelText;
        const grid = document.createElement("div");
        grid.className = `grid ${colsClass} min-w-0 gap-1 rounded-full bg-black/45 dark:bg-white/[0.06] p-1 ring-1 ring-white/10`;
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
      if (!settingsList || isAudio) return;
      const existing = settingsList.querySelector('[data-menu-view="danmaku-settings"]');
      if (existing) {
        populateDanmakuSettingsSubView(existing);
      }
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
      CAPTION_OFFSET_STEP,
      getCaptionOffsetSec,
      formatCaptionOffset,
      getCaptionPositionLabel,
      updateCaptionStyle,
      applyCaptionOffset,
      resetCaptionStyle,
      selectSubtitleTrack,
      selectSecondarySubtitleTrack,
      closeCaptions,
      closeMobileSheet,
      makeOptionButton,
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

        mobileCaptionsTracks.appendChild(
          makeTrackRow(I18n.t("Off"), { captionTrack: "off" }, () => {
            selectSubtitleTrack(null, true);
            closeMobileSheet();
          })
        );

        subtitleEntries.forEach((entry, idx) => {
          mobileCaptionsTracks.appendChild(
            makeTrackRow(
              entry.label || entry.srclang,
              { captionTrack: idx, captionLang: entry.srclang },
              () => {
                selectSubtitleTrack(entry.track, true);
                closeMobileSheet();
              }
            )
          );
        });

        if (mobileSecondaryCaptionSection && mobileSecondaryCaptionTracks) {
          if (subtitleEntries.length > 1) {
            mobileSecondaryCaptionSection.classList.remove("hidden");
            mobileSecondaryCaptionTracks.innerHTML = "";
            mobileSecondaryCaptionTracks.appendChild(
              makeTrackRow(I18n.t("Off"), { secondaryCaptionTrack: "off" }, () => {
                selectSecondarySubtitleTrack(null, true);
              })
            );
            subtitleEntries.forEach((entry, idx) => {
              mobileSecondaryCaptionTracks.appendChild(
                makeTrackRow(
                  entry.label || entry.srclang,
                  { secondaryCaptionTrack: idx, captionLang: entry.srclang },
                  () => {
                    selectSecondarySubtitleTrack(entry.track, true);
                  }
                )
              );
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

      const offBtn = makeOptionButton(I18n.t("Off"), { captionTrack: "off" }, () => {
        selectSubtitleTrack(null, true);
        closeCaptions();
      });
      main.appendChild(offBtn);

      subtitleEntries.forEach((entry, idx) => {
        const trackBtn = makeOptionButton(
          entry.label || entry.srclang,
          { captionTrack: idx, captionLang: entry.srclang },
          () => {
            selectSubtitleTrack(entry.track, true);
            closeCaptions();
          }
        );
        main.appendChild(trackBtn);
      });

      const sep = document.createElement("div");
      sep.className = "my-1 h-px bg-white/10";
      main.appendChild(sep);

      if (subtitleEntries.length > 1) {
        const secNav = document.createElement("button");
        secNav.type = "button";
        secNav.setAttribute("role", "menuitem");
        secNav.dataset.captionSecondaryNav = "1";
        secNav.className =
          "w-full flex items-center justify-between gap-4 rounded-xl px-3 py-2.5 text-xs font-medium text-white/90 hover:bg-white/12 transition-colors outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-white/70";
        const secLeft = document.createElement("span");
        secLeft.className = "flex items-center gap-2.5";
        const secLabel = document.createElement("span");
        secLabel.textContent = I18n.t("Secondary track");
        secLeft.appendChild(secLabel);
        secNav.appendChild(secLeft);
        const secRight = document.createElement("span");
        secRight.className = "ml-auto inline-flex items-center gap-1 text-white/55";
        const secVal = document.createElement("span");
        secVal.dataset.captionSecondaryValue = "1";
        secVal.className = "text-[11px] max-w-20 truncate";
        secVal.textContent = I18n.t("Off");
        const secChev = document.createElement("span");
        secChev.className = "inline-flex items-center justify-center";
        secChev.innerHTML = MENU_ICONS.chevronRight;
        secRight.appendChild(secVal);
        secRight.appendChild(secChev);
        secNav.appendChild(secRight);
        secNav.addEventListener("click", (e) => {
          e.stopPropagation();
          syncCaptionsState();
          setCaptionsMenuInvoker(secNav);
          switchCaptionsView("secondary", "forward");
        });
        main.appendChild(secNav);
      }

      if (document.getElementById("transcript-card")) {
        const transcriptNav = document.createElement("button");
        transcriptNav.type = "button";
        transcriptNav.setAttribute("role", "menuitem");
        transcriptNav.dataset.captionTranscriptNav = "1";
        transcriptNav.className =
          "w-full flex items-center justify-between gap-4 rounded-xl px-3 py-2.5 text-xs font-medium text-white/90 hover:bg-white/12 transition-colors outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-white/70";
        const trLeft = document.createElement("span");
        trLeft.className = "flex items-center gap-2.5";
        const trIcon = document.createElement("span");
        trIcon.className = "inline-flex items-center justify-center";
        trIcon.innerHTML = MENU_ICONS.transcript;
        trLeft.appendChild(trIcon);
        const trLabel = document.createElement("span");
        trLabel.textContent = I18n.t("Transcript");
        trLeft.appendChild(trLabel);
        transcriptNav.appendChild(trLeft);
        transcriptNav.addEventListener("click", (e) => {
          e.stopPropagation();
          closeCaptions();
          openTranscriptPanel();
        });
        main.appendChild(transcriptNav);
      }

      const settingsNav = document.createElement("button");
      settingsNav.type = "button";
      settingsNav.setAttribute("role", "menuitem");
      settingsNav.dataset.captionSettingsNav = "1";
      settingsNav.className =
        "w-full flex items-center justify-between gap-4 rounded-xl px-3 py-2.5 text-xs font-medium text-white/90 hover:bg-white/12 transition-colors outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-white/70";
      const navLeft = document.createElement("span");
      navLeft.className = "flex items-center gap-2.5";
      const navIcon = document.createElement("span");
      navIcon.className = "inline-flex items-center justify-center";
      navIcon.innerHTML = MENU_ICONS.captionsSettings;
      navLeft.appendChild(navIcon);
      const navLabel = document.createElement("span");
      navLabel.textContent = I18n.t("Caption settings");
      navLeft.appendChild(navLabel);
      settingsNav.appendChild(navLeft);
      const navChev = document.createElement("span");
      navChev.className = "ml-auto inline-flex items-center justify-center text-white/55";
      navChev.innerHTML = MENU_ICONS.chevronRight;
      settingsNav.appendChild(navChev);
      settingsNav.addEventListener("click", (e) => {
        e.stopPropagation();
        syncCaptionStyleUI();
        setCaptionsMenuInvoker(settingsNav);
        switchCaptionsView("settings", "forward");
      });
      main.appendChild(settingsNav);
      captionsList.appendChild(main);

      const settingsView = document.createElement("div");
      settingsView.dataset.menuView = "settings";
      settingsView.className = "flex flex-col gap-0.5 w-64";
      settingsView.hidden = true;

      const backBtn = document.createElement("button");
      backBtn.type = "button";
      backBtn.setAttribute("role", "menuitem");
      backBtn.className =
        "w-full flex items-center gap-2 rounded-xl px-3 py-2 text-xs font-semibold text-white/80 hover:bg-white/12 transition-colors outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-white/70";
      const backChev = document.createElement("span");
      backChev.className = "inline-flex items-center justify-center";
      backChev.innerHTML = MENU_ICONS.chevronLeft;
      backBtn.appendChild(backChev);
      const backTxt = document.createElement("span");
      backTxt.textContent = I18n.t("Caption settings");
      backBtn.appendChild(backTxt);
      backBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        switchCaptionsView("main", "back");
      });
      settingsView.appendChild(backBtn);

      const headerSep = document.createElement("div");
      headerSep.className = "my-1 h-px bg-white/10";
      settingsView.appendChild(headerSep);

      settingsView.appendChild(buildCaptionStyleControls("px-2.5 py-2 space-y-3"));

      captionsList.appendChild(settingsView);

      if (subtitleEntries.length > 1) {
        const secondaryView = document.createElement("div");
        secondaryView.dataset.menuView = "secondary";
        secondaryView.className = "flex flex-col gap-0.5";
        secondaryView.hidden = true;
        const secBackBtn = document.createElement("button");
        secBackBtn.type = "button";
        secBackBtn.setAttribute("role", "menuitem");
        secBackBtn.className =
          "w-full flex items-center gap-2 rounded-xl px-3 py-2 text-xs font-semibold text-white/80 hover:bg-white/12 transition-colors outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-white/70";
        const secBackChev = document.createElement("span");
        secBackChev.className = "inline-flex items-center justify-center";
        secBackChev.innerHTML = MENU_ICONS.chevronLeft;
        secBackBtn.appendChild(secBackChev);
        const secBackTxt = document.createElement("span");
        secBackTxt.textContent = I18n.t("Secondary track");
        secBackBtn.appendChild(secBackTxt);
        secBackBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          switchCaptionsView("main", "back");
        });
        secondaryView.appendChild(secBackBtn);
        const secSep = document.createElement("div");
        secSep.className = "my-1 h-px bg-white/10";
        secondaryView.appendChild(secSep);
        secondaryView.appendChild(
          makeOptionButton(I18n.t("Off"), { secondaryCaptionTrack: "off" }, () => {
            selectSecondarySubtitleTrack(null, true);
            closeCaptions();
          })
        );
        subtitleEntries.forEach((entry, idx) => {
          secondaryView.appendChild(
            makeOptionButton(
              entry.label || entry.srclang,
              { secondaryCaptionTrack: idx, captionLang: entry.srclang },
              () => {
                selectSecondarySubtitleTrack(entry.track, true);
                closeCaptions();
              }
            )
          );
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
    } = ctx;
    const MENU_ICONS = { ...baseMenuIcons, ...EXTRA_MENU_ICONS };

    let contextMenuOpen = false;
    let contextMenuInvoker = null;

    function buildShareableVideoUrl(withTime) {
      const curTime = withTime ? Math.floor(Number(video.currentTime) || 0) : 0;
      if (window.MikuShare && typeof window.MikuShare.buildShareUrl === "function") {
        const shareBtn = document.querySelector("[data-share-trigger]");
        const vid = shareBtn?.dataset?.shareVid || window.current_vid || "";
        const epId = shareBtn?.dataset?.shareEpId || "";
        if (vid || epId) {
          return window.MikuShare.buildShareUrl({
            destination: "miku",
            origin: window.location?.origin || "",
            pathname: window.location?.pathname || "",
            vid,
            epId,
            includeStart: Boolean(withTime && curTime > 0),
            startSeconds: curTime,
          });
        }
      }
      try {
        const url = new URL(window.location.href);
        if (withTime && curTime > 0) {
          url.searchParams.set("t", String(curTime));
        } else {
          url.searchParams.delete("t");
        }
        return url.toString();
      } catch {
        return window.location.href;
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
          ctx2d.drawImage(video, 0, 0, canvas.width, canvas.height);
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
          checked: Boolean(video.loop),
          icon: MENU_ICONS.loop,
          label: I18n.t("Loop"),
          onSelect: () => toggleLoop(true),
        });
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
          action: "copy-frame",
          icon: MENU_ICONS.image,
          label: I18n.t("Copy video frame"),
          onSelect: () => copyVideoFrameFromMenu(),
        });
        addItem({
          action: "save-frame",
          icon: MENU_ICONS.download,
          label: I18n.t("Save video frame"),
          onSelect: () => saveVideoFrameFromMenu(),
        });
        const pipSupported =
          typeof document !== "undefined" &&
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
      contextMenuOpen = true;

      const rootRect = root.getBoundingClientRect();
      const menuW = contextMenuEl.offsetWidth || 224;
      const menuH = contextMenuEl.offsetHeight || 220;
      const relX = clientX - rootRect.left;
      const relY = clientY - rootRect.top;
      const maxX = Math.max(8, (rootRect.width || 320) - menuW - 8);
      const maxY = Math.max(8, (rootRect.height || 240) - menuH - 8);
      const clampedX = clamp(relX, 8, maxX);
      const clampedY = clamp(relY, 8, maxY);
      contextMenuEl.style.left = clampedX + "px";
      contextMenuEl.style.top = clampedY + "px";

      const firstItem = contextMenuEl.querySelector("button");
      firstItem?.focus?.();
    }

    return {
      open,
      close,
      isOpen: () => contextMenuOpen,
    };
  }

  function createStatsController(ctx) {
    const {
      video,
      statsOverlay,
      statsCopyBtn,
      statsEngineEl,
      statsVideoCodecEl,
      statsAudioCodecEl,
      statsResolutionEl,
      statsViewportEl,
      statsDroppedFramesEl,
      statsBufferAheadEl,
      statsReconnectsEl,
      getStatsProvider,
      syncStatsToggleState,
      onStatsStateChange,
    } = ctx;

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
    const { closeShortcuts, signal } = ctx;
    const overlay = document.createElement("div");
    overlay.setAttribute("data-shortcuts-dialog", "");
    overlay.setAttribute("role", "dialog");
    overlay.setAttribute("aria-modal", "true");
    overlay.setAttribute("aria-label", I18n.t("Keyboard shortcuts"));
    overlay.className = "absolute inset-0 z-40 flex items-center justify-center p-4";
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

    const shortcuts = [
      ["Space / K", I18n.t("Play / Pause")],
      ["← / →", I18n.t("Seek ±5s")],
      ["J / L", I18n.t("Seek ±10s")],
      ["Shift+L", I18n.t("Loop")],
      [", / .", I18n.t("Frame step (paused)")],
      ["Home / End", I18n.t("Start / End")],
      ["0 – 9", I18n.t("Jump to 0% – 90%")],
      ["< / >", I18n.t("Playback speed")],
      ["↑ / ↓", I18n.t("Volume (focused)")],
      ["M", I18n.t("Mute / Unmute")],
      ["F / T / I", I18n.t("Fullscreen / Theater / PiP")],
      ["C / D", I18n.t("Captions / Danmaku")],
      ["Shift+N / P", I18n.t("Next / Previous")],
      ["?", I18n.t("Toggle shortcuts")],
    ];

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

  window.MikuPlayerUIMenus = {
    createDanmakuSettingsController,
    createCaptionsMenuController,
    createContextMenuController,
    createStatsController,
    createHelpDialog,
  };
})();

/* @license-end */
