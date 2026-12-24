# Configuration Reference

MikuInvidious can be configured using `config.toml` (recommended) or environment variables. Configuration file settings (`config.toml`) override environment variable defaults, except for `SITE_URL`, `DEFAULT_ACCENT_COLOR` / `DEFAULT_ACCENT`, `BILI_LOCALE_ENABLED`, `BILI_DEFAULT_LOCALE`, `PRIVACY_CUSTOM_FILE`, `MEDIA_PROXY_URL`, and `MEDIA_DIRECT`, which take precedence when set in the environment.

---

## `[site]`
Settings related to site identity, security flags, and features.

| Key | Environment Variable | Default | Description |
| :--- | :--- | :--- | :--- |
| `site_name` | `SITE_NAME` | `MikuInvidious` | The public name of your instance. |
| `site_url` | `SITE_URL` | `http://localhost:8888` | The public URL of your instance, including actual HTTP/HTTPS scheme. The session cookie `Secure` flag dynamically defaults based on `site_url.startswith("https://")`, but can be explicitly overridden by `SESSION_COOKIE_SECURE` in `[quart]`. |
| `site_modified_source_code_url` | `SITE_MODIFIED_SOURCE_CODE_URL` | `false` | Link to modified source code (required by AGPL-3.0 if you modified the code). Set to `false` if unmodified. |
| `site_allow_download` | `SITE_ALLOW_DOWNLOAD` | `true` | When `false`, hides video download UI elements (media proxy remains available). |
| `max_download_size_mb` | `MAX_DOWNLOAD_SIZE_MB` | `1024` | Maximum allowed size (in MB) per downloaded track. Jobs exceeding this limit are rejected. |
| `max_download_disk_mb` | `MAX_DOWNLOAD_DISK_MB` | `4096` | Maximum total disk space (in MB) retained by completed download jobs before oldest files are evicted. |
| `site_show_unsafe_error_response` | `SITE_SHOW_UNSAFE_ERROR_RESPONSE` | `false` | When `true`, exposes raw backend error responses directly in the UI. **Use only for local debugging.** |
| `nyaa_bangumi` | `NYAA_BANGUMI` | `false` | Enable or disable Nyaa.si torrent search in the Bangumi view. |
| `robots_policy` | `ROBOTS_POLICY` | `strict` | Controls `robots.txt`: `strict` (disallow all), `relaxed` (allows articles/search), or `PLEASE_INDEX_EVERYTHING`. |

---

## `[server]`
Configuration for the web server (Granian / Quart).

| Key | Environment Variable | Default | Description |
| :--- | :--- | :--- | :--- |
| `host` | `SERVER_HOST` | `0.0.0.0` | Host IP address to bind to (`::` for dual-stack IPv4/IPv6). |
| `port` | `SERVER_PORT` | `8888` | Port to bind to. |
| `secret_key` | `QUART_SECRET_KEY` | (ephemeral) | Secret key for signing session cookies and CSRF tokens. Recommended in production so sessions survive restarts. |
| `debug` | `QUART_DEBUG` | `false` | Enables Quart debug mode, auto-reload, and `DEBUG` log level. |
| `access_log` | `SERVER_ACCESS_LOG` | `false` | Granian per-request access log. Disabled by default because media proxying/polling floods application logs. |
| `monitor_fd` | `MONITOR_FD` | `false` | Enables file descriptor leak monitoring. |
| (None) | `LOG_COLOR` | `true` | Controls ANSI colored logs. Set to `false`, `0`, `no`, `never`, or `off` to disable color output. |
| (None) | `NO_COLOR` | (unset) | Standard [no-color.org](https://no-color.org/) override: when set to any non-empty value, disables ANSI colored logs. |

> [!NOTE]
> **Session Secret Key:** `miku.core.app.create_app()` uses `[server].secret_key` (or `QUART_SECRET_KEY`) when configured, and otherwise generates an ephemeral 32-byte random hex key (`os.urandom(32).hex()`) at each startup (which resets active sessions and CSRF tokens across restarts). Setting `QUART_SECRET_KEY` is recommended in production.

---

## `[display]`
UI themes and internationalization.

| Key | Environment Variable | Default | Description |
| :--- | :--- | :--- | :--- |
| `default_theme` | (None) | `modern` | Default theme for new visitors (`modern` is the active Tailwind CSS theme). |
| `default_accent` | `DEFAULT_ACCENT_COLOR`, `DEFAULT_ACCENT` | `#a85383` | Default Material You seed accent hex color (`#rgb`, `#rrggbb`, or `#rrggbbaa`). Environment variables override `config.toml`. |
| `default_locale` | `DEFAULT_LOCALE` | `zh-CN` | Fallback UI locale when no query param (`?lang=`), cookie, or `Accept-Language` match. |
| `supported_locales` | `SUPPORTED_LOCALES` | (auto-discover) | Comma-separated list of allowed locales (e.g. `en,zh-CN,zh-TW,ja`). If unset, offers all locales under `locales/`. |

---

## `[live]`
Live stream format and CDN route failover policies.

| Key | Environment Variable | Default | Description |
| :--- | :--- | :--- | :--- |
| `prefer_hls` | `LIVE_PREFER_HLS` | `false` | When `false`, FLV is served first with HLS master as fallback. When `true`, HLS is served first with FLV fallback. |
| `cdn_route` | `LIVE_CDN_ROUTE` | `auto` | Preferred live `gotcha` CDN route (`auto`, `ov`, `ovb`, `cn`, `cnb`). `auto` keeps upstream order first and appends `gotcha` variants as failover backups; explicit routes prioritize that variant first. |

---

## `[dash]`
DASH CDN mirror synthesis and regional selection.

| Key | Environment Variable | Default | Description |
| :--- | :--- | :--- | :--- |
| `cdn_region` | `DASH_CDN_REGION` | `overseas_hk_tw` | Pool-diverse regional mirror preset for `.bilivideo.{com,cn}` DASH host-rewriting (never synthesizes `akamaized.net`): `overseas_hk_tw`, `overseas`, `hk_tw`, `mainland`, `auto` (self-calibrating background pool prober in `probe.py` + passive EWMA throughput/latency), or `none` (disable synthesis). |
| `custom_cdn_mirrors` | `DASH_CUSTOM_CDN_MIRRORS` | `[]` | Optional list of allowed Bilibili CDN hostnames prepended to Tier 1 (TOML array in `config.toml`, comma-separated string in env). Non-allowlisted domains are ignored. |
| `hedge_delay_ms` | `DASH_HEDGE_DELAY_MS` | `350` | Milliseconds to wait before launching a hedged request to a second CDN mirror on cold DASH playback opens. Set to `0` to disable hedged opens. |
| `overlap_verify_bytes` | `DASH_OVERLAP_VERIFY_BYTES` | `16384` | Trailing bytes overlapped and verified byte-for-byte when failing over mid-body to another CDN mirror. Set to `0` to disable overlap verification. |
| `warmup_enabled` | `DASH_WARMUP_ENABLED` | `true` | Enable bounded in-memory pre-warming of `init+sidx` headers and the first media segment when serving a DASH MPD manifest. |
| `warmup_cache_mb` | `DASH_WARMUP_CACHE_MB` | `32` | Maximum in-memory LRU budget (in MiB) for the DASH startup warmup cache. Set to `0` to disable caching. |
| `warmup_max_concurrent` | `DASH_WARMUP_MAX_CONCURRENT` | `4` | Maximum concurrent background warmup/prefetch upstream fetches (clamped to `1..16`). |

---

## `[credential]`
Authentication credentials for accessing higher video resolutions (e.g., 1080p+), paid content, or reducing datacenter IP risk-control gating.

| Key | Environment Variable | Default | Description |
| :--- | :--- | :--- | :--- |
| `use_cred` | `USE_CRED` | `false` | Explicitly enable or disable credential usage. Setting `sessdata` alone does **not** activate credentials while `use_cred` is `false`. |
| `sessdata` | `SESSDATA` | (None) | Bilibili `SESSDATA` cookie. |
| `bili_jct` | `BILI_JCT` | (None) | Bilibili `bili_jct` CSRF token. |
| `buvid3` | `BUVID3` | (None) | Bilibili `buvid3` cookie. |
| `buvid4` | `BUVID4` | (None) | Bilibili `buvid4` cookie. |
| `dedeuserid` | `DEDEUSERID` | (None) | Bilibili `DedeUserID`. |
| `ac_time_value` | `AC_TIME_VALUE` | (None) | Bilibili local-storage refresh token (`window.localStorage.ac_time_value`). |

> [!TIP]
> **Encrypted Credentials:** Credentials can be encrypted using libsodium XSalsa20-Poly1305 (via PyNaCl `SecretBox`) with `python tools/encrypt_secrets.py --encrypt SESSDATA "your_cookie"`. A 32-byte master key must first be generated and exported as `SECRETS_MASTER_KEY` (e.g., `export SECRETS_MASTER_KEY=$(python3 -c "import nacl.utils, base64; print(base64.b64encode(nacl.utils.random(32)).decode())")`). The same `SECRETS_MASTER_KEY` must be set in the environment at runtime for the application to decrypt secrets into memory.

---

## `[proxy]`
Outbound network proxy for upstream Bilibili APIs and separate media/image CDN routing.

| Key | Environment Variable | Default | Description |
| :--- | :--- | :--- | :--- |
| `proxy_url` | `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY` | (None) | Proxy URL (e.g. `socks5h://127.0.0.1:1080` for Cloudflare WARP or HTTP proxy) for upstream Bilibili API requests, and fallback for media requests when `media_proxy_url` / `media_direct` are unset. `socks5h://` tunnels DNS lookups through the proxy (plain `socks5://` is automatically upgraded to remote DNS resolution). Required on datacenter IPs to bypass HTTP 412 / `-352` risk control. |
| `media_proxy_url` | `MEDIA_PROXY_URL` | (None) | Optional separate proxy URL for media streaming and image proxying (`Network.get_media_proxy()` across DASH, progressive VOD, live FLV/HLS, downloads, and `/proxy/pic/`). |
| `media_direct` | `MEDIA_DIRECT` | `false` | When `true`, forces media streaming and image proxying to connect directly (`proxy=None`), overriding both `proxy_url` and `media_proxy_url` while keeping API requests on `proxy_url`. |

> [!NOTE]
> **DNS Pinning & Proxies:** `PinnedAsyncNetworkBackend` pins direct `httpx` connections to validated public IPs from `miku/core/dns_cache.py`, while proxied `httpx` traffic delegates target hostname resolution to the configured proxy.

---

## `[render]`
Settings for rendering Bilibili articles using Pandoc.

| Key | Environment Variable | Default | Description |
| :--- | :--- | :--- | :--- |
| `use_pandoc` | `USE_PANDOC` | `false` | When `true`, uses system `pandoc` to convert articles. |
| `article_allowed_formats` | `ARTICLE_ALLOWED_FORMATS` | `markdown,plain,html` | Allowed formats Pandoc is permitted to convert from. In `config.toml`, specify as a TOML array (e.g., `['markdown', 'plain', 'html']`). In the environment variable, provide a comma-separated string. |

---

## `[bili]`
Upstream Bilibili client headers and platform parameters.

| Key | Environment Variable | Default | Description |
| :--- | :--- | :--- | :--- |
| `user_agent` | `BILI_USER_AGENT` | `DEFAULT_APP_UA` | Default User-Agent for Bilibili app API calls (Android BiliDroid). |
| `referer` | `BILI_REFERER` | `https://www.bilibili.com` | Upstream Referer header. |
| `env` | `BILI_ENV` | `prod` | Upstream API environment. |
| `app_key` | `BILI_APP_KEY` | `android64` | App key identifier for signed API endpoints. |
| `ip_region` | `BILI_IP_REGION` | `CN` | Region header for API routing. |
| `legal_region` | `BILI_LEGAL_REGION` | `CN` | Legal region compliance header. |
| `locale_enabled` | `BILI_LOCALE_ENABLED` | `true` | Enable or disable Bilibili server-side content translation (`bili_locale` preference and API translation). |
| `default_locale` | `BILI_DEFAULT_LOCALE` | `""` | Default Bilibili content translation locale when visitors have not set a preference (e.g., `zh-Hant`, `en`, `ja`; empty = off / original). |

---

## `[redis]`
Redis database connection settings (used for media caching, rate limiting, and ticket storage; note that Quart sessions are stored in signed client cookies, so flushing Redis does not log out users).

| Key | Environment Variable | Default | Description |
| :--- | :--- | :--- | :--- |
| `redis_url` | `REDIS_URL` | (None) | Full Redis connection string (e.g., `redis://127.0.0.1:6379`). Overrides `host`, `port`, `username`, and `password`. |
| `host` | `REDIS_HOST` | `localhost` | Redis server hostname. |
| `port` | `REDIS_PORT` | `6379` | Redis server port. |
| `username` | `REDIS_USERNAME` | (None) | Redis username (if ACL enabled). |
| `password` | `REDIS_PASSWORD` | (None) | Redis password. |
| `cache_cooldown_seconds` | `REDIS_CACHE_COOLDOWN_SECONDS` | `30.0` | Cooldown window in seconds after a Redis connectivity/timeout error before probing again in `cache.py` (`0` disables the circuit breaker). |

---

## `[cache]`
TTLs in minutes for Redis-backed page data. Set any TTL to `0` to disable caching for that route.

| Key | Environment Variable | Default | Description |
| :--- | :--- | :--- | :--- |
| `space_minutes` | `SPACE_CACHE_MINUTES` | `5` | `/space/<mid>` page 1 payload. Shared with JSON feed. |
| `space_json_minutes` | `SPACE_JSON_CACHE_MINUTES` | `5` | `/space/<mid>/json` feed payload. Shared with HTML space page. |
| `video_minutes` | `VIDEO_CACHE_MINUTES` | `15` | `/video/<vid>` metadata payload (info/tags/related/pages). |
| `comment_minutes` | `COMMENT_CACHE_MINUTES` | `5` | Structured top-level and sub-comment payloads across video, audio, and article views. Set to `0` to disable Redis comment caching while keeping singleflight coalescing active. |
| `bangumi_minutes` | `BANGUMI_CACHE_MINUTES` | `60` | `/bangumi/view/<ssid>` season metadata payload. |
| `bangumi_index_minutes` | `BANGUMI_INDEX_CACHE_MINUTES` | `15` | `/bangumi/` catalog index payload. |
| `author_minutes` | `AUTHOR_CACHE_MINUTES` | `30` | `/author/<mid>` user overview payload. |
| `article_minutes` | `ARTICLE_CACHE_MINUTES` | `30` | `/read/<cid>` and `/opus/<cid>` parsed article payloads. |
| `audio_minutes` | `AUDIO_CACHE_MINUTES` | `30` | `/audio/<auid>` and `/audio_list/<amid>` metadata payloads. |
| `home_minutes` | `HOME_CACHE_MINUTES` | `30` | `/` homepage feed payload. |
| `search_minutes` | `SEARCH_CACHE_MINUTES` | `5` | `/search` upstream search result payload. |
| `live_list_minutes` | `LIVE_LIST_CACHE_MINUTES` | `2` | `/live` channel list payload. |

All cached pages emit `X-Cache: HIT` or `X-Cache: MISS`.

---

## `[rate_limit]`
Sliding-window rate limiting per IP address (bounded in-memory by default for single-worker deployments, with optional Redis backend and automatic 30s in-memory fallback on Redis errors).

| Key | Environment Variable | Default | Description |
| :--- | :--- | :--- | :--- |
| `enabled` | `RATE_LIMIT_ENABLED` | `false` | Master toggle for rate limiting. |
| `backend` | `RATE_LIMIT_BACKEND` | `memory` | Rate limiter backend: `memory` (bounded in-process buckets) or `redis` (shared Redis counters with 30s in-memory fallback on errors). |
| `trusted_proxies` | `TRUSTED_PROXIES` | `127.0.0.1/8,::1/128` | Comma-separated list of IP addresses or CIDR blocks whose `X-Forwarded-For` header is trusted for client IP extraction (`get_client_ip()`) and whose `X-Forwarded-Proto` header is trusted for ASGI request scheme normalization. |
| `limits.<profile>.limit` | `RATE_LIMIT_<PROFILE>_LIMIT` | See below | Maximum requests allowed per window for profile `<profile>` (`strict`, `normal`, `loose`, `search`, `proxy`, `auth`). |
| `limits.<profile>.window` | `RATE_LIMIT_<PROFILE>_WINDOW` | See below | Sliding window duration in seconds for profile `<profile>`. |

Default profile limits (`[rate_limit.limits.<profile>]`):
- `strict`: `10` requests / `60`s (`RATE_LIMIT_STRICT_LIMIT`, `RATE_LIMIT_STRICT_WINDOW`)
- `normal`: `60` requests / `60`s (`RATE_LIMIT_NORMAL_LIMIT`, `RATE_LIMIT_NORMAL_WINDOW`)
- `loose`: `300` requests / `60`s (`RATE_LIMIT_LOOSE_LIMIT`, `RATE_LIMIT_LOOSE_WINDOW`)
- `search`: `20` requests / `60`s (`RATE_LIMIT_SEARCH_LIMIT`, `RATE_LIMIT_SEARCH_WINDOW`)
- `proxy`: `100` requests / `60`s (`RATE_LIMIT_PROXY_LIMIT`, `RATE_LIMIT_PROXY_WINDOW`)
- `auth`: `5` requests / `300`s (`RATE_LIMIT_AUTH_LIMIT`, `RATE_LIMIT_AUTH_WINDOW`)

> [!IMPORTANT]
> **Reverse Proxy Trust (`TRUSTED_PROXIES`):** `rate_limit.py` and the ASGI scheme-normalization middleware trust forwarding headers **only** from peers matching `trusted_proxies` (defaulting to loopback `127.0.0.1/8,::1/128`; private networks are **not** implicitly trusted). When deploying behind Caddy or Nginx in Docker, include the proxy container's subnet in `TRUSTED_PROXIES` (for example, `compose.yml` pins the `miku_net` bridge to `172.30.0.0/24` and sets `TRUSTED_PROXIES=127.0.0.1/8,::1/128,172.30.0.0/24`) so `rate_limit` and `PerIpSlotLimiter` see real client IPs instead of the proxy's IP, and HTTPS requests preserve `https` scheme detection. Ensure your reverse proxy overwrites/strips untrusted `X-Forwarded-For` and `X-Forwarded-Proto` headers at the edge.

---

## `[privacy]`
Optional plain-text privacy policy served at `/privacy`. When unset or empty, the `/privacy` footer link is hidden and `/privacy` returns `404`.

| Key | Environment Variable | Default | Description |
| :--- | :--- | :--- | :--- |
| `custom_file` | `PRIVACY_CUSTOM_FILE` | `""` | Path to a UTF-8 plain-text privacy policy file (max 128 KiB; see `example/docker/privacy.txt.example` and `example/docker/compose.yml.example`). Blank lines split paragraphs; HTML is escaped. |
| `anonymous_cookie_ttl_seconds` | `PRIVACY_ANONYMOUS_COOKIE_TTL_SECONDS` | `3600` | TTL (seconds, minimum `60`) for anonymous Bilibili device cookies (`buvid3`, `buvid4`, `b_nut`, `_uuid`, `buvid_fp`, `LIVE_BUVID`). Falls back to a `60`s retry TTL if `/spi` fails. |
| `anonymous_session_ttl_seconds` | `PRIVACY_ANONYMOUS_SESSION_TTL_SECONDS` | `900` | TTL (seconds, minimum `30`) for ephemeral anonymous session tokens (`b_lsid`, `sid`), refreshed locally without calling `/spi`. |

---

## Image Disk Cache (Environment Configured)
The local disk cache for proxied images (`/proxy/pic/*`) in `python/miku/media/image_cache.py` is configured via environment variables:

| Environment Variable | Default | Description |
| :--- | :--- | :--- |
| `IMAGE_CACHE_DIR` | `data/img_cache` | Filesystem path for caching images. Falls back to `miku_img_cache` inside `tempfile.gettempdir()` (e.g. `/tmp/miku_img_cache`) if unwritable. |
| `IMAGE_CACHE_MAX_SIZE_MB` | `2048` | Maximum cache size in MB before LRU pruning trims disk usage to 80%. |
| `IMAGE_CACHE_TTL_DAYS` | `7` | Retention period in days for cached images. |

---

## Framework Defaults & Timeouts (`python/miku/core/config.py`)
To support long-form video playback and media streaming without idle connection drops, Quart is configured by default with:
- `RESPONSE_TIMEOUT = 10800` (3 hours)
- `BODY_TIMEOUT = 10800` (3 hours)
- `SESSION_COOKIE_SAMESITE = "Lax"` (can be overridden via `[quart]` in `config.toml`)
