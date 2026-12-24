# DASH Playback & Download Subsystem Specification

MikuInvidious employs Dynamic Adaptive Streaming over HTTP (ISO/IEC 23009-1 DASH) as its primary VOD pipeline, with progressive MP4 (`durl`) retained as an automated fallback for legacy uploads.

---

## 1. Architectural Overview

The DASH engine is divided into nine modular components located in `python/miku/dash/`:

```
               [ Client Browser (dash.js v5) ]
                              |
            +-----------------+-----------------+
            |                                   |
            v /video/dash/.../manifest.mpd      v /proxy/dash/... (Fragments)
    +-----------------+                 +-----------------------+
    |     mpd.py      |   pre-warm      |       stream.py       |
    | Dynamic MPD Gen | --------------> | HTTP Range Track Proxy|
    |                 |   warmup.py     | Hedged Open / Overlap |
    |                 |   (RAM LRU)     | Socket Keep-Alive Pool|
    +-----------------+                 +-----------------------+
            |                               |               |
            v                               |               |
    +-----------------+                     |               |
    |    tracks.py    |                     |               |
    | Playback Codec  |                     |               |
    | & Audio Helpers |                     |               |
    +-----------------+                     |               |
            |                               v               v
            v                               |               |
    +-----------------+       +-----------------+   +-------------------+
    |    fetch.py     |       |    common.py    |   |     probe.py      |
    | Playurl Fetch & |       | Pool-Aware CDN  |   | Self-Calibrating  |
    | Dual-Layer Cache|       | Health & Cache  |   | Auto Pool Prober  |
    +-----------------+       +-----------------+   +-------------------+
            |                               |
            +---------------+---------------+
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
- **Resolution Strategy:** Requests upstream UGC playurl via WBI with `fnval=4048, fourk=1, qn=120`, falling back to `/pgc/player/web/v2/playurl` for Bangumi/PGC media.
- **Dual-Layer Cache:**
  - **L1 Process Memory:** In-memory LRU cache (`_DASH_MEM_MAX = 64` entries, `_DASH_MEM_TTL = 30s`) serves hot fragment bursts. Fresh entries bypass Redis entirely, eliminating lookup overhead for consecutive fragments. Misses fall back to Redis unless in cooldown.
  - **L2 Redis Cache:** Cached under `miku_dash_<vid>_<idx>` with an 1800-second TTL. Keys normalize `base_url` and `backup_url` lists.
- **Fail-Fast Protection:** Hot paths degrade gracefully on Redis timeouts or disconnections without throwing exceptions. A 30-second cooldown prevents repeated Redis timeouts on subsequent fragments. Expired or 403-invalidated tokens trigger proactive memory drops.

### B. Dynamic MPD Generation (`miku/dash/mpd.py`)
- Emits a standards-compliant `isoff-on-demand` MPD at `/video/dash/<vid>/<idx>/manifest.mpd`.
- Only audio and video tracks containing valid `SegmentBase.indexRange` headers are included.
- BaseURLs dynamically point to the local track proxy (`/proxy/dash/...`), resolved per request rather than hardcoded in the manifest.

### C. Track Proxying & Upstream Socket Pooling (`miku/dash/stream.py`)
- **Range Forwarding & Media Proxy Routing:** Proxies client `Range` headers using raw-socket `CdnConnection` via `Network.get_media_proxy()` (independent of API `proxy_url` when `media_proxy_url` or `media_direct` is configured). Responds with `206 Partial Content`. Clients must request bounded ranges (`bytes=<start>-<end>`) with a maximum span of 32 MiB (`DASH_MAX_FRAGMENT_BYTES = 32 * 1024 * 1024`); open-ended ranges (`bytes=0-`) or requests exceeding 32 MiB are rejected with `HTTP 416 Range Not Satisfiable`.
- **Derivable Content-Length:** dash.js relies on computable sizes for ABR and throughput profiling. Responses missing explicit content sizes are rejected or synthesized from `Content-Range` to avoid client abandon timeouts.
- **Upstream Socket Reuse (`CdnKeepAlivePool` / `playback_pool`):** Banks exactly consumed, length-framed connections by `(proxy, url)` using `url_pool_key` in `miku/media/stream.py`. Consecutive fragments reuse existing TCP+TLS handshakes, significantly reducing latency and eliminating slow-start penalties. Idle connections are reaped after 30 seconds (pool capacity: 8, 1 per URL).
- **Staggered Hedged Mirror Opens:** On cold playback connects (when keep-alive reuse misses and `[dash].hedge_delay_ms > 0`, default `350` ms), `_race_dash_pair` launches a second attempt to an alternate-pool SSRF-safe mirror if the primary has not responded within the hedge delay. Whichever mirror responds first with a usable `200`/`206`/`304` wins and the losing task/socket is cancelled and closed cleanly.
- **Startup Warmup Cache (`miku/dash/warmup.py`):** When `mpd.py` serves a manifest (and `[dash].warmup_enabled = true`), `schedule_dash_warmup()` asynchronously pre-fetches `init+sidx` (`0..indexEnd`, ≤ 64 KiB) for the top `<= 1080p` video track in the preferred codec plus the best audio track, parses the ISO BMFF `sidx` box (`parse_sidx_segments`), and pre-fetches the first media segment (≤ 4 MiB) into a bounded in-memory LRU (`[dash].warmup_cache_mb`, default 32 MiB, 120s TTL, coalesced with singleflight `get_or_wait`). Served requests opportunistically prefetch the next segment when concurrency slots are idle. `?fresh=1` invalidates cached entries for that video.
- **Persistent TLS Context:** Reuses a process-global `_TLS_CONTEXT` in `miku/media/stream.py` to prevent redundant CA certificate bundle parsing on every connection.

### D. Pool-Aware Mirror Failover, Probing & Edge Health Memory (`miku/dash/common.py`, `miku/dash/probe.py`)
- **Pool-Diverse Presets & Strict `.bilivideo` Synthesis:** Rewritable `.bilivideo.{com,cn}` tracks synthesize Tier 1 and Tier 2 mirrors according to `[dash].cdn_region` (`overseas_hk_tw` default, `overseas`, `hk_tw`, `mainland`, `auto`, or `none`) plus optional allowlist-validated `[dash].custom_cdn_mirrors`. Candidate pools are mapped (`_DASH_HOST_POOLS`) and round-robin interleaved (`_interleave_by_pool`) so one provider outage does not dominate consecutive retries. `akamaized.net` is **never** synthesized (Akamai URLs are only tried if returned directly by Bilibili playurl).
- **Self-Calibrating Pool Prober (`miku/dash/probe.py`):** When `cdn_region == "auto"`, `maybe_schedule_dash_probe()` runs a coalesced, cooldown-gated background `Range: bytes=0-262143` probe across one representative host per CDN pool (over `Network.get_media_proxy()`), feeding calibrated handshake latencies and byte-rate scores into `common.py` so `auto` adapts to the instance's actual network path.
- **Mirror Selection, Expected-Time Scoring & Per-Host 403 Cooldown:** Candidates are sorted healthy-first. Transport failures, and per-host HTTP 403 rejections when another candidate then succeeds, trigger escalating strike cooldowns (30s → 120s → 300s); when every candidate returns 403 (an expired signature), no cooldown is recorded so broken or host-rejecting edges rotate out quickly, while clean transfers decay strikes and record passive EWMA throughput (`bytes/sec`) and handshake latency (`ms`). Healthy mirrors are scored by expected segment completion time (`_mirror_expected_ms`, combining latency, throughput over a typical segment, and residual strike penalty): slow/high-latency or recently-penalized mirrors are demoted behind fast and unmeasured peers while preserving CRC32-sharded keep-alive stickiness among fast mirrors. Host-locking (disabling synthesized mirrors for a signature for 30 minutes) only triggers when an original playurl URL succeeds after ≥2 distinct synthesized hosts returned 403; a single host's 403 followed by another candidate's success only puts that host on cooldown.
- **Range-Shy Edge Detection:** Thin CDN edges that return mid-file `416 Range Not Satisfiable` errors are marked as "range-shy" with offset granularity, preventing future fragments from attempting doomed mirrors.
- **Wall-Clock Sweep Budget:** Sweeps are bounded by time and attempt count (`DASH_PLAYBACK_MIN_MIRRORS = 2`, `DASH_PLAYBACK_MIRROR_BUDGET = 3s`, `DASH_PLAYBACK_ATTEMPT_TIMEOUT = 4s`). The 3-second budget gates whether *additional* mirrors are attempted after the first two; because individual handshake attempts have a 4-second timeout, the total sweep duration across multiple attempts can exceed 3 seconds. Fast connection resets quickly check alternative mirrors, while slow edges fail over before client-side player timeouts trip.
- **Mid-Body Failover & Overlap Verification:** Stream dropouts or idle pauses past `DASH_BODY_IDLE_TIMEOUT` (5s) automatically resume on the next available healthy mirror. When `[dash].overlap_verify_bytes > 0` (default `16384`), failover shifts the resume `Range` backward by up to 16 KiB and verifies those overlapping bytes match the trailing bytes already sent downstream before streaming the remainder; mirrors returning mismatched bytes are closed, marked sick, and skipped so corrupt splice bytes never reach the decoder.

### E. Background Download Pipeline (`miku/dash/download_*.py`)
- **Queue & Concurrency:** Managed by `miku/dash/download_job.py` (`_JOB_SLOTS = 3` concurrent download/mux slots, `_MAX_ACTIVE_JOBS = 12` queued/active ceiling). Per-IP media concurrency is enforced via `PerIpSlotLimiter` (`DASH_MAX_CONCURRENT_PER_IP = 8` for DASH track proxying in `miku/dash/stream.py`; `LIVE_CHAT_MAX_PER_IP = 4` for live chat SSE in `miku/views/live.py`). Each download job is assigned an unguessable UUID.
- **Segment Downloading:** Downloads video and audio tracks concurrently as 32MB `Range` segments with 1MB disk write batches.
- **Adaptive Pacing & Slowdown Watchdog:** Consecutive slow transfers trigger an adaptive backoff ladder (2s to 10s). A 1-second rolling watchdog detects edge throttling, dropping stalled connections and pausing before reconnecting.
- **Muxing & Delivery:** Completed tracks are remuxed with stream copy (`ffmpeg -c copy -movflags +faststart`) up to 1080p anonymous ceiling. Cancelled jobs cleanly abort CDN transfers and prune temporary files.

### F. Progressive `durl` Fallback (`miku/media/proxy.py`)
- **Legacy Fallback:** UGC uploads lacking DASH tracks automatically fall back to progressive MP4 streams served by `/proxy/video/...` via `Network.get_media_proxy()`. On primary + `_bak` connection failure or 403/412/514 rejection, `_synthesize_progressive_mirrors()` rotates `.bilivideo.{com,cn}` mirrors (excluding `akamaized.net` and MCDN) before falling back to lower qualities.
- **Validation:** `has_valid_dash_tracks()` inspects playurl payloads; if invalid, `fetch_durl_supported_src()` resolves quality-specific progressive sources.
