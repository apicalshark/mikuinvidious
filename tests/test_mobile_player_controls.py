# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import unittest
from pathlib import Path

from node_test_helpers import DOM_MOCK_PATH, assert_node_script
from template_test_helpers import create_template_env

ROOT = Path(__file__).resolve().parent.parent
HELPERS_JS = ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js"
PLAYER_UI_JS = ROOT / "static" / "themes" / "modern" / "js" / "player_ui.js"
PLAYER_UI_PANELS_JS = ROOT / "static" / "themes" / "modern" / "js" / "player_ui_panels.js"
PLAYER_UI_MENUS_JS = ROOT / "static" / "themes" / "modern" / "js" / "player_ui_menus.js"
PLAYER_CSS = ROOT / "static" / "themes" / "modern" / "css" / "player-input.css"
BANGUMI_JS = ROOT / "static" / "themes" / "modern" / "js" / "bangumi.js"
VIDEO_HTML = ROOT / "templates" / "themes" / "modern" / "video.html"
BANGUMI_HTML = ROOT / "templates" / "themes" / "modern" / "bangumi_view.html"
MACROS_HTML = ROOT / "templates" / "macros.html"


class MobilePlayerControlsTests(unittest.TestCase):
    def test_templates_mobile_ergonomics_and_drawers(self):
        video_src = VIDEO_HTML.read_text(encoding="utf-8")
        self.assertIn("-mx-4 md:mx-0", video_src)
        self.assertIn("data-desc-toggle", video_src)
        self.assertIn('aria-expanded="false"', video_src)
        self.assertNotIn("hover:max-h-[50vh]", video_src)

        bangumi_src = BANGUMI_HTML.read_text(encoding="utf-8")
        self.assertIn("data-ep-drawer-toggle", bangumi_src)
        self.assertIn('aria-expanded="false"', bangumi_src)
        self.assertNotIn("group-hover:grid-rows-[1fr]", bangumi_src)

        macros_src = MACROS_HTML.read_text(encoding="utf-8")
        self.assertIn("h-11", macros_src)
        self.assertIn("data-lock-btn", macros_src)
        self.assertIn("data-mobile-sheet", macros_src)
        self.assertIn("max-h-[85dvh]", macros_src)
        self.assertIn("overscroll-contain", macros_src)
        self.assertIn("data-mobile-volume-slider", macros_src)
        self.assertIn("data-mobile-speed-pills", macros_src)
        self.assertIn("data-mobile-quality-row", macros_src)
        self.assertIn("data-mobile-danmaku-switch", macros_src)
        self.assertIn("data-mobile-loop-switch", macros_src)
        self.assertIn("data-mobile-secondary-caption-options", macros_src)
        self.assertNotIn("data-mobile-secondary-caption-tracks", macros_src)
        self.assertIn("max-w-[calc(100%-1rem)]", macros_src)

        js_src = PLAYER_UI_JS.read_text(encoding="utf-8")
        self.assertIn("data-mobile-secondary-caption-options", js_src)
        self.assertNotIn("data-mobile-secondary-caption-tracks", js_src)

        css_src = PLAYER_CSS.read_text(encoding="utf-8")
        self.assertIn("flex-shrink: 0;", css_src)
        self.assertIn("overflow-x: hidden;", css_src)
        self.assertIn("overflow-y: visible;", css_src)
        self.assertIn("[data-mobile-sheet-panel] > *", css_src)
        sheet_child_block = css_src.split("[data-mobile-sheet-panel] > * {")[1].split("}")[0]
        self.assertIn("min-width: 0;", sheet_child_block)
        menu_view_block = css_src.split("#quality-list [data-menu-view],\n#captions-list [data-menu-view] {")[1].split(
            "}"
        )[0]
        self.assertNotIn("overflow: hidden;", menu_view_block)
        self.assertIn("flex-shrink: 0;", menu_view_block)

    def test_mobile_sheet_overflow_safety_compact_layout_and_oled_dark_theme(self):
        macros_src = MACROS_HTML.read_text(encoding="utf-8")
        sheet_idx = macros_src.index("data-mobile-sheet-panel")
        sheet_end = macros_src.index('id="autoplay-overlay"', sheet_idx)
        sheet_snippet = macros_src[sheet_idx:sheet_end]

        # Narrow-width horizontal overflow prevention
        self.assertIn("overflow-x-hidden", sheet_snippet)
        self.assertIn("max-w-full", sheet_snippet)
        self.assertIn("box-border", sheet_snippet)
        self.assertIn("grid min-w-0 grid-cols-5 gap-1", sheet_snippet)
        self.assertIn("min-w-0 flex-1", sheet_snippet)
        self.assertIn("truncate", sheet_snippet)

        # Compact, grouped layout and sleeker switches
        self.assertIn("gap-2.5", sheet_snippet)
        self.assertIn("rounded-xl border border-white/10 bg-white/[0.04]", sheet_snippet)
        self.assertIn("divide-y divide-white/[0.08]", sheet_snippet)
        self.assertIn("h-6 w-11", sheet_snippet)
        self.assertNotIn("w-[52px]", sheet_snippet)

        # True OLED dark mode surfaces in templates
        self.assertIn("dark:bg-black", sheet_snippet)
        self.assertIn("dark:border-white/15", sheet_snippet)
        self.assertNotIn("bg-[#1f1f22]", sheet_snippet)
        for menu_id in ('id="captions-menu"', 'id="quality-menu"', "data-shortcuts-panel"):
            idx = macros_src.index(menu_id)
            menu_snippet = macros_src[idx : idx + 600]
            self.assertIn("dark:bg-black", menu_snippet, f"{menu_id} should use OLED black in dark mode")
            if menu_id != "data-shortcuts-panel":
                self.assertIn("overflow-x-hidden", menu_snippet, f"{menu_id} should prevent horizontal overflow")

        # True OLED dark mode overrides in player.css
        css_src = PLAYER_CSS.read_text(encoding="utf-8")
        self.assertIn(".dark #quality-menu,", css_src)
        self.assertIn(".dark #captions-menu,", css_src)
        self.assertIn(".dark [data-shortcuts-panel]", css_src)
        dark_menu_block = css_src.split(".dark [data-shortcuts-panel] {")[1].split("}")[0]
        self.assertIn("background: #000;", dark_menu_block)
        self.assertIn(".dark .miku-dm-slider::-webkit-slider-thumb", css_src)
        self.assertIn(".dark .miku-dm-slider::-moz-range-thumb", css_src)

        # Narrow-width guards in player_ui_menus.js buildDanmakuSettingsBody & player_ui.js syncMobileQualityOptions
        js_src = PLAYER_UI_JS.read_text(encoding="utf-8")
        menus_src = PLAYER_UI_MENUS_JS.read_text(encoding="utf-8")
        self.assertIn("flex min-w-0 flex-wrap items-center justify-between", menus_src)
        self.assertIn("danmaku-seg-btn miku-dm-seg min-w-0 truncate", menus_src)
        self.assertIn("h-7 rounded-full", js_src)

    def test_mobile_control_bar_responsive_classes_prevent_overlap(self):
        from template_test_helpers import create_template_env

        env = create_template_env(
            autoescape=True,
            filters={
                "subtitle_url": lambda s: f"/sub/{s}",
                "danmaku_url": lambda s: f"/dm/{s}",
            },
        )
        tpl = env.from_string(
            "{% from 'macros.html' import video_player %}"
            "{{ video_player('BV1test', {}, 0, [], is_live=is_live, is_audio=is_audio, prev_url=prev_url, next_url=next_url, subtitles=subtitles) }}"
        )
        video_html = tpl.render(
            is_live=False,
            is_audio=False,
            prev_url="/video/BV1prev",
            next_url="/video/BV1next",
            subtitles=[{"lan": "en", "lan_doc": "English"}],
        )
        self.assertIn("justify-between gap-1.5 @max-md:gap-1", video_html)
        self.assertIn("flex shrink-0 items-center gap-2 @max-md:gap-1", video_html)
        self.assertIn("@max-md:hidden bg-black/30", video_html)
        self.assertIn("hidden @max-lg:inline", video_html)
        self.assertIn("hidden @max-lg:inline-flex", video_html)
        self.assertIn("@max-lg:hidden", video_html)
        self.assertIn("data-mobile-loop-switch", video_html)
        # Secondary buttons hidden on narrow video viewports
        for marker in ("data-loop-btn", 'id="danmaku-toggle"', "data-pip-btn"):
            idx = video_html.index(marker)
            snippet = video_html[idx : idx + 600]
            self.assertIn("@max-md:hidden", snippet, f"{marker} should hide on @max-md in video mode")

        audio_html = tpl.render(
            is_live=False,
            is_audio=True,
            prev_url=None,
            next_url=None,
            subtitles=[],
        )
        vol_idx = audio_html.index("data-volume-group")
        self.assertIn("@max-md:hidden", audio_html[vol_idx : vol_idx + 250])
        loop_idx = audio_html.index("data-loop-btn")
        self.assertIn("@max-md:hidden", audio_html[loop_idx : loop_idx + 400])
        self.assertIn("data-mobile-loop-switch", audio_html)
        mobile_loop_idx = audio_html.index("data-mobile-loop-panel")
        mobile_loop_snippet = audio_html[mobile_loop_idx : mobile_loop_idx + 450]
        self.assertIn(">Loop<", mobile_loop_snippet)
        self.assertNotIn("Loop video", mobile_loop_snippet)

    def test_mobile_gestures_fullscreen_lock_and_bottom_sheet_in_node(self):
        script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;
const {{ MockEl: BaseMockEl }} = require({str(DOM_MOCK_PATH)!r});
const mobileRect = {{ left: 0, right: 400, top: 0, bottom: 225, width: 400, height: 225 }};
const MockEl = function (tag = "div") {{
  return new BaseMockEl(tag, {{
    offsetWidth: 40,
    offsetHeight: 40,
    rect: mobileRect,
    closest(sel) {{
      if (sel.includes("[data-mobile-volume-slider]") && this._isMobileVolSlider) return this;
      return BaseMockEl.prototype.closest.call(this, sel);
    }},
  }});
}};

const gestureLayer = new MockEl();
const hudPill = new MockEl();
const hudIcon = new MockEl();
const hudText = new MockEl();
const bottomBar = new MockEl();
bottomBar.setAttribute("data-visible", "");
const scrubber = new MockEl();
const scrubberFill = new MockEl();
const scrubberThumb = new MockEl();
const scrubberBuffer = new MockEl();
const scrubberTooltip = new MockEl();
const muteBtn = new MockEl("button");
const settingsBtn = new MockEl("button");
const settingsMenu = new MockEl();
settingsMenu.inert = true;
const settingsList = new MockEl();
const fullscreenBtn = new MockEl("button");
const lockBtn = new MockEl("button");
lockBtn.classList.add("hidden");
const iconLocked = new MockEl("svg");
iconLocked.classList.add("hidden");
const iconUnlocked = new MockEl("svg");
const danmakuBtn = new MockEl("button");

const mobileSheet = new MockEl();
mobileSheet.classList.add("hidden");
mobileSheet.inert = true;
const mobileSheetBackdrop = new MockEl();
const mobileSheetPanel = new MockEl();
const mobileSheetHandle = new MockEl();
const mobileSheetClose = new MockEl("button");
const mobileMuteBtn = new MockEl("button");
const mobileVolumeSlider = new MockEl();
mobileVolumeSlider._isMobileVolSlider = true;
mobileVolumeSlider._rect = {{ left: 0, right: 200, top: 0, bottom: 48, width: 200, height: 48 }};
const mobileVolumeFill = new MockEl();
const mobileVolumeThumb = new MockEl();
const mobileVolumeReadout = new MockEl();
const mobileQualityRow = new MockEl("button");
mobileQualityRow.setAttribute("aria-expanded", "false");
const mobileQualityValue = new MockEl("span");
const mobileQualityChevron = new MockEl("svg");
const mobileQualityOptions = new MockEl();
mobileQualityOptions.classList.add("hidden");
const mobileDanmakuSwitch = new MockEl("button");
mobileDanmakuSwitch.setAttribute("aria-checked", "true");
const mobileDanmakuKnob = new MockEl("span");
const mobileDanmakuCheck = new MockEl("svg");

const speedPills = ["0.75", "1", "1.25", "1.5", "2"].map((rate) => {{
  const b = new MockEl("button");
  b.dataset.mobileSpeedRate = rate;
  return b;
}});

const root = new MockEl();
const qMap = {{
  "[data-player-gesture-layer]": gestureLayer,
  "[data-player-hud-pill]": hudPill,
  "[data-player-hud-icon]": hudIcon,
  "[data-player-hud-text]": hudText,
  "[data-skin-bottom]": bottomBar,
  "[data-scrubber]": scrubber,
  "[data-scrubber-fill]": scrubberFill,
  "[data-scrubber-thumb]": scrubberThumb,
  "[data-scrubber-buffer]": scrubberBuffer,
  "[data-scrubber-tooltip]": scrubberTooltip,
  "[data-mute-btn]": muteBtn,
  "#quality-btn": settingsBtn,
  "#quality-menu": settingsMenu,
  "#quality-list": settingsList,
  "[data-fullscreen-btn]": fullscreenBtn,
  "[data-lock-btn]": lockBtn,
  "[data-icon-locked]": iconLocked,
  "[data-icon-unlocked]": iconUnlocked,
  "#danmaku-toggle": danmakuBtn,
  "[data-mobile-sheet]": mobileSheet,
  "[data-mobile-sheet-backdrop]": mobileSheetBackdrop,
  "[data-mobile-sheet-panel]": mobileSheetPanel,
  "[data-mobile-sheet-handle]": mobileSheetHandle,
  "[data-mobile-sheet-close]": mobileSheetClose,
  "[data-mobile-mute-btn]": mobileMuteBtn,
  "[data-mobile-volume-slider]": mobileVolumeSlider,
  "[data-mobile-volume-fill]": mobileVolumeFill,
  "[data-mobile-volume-thumb]": mobileVolumeThumb,
  "[data-mobile-volume-readout]": mobileVolumeReadout,
  "[data-mobile-quality-row]": mobileQualityRow,
  "[data-mobile-quality-value]": mobileQualityValue,
  "[data-mobile-quality-chevron]": mobileQualityChevron,
  "[data-mobile-quality-options]": mobileQualityOptions,
  "[data-mobile-danmaku-switch]": mobileDanmakuSwitch,
  "[data-mobile-danmaku-knob]": mobileDanmakuKnob,
  "[data-mobile-danmaku-check]": mobileDanmakuCheck,
}};
root.querySelector = (sel) => qMap[sel] || null;
root.querySelectorAll = (sel) => (sel === "[data-mobile-speed-rate]" ? speedPills : []);

const docEl = new MockEl("html");
const doc = new EventTarget();
doc.documentElement = docEl;
doc.getElementById = () => null;
doc.createElement = (tag) => new MockEl(tag);
doc.createDocumentFragment = () => ({{ isFragment: true, children: [], appendChild(c) {{ this.children.push(c); }} }});
doc.fullscreenElement = null;
doc.pictureInPictureEnabled = false;
globalThis.document = doc;
globalThis.Element = BaseMockEl;
globalThis.localStorage = {{ getItem: () => null, setItem: () => {{}} }};

let isMobile = true;
globalThis.window = {{
  I18n: {{ t: (k) => k }},
  matchMedia: () => ({{ matches: isMobile }}),
  getComputedStyle: () => ({{ paddingTop: "6px", paddingBottom: "6px" }}),
  dm_status: true,
}};

const video = new MockEl("video");
video.currentTime = 50;
video.duration = 200;
video.paused = false;
video.ended = false;
video.volume = 0.8;
video.muted = false;
video.playbackRate = 1;
video.buffered = {{ length: 0 }};
video.play = () => {{ video.paused = false; return Promise.resolve(); }};
video.pause = () => {{ video.paused = true; }};

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(PLAYER_UI_PANELS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_MENUS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));
window.MikuPlayerUI.mount(root, video, {{ isLive: false }});

let selectedQn = null;
window.MikuPlayerUI.setupVodMenu({{
  sources: [
    {{ quality: 80, new_description: "1080P" }},
    {{ quality: 64, new_description: "720P" }},
  ],
  isDash: false,
  onSelectVideo: (src) => {{ selectedQn = src.quality; }},
}});

const mkPointer = (type, clientX, clientY, pointerId = 1, pointerType = "touch") => {{
  const e = new Event(type, {{ cancelable: true }});
  e.clientX = clientX;
  e.clientY = clientY;
  e.pointerId = pointerId;
  e.pointerType = pointerType;
  e.button = 0;
  e.stopPropagation = () => {{}};
  return e;
}};

(async () => {{
  // 1. Portrait vertical drag does NOT preventDefault, does NOT seek/change volume/brightness
  const pd1 = mkPointer("pointerdown", 300, 100, 1);
  gestureLayer.dispatchEvent(pd1);
  const pm1 = mkPointer("pointermove", 300, 160, 1);
  gestureLayer.dispatchEvent(pm1);
  gestureLayer.dispatchEvent(mkPointer("pointerup", 300, 160, 1));
  if (pm1.defaultPrevented) throw new Error("Portrait vertical drag must not preventDefault");
  if (video.volume !== 0.8 || video.currentTime !== 50) {{
    throw new Error("Portrait vertical drag must not alter volume or seek");
  }}

  // 2. Portrait long-press activates 2x speed and restores on release
  gestureLayer.dispatchEvent(mkPointer("pointerdown", 200, 100, 2));
  await new Promise((r) => setTimeout(r, 400));
  if (video.playbackRate !== 2) throw new Error("Expected 2x rate on long-press, got: " + video.playbackRate);
  if (!hudPill.hasAttribute("data-hud-persistent") || hudText.textContent !== "2x") {{
    throw new Error("Expected persistent 2x HUD during long-press");
  }}
  gestureLayer.dispatchEvent(mkPointer("pointerup", 200, 100, 2));
  if (video.playbackRate !== 1) throw new Error("Expected rate restored to 1x on release, got: " + video.playbackRate);
  if (hudPill.hasAttribute("data-hud-persistent")) throw new Error("Expected persistent HUD cleared");

  // 3. CSS fullscreen fallback (iOS Safari: requestFullscreen absent)
  fullscreenBtn.click();
  if (root.getAttribute("data-css-fullscreen") !== "true") {{
    throw new Error("Expected CSS fullscreen fallback attribute on root");
  }}
  if (lockBtn.classList.contains("hidden")) {{
    throw new Error("Expected screen-lock button visible in fullscreen");
  }}

  // 4. Fullscreen horizontal swipe-to-seek
  gestureLayer.dispatchEvent(mkPointer("pointerdown", 100, 100, 3));
  gestureLayer.dispatchEvent(mkPointer("pointermove", 200, 102, 3));
  if (!hudPill.hasAttribute("data-hud-persistent")) throw new Error("Expected persistent HUD during swipe-seek");
  if (video.currentTime !== 50) throw new Error("Swipe-seek should defer commit until pointerup");
  gestureLayer.dispatchEvent(mkPointer("pointerup", 200, 102, 3));
  if (video.currentTime <= 50) throw new Error("Expected currentTime to advance after swipe right, got: " + video.currentTime);
  const timeAfterSeek = video.currentTime;

  // 5. Fullscreen left-half vertical swipe -> brightness
  gestureLayer.dispatchEvent(mkPointer("pointerdown", 80, 150, 4));
  gestureLayer.dispatchEvent(mkPointer("pointermove", 80, 200, 4));
  gestureLayer.dispatchEvent(mkPointer("pointerup", 80, 200, 4));
  if (Number(root.dataset.brightness) >= 100) {{
    throw new Error("Expected brightness < 100 after downward left swipe, got: " + root.dataset.brightness);
  }}

  // 6. Fullscreen right-half vertical swipe -> volume
  gestureLayer.dispatchEvent(mkPointer("pointerdown", 320, 150, 5));
  gestureLayer.dispatchEvent(mkPointer("pointermove", 320, 220, 5));
  gestureLayer.dispatchEvent(mkPointer("pointerup", 320, 220, 5));
  if (video.volume >= 0.8) {{
    throw new Error("Expected volume < 0.8 after downward right swipe, got: " + video.volume);
  }}
  const volAfterSwipe = video.volume;

  // 7. Screen lock hides bottom bar and blocks gestures
  lockBtn.click();
  if (root.getAttribute("data-screen-locked") !== "true") throw new Error("Expected screen locked");
  if (bottomBar.hasAttribute("data-visible")) throw new Error("Expected bottom bar hidden when locked");
  gestureLayer.dispatchEvent(mkPointer("pointerdown", 100, 100, 6));
  gestureLayer.dispatchEvent(mkPointer("pointermove", 250, 100, 6));
  gestureLayer.dispatchEvent(mkPointer("pointerup", 250, 100, 6));
  if (video.currentTime !== timeAfterSeek || video.volume !== volAfterSwipe) {{
    throw new Error("Locked screen must block swipe gestures");
  }}

  // Unlock and exit fullscreen
  lockBtn.click();
  if (root.hasAttribute("data-screen-locked")) throw new Error("Expected screen unlocked");
  fullscreenBtn.click();
  if (root.hasAttribute("data-css-fullscreen")) throw new Error("Expected CSS fullscreen exited");
  if (!lockBtn.classList.contains("hidden")) throw new Error("Expected lock button hidden outside fullscreen");

  // 8. Mobile bottom sheet opens on settings click (< md), not desktop popover
  settingsBtn.click();
  if (mobileSheet.classList.contains("hidden") || mobileSheet.inert) {{
    throw new Error("Expected mobile bottom sheet open on mobile viewport");
  }}
  if (!settingsMenu.inert) {{
    throw new Error("Desktop #quality-menu must stay closed on mobile viewport");
  }}

  // Volume slider inside mobile sheet
  mobileVolumeSlider.dispatchEvent(mkPointer("pointerdown", 100, 24, 7));
  mobileVolumeSlider.dispatchEvent(mkPointer("pointerup", 100, 24, 7));
  if (Math.abs(video.volume - 0.5) > 0.01 || mobileVolumeReadout.textContent !== "50%") {{
    throw new Error("Expected 50% volume from mobile sheet slider, got: " + video.volume + " / " + mobileVolumeReadout.textContent);
  }}

  // Speed pill inside mobile sheet
  speedPills[4].click();
  if (video.playbackRate !== 2) throw new Error("Expected 2x speed from pill, got: " + video.playbackRate);

  // Danmaku switch inside mobile sheet
  mobileDanmakuSwitch.click();
  if (mobileDanmakuSwitch.getAttribute("aria-checked") !== "false" || danmakuBtn.getAttribute("aria-pressed") !== "false") {{
    throw new Error("Expected danmaku switch to sync with danmaku button");
  }}

  // Quality selector inside mobile sheet
  mobileQualityRow.click();
  if (mobileQualityRow.getAttribute("aria-expanded") !== "true" || mobileQualityOptions.classList.contains("hidden")) {{
    throw new Error("Expected mobile quality options expanded");
  }}
  const qualPills = mobileQualityOptions.children;
  if (qualPills.length !== 2) throw new Error("Expected 2 quality options, got: " + qualPills.length);
  qualPills[1].click();
  if (selectedQn !== 64) throw new Error("Expected quality 64 selected, got: " + selectedQn);
  if (!mobileSheet.classList.contains("hidden")) throw new Error("Expected sheet closed after quality selection");

  // Mute button on mobile opens sheet; swipe-down dismisses sheet
  muteBtn.click();
  if (mobileSheet.classList.contains("hidden")) throw new Error("Expected mute button to open sheet on mobile");
  mobileSheetPanel.dispatchEvent(mkPointer("pointerdown", 100, 200, 8));
  mobileSheetPanel.dispatchEvent(mkPointer("pointermove", 100, 280, 8));
  mobileSheetPanel.dispatchEvent(mkPointer("pointerup", 100, 280, 8));
  if (!mobileSheet.classList.contains("hidden")) throw new Error("Expected swipe-down to dismiss mobile sheet");

  // Backdrop click dismisses sheet
  settingsBtn.click();
  mobileSheetBackdrop.click();
  if (!mobileSheet.classList.contains("hidden")) throw new Error("Expected backdrop tap to dismiss mobile sheet");

  // 9. Desktop viewport preserves #quality-menu popover
  isMobile = false;
  settingsBtn.click();
  if (settingsMenu.inert) throw new Error("Expected desktop #quality-menu to open on >= md");
  if (!mobileSheet.classList.contains("hidden")) throw new Error("Mobile sheet must stay hidden on desktop");
  window.MikuPlayerUI.closeSettings();
  window.MikuPlayerUI.destroy();
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    def test_description_and_bangumi_drawers_toggle_in_node(self):
        script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;
const {{ MockEl: BaseMockEl }} = require({str(DOM_MOCK_PATH)!r});
const MockEl = function (classes = []) {{
  const el = new BaseMockEl("div", {{ classes }});
  el._children = {{}};
  el.querySelector = (sel) => el._children[sel] || null;
  return el;
}};

const descContent = new MockEl(["max-h-36", "overflow-hidden"]);
const descToggle = new MockEl();
descToggle.setAttribute("aria-expanded", "false");
descToggle.setAttribute("aria-controls", "video-desc-content");
descToggle.dataset.labelMore = "Show more";
descToggle.dataset.labelLess = "Show less";
const descLabel = new MockEl();
descLabel.textContent = "Show more";
const descChevron = new MockEl();
descToggle._children["[data-desc-toggle-label]"] = descLabel;
descToggle._children["[data-desc-chevron]"] = descChevron;

const epPanel = new MockEl(["grid", "grid-rows-[0fr]"]);
const epToggle = new MockEl();
epToggle.setAttribute("aria-expanded", "false");
epToggle.setAttribute("aria-controls", "ep-torrents-1");
const epChevron = new MockEl();
epToggle._children["[data-ep-drawer-chevron]"] = epChevron;

const doc = new EventTarget();
doc.getElementById = (id) => {{
  if (id === "video-desc-content") return descContent;
  if (id === "ep-torrents-1") return epPanel;
  return null;
}};
doc.querySelectorAll = (sel) => {{
  if (sel === "[data-desc-toggle]") return [descToggle];
  if (sel === "[data-ep-drawer-toggle]") return [epToggle];
  return [];
}};
globalThis.document = doc;
globalThis.window = {{ I18n: {{ t: (k) => k }} }};
globalThis.I18n = globalThis.window.I18n;

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
eval(fs.readFileSync({str(PLAYER_UI_PANELS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_MENUS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));
eval(fs.readFileSync({str(BANGUMI_JS)!r}, "utf8"));
doc.dispatchEvent(new Event("DOMContentLoaded"));

descToggle.dispatchEvent(new Event("click"));
if (descToggle.getAttribute("aria-expanded") !== "true") throw new Error("Expected desc aria-expanded true");
if (!descContent.classList.contains("max-h-[50vh]")) throw new Error("Expected desc expanded max-h-[50vh]");
if (descLabel.textContent !== "Show less") throw new Error("Expected Show less label");
if (!descChevron.classList.contains("rotate-180")) throw new Error("Expected chevron rotated");

epToggle.dispatchEvent(new Event("click"));
if (epToggle.getAttribute("aria-expanded") !== "true") throw new Error("Expected bangumi drawer aria-expanded true");
if (!epPanel.classList.contains("grid-rows-[1fr]")) throw new Error("Expected bangumi drawer expanded grid-rows-[1fr]");
if (!epChevron.classList.contains("rotate-180")) throw new Error("Expected bangumi chevron rotated");

epToggle.dispatchEvent(new Event("click"));
if (epToggle.getAttribute("aria-expanded") !== "false" || !epPanel.classList.contains("grid-rows-[0fr]")) {{
  throw new Error("Expected bangumi drawer collapsed on second click");
}}
"""
        assert_node_script(self, script)

    def test_settings_captions_clamping_and_mobile_sheet_scroll_guards_in_node(self):
        script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;
const {{ MockEl: BaseMockEl }} = require({str(DOM_MOCK_PATH)!r});
const clampRect = {{ left: 0, right: 390, top: 0, bottom: 220, width: 390, height: 220 }};
const MockEl = function (tag = "div") {{
  const el = new BaseMockEl(tag, {{ offsetWidth: 224, offsetHeight: 160, rect: clampRect }});
  el.scrollWidth = 220;
  return el;
}};

const root = new MockEl();
root._rect = {{ left: 0, right: 390, top: 0, bottom: 160, width: 390, height: 160 }};
const bottomBar = new MockEl();
const loopBtn = new MockEl("button");
const settingsBtn = new MockEl("button");
settingsBtn._rect = {{ left: 310, right: 346, top: 112, bottom: 148, width: 36, height: 36 }};
const settingsMenu = new MockEl();
settingsMenu.inert = true;
const settingsList = new MockEl();
const captionsBtn = new MockEl("button");
captionsBtn._rect = {{ left: 270, right: 306, top: 112, bottom: 148, width: 36, height: 36 }};
const captionsMenu = new MockEl();
captionsMenu.inert = true;
const captionsList = new MockEl();

const mobileSheet = new MockEl();
mobileSheet.classList.add("hidden");
mobileSheet.inert = true;
const mobileSheetPanel = new MockEl();
const mobileSheetHandle = new MockEl();
const mobileLoopSwitch = new MockEl("button");
mobileLoopSwitch.setAttribute("aria-checked", "false");
const mobileLoopKnob = new MockEl("span");
const mobileLoopCheck = new MockEl("svg");
mobileLoopCheck.classList.add("hidden");

const qMap = {{
  "[data-skin-bottom]": bottomBar,
  "[data-loop-btn]": loopBtn,
  "#quality-btn": settingsBtn,
  "#quality-menu": settingsMenu,
  "#quality-list": settingsList,
  "#captions-btn": captionsBtn,
  "#captions-menu": captionsMenu,
  "#captions-list": captionsList,
  "[data-mobile-sheet]": mobileSheet,
  "[data-mobile-sheet-panel]": mobileSheetPanel,
  "[data-mobile-sheet-handle]": mobileSheetHandle,
  "[data-mobile-loop-switch]": mobileLoopSwitch,
  "[data-mobile-loop-knob]": mobileLoopKnob,
  "[data-mobile-loop-check]": mobileLoopCheck,
}};
root.querySelector = (sel) => qMap[sel] || null;
root.querySelectorAll = () => [];

const doc = new EventTarget();
doc.documentElement = new MockEl("html");
doc.getElementById = () => null;
doc.createElement = (tag) => new MockEl(tag);
doc.createDocumentFragment = () => ({{ isFragment: true, children: [], appendChild(c) {{ this.children.push(c); }} }});
globalThis.document = doc;
globalThis.Element = BaseMockEl;
globalThis.localStorage = {{ getItem: () => null, setItem: () => {{}} }};

let isMobile = false;
const winTarget = new EventTarget();
globalThis.window = Object.assign(winTarget, {{
  I18n: {{ t: (k) => k }},
  matchMedia: () => ({{ matches: isMobile }}),
  getComputedStyle: () => ({{ paddingLeft: "6px", paddingRight: "6px", paddingTop: "6px", paddingBottom: "6px" }}),
  dm_status: true,
}});

const video = new MockEl("video");
video.currentTime = 0;
video.duration = 120;
video.volume = 1;
video.muted = false;
video.loop = false;
video.playbackRate = 1;
video.buffered = {{ length: 0 }};

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(PLAYER_UI_PANELS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_MENUS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));
window.MikuPlayerUI.mount(root, video, {{
  isLive: false,
  subtitles: [{{ lan: "en", lan_doc: "English", url: "/sub.vtt" }}],
}});
window.MikuPlayerUI.setupVodMenu({{
  sources: [{{ quality: 80, new_description: "1080P" }}],
  isDash: false,
  onSelectVideo: () => {{}},
}});

settingsBtn.click();
if (settingsList.style.maxHeight !== "82px") {{
  throw new Error("Expected settingsList maxHeight 82px on short viewport, got: " + settingsList.style.maxHeight);
}}

// Horizontal clamping on narrow 320px viewport keeps #quality-menu within bounds
root._rect = {{ left: 0, right: 320, top: 0, bottom: 160, width: 320, height: 160 }};
settingsBtn._rect = {{ left: 114, right: 150, top: 112, bottom: 148, width: 36, height: 36 }};
window.dispatchEvent(new Event("resize"));
if (settingsMenu.style.right !== "80px") {{
  throw new Error("Expected settingsMenu right clamped to 80px on 320px viewport, got: " + settingsMenu.style.right);
}}
root._rect = {{ left: 0, right: 390, top: 0, bottom: 160, width: 390, height: 160 }};
settingsBtn._rect = {{ left: 310, right: 346, top: 112, bottom: 148, width: 36, height: 36 }};
window.dispatchEvent(new Event("resize"));

settingsList.scrollTop = 95;
const mainView = settingsList.querySelector("[data-menu-view]:not([hidden])");
const speedNavBtn = mainView.querySelectorAll("button:not(:disabled)").find((b) => b.querySelector("[data-speed-value]"));
if (!speedNavBtn) throw new Error("Expected speed submenu button");
speedNavBtn.click();
if (settingsList.scrollTop !== 0) {{
  throw new Error("Expected scrollTop reset to 0 on switchMenuView, got: " + settingsList.scrollTop);
}}
if (settingsList.style.maxHeight !== "82px") {{
  throw new Error("Expected submenu maxHeight to stay clamped to 82px (no 120px floor), got: " + settingsList.style.maxHeight);
}}

root._rect = {{ left: 0, right: 640, top: 0, bottom: 360, width: 640, height: 360 }};
settingsBtn._rect = {{ left: 560, right: 600, top: 312, bottom: 352, width: 40, height: 40 }};
window.dispatchEvent(new Event("resize"));
if (settingsList.style.maxHeight !== "282px") {{
  throw new Error("Expected settingsList maxHeight updated to 282px on resize, got: " + settingsList.style.maxHeight);
}}

root._rect = {{ left: 0, right: 390, top: 0, bottom: 160, width: 390, height: 160 }};
captionsBtn._rect = {{ left: 270, right: 306, top: 112, bottom: 148, width: 36, height: 36 }};
captionsBtn.click();
if (captionsList.style.maxHeight !== "82px") {{
  throw new Error("Expected captionsList maxHeight 82px, got: " + captionsList.style.maxHeight);
}}
root._rect = {{ left: 0, right: 844, top: 0, bottom: 260, width: 844, height: 260 }};
captionsBtn._rect = {{ left: 700, right: 740, top: 212, bottom: 252, width: 40, height: 40 }};
window.dispatchEvent(new Event("orientationchange"));
if (captionsList.style.maxHeight !== "182px") {{
  throw new Error("Expected captionsList maxHeight updated to 182px on orientationchange, got: " + captionsList.style.maxHeight);
}}

isMobile = true;
settingsBtn.click();
if (mobileSheet.classList.contains("hidden")) throw new Error("Expected mobile sheet open");
mobileLoopSwitch.click();
if (!video.loop || mobileLoopSwitch.getAttribute("aria-checked") !== "true" || loopBtn.getAttribute("aria-pressed") !== "true") {{
  throw new Error("Expected mobileLoopSwitch to enable video.loop and sync loopBtn");
}}
mobileLoopSwitch.click();
if (video.loop || mobileLoopSwitch.getAttribute("aria-checked") !== "false") {{
  throw new Error("Expected mobileLoopSwitch to disable video.loop");
}}

const mkPointer = (type, clientY, target, pointerId = 10) => {{
  const e = new Event(type, {{ cancelable: true }});
  e.clientX = 100;
  e.clientY = clientY;
  e.pointerId = pointerId;
  Object.defineProperty(e, "target", {{ value: target }});
  return e;
}};

const rangeInput = new MockEl("input");
mobileSheetPanel.dispatchEvent(mkPointer("pointerdown", 100, rangeInput, 11));
mobileSheetPanel.dispatchEvent(mkPointer("pointermove", 220, rangeInput, 11));
mobileSheetPanel.dispatchEvent(mkPointer("pointerup", 220, rangeInput, 11));
if (mobileSheet.classList.contains("hidden")) {{
  throw new Error("Dragging on an <input> inside mobile sheet must not dismiss it");
}}

mobileSheetPanel.scrollTop = 40;
mobileSheetPanel.dispatchEvent(mkPointer("pointerdown", 100, mobileSheetPanel, 12));
mobileSheetPanel.dispatchEvent(mkPointer("pointermove", 220, mobileSheetPanel, 12));
mobileSheetPanel.dispatchEvent(mkPointer("pointerup", 220, mobileSheetPanel, 12));
if (mobileSheet.classList.contains("hidden")) {{
  throw new Error("Dragging when mobileSheetPanel.scrollTop > 0 must not dismiss it");
}}

mobileSheetPanel.dispatchEvent(mkPointer("pointerdown", 100, mobileSheetHandle, 13));
mobileSheetPanel.dispatchEvent(mkPointer("pointermove", 220, mobileSheetHandle, 13));
mobileSheetPanel.dispatchEvent(mkPointer("pointerup", 220, mobileSheetHandle, 13));
if (!mobileSheet.classList.contains("hidden")) {{
  throw new Error("Dragging from handle should dismiss mobile sheet");
}}

window.MikuPlayerUI.destroy();
"""
        assert_node_script(self, script)

    def test_video_compositing_performance_guards_brightness_and_closed_overlays(self):
        # 1. CSS brightness filter must be gated behind data-brightness-active="true"
        css_src = PLAYER_CSS.read_text(encoding="utf-8")
        base_video_block = css_src.split("video#player {")[1].split("}")[0]
        self.assertNotIn("filter:", base_video_block)
        self.assertIn('#miku-player[data-brightness-active="true"] video#player', css_src)
        gated_block = css_src.split('#miku-player[data-brightness-active="true"] video#player {')[1].split("}")[0]
        self.assertIn("filter: brightness(var(--player-brightness));", gated_block)

        # 1b. Scrubber tooltip backdrop-filter must only apply during active pointing or dragging
        tooltip_rich_block = css_src.split('[data-scrubber-tooltip][data-rich="1"] {')[1].split("}")[0]
        self.assertNotIn("backdrop-filter", tooltip_rich_block)
        active_tooltip_selector = (
            '[data-scrubber][data-pointing] [data-scrubber-tooltip][data-rich="1"],\n'
            '[data-scrubber][data-dragging] [data-scrubber-tooltip][data-rich="1"] {'
        )
        self.assertIn(active_tooltip_selector, css_src)
        active_tooltip_block = css_src.split(active_tooltip_selector)[1].split("}")[0]
        self.assertIn("backdrop-filter: blur(12px);", active_tooltip_block)

        # 2. Closed shortcuts modal & autoplay overlay must be hidden without active backdrop-blur
        macros_src = MACROS_HTML.read_text(encoding="utf-8")
        shortcuts_idx = macros_src.index("data-shortcuts-modal")
        shortcuts_tag = macros_src[shortcuts_idx : macros_src.index(">", shortcuts_idx)]
        self.assertIn("hidden", shortcuts_tag)
        self.assertNotIn(" flex ", f" {shortcuts_tag} ")

        panel_idx = macros_src.index("data-shortcuts-panel")
        panel_tag = macros_src[panel_idx : macros_src.index(">", panel_idx)]
        self.assertNotIn("backdrop-blur", panel_tag)

        autoplay_idx = macros_src.index('id="autoplay-overlay"')
        autoplay_tag = macros_src[autoplay_idx : macros_src.index(">", autoplay_idx)]
        self.assertIn("hidden", autoplay_tag)
        self.assertNotIn(" flex ", f" {autoplay_tag} ")
        self.assertNotIn("backdrop-blur", autoplay_tag)

        # 3. Verify runtime toggling in Node for brightness attribute, shortcuts modal, and autoplay overlay
        player_js = ROOT / "static" / "themes" / "modern" / "js" / "player.js"
        script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;
const {{ MockEl: BaseMockEl }} = require({str(DOM_MOCK_PATH)!r});
const compRect = {{ left: 0, right: 400, top: 0, bottom: 225, width: 400, height: 225 }};
const MockEl = function (tag = "div", classes = []) {{
  return new BaseMockEl(tag, {{ classes, rect: compRect }});
}};

const gestureLayer = new MockEl();
const hudPill = new MockEl();
const hudIcon = new MockEl();
const hudText = new MockEl();
const shortcutsModal = new MockEl("div", ["hidden", "opacity-0", "pointer-events-none"]);
shortcutsModal.inert = true;
const shortcutsPanel = new MockEl("div");
const shortcutsClose = new MockEl("button");
const mobileSheet = new MockEl("div", ["hidden"]);
mobileSheet.inert = true;
const mobileSheetPanel = new MockEl("div", ["overflow-y-auto", "overscroll-contain"]);
const mobileSheetHandle = new MockEl("div");
const settingsBtn = new MockEl("button");
const settingsMenu = new MockEl("div");
settingsMenu.inert = true;
const video = new MockEl("video");
video.duration = 120;
video.currentTime = 10;
video.volume = 1;
video.muted = false;
video.paused = false;
video.playbackRate = 1;
video.play = () => Promise.resolve();
video.pause = () => {{}};

const detailsCol = new MockEl("div");
detailsCol._rect = {{ left: 0, right: 390, top: 260, bottom: 520, width: 390, height: 260 }};
const playerWrapper = new MockEl("div");
playerWrapper._rect = {{ left: 0, right: 390, top: 56, bottom: 276, width: 390, height: 220 }};
const autoplayOverlay = new MockEl("div", ["hidden", "opacity-0", "pointer-events-none"]);
autoplayOverlay.inert = true;
const autoplayBtn = new MockEl("button");

let detailsColPresent = true;
let isMobile = true;
const root = new MockEl("div");
root._rect = {{ left: 0, right: 390, top: 56, bottom: 276, width: 390, height: 220 }};
const selectors = {{
  "[data-player-gesture-layer]": gestureLayer,
  "[data-player-hud-pill]": hudPill,
  "[data-player-hud-icon]": hudIcon,
  "[data-player-hud-text]": hudText,
  "[data-shortcuts-modal]": shortcutsModal,
  "[data-shortcuts-panel]": shortcutsPanel,
  "[data-shortcuts-close]": shortcutsClose,
  "[data-mobile-sheet]": mobileSheet,
  "[data-mobile-sheet-panel]": mobileSheetPanel,
  "[data-mobile-sheet-handle]": mobileSheetHandle,
  "#quality-btn": settingsBtn,
  "#quality-menu": settingsMenu,
}};
root.querySelector = (sel) => selectors[sel] || null;
root.querySelectorAll = () => [];

globalThis.Element = BaseMockEl;
const windowTarget = new EventTarget();
globalThis.window = Object.assign(windowTarget, {{
  innerWidth: 390,
  innerHeight: 844,
  matchMedia: () => ({{ matches: isMobile }}),
  localStorage: {{ getItem: () => null, setItem: () => {{}} }},
  addEventListener: windowTarget.addEventListener.bind(windowTarget),
  removeEventListener: windowTarget.removeEventListener.bind(windowTarget),
  dispatchEvent: windowTarget.dispatchEvent.bind(windowTarget),
}});
const docTarget = new EventTarget();
globalThis.document = Object.assign(docTarget, {{
  documentElement: new MockEl("html"),
  fullscreenElement: null,
  activeElement: null,
  getElementById: (id) => {{
    if (id === "miku-player") return root;
    if (id === "player") return video;
    if (id === "video-details-col") return detailsColPresent ? detailsCol : null;
    if (id === "player-wrapper") return playerWrapper;
    if (id === "autoplay-overlay") return autoplayOverlay;
    if (id === "autoplay-unlock-btn") return autoplayBtn;
    return null;
  }},
  createElement: (tag) => new MockEl(tag),
  querySelector: () => null,
  querySelectorAll: () => [],
}});

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(PLAYER_UI_PANELS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_MENUS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));
window.MikuPlayerUI.mount(root, video, {{ isLive: false }});

// 1. Brightness gating: absent at 100%, present when dimmed, removed when restored to 100%
if (root.getAttribute("data-brightness-active") !== null) {{
  throw new Error("Expected data-brightness-active absent initially");
}}
// Enter fullscreen so vertical touch swipe on left side adjusts brightness
document.fullscreenElement = root;
const mkTouch = (type, x, y, id = 1) => {{
  const e = new Event(type, {{ cancelable: true }});
  e.pointerType = "touch";
  e.pointerId = id;
  e.clientX = x;
  e.clientY = y;
  Object.defineProperty(e, "target", {{ value: gestureLayer }});
  return e;
}};
gestureLayer.dispatchEvent(mkTouch("pointerdown", 60, 100, 1));
gestureLayer.dispatchEvent(mkTouch("pointermove", 60, 160, 1));
gestureLayer.dispatchEvent(mkTouch("pointerup", 60, 160, 1));
if (root.getAttribute("data-brightness-active") !== "true") {{
  throw new Error("Expected data-brightness-active='true' when dimmed, got: " + root.getAttribute("data-brightness-active"));
}}
// Swipe back up to restore 100% brightness
gestureLayer.dispatchEvent(mkTouch("pointerdown", 60, 180, 2));
gestureLayer.dispatchEvent(mkTouch("pointermove", 60, 20, 2));
gestureLayer.dispatchEvent(mkTouch("pointerup", 60, 20, 2));
if (root.getAttribute("data-brightness-active") !== null) {{
  throw new Error("Expected data-brightness-active removed at 100%, got: " + root.getAttribute("data-brightness-active"));
}}
document.fullscreenElement = null;

// 2. Shortcuts modal toggles hidden / flex and backdrop-blur-md cleanly
const keyQ = new Event("keydown", {{ cancelable: true }});
keyQ.key = "?";
keyQ.shiftKey = true;
document.dispatchEvent(keyQ);
if (shortcutsModal.classList.contains("hidden") || !shortcutsModal.classList.contains("flex")) {{
  throw new Error("Expected shortcutsModal visible with flex when open");
}}
if (!shortcutsPanel.classList.contains("backdrop-blur-md")) {{
  throw new Error("Expected shortcutsPanel to add backdrop-blur-md when open");
}}
const keyEsc = new Event("keydown", {{ cancelable: true }});
keyEsc.key = "Escape";
document.dispatchEvent(keyEsc);
if (!shortcutsModal.classList.contains("hidden") || shortcutsModal.classList.contains("flex")) {{
  throw new Error("Expected shortcutsModal hidden without flex when closed");
}}
if (shortcutsPanel.classList.contains("backdrop-blur-md")) {{
  throw new Error("Expected shortcutsPanel to remove backdrop-blur-md when closed");
}}

// 3. Mobile sheet dynamic height aligns with #video-details-col, updates on scroll/resize, falls back to #player-wrapper, clears on close
settingsBtn.click();
if (mobileSheetPanel.style.height !== "584px" || mobileSheetPanel.style.maxHeight !== "584px") {{
  throw new Error("Expected mobile sheet height 584px (844 - 260), got: " + mobileSheetPanel.style.height);
}}

// Scroll past #video-details-col (top <= 0) -> 85dvh
detailsCol._rect = {{ left: 0, right: 390, top: -40, bottom: 220, width: 390, height: 260 }};
window.dispatchEvent(new Event("scroll"));
if (mobileSheetPanel.style.height !== "85dvh" || mobileSheetPanel.style.maxHeight !== "85dvh") {{
  throw new Error("Expected mobile sheet height 85dvh when scrolled past details col, got: " + mobileSheetPanel.style.height);
}}

// Near top (clamped to 92% of 844 = 776px)
detailsCol._rect = {{ left: 0, right: 390, top: 20, bottom: 280, width: 390, height: 260 }};
window.dispatchEvent(new Event("resize"));
if (mobileSheetPanel.style.height !== "776px" || mobileSheetPanel.style.maxHeight !== "776px") {{
  throw new Error("Expected mobile sheet height clamped to 776px, got: " + mobileSheetPanel.style.height);
}}

// Close clears inline height/maxHeight
settingsBtn.click();
if (mobileSheetPanel.style.height !== "" || mobileSheetPanel.style.maxHeight !== "") {{
  throw new Error("Expected inline height/maxHeight cleared on closeMobileSheet");
}}

// Fallback to #player-wrapper bottom when #video-details-col is absent (844 - 276 = 568px)
detailsColPresent = false;
settingsBtn.click();
if (mobileSheetPanel.style.height !== "568px" || mobileSheetPanel.style.maxHeight !== "568px") {{
  throw new Error("Expected fallback mobile sheet height 568px from #player-wrapper.bottom, got: " + mobileSheetPanel.style.height);
}}

// Resizing from mobile (< 768px) to desktop (>= 768px) closes the open mobile sheet and resets aria-expanded
isMobile = false;
window.innerWidth = 1024;
window.dispatchEvent(new Event("resize"));
if (!mobileSheet.classList.contains("hidden") || mobileSheet.classList.contains("flex") || !mobileSheet.inert) {{
  throw new Error("Expected mobile-to-desktop resize to close open mobile sheet");
}}
if (settingsBtn.getAttribute("aria-expanded") !== "false") {{
  throw new Error("Expected settingsBtn aria-expanded='false' after mobile-to-desktop resize, got: " + settingsBtn.getAttribute("aria-expanded"));
}}
if (mobileSheetPanel.style.height !== "" || mobileSheetPanel.style.maxHeight !== "") {{
  throw new Error("Expected inline mobile sheet height cleared on mobile-to-desktop resize");
}}

// 4. Autoplay overlay toggles hidden / flex / backdrop-blur-xs in player.js
const playerSrc = fs.readFileSync({str(player_js)!r}, "utf8");
const fnStart = playerSrc.indexOf("function showAutoplayOverlay(");
const fnEnd = playerSrc.indexOf("\\nfunction buildWatchHistoryPayload(");
const showAutoplayOverlay = new Function("document", playerSrc.slice(fnStart, fnEnd) + "; return showAutoplayOverlay;")(document);
video.paused = true;
showAutoplayOverlay(video);
if (autoplayOverlay.classList.contains("hidden") || !autoplayOverlay.classList.contains("flex") || !autoplayOverlay.classList.contains("backdrop-blur-xs")) {{
  throw new Error("Expected autoplayOverlay visible with flex and backdrop-blur-xs");
}}
autoplayBtn.onclick({{ stopPropagation() {{}} }});
if (!autoplayOverlay.classList.contains("hidden") || autoplayOverlay.classList.contains("flex") || autoplayOverlay.classList.contains("backdrop-blur-xs")) {{
  throw new Error("Expected autoplayOverlay hidden without flex or backdrop-blur-xs after unlock");
}}

window.MikuPlayerUI.destroy();
"""
        assert_node_script(self, script)

    def test_mobile_sheet_internal_clicks_do_not_close_sheet_in_node(self):
        script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;
const {{ MockEl: BaseMockEl }} = require({str(DOM_MOCK_PATH)!r});
const sheetRect = {{ left: 0, top: 0, width: 390, height: 220, right: 390, bottom: 220 }};
const MockEl = function (tag = "DIV", classes = []) {{
  return new BaseMockEl(tag, {{ classes, rect: sheetRect }});
}};

const doc = new EventTarget();
doc.createElement = (tag) => new MockEl(tag);
doc.activeElement = null;
doc.fullscreenElement = null;

const root = new MockEl("DIV");
root.id = "miku-player";
const video = new MockEl("VIDEO");
video.id = "player";
video.paused = false;
video.duration = 120;
video.currentTime = 10;
video.volume = 0.8;
video.muted = false;
video.playbackRate = 1;
video.play = () => Promise.resolve();
video.pause = () => {{}};

const settingsBtn = new MockEl("BUTTON");
settingsBtn.id = "settings-btn";
const settingsMenu = new MockEl("DIV");
settingsMenu.id = "quality-menu";
const mobileSheet = new MockEl("DIV", ["hidden"]);
mobileSheet.inert = true;
const mobileSheetBackdrop = new MockEl("DIV");
const mobileSheetPanel = new MockEl("DIV");
const mobileVolumeSlider = new MockEl("DIV");
const mobileLabel = new MockEl("LABEL");
const mobileDmSettingsRow = new MockEl("BUTTON");
const mobileDmSettingsPanel = new MockEl("DIV", ["hidden"]);
const mobileDmKeywordInput = new MockEl("INPUT");
mobileDmKeywordInput.id = "mobile-danmaku-keyword-input";

mobileSheetPanel.append(mobileVolumeSlider, mobileLabel, mobileDmSettingsRow, mobileDmSettingsPanel);
mobileDmSettingsPanel.append(mobileDmKeywordInput);
mobileSheet.append(mobileSheetBackdrop, mobileSheetPanel);
root.append(video, settingsBtn, settingsMenu, mobileSheet);

const map = {{
  "#quality-btn": settingsBtn,
  "#quality-menu": settingsMenu,
  "[data-mobile-sheet]": mobileSheet,
  "[data-mobile-sheet-backdrop]": mobileSheetBackdrop,
  "[data-mobile-sheet-panel]": mobileSheetPanel,
  "[data-mobile-volume-slider]": mobileVolumeSlider,
  "[data-mobile-danmaku-settings-row]": mobileDmSettingsRow,
  "[data-mobile-danmaku-settings-panel]": mobileDmSettingsPanel,
}};
root.querySelector = (sel) => map[sel] || null;
doc.getElementById = (id) => {{
  if (id === "miku-player") return root;
  if (id === "player") return video;
  if (id === "settings-btn") return settingsBtn;
  if (id === "quality-menu") return settingsMenu;
  if (id === "mobile-danmaku-keyword-input") return mobileDmKeywordInput;
  return null;
}};
doc.querySelector = () => null;
doc.querySelectorAll = () => [];

globalThis.document = doc;
globalThis.Element = BaseMockEl;
globalThis.window = Object.assign(new EventTarget(), {{
  innerWidth: 390,
  innerHeight: 844,
  matchMedia: () => ({{ matches: true, addEventListener() {{}}, removeEventListener() {{}} }}),
  I18n: {{ t: (k) => k }},
  is_live: false,
  is_audio: false,
}});
globalThis.I18n = globalThis.window.I18n;
globalThis.localStorage = {{ getItem: () => null, setItem() {{}} }};
globalThis.navigator = {{ userAgent: "Mozilla/5.0" }};

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(PLAYER_UI_PANELS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_MENUS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));
window.MikuPlayerUI.mount(root, video, {{ isLive: false }});

function clickBubblingToDocument(target) {{
  let stopped = false;
  const ev = new Event("click");
  Object.defineProperty(ev, "target", {{ value: target }});
  ev.stopPropagation = () => {{ stopped = true; }};
  target.dispatchEvent(ev);
  if (!stopped) {{
    doc.dispatchEvent(ev);
  }}
}}

// Open mobile sheet via settingsBtn
clickBubblingToDocument(settingsBtn);
if (mobileSheet.classList.contains("hidden")) {{
  throw new Error("Expected mobile sheet open after clicking settingsBtn");
}}

// Clicking slider, #mobile-danmaku-keyword-input, <label>, and panel background must NOT close the sheet
for (const [name, el] of [
  ["slider", mobileVolumeSlider],
  ["#mobile-danmaku-keyword-input", mobileDmKeywordInput],
  ["<label>", mobileLabel],
  ["panel background", mobileSheetPanel],
]) {{
  clickBubblingToDocument(el);
  if (mobileSheet.classList.contains("hidden")) {{
    throw new Error(`Mobile sheet prematurely closed on internal click: ${{name}}`);
  }}
}}

// Backdrop click MUST dismiss the sheet
clickBubblingToDocument(mobileSheetBackdrop);
if (!mobileSheet.classList.contains("hidden")) {{
  throw new Error("Expected backdrop click to dismiss mobile sheet");
}}

// Re-open and verify Escape key MUST dismiss the sheet
clickBubblingToDocument(settingsBtn);
if (mobileSheet.classList.contains("hidden")) {{
  throw new Error("Expected mobile sheet re-opened");
}}
const esc = new Event("keydown");
esc.key = "Escape";
Object.defineProperty(esc, "target", {{ value: mobileDmKeywordInput }});
doc.dispatchEvent(esc);
if (!mobileSheet.classList.contains("hidden")) {{
  throw new Error("Expected Escape key to dismiss mobile sheet");
}}

window.MikuPlayerUI.destroy();
"""
        assert_node_script(self, script)

    def test_listen_mode_settings_gear_does_not_squeeze_and_uses_gradient_styles(self):
        css_src = (ROOT / "static/themes/modern/css/player-input.css").read_text(encoding="utf-8")
        macros_src = (ROOT / "templates/macros.html").read_text(encoding="utf-8")
        js_src = (ROOT / "static/themes/modern/js/player_ui.js").read_text(encoding="utf-8")

        self.assertIn(".miku-audio-card {", css_src)
        self.assertIn(".dark .miku-audio-card {", css_src)
        self.assertIn(".miku-audio-scrim {", css_src)
        self.assertIn(".dark .miku-audio-scrim {", css_src)
        self.assertIn("linear-gradient(", css_src.split(".miku-audio-card {")[1].split("}")[0])
        self.assertIn("linear-gradient(", css_src.split(".dark .miku-audio-card {")[1].split("}")[0])
        self.assertIn("miku-audio-backdrop", macros_src)
        self.assertIn("miku-audio-scrim", macros_src)
        self.assertIn("miku-audio-ctrl-btn", macros_src)
        self.assertIn("preventScroll: true", js_src)
        self.assertIn("[data-audio-mode='true'], .miku-audio-card", js_src)

        video_block = css_src.split("video#player {")[1].split("}")[0]
        self.assertNotIn("filter:", video_block)

    def test_mobile_listen_mode_sheet_clears_inline_height_and_hydrates_theme_nav_in_node(self):
        script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;
const {{ MockEl: BaseMockEl }} = require({str(DOM_MOCK_PATH)!r});
const listenRect = {{ left: 0, right: 375, top: 82, bottom: 318, width: 375, height: 236 }};
const MockElement = function (tag = "div", classes = []) {{
  return new BaseMockEl(tag, {{
    classes,
    rect: listenRect,
    closest(sel) {{
      if (sel.includes("data-audio-mode")) return this._isAudioHost ? this : null;
      return BaseMockEl.prototype.closest.call(this, sel);
    }},
  }});
}};

const root = new MockElement("div");
root._isAudioHost = true;
const video = new MockElement("video");
video.duration = 200;
video.currentTime = 0;
video.volume = 1;
video.muted = false;
video.paused = true;
video.playbackRate = 1;
video.play = () => Promise.resolve();
video.pause = () => {{}};

const transportPill = new MockElement("span");
const playBtn = new MockElement("button");
transportPill.appendChild(playBtn);
const settingsBtn = new MockElement("button");
const settingsMenu = new MockElement("div", ["opacity-0", "pointer-events-none", "scale-95"]);
const settingsList = new MockElement("div");
settingsMenu.appendChild(settingsList);
const mobileSheet = new MockElement("div", ["fixed", "inset-0", "hidden"]);
mobileSheet.inert = true;
const mobileSheetPanel = new MockElement("div");
mobileSheetPanel.style.height = "520px";
mobileSheetPanel.style.maxHeight = "520px";
mobileSheet.appendChild(mobileSheetPanel);
const detailsCol = new MockElement("div");
detailsCol._rect = {{ left: 0, right: 375, top: 340, bottom: 780, width: 375, height: 440 }};

const selectorMap = {{
  "[data-transport-pill]": transportPill,
  "[data-play-btn]": playBtn,
  "#quality-btn": settingsBtn,
  "#quality-menu": settingsMenu,
  "#quality-list": settingsList,
  "[data-mobile-sheet]": mobileSheet,
  "[data-mobile-sheet-panel]": mobileSheetPanel,
}};
root.querySelector = (sel) => selectorMap[sel] || null;
root.querySelectorAll = () => [];

const doc = new EventTarget();
doc.documentElement = new MockElement("html");
doc.body = new MockElement("body");
doc.getElementById = (id) => (id === "video-details-col" ? detailsCol : null);
doc.createElement = (tag) => new MockElement(tag);
doc.createTextNode = (txt) => ({{ textContent: String(txt) }});
doc.fullscreenElement = null;
doc.activeElement = null;

const win = new EventTarget();
win.innerWidth = 375;
win.innerHeight = 812;
win.matchMedia = (q) => ({{ matches: q.includes("767.98") }});
win.getComputedStyle = () => ({{ paddingLeft: "6px", paddingRight: "6px", paddingTop: "6px", paddingBottom: "6px" }});
win.requestAnimationFrame = (cb) => cb();
win.player_nav = {{ prevUrl: "/video/BV1prev?listen=1", nextUrl: "/video/BV1next?listen=1" }};

globalThis.window = win;
globalThis.document = doc;
globalThis.Element = BaseMockEl;
globalThis.HTMLElement = BaseMockEl;
globalThis.localStorage = {{ getItem: () => null, setItem: () => {{}}, removeItem: () => {{}} }};

const helpersSrc = fs.readFileSync({str(HELPERS_JS)!r}, "utf8") + "\\n" + fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8");
new Function("window", "document", helpersSrc)(win, doc);
globalThis.helpers = win.helpers;
globalThis.I18n = win.I18n;
const uiSrc = fs.readFileSync({str(ROOT / "static/themes/modern/js/player_ui.js")!r}, "utf8");
new Function("window", "document", uiSrc)(win, doc);

// Mount WITHOUT explicit opts.isAudio to verify DOM fallback detection
win.MikuPlayerUI.mount(root, video, {{ isLive: false }});

const hydratedPrev = transportPill.children.find((c) => c.hasAttribute("data-prev-part"));
const hydratedNext = transportPill.children.find((c) => c.hasAttribute("data-next-part"));
if (!hydratedPrev || !hydratedNext) {{
  throw new Error("Expected hydrated prev/next part links");
}}
if (!hydratedPrev.classList.contains("miku-audio-ctrl-btn") || !hydratedPrev.classList.contains("text-on-surface")) {{
  throw new Error("Expected listen-mode light/dark theme classes on hydrated prev link: " + hydratedPrev.className);
}}

// Clicking settings gear in mobile listen mode opens sheet and clears inline height instead of squeezing/stretching
settingsBtn.click();
if (mobileSheet.classList.contains("hidden") || !mobileSheet.classList.contains("flex")) {{
  throw new Error("Expected mobile sheet open on settings gear click in listen mode");
}}
if (mobileSheetPanel.style.height !== "" || mobileSheetPanel.style.maxHeight !== "") {{
  throw new Error("Expected inline height/maxHeight cleared in listen mode, got: " + mobileSheetPanel.style.height);
}}

win.MikuPlayerUI.destroy();
"""
        assert_node_script(self, script)

    def test_mobile_sheet_codec_audio_10_speeds_and_listen_mode_markup(self):
        from template_test_helpers import create_template_env

        env = create_template_env(
            autoescape=True,
            filters={
                "subtitle_url": lambda s: f"/sub/{s}",
                "danmaku_url": lambda s: f"/dm/{s}",
            },
        )
        tpl = env.from_string(
            "{% from 'macros.html' import video_player %}"
            "{{ video_player('BV1test', {}, 0, [], is_live=is_live, is_audio=is_audio, subtitles=subtitles) }}"
        )

        video_html = tpl.render(
            is_live=False,
            is_audio=False,
            subtitles=[{"lan": "en", "lan_doc": "English"}],
        )
        for rate in ("0.25", "0.5", "0.75", "1", "1.25", "1.5", "1.75", "2", "2.5", "3"):
            self.assertIn(f'data-mobile-speed-rate="{rate}"', video_html)
        self.assertIn("data-mobile-quality-section", video_html)
        self.assertIn("data-mobile-codec-section", video_html)
        self.assertIn("data-mobile-audio-section", video_html)
        self.assertIn("data-mobile-sheet-captions", video_html)
        self.assertIn("data-mobile-captions-tracks", video_html)
        self.assertIn("data-mobile-caption-settings-row", video_html)

        audio_html = tpl.render(
            is_live=False,
            is_audio=True,
            subtitles=[{"lan": "en", "lan_doc": "English"}],
        )
        for rate in ("0.25", "0.5", "0.75", "1", "1.25", "1.5", "1.75", "2", "2.5", "3"):
            self.assertIn(f'data-mobile-speed-rate="{rate}"', audio_html)
        self.assertIn("data-mobile-quality-section", audio_html)
        self.assertIn("data-mobile-audio-section", audio_html)
        self.assertNotIn("data-mobile-codec-section", audio_html)
        self.assertNotIn("data-mobile-danmaku-switch", audio_html)
        self.assertIn("data-mobile-loop-switch", audio_html)
        cap_idx = audio_html.index('id="captions-menu"')
        self.assertIn("origin-top-right", audio_html[cap_idx : cap_idx + 400])

    def test_mobile_codec_audio_speed_persistence_and_captions_in_node(self):
        script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;

class MockClassList {{
  constructor(initial = []) {{ this._set = new Set(initial); }}
  add(...c) {{ c.forEach((x) => this._set.add(x)); }}
  remove(...c) {{ c.forEach((x) => this._set.delete(x)); }}
  toggle(c, force) {{
    if (force === undefined) {{
      if (this._set.has(c)) this._set.delete(c); else this._set.add(c);
    }} else if (force) {{
      this._set.add(c);
    }} else {{
      this._set.delete(c);
    }}
  }}
  contains(c) {{ return this._set.has(c); }}
}}

class MockEl extends EventTarget {{
  constructor(tag = "div", classes = []) {{
    super();
    this.tagName = tag.toUpperCase();
    this.attrs = new Map();
    this.dataset = {{}};
    this.style = {{
      _props: new Map(),
      setProperty(k, v) {{ this._props.set(k, v); this[k] = v; }},
      removeProperty(k) {{ this._props.delete(k); delete this[k]; }},
    }};
    this.children = [];
    this.parentElement = null;
    this.textContent = "";
    this._innerHTML = "";
    this.hidden = false;
    this.inert = false;
    this.offsetWidth = 224;
    this.offsetHeight = 160;
    this.scrollWidth = 220;
    this.scrollTop = 0;
    this.classList = new MockClassList(classes);
    this._rect = {{ left: 0, right: 390, top: 0, bottom: 220, width: 390, height: 220 }};
  }}
  get innerHTML() {{ return this._innerHTML; }}
  set innerHTML(v) {{
    this._innerHTML = String(v);
    if (this._innerHTML === "") this.children = [];
  }}
  setAttribute(k, v) {{ this.attrs.set(k, String(v)); }}
  getAttribute(k) {{ return this.attrs.get(k) ?? null; }}
  removeAttribute(k) {{ this.attrs.delete(k); }}
  hasAttribute(k) {{ return this.attrs.has(k); }}
  getBoundingClientRect() {{ return this._rect; }}
  focus() {{}}
  appendChild(child) {{
    if (child && child.isFragment) {{
      child.children.forEach((c) => this.appendChild(c));
      return child;
    }}
    child.parentElement = this;
    this.children.push(child);
    return child;
  }}
  click() {{
    const e = new Event("click");
    e.stopPropagation = () => {{}};
    this.dispatchEvent(e);
  }}
  contains(target) {{
    if (target === this) return true;
    return this.children.some((c) => c && typeof c.contains === "function" && c.contains(target));
  }}
  closest() {{ return null; }}
  querySelectorAll(sel) {{
    const out = [];
    const match = (el) => {{
      if (sel.includes("button[data-video-qn]") && el.tagName === "BUTTON" && el.dataset.videoQn !== undefined) return true;
      if (sel.includes("button[data-live-qn]") && el.tagName === "BUTTON" && el.dataset.liveQn !== undefined) return true;
      if (sel.includes("button[data-video-codec-id]") && el.tagName === "BUTTON" && el.dataset.videoCodecId !== undefined) return true;
      if (sel.includes("button[data-audio-qn]") && el.tagName === "BUTTON" && el.dataset.audioQn !== undefined) return true;
      if (sel.includes("button[data-speed-rate]") && el.tagName === "BUTTON" && el.dataset.speedRate !== undefined) return true;
      if (sel.includes("button[data-caption-track]") && el.tagName === "BUTTON" && el.dataset.captionTrack !== undefined) return true;
      if (sel.includes("button[data-caption-font-size]") && el.tagName === "BUTTON" && el.dataset.captionFontSize !== undefined) return true;
      if (sel.includes("button[data-caption-bg-opacity]") && el.tagName === "BUTTON" && el.dataset.captionBgOpacity !== undefined) return true;
      if (sel.includes("button[data-caption-position]") && el.tagName === "BUTTON" && el.dataset.captionPosition !== undefined) return true;
      if (sel === "[data-caption-reset]" && el.dataset.captionReset !== undefined) return true;
      if (sel === "[data-resolution-value]" && el.hasAttribute("data-resolution-value")) return true;
      if (sel === "[data-codec-value]" && el.hasAttribute("data-codec-value")) return true;
      if (sel === "[data-audio-value]" && el.hasAttribute("data-audio-value")) return true;
      if (sel === "[data-video-codec-row]" && el.dataset.videoCodecRow !== undefined) return true;
      if (sel === "[data-video-codec-options]" && el.dataset.videoCodecOptions !== undefined) return true;
      if (sel === "[data-audio-options]" && el.dataset.audioOptions !== undefined) return true;
      if (sel === "[data-menu-view]" && el.dataset.menuView !== undefined) return true;
      if (sel === "[data-menu-view]:not([hidden])" && el.dataset.menuView !== undefined && !el.hidden) return true;
      if (sel === "span" && el.tagName === "SPAN") return true;
      const eqMatch = sel.match(/^button\\[data-audio-qn="(.+)"\\]$/);
      if (eqMatch && el.tagName === "BUTTON" && String(el.dataset.audioQn) === eqMatch[1]) return true;
      const codecMatch = sel.match(/^button\\[data-video-codec-id="(.+)"\\]$/);
      if (codecMatch && el.tagName === "BUTTON" && String(el.dataset.videoCodecId) === codecMatch[1]) return true;
      return false;
    }};
    const walk = (node) => {{
      for (const c of node.children || []) {{
        if (match(c)) out.push(c);
        walk(c);
      }}
    }};
    walk(this);
    return out;
  }}
  querySelector(sel) {{ return this.querySelectorAll(sel)[0] || null; }}
}}

const storage = new Map();
globalThis.localStorage = {{
  getItem: (k) => (storage.has(k) ? storage.get(k) : null),
  setItem: (k, v) => {{ storage.set(k, String(v)); }},
}};

const doc = new EventTarget();
doc.documentElement = new MockEl("html");
doc.getElementById = () => null;
doc.createElement = (tag) => new MockEl(tag);
doc.createDocumentFragment = () => ({{ isFragment: true, children: [], appendChild(c) {{ this.children.push(c); }} }});
doc.fullscreenElement = null;
doc.activeElement = null;
globalThis.document = doc;
globalThis.Element = MockEl;

let isMobile = true;
const win = Object.assign(new EventTarget(), {{
  innerWidth: 390,
  innerHeight: 844,
  I18n: {{ t: (k) => k }},
  matchMedia: () => ({{ matches: isMobile }}),
  getComputedStyle: () => ({{ paddingLeft: "6px", paddingRight: "6px", paddingTop: "6px", paddingBottom: "6px" }}),
  dm_status: true,
}});
globalThis.window = win;
globalThis.I18n = win.I18n;

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
eval(fs.readFileSync({str(PLAYER_UI_PANELS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_MENUS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));

function buildHarness(isAudio) {{
  const root = new MockEl();
  root._rect = {{ left: 0, right: 390, top: 0, bottom: 220, width: 390, height: 220 }};
  const settingsBtn = new MockEl("button");
  const settingsMenu = new MockEl();
  settingsMenu.inert = true;
  const settingsList = new MockEl();
  const captionsBtn = new MockEl("button");
  captionsBtn._rect = {{ left: 260, right: 296, top: 120, bottom: 156, width: 36, height: 36 }};
  const captionsMenu = new MockEl();
  captionsMenu.inert = true;
  const captionsList = new MockEl();
  const speedBtn = new MockEl("button");

  const mobileSheet = new MockEl("div", ["hidden"]);
  mobileSheet.inert = true;
  const mobileSheetBackdrop = new MockEl();
  const mobileSheetPanel = new MockEl();
  const mobileSheetTitle = new MockEl("h2");
  const mobileSheetSettings = new MockEl("div", ["flex"]);
  const mobileSheetCaptions = new MockEl("div", ["hidden"]);
  const mobileOptionsCard = new MockEl("div", isAudio ? ["hidden"] : ["flex"]);
  const mobileQualitySection = new MockEl("div", isAudio ? ["hidden"] : ["flex"]);
  mobileQualitySection.setAttribute("data-mobile-quality-section", "");
  const mobileQualityRow = new MockEl("button");
  mobileQualityRow.setAttribute("aria-expanded", "false");
  const mobileQualityValue = new MockEl("span");
  const mobileQualityChevron = new MockEl("svg");
  const mobileQualityOptions = new MockEl("div", ["hidden"]);
  mobileQualitySection.appendChild(mobileQualityRow);
  mobileQualitySection.appendChild(mobileQualityOptions);

  const mobileCodecSection = new MockEl("div", ["hidden"]);
  const mobileCodecRow = new MockEl("button");
  mobileCodecRow.setAttribute("aria-expanded", "false");
  const mobileCodecValue = new MockEl("span");
  const mobileCodecChevron = new MockEl("svg");
  const mobileCodecOptions = new MockEl("div", ["hidden"]);

  const mobileAudioSection = new MockEl("div", ["hidden"]);
  const mobileAudioRow = new MockEl("button");
  mobileAudioRow.setAttribute("aria-expanded", "false");
  const mobileAudioValue = new MockEl("span");
  const mobileAudioChevron = new MockEl("svg");
  const mobileAudioOptions = new MockEl("div", ["hidden"]);

  const mobileCaptionsTracks = new MockEl("div");
  const mobileSecondaryCaptionSection = new MockEl("div", ["hidden"]);
  const mobileSecondaryCaptionRow = new MockEl("button");
  mobileSecondaryCaptionRow.setAttribute("aria-expanded", "false");
  const mobileSecondaryCaptionValue = new MockEl("span");
  const mobileSecondaryCaptionChevron = new MockEl("svg");
  const mobileSecondaryCaptionOptions = new MockEl("div", ["hidden"]);
  const mobileCaptionSettingsRow = new MockEl("button");
  mobileCaptionSettingsRow.setAttribute("aria-expanded", "false");
  const mobileCaptionSettingsChevron = new MockEl("svg");
  const mobileCaptionSettingsPanel = new MockEl("div", ["hidden"]);

  const speedPills = ["0.25", "0.5", "0.75", "1", "1.25", "1.5", "1.75", "2", "2.5", "3"].map((rate) => {{
    const b = new MockEl("button");
    b.dataset.mobileSpeedRate = rate;
    return b;
  }});

  const qMap = {{
    "#quality-btn": settingsBtn,
    "#quality-menu": settingsMenu,
    "#quality-list": settingsList,
    "#captions-btn": captionsBtn,
    "#captions-menu": captionsMenu,
    "#captions-list": captionsList,
    "[data-speed-btn]": speedBtn,
    "[data-mobile-sheet]": mobileSheet,
    "[data-mobile-sheet-backdrop]": mobileSheetBackdrop,
    "[data-mobile-sheet-panel]": mobileSheetPanel,
    "[data-mobile-sheet-title]": mobileSheetTitle,
    "[data-mobile-sheet-settings]": mobileSheetSettings,
    "[data-mobile-sheet-captions]": mobileSheetCaptions,
    "[data-mobile-options-card]": mobileOptionsCard,
    "[data-mobile-quality-section]": mobileQualitySection,
    "[data-mobile-quality-row]": mobileQualityRow,
    "[data-mobile-quality-value]": mobileQualityValue,
    "[data-mobile-quality-chevron]": mobileQualityChevron,
    "[data-mobile-quality-options]": mobileQualityOptions,
    "[data-mobile-codec-section]": mobileCodecSection,
    "[data-mobile-codec-row]": mobileCodecRow,
    "[data-mobile-codec-value]": mobileCodecValue,
    "[data-mobile-codec-chevron]": mobileCodecChevron,
    "[data-mobile-codec-options]": mobileCodecOptions,
    "[data-mobile-audio-section]": mobileAudioSection,
    "[data-mobile-audio-row]": mobileAudioRow,
    "[data-mobile-audio-value]": mobileAudioValue,
    "[data-mobile-audio-chevron]": mobileAudioChevron,
    "[data-mobile-audio-options]": mobileAudioOptions,
    "[data-mobile-captions-tracks]": mobileCaptionsTracks,
    "[data-mobile-secondary-caption-section]": mobileSecondaryCaptionSection,
    "[data-mobile-secondary-caption-row]": mobileSecondaryCaptionRow,
    "[data-mobile-secondary-caption-value]": mobileSecondaryCaptionValue,
    "[data-mobile-secondary-caption-chevron]": mobileSecondaryCaptionChevron,
    "[data-mobile-secondary-caption-options]": mobileSecondaryCaptionOptions,
    "[data-mobile-caption-settings-row]": mobileCaptionSettingsRow,
    "[data-mobile-caption-settings-chevron]": mobileCaptionSettingsChevron,
    "[data-mobile-caption-settings-panel]": mobileCaptionSettingsPanel,
  }};
  root.querySelector = (sel) => qMap[sel] || null;
  root.querySelectorAll = (sel) => (sel === "[data-mobile-speed-rate]" ? speedPills : []);

  const trackEn = {{ kind: "subtitles", language: "en", label: "English", mode: "disabled" }};
  const trackJa = {{ kind: "subtitles", language: "ja", label: "Japanese", mode: "disabled" }};
  const video = new MockEl("video");
  video.duration = 200;
  video.currentTime = 0;
  video.volume = 1;
  video.muted = false;
  video.playbackRate = 1;
  video.textTracks = [trackEn, trackJa];
  video.querySelectorAll = () => [
    {{ track: trackEn, srclang: "en", label: "English" }},
    {{ track: trackJa, srclang: "ja", label: "Japanese" }},
  ];

  return {{
    root, video, trackEn, trackJa,
    settingsBtn, settingsMenu, settingsList,
    captionsBtn, captionsMenu, captionsList, speedBtn,
    mobileSheet, mobileSheetPanel, mobileSheetTitle,
    mobileSheetSettings, mobileSheetCaptions, mobileOptionsCard,
    mobileQualitySection, mobileQualityRow, mobileQualityValue, mobileQualityOptions,
    mobileCodecSection, mobileCodecRow, mobileCodecValue, mobileCodecOptions,
    mobileAudioSection, mobileAudioRow, mobileAudioValue, mobileAudioOptions,
    mobileCaptionsTracks, mobileCaptionSettingsRow, mobileCaptionSettingsPanel,
    mobileSecondaryCaptionSection, mobileSecondaryCaptionRow, mobileSecondaryCaptionValue, mobileSecondaryCaptionOptions,
    speedPills,
  }};
}}

const h1 = buildHarness(false);
window.MikuPlayerUI.mount(h1.root, h1.video, {{ isLive: false, isAudio: false }});
let pickedCodec = null;
let pickedAudio = null;
window.MikuPlayerUI.setupVodMenu({{
  sources: [{{ quality: 80, new_description: "1080P" }}, {{ quality: 64, new_description: "720P" }}],
  isDash: true,
  onSelectVideo: () => {{}},
}});
window.MikuPlayerUI.setVideoCodecs([{{ id: "avc", label: "AVC" }}], "avc", (id) => {{ pickedCodec = id; }});
if (!h1.mobileCodecSection.classList.contains("hidden")) {{
  throw new Error("Codec section must stay hidden when <= 1 codec");
}}
window.MikuPlayerUI.setVideoCodecs(
  [{{ id: "av1", label: "AV1" }}, {{ id: "hevc", label: "HEVC" }}, {{ id: "avc", label: "AVC" }}],
  "av1",
  (id) => {{ pickedCodec = id; }}
);
window.MikuPlayerUI.setAudioTracks(
  [{{ id: 30280, label: "192k" }}, {{ id: 30216, label: "64k" }}],
  30280,
  (id) => {{ pickedAudio = id; }}
);
if (h1.mobileCodecSection.classList.contains("hidden")) {{
  throw new Error("Expected Codec section visible when multiple codecs exist");
}}
if (h1.mobileAudioSection.classList.contains("hidden")) {{
  throw new Error("Expected Audio section visible when DASH audio tracks exist");
}}
h1.settingsBtn.click();
h1.speedPills[6].click();
if (h1.video.playbackRate !== 1.75 || storage.get("miku_player_speed") !== "1.75") {{
  throw new Error("Expected mobile speed pill to persist 1.75 to localStorage, got: " + storage.get("miku_player_speed"));
}}
h1.mobileCodecRow.click();
if (h1.mobileCodecOptions.children.length !== 3) {{
  throw new Error("Expected 3 codec pills, got: " + h1.mobileCodecOptions.children.length);
}}
h1.mobileCodecOptions.children[2].click();
if (pickedCodec !== "avc") {{
  throw new Error("Expected AVC codec selected, got: " + pickedCodec);
}}
h1.settingsBtn.click();
h1.mobileAudioRow.click();
if (h1.mobileAudioOptions.children.length !== 2) {{
  throw new Error("Expected 2 audio pills, got: " + h1.mobileAudioOptions.children.length);
}}
h1.mobileAudioOptions.children[1].click();
if (pickedAudio !== 30216) {{
  throw new Error("Expected audio 30216 selected, got: " + pickedAudio);
}}

h1.captionsBtn.click();
if (h1.mobileSheet.classList.contains("hidden") || h1.mobileSheetCaptions.classList.contains("hidden")) {{
  throw new Error("Expected mobile sheet open in Captions mode on < 768px");
}}
if (!h1.mobileSheetSettings.classList.contains("hidden")) {{
  throw new Error("Expected settings section hidden in Captions mode");
}}
if (h1.mobileSheetTitle.textContent !== "Captions") {{
  throw new Error("Expected sheet title 'Captions', got: " + h1.mobileSheetTitle.textContent);
}}
if (h1.mobileCaptionsTracks.children.length !== 3) {{
  throw new Error("Expected Off + 2 subtitle tracks in mobile sheet, got: " + h1.mobileCaptionsTracks.children.length);
}}
if (h1.mobileSecondaryCaptionSection.classList.contains("hidden")) {{
  throw new Error("Expected secondary caption section visible for multi-track video");
}}
if (h1.mobileSecondaryCaptionOptions.children.length !== 3) {{
  throw new Error("Expected Off + 2 secondary caption tracks, got: " + h1.mobileSecondaryCaptionOptions.children.length);
}}
h1.mobileSecondaryCaptionRow.click();
if (h1.mobileSecondaryCaptionOptions.classList.contains("hidden")) {{
  throw new Error("Expected secondary caption options expanded after row click");
}}
h1.mobileSecondaryCaptionOptions.children[2].click();
if (h1.mobileSecondaryCaptionValue.textContent !== "Japanese") {{
  throw new Error("Expected Japanese secondary caption selected, got: " + h1.mobileSecondaryCaptionValue.textContent);
}}
h1.mobileSecondaryCaptionOptions.children[0].click();
if (h1.mobileSecondaryCaptionValue.textContent !== "Off") {{
  throw new Error("Expected secondary caption reset to Off, got: " + h1.mobileSecondaryCaptionValue.textContent);
}}
h1.mobileCaptionSettingsRow.click();
if (h1.mobileCaptionSettingsPanel.classList.contains("hidden")) {{
  throw new Error("Expected mobile Caption settings panel expanded");
}}
const font150 = h1.mobileCaptionSettingsPanel.querySelectorAll("button[data-caption-font-size]").find((b) => b.dataset.captionFontSize === "150%");
font150.click();
if (h1.root.style["--miku-cue-font-size"] !== "150%") {{
  throw new Error("Expected mobile caption font size 150% applied");
}}
const resetBtn = h1.mobileCaptionSettingsPanel.querySelector("[data-caption-reset]");
resetBtn.click();
if (h1.root.style["--miku-cue-font-size"] !== "100%") {{
  throw new Error("Expected mobile caption style reset to 100%");
}}
h1.mobileCaptionsTracks.children[1].click();
if (h1.trackEn.mode !== "showing" || !h1.mobileSheet.classList.contains("hidden")) {{
  throw new Error("Expected English track enabled and mobile sheet closed");
}}
window.MikuPlayerUI.destroy();

const h2 = buildHarness(true);
storage.clear();
window.MikuPlayerUI.mount(h2.root, h2.video, {{ isLive: false, isAudio: true }});
window.MikuPlayerUI.setupVodMenu({{
  sources: [],
  isDash: true,
  isAudio: true,
}});
window.MikuPlayerUI.setAudioTracks(
  [{{ id: 30280, label: "192k" }}, {{ id: 30232, label: "132k" }}],
  30280,
  () => {{}}
);
h2.settingsBtn.click();
if (!h2.mobileQualitySection.classList.contains("hidden")) {{
  throw new Error("Expected Quality section hidden in Listen Mode");
}}
if (h2.mobileAudioSection.classList.contains("hidden") || h2.mobileOptionsCard.classList.contains("hidden")) {{
  throw new Error("Expected Audio section and options card visible in mobile Listen Mode with DASH audio");
}}
if (h2.mobileSheetPanel.style.height !== "" || h2.mobileSheetPanel.style.maxHeight !== "") {{
  throw new Error("Expected Listen Mode mobile sheet inline height cleared");
}}
h2.speedBtn.click();
if (h2.video.playbackRate !== 1.25 || storage.get("miku_player_speed") !== "1.25") {{
  throw new Error("Expected Listen Mode speedBtn to persist 1.25 to localStorage, got: " + storage.get("miku_player_speed"));
}}

isMobile = false;
h2.captionsBtn.click();
if (h2.captionsMenu.style.bottom !== "auto") {{
  throw new Error("Expected desktop Listen Mode captions menu bottom='auto', got: " + h2.captionsMenu.style.bottom);
}}
if (h2.captionsMenu.style.top !== "164px") {{
  throw new Error("Expected desktop Listen Mode captions menu top='164px' (156 - 0 + 8), got: " + h2.captionsMenu.style.top);
}}
if (h2.captionsList.style.maxHeight !== "320px") {{
  throw new Error("Expected desktop Listen Mode captionsList maxHeight='320px', got: " + h2.captionsList.style.maxHeight);
}}
window.MikuPlayerUI.destroy();
"""
        assert_node_script(self, script)

    def test_overlay_touch_gestures_skip_long_press_and_reset_pointer_state(self):
        script = f"""
const fs = require("fs");
const assert = require("assert");
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const storage = new Map();
const scheduledTimers = [];
let nextTimerId = 1;
const fakeSetTimeout = (fn, ms) => {{
  const id = nextTimerId++;
  scheduledTimers.push({{ id, fn, ms, cleared: false, fired: false }});
  return id;
}};
const fakeClearTimeout = (id) => {{
  const t = scheduledTimers.find((item) => item.id === id);
  if (t) t.cleared = true;
}};
const fireAllTimers = () => {{
  for (const t of scheduledTimers.slice()) {{
    if (!t.cleared && !t.fired) {{
      t.fired = true;
      t.fn();
    }}
  }}
}};

globalThis.Element = MockEl;
globalThis.Node = MockEl;
globalThis.I18n = {{ t: (s) => s }};
globalThis.localStorage = {{
  getItem: (k) => (storage.has(k) ? storage.get(k) : null),
  setItem: (k, v) => storage.set(k, String(v)),
  removeItem: (k) => storage.delete(k),
}};
globalThis.matchMedia = () => ({{ matches: false, addEventListener() {{}}, removeEventListener() {{}} }});
globalThis.performance = {{ now: () => 1000 }};
globalThis.setTimeout = fakeSetTimeout;
globalThis.clearTimeout = fakeClearTimeout;

const doc = new MockEl("document");
doc.body = new MockEl("body");
doc.documentElement = new MockEl("html");
doc.createElement = (tag) => new MockEl(tag);
doc.createDocumentFragment = () => new MockEl("fragment");
doc.getElementById = (id) => doc.querySelector("#" + id);
doc.fullscreenElement = null;
globalThis.document = doc;
globalThis.window = Object.assign(new EventTarget(), {{
  innerWidth: 1024,
  innerHeight: 768,
  matchMedia: globalThis.matchMedia,
  localStorage: globalThis.localStorage,
  setTimeout: fakeSetTimeout,
  clearTimeout: fakeClearTimeout,
  getComputedStyle: () => ({{ getPropertyValue: () => "" }}),
}});

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_PANELS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_MENUS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));

const root = new MockEl("div", {{ id: "player-wrapper" }});
const gestureLayer = new MockEl("div", {{ attrs: {{ "data-player-gesture-layer": "1" }} }});
gestureLayer.getBoundingClientRect = () => ({{ left: 0, top: 0, width: 400, height: 300 }});
const shortcutsModal = new MockEl("div", {{ classes: ["hidden"], attrs: {{ "data-shortcuts-modal": "1" }} }});
const captionsBtn = new MockEl("button", {{ id: "captions-btn" }});
const captionsMenu = new MockEl("div", {{ id: "captions-menu", classes: ["hidden"] }});
const captionsList = new MockEl("div", {{ id: "captions-list" }});
captionsMenu.appendChild(captionsList);
const chaptersBtn = new MockEl("button", {{ id: "chapters-btn" }});
const chaptersMenu = new MockEl("div", {{ id: "chapters-menu", classes: ["hidden"] }});
const chaptersList = new MockEl("div", {{ id: "chapters-list" }});
chaptersMenu.appendChild(chaptersList);

const video = new MockEl("video", {{ id: "player" }});
video.duration = 120;
video.currentTime = 10;
video.volume = 1;
video.muted = false;
video.paused = false;
video.ended = false;
video.playbackRate = 1;
video.textTracks = [];
video.play = () => Promise.resolve();
video.pause = () => {{ video.paused = true; }};
const trackEl = new MockEl("track", {{ attrs: {{ kind: "subtitles", srclang: "en", label: "English" }} }});
trackEl.srclang = "en";
trackEl.label = "English";
trackEl.track = {{ kind: "subtitles", language: "en", label: "English", mode: "disabled" }};
video.appendChild(trackEl);

root.append(gestureLayer, shortcutsModal, captionsBtn, captionsMenu, chaptersBtn, chaptersMenu, video);
doc.body.appendChild(root);

window.MikuPlayerUI.mount(root, video, {{ isLive: false }});
window.MikuPlayerUI.setTimelineData({{
  chapters: [
    {{ content: "Intro", from: 0, to: 30 }},
    {{ content: "Main", from: 30, to: 120 }},
  ],
}});

function touchEvent(type, pointerId) {{
  return {{
    type,
    pointerType: "touch",
    pointerId,
    clientX: 200,
    clientY: 150,
    preventDefault() {{}},
    stopPropagation() {{}},
  }};
}}

// Helper: open overlay, touch-hold on gestureLayer -> must NOT trigger 2x long-press,
// then touch pointerup dismisses overlay AND resets touchPointerId so a subsequent long-press works.
function verifyOverlayTouchLifecycle(name, openFn, isClosedFn, baseId) {{
  openFn();
  gestureLayer.dispatchEvent(touchEvent("pointerdown", baseId));
  fireAllTimers();
  assert.strictEqual(video.playbackRate, 1, name + ": long-press must not activate while overlay is open");

  gestureLayer.dispatchEvent(touchEvent("pointerup", baseId));
  assert.strictEqual(isClosedFn(), true, name + ": overlay should close on touch pointerup");

  // Subsequent touch gesture with a new pointerId must be accepted (proves touchPointerId was reset)
  gestureLayer.dispatchEvent(touchEvent("pointerdown", baseId + 1));
  fireAllTimers();
  assert.strictEqual(video.playbackRate, 2, name + ": subsequent long-press should work after touchPointerId reset");
  gestureLayer.dispatchEvent(touchEvent("pointerup", baseId + 1));
  assert.strictEqual(video.playbackRate, 1, name + ": playbackRate should restore after long-press release");
}}

verifyOverlayTouchLifecycle(
  "shortcuts",
  () => doc.dispatchEvent({{ type: "keydown", key: "?", shiftKey: true, target: root, preventDefault() {{}} }}),
  () => shortcutsModal.classList.contains("hidden"),
  10
);
verifyOverlayTouchLifecycle(
  "captions",
  () => captionsBtn.click(),
  () => captionsMenu.classList.contains("hidden"),
  20
);
verifyOverlayTouchLifecycle(
  "chapters",
  () => chaptersBtn.click(),
  () => chaptersMenu.classList.contains("hidden"),
  30
);

window.MikuPlayerUI.destroy();
"""
        assert_node_script(self, script)

    def test_viewport_resize_scroll_raf_coalescing_and_description_resize_observer(self):
        script = f"""
const fs = require("fs");
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const storage = new Map();
const rafQueue = [];
let nextRafId = 1;
let cancelledRafs = [];
const flushRaf = () => {{
  const pending = rafQueue.splice(0, rafQueue.length);
  for (const item of pending) {{
    if (!item.cancelled) item.cb(16);
  }}
}};

const resizeObservers = [];
class FakeResizeObserver {{
  constructor(cb) {{
    this.cb = cb;
    this.observed = [];
    resizeObservers.push(this);
  }}
  observe(el) {{
    this.observed.push(el);
  }}
  disconnect() {{}}
}}

globalThis.Element = MockEl;
globalThis.Node = MockEl;
globalThis.I18n = {{ t: (s) => s }};
globalThis.localStorage = {{
  getItem: (k) => (storage.has(k) ? storage.get(k) : null),
  setItem: (k, v) => storage.set(k, String(v)),
  removeItem: (k) => storage.delete(k),
}};
globalThis.matchMedia = () => ({{ matches: true, addEventListener() {{}}, removeEventListener() {{}} }});
globalThis.performance = {{ now: () => 1000 }};
globalThis.requestAnimationFrame = (cb) => {{
  const id = nextRafId++;
  rafQueue.push({{ id, cb, cancelled: false }});
  return id;
}};
globalThis.cancelAnimationFrame = (id) => {{
  cancelledRafs.push(id);
  const item = rafQueue.find((r) => r.id === id);
  if (item) item.cancelled = true;
}};
globalThis.ResizeObserver = FakeResizeObserver;

const doc = new MockEl("document");
doc.body = new MockEl("body");
doc.documentElement = new MockEl("html");
doc.appendChild(doc.body);
doc.createElement = (tag) => new MockEl(tag);
doc.createDocumentFragment = () => new MockEl("fragment");
doc.getElementById = (id) => doc.querySelector("#" + id);
doc.fullscreenElement = null;
globalThis.document = doc;

const win = Object.assign(new EventTarget(), {{
  innerWidth: 390,
  innerHeight: 844,
  matchMedia: globalThis.matchMedia,
  localStorage: globalThis.localStorage,
  requestAnimationFrame: globalThis.requestAnimationFrame,
  cancelAnimationFrame: globalThis.cancelAnimationFrame,
  getComputedStyle: () => ({{ getPropertyValue: () => "" }}),
}});
globalThis.window = win;

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_PANELS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_MENUS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));

const root = new MockEl("div", {{ id: "player-wrapper" }});
const settingsBtn = new MockEl("button", {{ id: "quality-btn" }});
const settingsMenu = new MockEl("div", {{ id: "quality-menu", classes: ["hidden"] }});
const settingsList = new MockEl("div", {{ id: "quality-list" }});
settingsMenu.appendChild(settingsList);
const mobileSheet = new MockEl("div", {{ id: "mobile-player-sheet", classes: ["hidden"], attrs: {{ "data-mobile-sheet": "1" }} }});
const mobileSheetPanel = new MockEl("div", {{ attrs: {{ "data-mobile-sheet-panel": "1" }} }});
let heightWrites = 0;
let _height = "";
let _maxHeight = "";
Object.defineProperty(mobileSheetPanel.style, "height", {{
  get: () => _height,
  set: (v) => {{
    heightWrites += 1;
    _height = v;
  }},
}});
Object.defineProperty(mobileSheetPanel.style, "maxHeight", {{
  get: () => _maxHeight,
  set: (v) => {{
    _maxHeight = v;
  }},
}});
mobileSheet.appendChild(mobileSheetPanel);

const detailsCol = new MockEl("div", {{ id: "video-details-col" }});
let detailsRectReads = 0;
let detailsTop = 260;
detailsCol.getBoundingClientRect = () => {{
  detailsRectReads += 1;
  return {{ left: 0, right: 390, top: detailsTop, bottom: detailsTop + 260, width: 390, height: 260 }};
}};

const video = new MockEl("video", {{ id: "player" }});
video.duration = 120;
video.currentTime = 0;
video.paused = true;
video.textTracks = [];
video.play = () => Promise.resolve();

const desc = new MockEl("div", {{ id: "video-description" }});
desc.scrollHeight = 100;
desc.clientHeight = 100;
const descBtn = new MockEl("button", {{
  id: "video-description-toggle",
  attrs: {{ "data-description-toggle": "1", "aria-controls": "video-description", "aria-expanded": "false" }},
}});

root.append(settingsBtn, settingsMenu, mobileSheet, video);
doc.body.append(root, detailsCol, desc, descBtn);
doc.dispatchEvent(new Event("DOMContentLoaded"));

// Description toggle should use ResizeObserver instead of window resize
if (resizeObservers.length !== 1 || resizeObservers[0].observed[0] !== desc) {{
  throw new Error("Expected ResizeObserver attached to #video-description");
}}
if (!descBtn.classList.contains("hidden")) {{
  throw new Error("Expected description toggle hidden when content fits");
}}
desc.scrollHeight = 260;
resizeObservers[0].cb();
if (descBtn.classList.contains("hidden") || !descBtn.classList.contains("inline-flex")) {{
  throw new Error("Expected ResizeObserver callback to reveal description toggle on overflow");
}}

window.MikuPlayerUI.mount(root, video, {{ isLive: false }});
settingsBtn.click();
if (_height !== "584px") {{
  throw new Error("Expected initial mobile sheet height 584px, got: " + _height);
}}

// Burst of 5 scroll events coalesces into 1 rAF and skips style write when height unchanged
const readsBeforeBurst = detailsRectReads;
const writesBeforeBurst = heightWrites;
for (let i = 0; i < 5; i++) {{
  win.dispatchEvent(new Event("scroll"));
}}
if (rafQueue.length !== 1) {{
  throw new Error("Expected 5 scroll events to queue exactly 1 rAF, got: " + rafQueue.length);
}}
flushRaf();
if (detailsRectReads !== readsBeforeBurst + 1) {{
  throw new Error("Expected 1 layout read after coalesced scroll rAF, got: " + (detailsRectReads - readsBeforeBurst));
}}
if (heightWrites !== writesBeforeBurst) {{
  throw new Error("Expected unchanged sheet height to skip style writes, got: " + (heightWrites - writesBeforeBurst));
}}

// Changing anchor triggers exactly 1 write after rAF flush
detailsTop = 100;
win.dispatchEvent(new Event("resize"));
win.dispatchEvent(new Event("resize"));
if (rafQueue.length !== 1) {{
  throw new Error("Expected burst resize events to coalesce into 1 rAF, got: " + rafQueue.length);
}}
flushRaf();
if (_height !== "744px" || heightWrites !== writesBeforeBurst + 1) {{
  throw new Error("Expected single write to 744px, got height=" + _height + " writes=" + (heightWrites - writesBeforeBurst));
}}

// Pending rAF is cancelled on destroy()
win.dispatchEvent(new Event("resize"));
const pendingId = rafQueue[0]?.id;
window.MikuPlayerUI.destroy();
if (!cancelledRafs.includes(pendingId)) {{
  throw new Error("Expected pending viewport resize rAF to be cancelled on destroy()");
}}
"""
        assert_node_script(self, script)

    def test_gesture_volume_swipe_caches_rect_batches_raf_and_defers_storage(self):
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const {{ EventTarget }} = globalThis;
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const storage = new Map();
let volumeWrites = 0;
const localStorageMock = {{
  getItem: (k) => storage.get(k) ?? null,
  setItem: (k, v) => {{
    if (k === "miku_player_volume") volumeWrites += 1;
    storage.set(k, String(v));
  }},
  removeItem: (k) => storage.delete(k),
}};

const rafQueue = [];
let nextRafId = 1;
const cancelledRafs = [];
const scheduleRaf = (fn) => {{
  const id = nextRafId++;
  rafQueue.push({{ id, fn }});
  return id;
}};
const cancelRaf = (id) => {{
  cancelledRafs.push(id);
  const idx = rafQueue.findIndex((item) => item.id === id);
  if (idx >= 0) rafQueue.splice(idx, 1);
}};
const flushRaf = () => {{
  const batch = rafQueue.splice(0, rafQueue.length);
  for (const item of batch) item.fn();
}};

const doc = new EventTarget();
doc.cookie = "";
doc.getElementById = () => null;
doc.querySelector = () => null;
doc.querySelectorAll = () => [];
const win = new EventTarget();
win.document = doc;
win.localStorage = localStorageMock;
win.I18n = {{ t: (k) => k }};
win.requestAnimationFrame = scheduleRaf;
win.cancelAnimationFrame = cancelRaf;

const ctx = {{
  console,
  window: win,
  document: doc,
  localStorage: localStorageMock,
  Element: MockEl,
  Event: globalThis.Event,
  EventTarget,
  AbortController,
  requestAnimationFrame: scheduleRaf,
  cancelAnimationFrame: cancelRaf,
  setTimeout,
  clearTimeout,
  I18n: win.I18n,
  performance: {{ now: () => 0 }},
}};
ctx.globalThis = ctx;

vm.runInNewContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
vm.runInNewContext(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"), ctx);
vm.runInNewContext(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"), ctx);

let gestureRectReads = 0;
const gestureLayer = new MockEl("div");
gestureLayer.getBoundingClientRect = () => {{
  gestureRectReads += 1;
  return {{ left: 0, top: 0, width: 400, height: 300, right: 400, bottom: 300 }};
}};
const hudPill = new MockEl("div");
const hudIcon = new MockEl("span");
let hudIconWrites = 0;
let _hudHtml = "";
Object.defineProperty(hudIcon, "innerHTML", {{
  get: () => _hudHtml,
  set: (v) => {{
    hudIconWrites += 1;
    _hudHtml = v;
  }},
}});
const hudText = new MockEl("span");

const root = new MockEl("div");
root.querySelector = (sel) => {{
  if (sel === "[data-player-gesture-layer]") return gestureLayer;
  if (sel === "[data-player-hud-pill]") return hudPill;
  if (sel === "[data-player-hud-icon]") return hudIcon;
  if (sel === "[data-player-hud-text]") return hudText;
  return null;
}};
root.querySelectorAll = () => [];
doc.fullscreenElement = root;

const video = new MockEl("video");
video.volume = 0.5;
video.muted = false;
video.duration = 120;
video.currentTime = 0;
video.paused = false;
video.buffered = {{ length: 0 }};

win.MikuPlayerUI.mount(root, video, {{ isLive: false }});

// Right-half vertical touch swipe -> volume mode
const down = new globalThis.Event("pointerdown");
down.pointerType = "touch";
down.pointerId = 7;
down.clientX = 300;
down.clientY = 200;
gestureLayer.dispatchEvent(down);
assert.strictEqual(gestureRectReads, 1, "pointerdown should cache gestureLayer rect once");

for (const y of [170, 150, 130]) {{
  const move = new globalThis.Event("pointermove");
  move.pointerType = "touch";
  move.pointerId = 7;
  move.clientX = 300;
  move.clientY = y;
  gestureLayer.dispatchEvent(move);
}}
assert.strictEqual(rafQueue.length, 1, "Multiple touch pointermoves must coalesce into 1 rAF");
assert.strictEqual(gestureRectReads, 1, "Touch pointermove must reuse cached gesture rect");
assert.strictEqual(volumeWrites, 0, "Active volume swipe must not write localStorage");

flushRaf();
assert.ok(video.volume > 0.5, "Swiping up on right half must increase volume");
assert.strictEqual(gestureRectReads, 1, "rAF touch handler must reuse cached rect");
assert.strictEqual(volumeWrites, 0, "rAF volume swipe must still defer storage write");
const hudWritesAfterFirstFrame = hudIconWrites;

// Second frame with same volume icon must not rewrite hudIcon.innerHTML
const move2 = new globalThis.Event("pointermove");
move2.pointerType = "touch";
move2.pointerId = 7;
move2.clientX = 300;
move2.clientY = 120;
gestureLayer.dispatchEvent(move2);
flushRaf();
assert.strictEqual(hudIconWrites, hudWritesAfterFirstFrame, "Repeated persistent HUD volume icon must be memoized");

// pointerup finishes gesture and persists volume once
const up = new globalThis.Event("pointerup");
up.pointerType = "touch";
up.pointerId = 7;
up.clientX = 300;
up.clientY = 120;
gestureLayer.dispatchEvent(up);
assert.strictEqual(volumeWrites, 1, "Touch swipe completion must persist volume once");

win.MikuPlayerUI.destroy();
"""
        assert_node_script(self, script)

    def test_mobile_settings_sheet_binds_extras_on_open_and_retries_after_load_failure(self):
        script = f"""
const fs = require("fs");
const assert = require("assert");
const {{ MockEl: BaseMockEl }} = require({str(DOM_MOCK_PATH)!r});

class MockEl extends BaseMockEl {{
  constructor(tag) {{
    super(tag);
    this.inert = false;
    this.scrollTop = 0;
  }}
  focus() {{}}
  closest() {{ return null; }}
  setPointerCapture() {{}}
  releasePointerCapture() {{}}
}}

const root = new MockEl("div");
root.dataset.playerUiMenusSrc = "/static/player_ui_menus.js";
const settingsBtn = new MockEl("button");
const settingsMenu = new MockEl("div");
const mobileSheet = new MockEl("div");
mobileSheet.classList.add("hidden");
mobileSheet.inert = true;
const mobileSheetPanel = new MockEl("div");
const mobileSheetHandle = new MockEl("div");
const mobileMirrorSwitch = new MockEl("button");
const mobileActionCopyFrame = new MockEl("button");
mobileActionCopyFrame.classList.add("hidden");

mobileSheet.querySelector = (sel) =>
  sel === "[data-mobile-action-copy-frame]" ? mobileActionCopyFrame : null;

const qMap = {{
  "#quality-btn": settingsBtn,
  "#quality-menu": settingsMenu,
  "[data-mobile-sheet]": mobileSheet,
  "[data-mobile-sheet-panel]": mobileSheetPanel,
  "[data-mobile-sheet-handle]": mobileSheetHandle,
  "[data-mobile-mirror-switch]": mobileMirrorSwitch,
  "[data-mobile-action-copy-frame]": mobileActionCopyFrame,
}};
root.querySelector = (sel) => qMap[sel] || null;
root.querySelectorAll = () => [];

const doc = new EventTarget();
doc.documentElement = new MockEl("html");
doc.fullscreenElement = null;
doc.getElementById = () => null;
doc.querySelector = () => null;
doc.createElement = (tag) => new MockEl(tag);
globalThis.document = doc;
globalThis.Element = BaseMockEl;
globalThis.localStorage = {{ getItem: () => null, setItem: () => {{}} }};
globalThis.ClipboardItem = function ClipboardItem() {{}};
Object.defineProperty(globalThis, "navigator", {{
  configurable: true,
  value: {{ clipboard: {{ write: () => Promise.resolve() }} }},
}});

let loadAttempts = 0;
let failFirstLoad = true;
globalThis.window = {{
  I18n: {{ t: (k) => k }},
  matchMedia: () => ({{ matches: true }}),
  getComputedStyle: () => ({{ paddingTop: "6px", paddingBottom: "6px" }}),
}};
eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
globalThis.window.helpers.loadScript = () => {{
  loadAttempts += 1;
  if (failFirstLoad) {{
    failFirstLoad = false;
    return Promise.reject(new Error("transient network error"));
  }}
  eval(fs.readFileSync({str(PLAYER_UI_MENUS_JS)!r}, "utf8"));
  return Promise.resolve();
}};
globalThis.I18n = globalThis.window.I18n;
globalThis.helpers = globalThis.window.helpers;

const video = new MockEl("video");
video.duration = 120;
video.currentTime = 10;
video.volume = 1;
video.playbackRate = 1;
video.buffered = {{ length: 0 }};

eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));
window.MikuPlayerUI.mount(root, video, {{ isLive: false }});

(async () => {{
  // First open: menus script fails transiently, but copy frame button is immediately visible
  settingsBtn.click();
  await new Promise((r) => setTimeout(r, 15));
  assert.strictEqual(loadAttempts, 1, "Opening mobile sheet must attempt to load menus bundle");
  assert.strictEqual(
    mobileActionCopyFrame.classList.contains("hidden"),
    false,
    "Copy video frame button must be visible immediately on open when clipboard API exists"
  );

  // Retry via click fallback on mobileSheet after transient failure (no pointerdown needed)
  mobileSheet.dispatchEvent(new Event("click"));
  await new Promise((r) => setTimeout(r, 15));
  assert.strictEqual(loadAttempts, 2, "Retryable fallback must reload menus bundle after transient failure");

  // Keyboard click on mobileMirrorSwitch works without any prior pointerdown
  mobileMirrorSwitch.dispatchEvent(new Event("click"));
  assert.strictEqual(
    root.getAttribute("data-mirrored"),
    "true",
    "Keyboard click on mobile mirror switch must toggle mirror state"
  );
  // Re-opening sheet and clicking again must toggle cleanly once (no duplicate listeners)
  settingsBtn.click();
  await new Promise((r) => setTimeout(r, 15));
  mobileMirrorSwitch.dispatchEvent(new Event("click"));
  assert.strictEqual(
    root.getAttribute("data-mirrored"),
    null,
    "Second toggle after reopen must not fire duplicate listeners"
  );

  // First downward swipe on mobileSheetPanel dismisses the sheet
  const mkPtr = (type, y) => {{
    const e = new Event(type, {{ cancelable: true }});
    e.clientX = 120;
    e.clientY = y;
    e.pointerId = 1;
    e.pointerType = "touch";
    e.target = mobileSheetHandle;
    return e;
  }};
  mobileSheetPanel.dispatchEvent(mkPtr("pointerdown", 100));
  mobileSheetPanel.dispatchEvent(mkPtr("pointermove", 220));
  mobileSheetPanel.dispatchEvent(mkPtr("pointerup", 220));
  assert.strictEqual(
    mobileSheet.classList.contains("hidden"),
    true,
    "First downward swipe must dismiss the mobile sheet"
  );

  window.MikuPlayerUI.destroy();
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    def test_touch_seek_chains_scaled_long_press_and_reset_clears_tap_chain(self):
        script = f"""
const fs = require("fs");
const assert = require("assert");
const {{ EventTarget }} = globalThis;
const {{ MockEl: BaseMockEl }} = require({str(DOM_MOCK_PATH)!r});

const rect = {{ left: 0, right: 400, top: 0, bottom: 225, width: 400, height: 225 }};
const MockEl = function (tag = "div") {{
  return new BaseMockEl(tag, {{ offsetWidth: 40, offsetHeight: 40, rect }});
}};

const gestureLayer = new MockEl();
const hudPill = new MockEl();
const hudIcon = new MockEl();
const hudText = new MockEl();
const bottomBar = new MockEl();
const root = new MockEl();
const qMap = {{
  "[data-player-gesture-layer]": gestureLayer,
  "[data-player-hud-pill]": hudPill,
  "[data-player-hud-icon]": hudIcon,
  "[data-player-hud-text]": hudText,
  "[data-skin-bottom]": bottomBar,
}};
root.querySelector = (sel) => qMap[sel] || null;
root.querySelectorAll = () => [];

const doc = new EventTarget();
doc.documentElement = new MockEl("html");
doc.getElementById = () => null;
doc.createElement = (tag) => new MockEl(tag);
doc.createDocumentFragment = () => ({{ children: [], appendChild(c) {{ this.children.push(c); }} }});
doc.fullscreenElement = null;
doc.pictureInPictureEnabled = false;
globalThis.document = doc;
globalThis.Element = BaseMockEl;
globalThis.localStorage = {{ getItem: () => null, setItem: () => {{}} }};
globalThis.window = Object.assign(new EventTarget(), {{
  I18n: {{ t: (k) => k }},
  matchMedia: () => ({{ matches: true }}),
  getComputedStyle: () => ({{ paddingTop: "0px", paddingBottom: "0px" }}),
  dm_status: true,
}});
globalThis.I18n = globalThis.window.I18n;

const video = new MockEl("video");
video.currentTime = 50;
video.duration = 200;
video.paused = false;
video.volume = 1;
video.playbackRate = 1;
video.buffered = {{ length: 0 }};
let playCalls = 0;
let pauseCalls = 0;
video.play = () => {{ video.paused = false; playCalls += 1; return Promise.resolve(); }};
video.pause = () => {{ video.paused = true; pauseCalls += 1; }};

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));
window.MikuPlayerUI.mount(root, video, {{ isLive: false }});

let now = 1000;
const origDateNow = Date.now;
Date.now = () => now;

let ptrSeq = 1;
function mkTouch(type, x, y = 100, id = ptrSeq) {{
  const e = new Event(type, {{ cancelable: true }});
  e.clientX = x;
  e.clientY = y;
  e.pointerId = id;
  e.pointerType = "touch";
  e.button = 0;
  e.stopPropagation = () => {{}};
  return e;
}}

function tap(x, y = 100) {{
  const id = ptrSeq++;
  gestureLayer.dispatchEvent(mkTouch("pointerdown", x, y, id));
  gestureLayer.dispatchEvent(mkTouch("pointerup", x, y, id));
}}

(async () => {{
  // 1. Consecutive right taps chain seeks: tap1 (arm), tap2 (+10s), tap3 (+10s again)
  tap(350);
  now += 100;
  tap(350);
  assert.strictEqual(video.currentTime, 60, "Second right tap should seek +10s");
  now += 100;
  tap(350);
  assert.strictEqual(video.currentTime, 70, "Third right tap in chain should seek another +10s");

  // 2. Center double-tap toggles pause and resets chain so 3rd tap does NOT toggle again
  now += 500;
  tap(200);
  now += 100;
  tap(200);
  assert.strictEqual(pauseCalls, 1, "Center double-tap should pause");
  now += 100;
  tap(200);
  assert.strictEqual(playCalls, 0, "Third center tap must not chain another toggle");

  // 3. Long-press scales speed: 1x -> 2x, 2x -> 3x, and clears tap chain on release
  now += 500;
  video.paused = false;
  video.playbackRate = 1;
  tap(350);
  now += 50;
  const lpId1 = ptrSeq++;
  gestureLayer.dispatchEvent(mkTouch("pointerdown", 350, 100, lpId1));
  await new Promise((r) => setTimeout(r, 420));
  assert.strictEqual(video.playbackRate, 2, "Long-press from 1x should boost to 2x");
  assert.strictEqual(hudText.textContent, "2x", "HUD should show 2x");
  gestureLayer.dispatchEvent(mkTouch("pointerup", 350, 100, lpId1));
  assert.strictEqual(video.playbackRate, 1, "Release must restore 1x");

  // Immediate right tap after long-press must NOT trigger double-tap seek
  const timeBefore = video.currentTime;
  now += 50;
  tap(350);
  assert.strictEqual(video.currentTime, timeBefore, "Tap immediately after long-press must not seek");

  // Long-press from 2x boosts to 3x and restores 2x
  video.playbackRate = 2;
  const lpId2 = ptrSeq++;
  gestureLayer.dispatchEvent(mkTouch("pointerdown", 200, 100, lpId2));
  await new Promise((r) => setTimeout(r, 420));
  assert.strictEqual(video.playbackRate, 3, "Long-press from 2x should boost to 3x");
  assert.strictEqual(hudText.textContent, "3x", "HUD should show 3x");
  gestureLayer.dispatchEvent(mkTouch("pointerup", 200, 100, lpId2));
  assert.strictEqual(video.playbackRate, 2, "Release must restore 2x");

  Date.now = origDateNow;
  window.MikuPlayerUI.destroy();
}})().catch((err) => {{
  Date.now = origDateNow;
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    def test_mobile_sheet_scroll_arbitration_deadzone_capture_and_focus_trap(self):
        script = f"""
const fs = require("fs");
const assert = require("assert");
const {{ EventTarget }} = globalThis;
const {{ MockEl: BaseMockEl }} = require({str(DOM_MOCK_PATH)!r});

const rect = {{ left: 0, right: 400, top: 0, bottom: 225, width: 400, height: 225 }};
const MockEl = function (tag = "div") {{
  const el = new BaseMockEl(tag, {{ offsetWidth: 40, offsetHeight: 40, rect }});
  el.scrollTop = 0;
  el.scrollHeight = 100;
  el.clientHeight = 100;
  return el;
}};

const root = new MockEl();
const settingsBtn = new MockEl("button");
const settingsMenu = new MockEl();
settingsMenu.inert = true;
const settingsList = new MockEl();
const mobileSheet = new MockEl();
mobileSheet.classList.add("hidden");
mobileSheet.inert = true;
const mobileSheetBackdrop = new MockEl();
const mobileSheetPanel = new MockEl();
const mobileSheetHandle = new MockEl();
const mobileSheetClose = new MockEl("button");
const scrolledAncestor = new MockEl("div");
scrolledAncestor.scrollHeight = 400;
scrolledAncestor.clientHeight = 120;
scrolledAncestor.scrollTop = 45;
const innerRow = new MockEl("div");
const innerBtn = new MockEl("button");
scrolledAncestor.appendChild(innerRow);
scrolledAncestor.appendChild(innerBtn);
mobileSheetPanel.appendChild(mobileSheetHandle);
mobileSheetPanel.appendChild(mobileSheetClose);
mobileSheetPanel.appendChild(scrolledAncestor);
mobileSheet.appendChild(mobileSheetBackdrop);
mobileSheet.appendChild(mobileSheetPanel);

const captureLog = [];
mobileSheetPanel.setPointerCapture = (id) => captureLog.push(["set", id]);
mobileSheetPanel.releasePointerCapture = (id) => captureLog.push(["release", id]);

const qMap = {{
  "#quality-btn": settingsBtn,
  "#quality-menu": settingsMenu,
  "#quality-list": settingsList,
  "[data-mobile-sheet]": mobileSheet,
  "[data-mobile-sheet-backdrop]": mobileSheetBackdrop,
  "[data-mobile-sheet-panel]": mobileSheetPanel,
  "[data-mobile-sheet-handle]": mobileSheetHandle,
  "[data-mobile-sheet-close]": mobileSheetClose,
}};
root.querySelector = (sel) => qMap[sel] || null;
root.querySelectorAll = () => [];

const doc = new EventTarget();
doc.documentElement = new MockEl("html");
doc.activeElement = settingsBtn;
doc.getElementById = () => null;
doc.createElement = (tag) => new MockEl(tag);
doc.createDocumentFragment = () => ({{ children: [], appendChild(c) {{ this.children.push(c); }} }});
doc.fullscreenElement = null;
doc.pictureInPictureEnabled = false;
globalThis.document = doc;
globalThis.Element = BaseMockEl;
globalThis.localStorage = {{ getItem: () => null, setItem: () => {{}} }};

const win = Object.assign(new EventTarget(), {{
  I18n: {{ t: (k) => k }},
  matchMedia: () => ({{ matches: true }}),
  getComputedStyle: (el) => ({{
    paddingTop: "0px",
    paddingBottom: "0px",
    overflowY: el === scrolledAncestor ? "auto" : "visible",
  }}),
  dm_status: true,
}});
globalThis.window = win;
globalThis.I18n = win.I18n;

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_MENUS_JS)!r}, "utf8"));

const video = new MockEl("video");
video.duration = 120;
video.currentTime = 10;
video.volume = 1;
video.playbackRate = 1;
video.buffered = {{ length: 0 }};

eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));
window.MikuPlayerUI.mount(root, video, {{ isLive: false }});

function mkPtr(type, y, target, id = 7) {{
  const e = new Event(type, {{ cancelable: true }});
  e.clientX = 120;
  e.clientY = y;
  e.pointerId = id;
  e.pointerType = "touch";
  Object.defineProperty(e, "target", {{ value: target }});
  return e;
}}

(async () => {{
  // 1. Open mobile sheet -> moves focus into sheet
  doc.activeElement = settingsBtn;
  settingsBtn.click();
  await new Promise((r) => setTimeout(r, 15));
  assert.strictEqual(mobileSheet.classList.contains("hidden"), false, "Sheet should open");
  assert.strictEqual(doc.activeElement, mobileSheetClose, "Opening sheet should focus first focusable element");

  // 2. Tab trap wraps forward and backward within mobileSheet
  doc.activeElement = innerBtn;
  const tabFwd = new Event("keydown", {{ cancelable: true }});
  tabFwd.key = "Tab";
  tabFwd.shiftKey = false;
  doc.dispatchEvent(tabFwd);
  assert.strictEqual(doc.activeElement, mobileSheetClose, "Tab at last focusable wraps to first");

  const tabBack = new Event("keydown", {{ cancelable: true }});
  tabBack.key = "Tab";
  tabBack.shiftKey = true;
  doc.dispatchEvent(tabBack);
  assert.strictEqual(doc.activeElement, innerBtn, "Shift+Tab at first focusable wraps to last");

  // 3. Drag starting inside scrolled ancestor (scrollTop > 0) must NOT drag or dismiss
  mobileSheetPanel.dispatchEvent(mkPtr("pointerdown", 100, innerRow, 1));
  mobileSheetPanel.dispatchEvent(mkPtr("pointermove", 240, innerRow, 1));
  mobileSheetPanel.dispatchEvent(mkPtr("pointerup", 240, innerRow, 1));
  assert.strictEqual(mobileSheet.classList.contains("hidden"), false, "Scrolled ancestor must block sheet dismiss");
  assert.strictEqual(captureLog.length, 0, "Blocked drag must not capture pointer");

  // 4. Non-handle drag at scrollTop=0 respects 8px dead-zone before capture/translateY and releases on window blur
  scrolledAncestor.scrollTop = 0;
  mobileSheetPanel.dispatchEvent(mkPtr("pointerdown", 100, innerRow, 2));
  mobileSheetPanel.dispatchEvent(mkPtr("pointermove", 105, innerRow, 2));
  assert.strictEqual(captureLog.length, 0, "Movement within 8px dead-zone must not capture pointer");
  mobileSheetPanel.dispatchEvent(mkPtr("pointermove", 130, innerRow, 2));
  assert.deepStrictEqual(captureLog[0], ["set", 2], "Exceeding dead-zone must capture pointer");
  win.dispatchEvent(new Event("blur"));
  assert.deepStrictEqual(captureLog[1], ["release", 2], "Window blur must release captured pointer");
  assert.strictEqual(mobileSheet.classList.contains("hidden"), false, "Small drag on blur snaps back without closing");

  // 5. Escape closes mobile sheet and restores focus to opener
  const esc = new Event("keydown", {{ cancelable: true }});
  esc.key = "Escape";
  doc.dispatchEvent(esc);
  assert.strictEqual(mobileSheet.classList.contains("hidden"), true, "Escape should close mobile sheet");
  assert.strictEqual(doc.activeElement, settingsBtn, "Closing sheet must restore focus to opener");

  window.MikuPlayerUI.destroy();
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    def test_batch4_overlay_lifecycle_safe_areas_mobile_sheet_and_fullscreen_fallback(self):
        base_html = (ROOT / "templates" / "themes" / "modern" / "base.html").read_text(encoding="utf-8")
        self.assertIn("viewport-fit=cover", base_html)

        tw_css = (ROOT / "static" / "themes" / "modern" / "css" / "tailwind-input.css").read_text(encoding="utf-8")
        for token in ("--safe-top:", "--safe-right:", "--safe-bottom:", "--safe-left:"):
            self.assertIn(token, tw_css)
        self.assertIn('html[data-miku-scroll-locked="true"]', tw_css)

        macros_html = (ROOT / "templates" / "macros.html").read_text(encoding="utf-8")
        self.assertIn("data-shortcuts-modal", macros_html)
        self.assertRegex(macros_html, r"data-shortcuts-modal[^>]*fixed inset-0 z-\[70\]")
        self.assertIn("var(--safe-bottom)", macros_html)
        self.assertIn("boost_val == '1'", macros_html)

        player_css = (ROOT / "static" / "themes" / "modern" / "css" / "player-input.css").read_text(encoding="utf-8")
        self.assertIn("[data-player-drawer] [data-transcript-content]:not(.hidden)", player_css)
        self.assertIn("[data-player-drawer] [data-danmaku-list-content]:not(.hidden)", player_css)
        self.assertIn("[data-player-drawer] #transcript-list", player_css)
        self.assertIn("[data-player-drawer] #danmaku-list-viewport", player_css)

        menus_js = (ROOT / "static" / "themes" / "modern" / "js" / "player_ui_menus.js").read_text(encoding="utf-8")
        self.assertIn('overlay.className = "fixed inset-0 z-[70] flex items-center justify-center p-4"', menus_js)

        helpers_js = ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js"
        player_ui_js = ROOT / "static" / "themes" / "modern" / "js" / "player_ui.js"
        script = f"""
const fs = require("fs");
const assert = require("assert");
const vm = require("vm");
const {{ MockEl, createMockFragment }} = require({str(DOM_MOCK_PATH)!r});

const body = new MockEl("body");
const htmlEl = new MockEl("html");
const root = new MockEl("div");
const video = new MockEl("video");
video.duration = 120;
video.currentTime = 10;
video.volume = 1;
video.playbackRate = 1;
video.paused = true;
video.play = () => {{ video.paused = false; return Promise.resolve(); }};
video.pause = () => {{ video.paused = true; }};

const settingsBtn = new MockEl("button");
settingsBtn.id = "quality-btn";
const settingsMenu = new MockEl("div");
settingsMenu.id = "quality-menu";
const settingsList = new MockEl("div");
settingsList.id = "quality-list";
settingsMenu.appendChild(settingsList);
const mobileSheet = new MockEl("div");
mobileSheet.setAttribute("data-mobile-sheet", "");
mobileSheet.classList.add("hidden");
const mobileSheetPanel = new MockEl("div");
mobileSheetPanel.setAttribute("data-mobile-sheet-panel", "");
const mobileOptionsCard = new MockEl("div");
mobileOptionsCard.setAttribute("data-mobile-options-card", "");
const mobileLoopRow = new MockEl("button");
mobileLoopRow.setAttribute("data-mobile-loop-row", "");
mobileLoopRow.setAttribute("aria-expanded", "true");
const mobileLoopPanel = new MockEl("div");
mobileLoopPanel.setAttribute("data-mobile-loop-panel", "");
const mobileSleepRow = new MockEl("button");
mobileSleepRow.setAttribute("data-mobile-sleep-row", "");
mobileSleepRow.setAttribute("aria-expanded", "true");
const mobileSleepOptions = new MockEl("div");
mobileSleepOptions.setAttribute("data-mobile-sleep-options", "");
const mobileSecCapRow = new MockEl("button");
mobileSecCapRow.setAttribute("data-mobile-secondary-caption-row", "");
mobileSecCapRow.setAttribute("aria-expanded", "true");
const mobileSecCapTracks = new MockEl("div");
mobileSecCapTracks.setAttribute("data-mobile-secondary-caption-options", "");
const mobileTrRow = new MockEl("button");
mobileTrRow.setAttribute("data-mobile-transcript-row", "");
mobileTrRow.setAttribute("aria-expanded", "true");
const mobileTrPanel = new MockEl("div");
mobileTrPanel.setAttribute("data-mobile-transcript-panel", "");
mobileOptionsCard.appendChild(mobileLoopRow);
mobileOptionsCard.appendChild(mobileLoopPanel);
mobileOptionsCard.appendChild(mobileSleepRow);
mobileOptionsCard.appendChild(mobileSleepOptions);
mobileSheetPanel.appendChild(mobileOptionsCard);
mobileSheetPanel.appendChild(mobileSecCapRow);
mobileSheetPanel.appendChild(mobileSecCapTracks);
mobileSheetPanel.appendChild(mobileTrRow);
mobileSheetPanel.appendChild(mobileTrPanel);
mobileSheet.appendChild(mobileSheetPanel);
root.appendChild(video);
root.appendChild(settingsBtn);
root.appendChild(settingsMenu);
root.appendChild(mobileSheet);
body.appendChild(root);

const doc = Object.assign(new EventTarget(), {{
  body,
  documentElement: htmlEl,
  activeElement: body,
  fullscreenElement: null,
  createElement: (tag) => new MockEl(tag),
  createDocumentFragment: () => createMockFragment(),
  getElementById: (id) => body.querySelector("#" + id),
  querySelector: (sel) => body.querySelector(sel),
  querySelectorAll: (sel) => body.querySelectorAll(sel),
}});

const win = Object.assign(new EventTarget(), {{
  document: doc,
  Element: MockEl,
  Event,
  AbortController,
  innerWidth: 390,
  innerHeight: 844,
  matchMedia: (q) => ({{ matches: q.includes("max-width") || q.includes("coarse") }}),
  getComputedStyle: () => ({{}}),
  I18n: {{ t: (k) => k }},
  localStorage: {{ getItem: () => null, setItem: () => {{}} }},
}});
win.window = win;
win.globalThis = win;

const ctx = vm.createContext(win);
vm.runInContext(fs.readFileSync({str(helpers_js)!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(helpers_js.with_name("danmaku_settings.js"))!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(helpers_js.with_name("modal_overlay.js"))!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(player_ui_js)!r}, "utf8"), ctx);

// 1. Reference-counted overlay lifecycle & scroll lock
const overlayA = new MockEl("div");
const overlayB = new MockEl("div");
win.helpers.registerOverlay(overlayA);
assert.strictEqual(win.helpers.hasActiveOverlay(), true);
assert.strictEqual(win.helpers.getScrollLockCount(), 1);
assert.strictEqual(htmlEl.getAttribute("data-miku-scroll-locked"), "true");
win.helpers.registerOverlay(overlayB);
assert.strictEqual(win.helpers.getScrollLockCount(), 2);
win.helpers.unregisterOverlay(overlayA);
assert.strictEqual(win.helpers.getScrollLockCount(), 1);
assert.strictEqual(htmlEl.getAttribute("data-miku-scroll-locked"), "true");
win.helpers.unregisterOverlay(overlayB);
assert.strictEqual(win.helpers.getScrollLockCount(), 0);
assert.strictEqual(win.helpers.hasActiveOverlay(), false);
assert.strictEqual(htmlEl.getAttribute("data-miku-scroll-locked"), null);

function makeKeyEvt(key) {{
  const ev = new Event("keydown", {{ cancelable: true }});
  ev.key = key;
  Object.defineProperty(ev, "target", {{ value: body }});
  return ev;
}}

// 2. Mount video player without native fullscreen APIs -> F key triggers CSS fullscreen fallback
const ui = win.MikuPlayerUI.mount(root, video, {{ isLive: false, isAudio: false }});
const fEvt = makeKeyEvt("f");
doc.dispatchEvent(fEvt);
assert.strictEqual(fEvt.defaultPrevented, true, "F key must work via CSS fullscreen fallback when native APIs are absent");
assert.strictEqual(htmlEl.getAttribute("data-miku-css-fullscreen"), "true");
const fEvt2 = makeKeyEvt("F");
doc.dispatchEvent(fEvt2);
assert.strictEqual(htmlEl.getAttribute("data-miku-css-fullscreen"), null);

// 3. Active overlay blocks player shortcuts (k and ?)
win.helpers.registerOverlay(overlayA);
const kEvt = makeKeyEvt("k");
doc.dispatchEvent(kEvt);
assert.strictEqual(kEvt.defaultPrevented, false, "Active overlay must block k shortcut");
const qEvt = makeKeyEvt("?");
doc.dispatchEvent(qEvt);
assert.strictEqual(qEvt.defaultPrevented, false, "Active overlay must block ? shortcuts modal");
win.helpers.unregisterOverlay(overlayA);

// 4. Mobile sheet registers overlay on open, unregisters & collapses all 4 accordions on close
settingsBtn.dispatchEvent(new Event("click"));
assert.strictEqual(win.helpers.hasActiveOverlay(), true, "Opening mobile sheet must register overlay");
assert.strictEqual(htmlEl.getAttribute("data-miku-scroll-locked"), "true");
const escEvt = makeKeyEvt("Escape");
doc.dispatchEvent(escEvt);
assert.strictEqual(win.helpers.hasActiveOverlay(), false, "Closing mobile sheet must unregister overlay");
assert.strictEqual(mobileLoopRow.getAttribute("aria-expanded"), "false");
assert.strictEqual(mobileSleepRow.getAttribute("aria-expanded"), "false");
assert.strictEqual(mobileSecCapRow.getAttribute("aria-expanded"), "false");
assert.strictEqual(mobileTrRow.getAttribute("aria-expanded"), "false");
assert.strictEqual(mobileLoopPanel.classList.contains("hidden"), true);
assert.strictEqual(mobileSleepOptions.classList.contains("hidden"), true);
assert.strictEqual(mobileSecCapTracks.classList.contains("hidden"), true);
assert.strictEqual(mobileTrPanel.classList.contains("hidden"), true);
ui.destroy();

// 5. Listen mode (isAudio=true) keeps mobileOptionsCard visible when sleep/stats/loop rows exist
const uiAudio = win.MikuPlayerUI.mount(root, video, {{ isLive: false, isAudio: true }});
win.MikuPlayerUI.setupVodMenu({{ sources: [], isDash: false }});
assert.strictEqual(mobileOptionsCard.classList.contains("hidden"), false, "Listen mode must keep mobileOptionsCard visible when sleep/loop/stats exist");
uiAudio.destroy();
"""
        assert_node_script(self, script)

    def test_caption_stage_clamped_bottom_offset_and_no_video_bottom_4(self):
        env = create_template_env(
            include_base_globals=True,
            filters={"danmaku_url": lambda s: f"/dm/{s}"},
        )
        tpl = env.from_string(
            "{% from 'macros.html' import video_player %}"
            "{{ video_player('BV1test', {}, 0, [], is_live=False, is_audio=False) }}"
        )
        html = tpl.render()
        stage_idx = html.index('id="miku-caption-stage"')
        stage_tag = html[stage_idx : html.index(">", stage_idx) + 1]
        self.assertIn("miku-caption-stage", stage_tag)
        self.assertNotIn("bottom-4", stage_tag)

        css = (ROOT / "static" / "themes" / "modern" / "css" / "player-input.css").read_text(encoding="utf-8")
        self.assertIn("--miku-caption-bottom: min(calc(1rem - var(--miku-cue-offset, 0rem)), 35%);", css)
        self.assertIn("--miku-caption-bottom: min(calc(5.25rem - var(--miku-cue-offset, 0rem)), 45%);", css)
        self.assertIn("max-height: calc(100% - var(--miku-caption-bottom) - 0.5rem);", css)
        self.assertIn("transition: bottom 200ms ease-out;", css)

    def test_context_menu_scroll_clamp_idle_guard_and_shortcuts_overlay(self):
        env = create_template_env(
            include_base_globals=True,
            filters={"danmaku_url": lambda s: f"/dm/{s}"},
        )
        tpl = env.from_string(
            "{% from 'macros.html' import video_player %}"
            "{{ video_player('BV1test', {}, 0, [], is_live=False, is_audio=False) }}"
        )
        html = tpl.render()
        cm_idx = html.index('id="miku-player-context-menu"')
        cm_tag = html[cm_idx : html.index(">", cm_idx) + 1]
        for cls in ("max-h-[calc(100%-1rem)]", "overflow-y-auto", "overscroll-contain", "custom-scrollbar"):
            self.assertIn(cls, cm_tag)

        helpers_js = ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js"
        player_ui_js = ROOT / "static" / "themes" / "modern" / "js" / "player_ui.js"
        player_ui_menus_js = ROOT / "static" / "themes" / "modern" / "js" / "player_ui_menus.js"
        script = f"""
const fs = require("fs");
const assert = require("assert");
const vm = require("vm");
const {{ MockEl, createMockFragment }} = require({str(DOM_MOCK_PATH)!r});

const htmlEl = new MockEl("html");
const body = new MockEl("body");
const root = new MockEl("div", {{ rect: {{ left: 0, top: 0, width: 640, height: 300 }} }});
root.id = "miku-player";

const gestureLayer = new MockEl("div");
gestureLayer.setAttribute("data-player-gesture-layer", "");
const ctxMenu = new MockEl("div");
ctxMenu.id = "miku-player-context-menu";
ctxMenu.setAttribute("data-player-context-menu", "");
ctxMenu.classList.add("hidden");
ctxMenu.scrollTop = 45;
ctxMenu.offsetHeight = 280;
ctxMenu.getBoundingClientRect = () => ({{ left: 0, top: 0, width: 220, height: 280 }});
const ctxList = new MockEl("div");
ctxList.setAttribute("data-player-context-menu-list", "");
ctxMenu.appendChild(ctxList);

const shortcutsModal = new MockEl("div");
shortcutsModal.setAttribute("data-shortcuts-modal", "");
shortcutsModal.classList.add("hidden");

const video = new MockEl("video");
video.id = "player";
video.duration = 120;
video.currentTime = 10;
video.paused = true;
video.playbackRate = 1;
video.textTracks = [];
video.textTracks.addEventListener = () => {{}};
let playCalls = 0;
video.play = () => {{ playCalls += 1; video.paused = false; return Promise.resolve(); }};
video.pause = () => {{ video.paused = true; }};

root.appendChild(gestureLayer);
root.appendChild(ctxMenu);
root.appendChild(shortcutsModal);
root.appendChild(video);
body.appendChild(root);

const doc = Object.assign(new EventTarget(), {{
  documentElement: htmlEl,
  body,
  baseURI: "http://localhost:8000/video/BV1test",
  activeElement: null,
  fullscreenElement: null,
  createElement: (tag) => new MockEl(tag),
  createDocumentFragment: () => createMockFragment(),
  getElementById: (id) => body.querySelector("#" + id),
  querySelector: (sel) => body.querySelector(sel),
  querySelectorAll: (sel) => body.querySelectorAll(sel),
}});

const win = Object.assign(new EventTarget(), {{
  document: doc,
  localStorage: {{ getItem: () => null, setItem: () => {{}}, removeItem: () => {{}} }},
  Element: MockEl,
  Event,
  CustomEvent,
  AbortController,
  URL,
  I18n: {{ t: (k) => k }},
  innerWidth: 1280,
  innerHeight: 720,
  matchMedia: () => ({{ matches: false }}),
  getComputedStyle: () => ({{ paddingTop: "0px", paddingBottom: "0px", paddingLeft: "0px", paddingRight: "0px" }}),
  requestAnimationFrame: (cb) => {{ cb(Date.now()); return 1; }},
  cancelAnimationFrame: () => {{}},
  setTimeout,
  clearTimeout,
  setInterval,
  clearInterval,
  performance: {{ now: () => 0 }},
}});
win.window = win;
win.globalThis = win;

const ctx = vm.createContext(win);
vm.runInContext(fs.readFileSync({str(helpers_js)!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(helpers_js.with_name("danmaku_settings.js"))!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(helpers_js.with_name("modal_overlay.js"))!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(player_ui_menus_js)!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(player_ui_js)!r}, "utf8"), ctx);

const ui = win.MikuPlayerUI.mount(root, video, {{ isLive: false, isAudio: false }});

root.setAttribute("data-idle", "true");
const cmEvt = new Event("contextmenu", {{ cancelable: true, bubbles: true }});
cmEvt.clientX = 500;
cmEvt.clientY = 290;
Object.defineProperty(cmEvt, "target", {{ value: gestureLayer }});
gestureLayer.dispatchEvent(cmEvt);

assert.strictEqual(ctxMenu.classList.contains("hidden"), false);
assert.strictEqual(ctxMenu.scrollTop, 0);
assert.strictEqual(root.getAttribute("data-idle"), null);
assert.strictEqual(ctxMenu.style.top, "12px");

const pd = new Event("pointerdown", {{ bubbles: true }});
pd.pointerType = "mouse";
pd.button = 0;
Object.defineProperty(pd, "target", {{ value: gestureLayer }});
doc.dispatchEvent(pd);
assert.strictEqual(ctxMenu.classList.contains("hidden"), true);

const pu = new Event("pointerup", {{ bubbles: true }});
pu.pointerType = "mouse";
pu.button = 0;
pu.clientX = 100;
pu.clientY = 100;
Object.defineProperty(pu, "target", {{ value: gestureLayer }});
gestureLayer.dispatchEvent(pu);
assert.strictEqual(playCalls, 0);

const qEvt = new Event("keydown", {{ cancelable: true }});
qEvt.key = "?";
Object.defineProperty(qEvt, "target", {{ value: body }});
doc.dispatchEvent(qEvt);
assert.strictEqual(win.helpers.hasActiveOverlay(), true);
assert.strictEqual(htmlEl.getAttribute("data-miku-scroll-locked"), "true");

ui.destroy();
assert.strictEqual(win.helpers.hasActiveOverlay(), false);
assert.strictEqual(htmlEl.getAttribute("data-miku-scroll-locked"), null);
"""
        assert_node_script(self, script)

    def test_drawer_playlist_content_css_guarded_with_not_hidden(self):
        player_input_css = Path("static/themes/modern/css/player-input.css").read_text(encoding="utf-8")
        player_built_css = Path("static/themes/modern/css/player.css").read_text(encoding="utf-8")
        self.assertIn(
            "[data-player-drawer] [data-playlist-content]:not(.hidden)",
            player_input_css,
        )
        self.assertNotRegex(
            player_input_css,
            r"\[data-player-drawer\]\s+\[data-playlist-content\]\s*\{",
        )
        self.assertIn(
            "[data-player-drawer] [data-playlist-content]:not(.hidden)",
            player_built_css,
        )
