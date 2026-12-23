# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests verifying Web Worker transmuxing is enabled for HLS live and FLV VOD players."""

import unittest
from pathlib import Path

from node_test_helpers import assert_node_script

ROOT = Path(__file__).resolve().parent.parent
PLAYER_JS = ROOT / "static" / "themes" / "modern" / "js" / "player.js"


class PlayerWebWorkerTests(unittest.TestCase):
    def test_hls_live_and_flv_vod_enable_web_workers(self):
        script = f"""
const fs = require("fs");
const vm = require("vm");
const crypto = require("crypto");

const doc = new EventTarget();
doc.getElementById = () => null;
doc.querySelector = () => null;
doc.querySelectorAll = () => [];

const win = new EventTarget();
win.location = {{ href: "https://example.test/watch?v=BV1xx411c7xx" }};
win.is_live = false;
win.I18n = {{ t: (k) => k }};

const hlsConfigs = [];
const hlsInstances = [];
class MockHls {{
  static isSupported() {{
    return true;
  }}
  static Events = {{
    MANIFEST_PARSED: "hlsManifestParsed",
    ERROR: "hlsError",
    LEVEL_SWITCHED: "hlsLevelSwitched",
  }};
  static ErrorTypes = {{
    NETWORK_ERROR: "networkError",
    MEDIA_ERROR: "mediaError",
    OTHER_ERROR: "otherError",
  }};
  constructor(config) {{
    this.config = config;
    this.handlers = new Map();
    this.loadedSource = null;
    this.attachedMedia = null;
    this.destroyed = false;
    hlsConfigs.push(config);
    hlsInstances.push(this);
  }}
  loadSource(url) {{
    this.loadedSource = url;
  }}
  attachMedia(video) {{
    this.attachedMedia = video;
  }}
  on(event, fn) {{
    this.handlers.set(event, fn);
  }}
  destroy() {{
    this.destroyed = true;
  }}
}}

const mpegtsCalls = [];
const mpegtsPlayers = [];
const mockMpegts = {{
  isSupported() {{
    return true;
  }},
  Events: {{
    MEDIA_INFO: "media_info",
    ERROR: "error",
    LOADING_COMPLETE: "loading_complete",
  }},
  createPlayer(mediaDataSource, config) {{
    mpegtsCalls.push({{ mediaDataSource, config }});
    const player = {{
      attachedMedia: null,
      loaded: false,
      played: false,
      paused: false,
      unloaded: false,
      detached: false,
      destroyed: false,
      handlers: new Map(),
      attachMediaElement(v) {{
        this.attachedMedia = v;
      }},
      load() {{
        this.loaded = true;
      }},
      play() {{
        this.played = true;
        return Promise.resolve();
      }},
      on(event, fn) {{
        this.handlers.set(event, fn);
      }},
      pause() {{
        this.paused = true;
      }},
      unload() {{
        this.unloaded = true;
      }},
      detachMediaElement() {{
        this.detached = true;
      }},
      destroy() {{
        this.destroyed = true;
      }},
    }};
    mpegtsPlayers.push(player);
    return player;
  }},
}};

const intervals = [];
const ctx = vm.createContext({{
  console: {{ log() {{}}, warn() {{}}, error() {{}} }},
  document: doc,
  window: win,
  URL,
  URLSearchParams,
  Blob,
  Uint8Array,
  Request,
  AbortController,
  crypto: crypto.webcrypto,
  navigator: {{ sendBeacon: () => true }},
  I18n: win.I18n,
  Hls: MockHls,
  mpegts: mockMpegts,
  setInterval: (fn, ms) => {{
    const id = intervals.length + 1;
    intervals.push({{ id, fn, ms, cleared: false }});
    return id;
  }},
  clearInterval: (id) => {{
    const entry = intervals.find((e) => e.id === id);
    if (entry) entry.cleared = true;
  }},
  setTimeout,
  clearTimeout,
}});

vm.runInContext(fs.readFileSync({str(PLAYER_JS)!r}, "utf8"), ctx);

const result = vm.runInContext(`
  (() => {{
    const makeVideo = () => ({{
      currentTime: 0,
      buffered: {{ length: 0 }},
      play: () => Promise.resolve(),
      addEventListener() {{}},
      removeEventListener() {{}},
    }});

    const hlsVideo = makeVideo();
    mountLiveHlsPlayer(hlsVideo, "/proxy/live/12345_10000?format=hls", null, null);

    const vodVideo = makeVideo();
    const vodManager = new VodStreamManager(vodVideo, "/proxy/video/BV1xx411c7xx_0_80.flv");
    vodManager.init();

    const liveVideo = makeVideo();
    const liveManager = new LiveStreamManager(liveVideo, "/proxy/live/12345_10000?format=flv");
    liveManager.init();

    vodManager.destroy();
    liveManager.destroy();

    const hlsInstance = window.hls;
    const errorHandler = hlsInstance.handlers.get(Hls.Events.ERROR);
    errorHandler(Hls.Events.ERROR, {{ fatal: true, type: Hls.ErrorTypes.OTHER_ERROR }});

    return {{
      hlsDestroyed: hlsInstance.destroyed,
      vodDestroyed: vodManager.destroyed,
      liveDestroyed: liveManager.destroyed,
    }};
  }})()
`, ctx);

if (hlsConfigs.length !== 1) {{
  throw new Error("Expected 1 Hls initialization, got " + hlsConfigs.length);
}}
if (hlsConfigs[0].enableWorker !== true) {{
  throw new Error("Expected mountLiveHlsPlayer to set enableWorker: true, got " + hlsConfigs[0].enableWorker);
}}
if (!result.hlsDestroyed) {{
  throw new Error("Expected fatal unrecoverable HLS error to call hls.destroy()");
}}

if (mpegtsCalls.length !== 2) {{
  throw new Error("Expected 2 mpegts.createPlayer calls (VOD + Live), got " + mpegtsCalls.length);
}}
const [vodCall, liveCall] = mpegtsCalls;
if (vodCall.mediaDataSource.type !== "flv" || vodCall.config.enableWorker !== true) {{
  throw new Error(
    "Expected VodStreamManager.init to set enableWorker: true, got " + JSON.stringify(vodCall.config)
  );
}}
if (liveCall.mediaDataSource.type !== "flv" || liveCall.config.enableWorker !== true) {{
  throw new Error(
    "Expected LiveStreamManager.init to set enableWorker: true, got " + JSON.stringify(liveCall.config)
  );
}}
if (!mpegtsPlayers[0].destroyed || !mpegtsPlayers[1].destroyed) {{
  throw new Error("Expected VodStreamManager.destroy and LiveStreamManager.destroy to destroy mpegts players");
}}
"""
        assert_node_script(self, script)


if __name__ == "__main__":
    unittest.main()
