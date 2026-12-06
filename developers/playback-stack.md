# DASH Playback & Download Subsystem Specification

MikuInvidious employs Dynamic Adaptive Streaming over HTTP (ISO/IEC 23009-1 DASH) as its primary VOD pipeline, with progressive MP4 (`durl`) retained as an automated fallback for legacy uploads.

---

## 1. Architectural Overview

The DASH engine is divided into six modular components located in `python/miku/dash/`:

```
               [ Client Browser (dash.js v5) ]
                              |
            +-----------------+-----------------+
            |                                   |
            v /video/dash/.../manifest.mpd      v /proxy/dash/... (Fragments)
    +-----------------+                 +-----------------------+
    |     mpd.py      |                 |       stream.py       |
    | Dynamic MPD Gen |                 | HTTP Range Track Proxy|
    |                 |                 | Socket Keep-Alive Pool|
    +-----------------+                 +-----------------------+
            |                                       |
            v                                       v
    +-----------------+                 +-----------------------+
    |    fetch.py     |                 |       common.py       |
    | Playurl Fetch & |                 | Mirror Health & Cache |
    | Dual-Layer Cache|                 |                       |
    +-----------------+                 +-----------------------+
            |                                       |
            +-------------------+-------------------+
                                |
                                v
               [ Background Download Queue ]
                                |
                +-------------------------------+
                |        download_job.py        |
                |   Concurrency & REST Endpoints|
                +-------------------------------+
                                |
                +-------------------------------+
                |       download_track.py       |
                | Segment Downloader & Muxer    |
                +-------------------------------+
```

---

## 2. Core Subsystems

### A. Playurl Fetch & Dual-Layer Caching (`miku/dash/fetch.py`)

- **Resolution Strategy**: Requests upstream UGC playurl via WBI with `fnval=4048, fourk=1, qn=120`, falling back to `/pgc/player/web/v2/playurl` for Bangumi/PGC media.
- **Dual-Layer Cache**:
  - **L1 Process Memory**: In-memory LRU cache (`_DASH_MEM_MAX = 64` entries, `_DASH_MEM_TTL = 30s`) serves hot fragment bursts. Fresh entries bypass Redis entirely, eliminating lookup overhead for consecutive fragments. Misses fall back to Redis unless in cooldown.
  - **L2 Redis Cache**: Cached under `miku_dash_<vid>_<idx>` with an 1800-second TTL. Keys normalize `base_url` and `backup_url` lists.
- **Fail-Fast Protection**: Hot paths degrade gracefully on Redis timeouts or disconnections without throwing exceptions. A 30-second cooldown (`_DASH_REDIS_COOLDOWN`) prevents repeated Redis timeouts on subsequent fragments. Expired or 403-invalidated tokens trigger proactive memory drops.

### B. Dynamic MPD Generation (`miku/dash/mpd.py`)

- Emits a standards-compliant `isoff-on-demand` MPD at `/video/dash/<vid>/<idx>/manifest.mpd` (HMAC-signed).
- Supports `?audio_only=1` (omits video adaptation sets for Listen Mode) and orders video adaptation sets by the `preferred_codec` cookie (`auto`: AV1 → HEVC → AVC, `av1`, `hevc`, or `avc`).
- Only audio and video tracks containing valid `SegmentBase.indexRange` headers are included.
- BaseURLs dynamically point to the local track proxy (`/proxy/dash/...`), resolved per request rather than hardcoded in the manifest.

### C. Track Proxying & Upstream Socket Pooling (`miku/dash/stream.py`)

- **Range Forwarding**: Proxies client `Range` headers using raw-socket `CdnConnection` (direct or via WARP SOCKS5). Responds with `206 Partial Content`.
- **Bounded Range Requirement**: Clients must request bounded ranges (`bytes=<start>-<end>`) with a maximum span of 32 MiB (`DASH_MAX_FRAGMENT_BYTES = 32 * 1024 * 1024`); open-ended ranges (`bytes=0-`) or requests exceeding 32 MiB are rejected with `HTTP 416 Range Not Satisfiable`.
- **Derivable Content-Length**: `dash.js` relies on computable sizes for ABR and throughput profiling. Responses missing explicit content sizes are rejected or synthesized from `Content-Range` to avoid client abandon timeouts.
- **Upstream Socket Reuse (`_PlaybackKeepAlivePool`)**: Banks exactly consumed, length-framed connections by `(proxy, url)`. Consecutive fragments reuse existing TCP+TLS handshakes, significantly reducing latency and eliminating slow-start penalties. Idle connections are reaped after 30 seconds (pool capacity: 8).
- **Persistent TLS Context**: Reuses a process-global `_TLS_CONTEXT` in `miku/media/stream.py` to prevent redundant CA certificate bundle parsing on every connection.

### D. Mirror Failover & Edge Health Memory (`miku/dash/common.py`)

- **Regional Mirror Presets & Custom Mirrors**: Rewritable `.bilivideo.*` tracks synthesize Tier 1 and Tier 2 mirrors according to `[dash].cdn_region` (`overseas_hk_tw` default, `overseas`, `hk_tw`, `mainland`, `auto`, or `none`) plus optional allowlist-validated `[dash].custom_cdn_mirrors`.
- **Mirror Selection, Expected-Time Scoring & Per-Host 403 Cooldown**: Candidates are sorted healthy-first. Transport failures, and per-host HTTP 403 rejections when another candidate then succeeds, trigger escalating strike cooldowns (30s → 120s → 300s); when every candidate returns 403 (an expired signature), no cooldown is recorded so broken or host-rejecting edges rotate out quickly, while clean transfers decay strikes and record passive EWMA throughput (`bytes/sec`) and handshake latency (`ms`). Healthy mirrors are scored by expected segment completion time (`_mirror_expected_ms`, combining latency, throughput over a typical segment, and residual strike penalty): slow/high-latency or recently-penalized mirrors are demoted behind fast and unmeasured peers while preserving CRC32-sharded keep-alive stickiness among fast mirrors. Host-locking (disabling synthesized mirrors for a signature for 30 minutes) only triggers when an original playurl URL succeeds after ≥2 distinct synthesized hosts returned 403; a single host's 403 followed by another candidate's success only puts that host on cooldown.
- **Range-Shy Edge Detection**: Thin CDN edges that return mid-file `416 Range Not Satisfiable` errors are marked as "range-shy" with offset granularity, preventing future fragments from attempting doomed mirrors.
- **Wall-Clock Sweep Budget**: Sweeps are bounded by time and attempt count (`DASH_PLAYBACK_MIN_MIRRORS = 2`, `DASH_PLAYBACK_MIRROR_BUDGET = 3s`, `DASH_PLAYBACK_ATTEMPT_TIMEOUT = 4s`). The 3-second budget gates whether *additional* mirrors are attempted after the first two; because individual handshake attempts have a 4-second timeout, the total sweep duration across multiple attempts can exceed 3 seconds. Fast connection resets quickly check alternative mirrors, while slow edges fail over before client-side player timeouts trip.
- **Mid-Body Failover**: Stream dropouts or idle pauses past `DASH_BODY_IDLE_TIMEOUT` (5s) automatically resume the remaining byte range on the next available healthy mirror.

### E. Background Download Pipeline (`miku/dash/download_*.py`)

- **Queue & Concurrency**: Managed by `miku/dash/download_job.py` (`_JOB_SLOTS = 3` concurrent download/mux slots, `_MAX_ACTIVE_JOBS = 12` queued/active ceiling, and disk retention bounded by `max_download_disk_mb`). Per-IP media concurrency is enforced via `PerIpSlotLimiter` (`DASH_MAX_CONCURRENT_PER_IP = 8` for DASH track proxying in `miku/dash/stream.py`; `LIVE_CHAT_MAX_PER_IP = 4` for live chat SSE in `miku/views/live.py`). Each download job is assigned an unguessable UUID.
- **Track Selection & Modes**: `extract_download_options()` exposes selectable video tracks (by quality and `v_cid` codec) and audio tracks (including `audio`, `dolby.audio`, and `flac.audio` by `a_qn`/`a_cid`). Jobs support `mode="video"` (muxed `.mp4`/`.mkv`), `mode="audio"` (`.m4a`/`.flac`), and `mode="video_only"`.
- **Segment Downloading**: Downloads selected video and audio tracks concurrently as 32MB `Range` segments with 1MB disk write batches.
- **Adaptive Pacing & Slowdown Watchdog**: Consecutive slow transfers trigger an adaptive backoff ladder (2s to 10s). A 1-second rolling watchdog detects edge throttling, dropping stalled connections and pausing before reconnecting.
- **Muxing & Delivery**: Completed tracks are muxed or remuxed with stream copy (`ffmpeg -c copy -movflags +faststart`) up to 1080p anonymous ceiling. Cancelled jobs cleanly abort CDN transfers and prune temporary files.

### F. Progressive `durl` Fallback (`miku/media/proxy.py`)

- **Legacy Fallback**: UGC uploads lacking DASH tracks automatically fall back to progressive MP4 streams served by `/proxy/video/...`.
- **Validation**: `has_valid_dash_tracks()` inspects playurl payloads; if invalid, `fetch_durl_supported_src()` resolves quality-specific progressive sources.

---

## 3. Frontend Players

- **Light-DOM Player UI (`player_ui.js`)**: Custom Tailwind v4 player chrome replacing `media-chrome`, with a themed settings menu, native caption selector, clickable timer, and danmaku controls (default size: small).
- **Unified VOD & Audio Player (`dash.js`)**: Vendored v5 representations API (`static/themes/modern/js/player.js`). Both Listen Mode (`?listen=1`) and `/audio/*` pages share the unified `video.html` template and player stack.
- **Live Stream Players**: `hls.js` (for HLS fMP4/TS playlists proxied server-side via `/proxy/live_hls`) and `mpegts.js` (for FLV streams). Visitors can override the server default (`[live].prefer_hls`) per-browser via the live backend preference in `/preferences`. Live player scripts are strictly segregated and never loaded on VOD pages.

---

## 4. Invariant Rules

- **DASH CDN User-Agent**: MUST send web Chrome UA (`get_cdn_headers()` in `python/miku/core/fingerprints.py`). Android UA (`BiliDroid`) triggers HTTP 403 on `.bilivideo.com`.
- **Ticket Cookie vs. Header**: NEVER send the `bili_ticket` cookie to web APIs (triggers anti-bot `v_voucher` precheck). Send it ONLY via the `x-bili-ticket` header for CDN/DASH proxying.
- **Playback vs. Download Segregation**:
  - *Playback*: Fails fast (2 mirrors min, 4s handshake, 3s sweep budget). dash.js owns abandon/ABR. Reuses upstream sockets.
  - *Downloads*: Persists (adaptive pacing ladder, 1s slowdown watchdog, 10s cooldown on slow probes, 32MB segment resumes).
  - *Never unify the two loops.*
