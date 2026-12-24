# MikuInvidious — Agent Guidelines

MikuInvidious is a lightweight, privacy-focused Bilibili frontend built with Python 3.15+, Quart (ASGI), Granian, Caddy (reverse proxy), Redis, and optional Cloudflare WARP (SOCKS5).

Detailed specs: [`doc/architecture.md`](doc/architecture.md) | [`doc/dash_architecture.md`](doc/dash_architecture.md) | [`doc/configuration.md`](doc/configuration.md) | [`doc/space_risk_control.md`](doc/space_risk_control.md) | [`doc/fingerprints.md`](doc/fingerprints.md) | [`doc/bilibili_api_reference.md`](doc/bilibili_api_reference.md)

---

## Critical Invariants & Gotchas (Do Not Regress)

- **DASH CDN User-Agent:** MUST send web Chrome UA (`get_cdn_headers()` in `python/miku/core/fingerprints.py`). Android UA (`BiliDroid`) triggers HTTP 403 on `.bilivideo.com`.
- **Ticket Cookie vs. Header:** NEVER send the `bili_ticket` cookie to web APIs (triggers anti-bot `v_voucher` precheck). Send it ONLY via the `x-bili-ticket` *header* for CDN/DASH proxying.
- **Redis Fast-Fail:** Hot paths must fail fast (`REDIS_SOCKET_TIMEOUT=1s`, `REDIS_RETRY=0`). In DASH track proxying, Redis failure must degrade to playurl fetch with a 30s cooldown (`_DASH_REDIS_COOLDOWN`) and use in-memory cache backup (`_DASH_MEM_TTL=30s`).
- **DNS SSRF Guard:** Uses stale-while-revalidate (`python/miku/core/dns_cache.py`) to keep DNS resolution off the hot fragment path.
- **Datacenter IP Risk-Control:** Datacenter IPs encounter HTTP 412 / `-352` without WARP. Space profile falls back to `/x/web-interface/card`; space archives use a 3-tier fallback (`arc/search` → Tier 2 `https://app.bilibili.com/x/v2/space/archive/cursor` on unfiltered page 1 → Tier 3 `/x/series/recArchivesByKeywords` with `dm_img_*` fingerprints). Throttled empty responses set `User._degraded` and emit `X-Degraded`.
- **Playurl Risk Gate:** Detects `code==0 + data.v_voucher`; retries once via avoidance lane (`isGaiaAvoided=true`, `dm_img_*` WebGL template), then falls back to PGC.
- **UGC Fake-404 on PGC:** Risk control causes UGC endpoints to return `-404` for PGC titles. Never let UGC `cid` resolution failure veto the PGC playurl path (`ep_id` fallback).
- **Playback vs. Download Design:**
  - *Playback:* Fails fast (2 mirrors, 4s handshake, 3s sweep budget). dash.js owns abandon/ABR. Reuses upstream sockets (`CdnKeepAlivePool` in `miku/media/stream.py`).
  - *Downloads:* Persists (adaptive pacing ladder, 1s slowdown watchdog, 10s cooldown on slow probes, 32MB segment resumes).
  - *Never unify the two loops.*
- **CDN Token Refresh:** URLs have ~2h signatures. Refresh playurl on 403 sweeps or expired timestamps; NEVER refresh on slow edges/tarpits.
- **Live Stream Format & Failover:** Server-side policy is FLV first, HLS fallback (`LIVE_PREFER_HLS=true` reverses). VOD never loads live player scripts. Live FLV/HLS and progressive VOD rotate `gotcha` routes (`ov`/`ovb`/`cn`/`cnb` via `[live].cdn_route` / `LIVE_CDN_ROUTE`) and `.bilivideo.{com,cn}` mirrors without synthesizing `akamaized.net` or MCDN hosts.
- **API vs. Media Proxy Separation:** `api/`, `state.py`, and metadata fetchers stay on `Network.get_proxy()` / `Network.get_async_client()`; media streaming and image proxying (`dash/stream.py`, `dash/download_job.py`, `media/proxy.py`, `media/live_manager.py`, `Network.get_image_client()`) use `Network.get_media_proxy()` / `Network.get_media_async_client()` (`MEDIA_PROXY_URL`, `MEDIA_DIRECT`).

---

## Development, Testing & Verification Commands

### CI & Security Audit Coverage

- **Push & PR Triggers:** `.github/workflows/ci.yml` (`CI`) and `.github/workflows/review.yml` (`Security audit`) run on pushes to `exp` and `ng`, on all `pull_request` events, and via `workflow_dispatch` (with `review.yml` also running weekly on Mondays).
- **Concurrency:** Both workflows set `cancel-in-progress: ${{ github.event_name == 'pull_request' }}` so superseded pull request runs cancel automatically while sequential merges/pushes to `exp` and `ng` run to completion.

### Verification Decision Matrix (MANDATORY)

Do not run tests indiscriminately. Evaluate the scope of your changes first:

| Modification Scope | Required Actions | Strictly FORBIDDEN / Redundant Actions |
| :--- | :--- | :--- |
| **Documentation / Markdown only** (`*.md`, `doc/*`) | Check git status & file links | **DO NOT run unit tests, compileall, or linters.** |
| **Frontend assets only** (`static/*`, `templates/*`, `tools/*.js`, `eslint.config.js`) | `npm run lint:frontend` (ESLint, Prettier, `djlint --check --lint`)<br>`npm run build:icons` (before `npm run build:css`, if `ion-*` classes change in modern templates, `templates/macros.html`, or modern JS; requires `node_modules/ionicons` from `npm ci`)<br>`npm run build:css` (if Tailwind CSS, `ion-*` icons, or template/JS utility classes modified)<br>`npm run check:css` (to verify `static/themes/modern/css/main.css` is up to date)<br>`npm run build:js` (if `static/themes/modern/js/*.js` changes: rebuilds minified files)<br>`npm run check:js` (to verify `static/themes/modern/dist/js/*.min.js` freshness and AGPL-3.0 LibreJS markers)<br>`npm run check:icons` (to verify `ionicons.woff2`, `ionicons-subset.css`, `main.css`, and `base.html` stay in sync)<br>`npm run build:i18n` (if translatable strings change: extracts the catalog, then updates and compiles translations)<br>`npm run check:i18n` (to verify catalogs)<br>`npm run check:static` (to verify vendored assets match `package-lock.json`) | **DO NOT run Python unit tests.** |
| **Python code modified** (`python/*`, `tests/*`) | `uv run ruff check python tests tools`<br>`uv run ruff format --check python tests tools`<br>`uv run python -m compileall -q python tests tools`<br>`npm run build:i18n` (if translatable strings change: extracts the catalog, then updates and compiles translations)<br>`npm run check:i18n` (if catalogs change)<br>`uv run python tools/run_tests.py` (or `--fail-on-skip` when `redis-server` is on `PATH` to match CI) | Do not skip bytecode or ruff checks before PRs. |
| **Docker / container workflow modified** (`Dockerfile`, `.dockerignore`, `.github/workflows/docker.yml`) | `docker build .` (verify image builds cleanly) | **DO NOT run Python unit tests or frontend linters unless app/frontend files also changed.** |

### Pre-commit Hooks (Local CI & Security Guardrails)

The repository ships a `.pre-commit-config.yaml` managed via `uv` (`pre-commit` in `[dependency-groups] dev`) that mirrors `.github/workflows/ci.yml` and `.github/workflows/review.yml` on staged files only (matching the Verification Decision Matrix above; `npm test` is intentionally excluded from hooks to keep commits fast):

- **Python (`python/`, `tests/`, `tools/`):** `ruff check`, `ruff format --check`, and `python -m compileall -q`.
- **Frontend (`static/themes/modern/js/*.js`, `static/themes/modern/css/*.css`, `tools/*.js`, `eslint.config.js`, `templates/*.html`):** `eslint .`, `prettier --check` (excluding `static/themes/modern/css/main.css` and `*.min.{js,css}` per `.prettierignore`), and `djlint templates --check --lint`.
- **i18n (`locales/`, `python/`, `templates/`, `static/themes/modern/js/`, `babel.cfg`, `tools/pomerge.py`, `tools/po2json.py`):** `npm run check:i18n`.
- **Security:** Gitleaks `v8.30.1` against `.gitleaks.toml` on staged changes (requires a local Go toolchain for `pre-commit install --install-hooks`), and Bandit (`uv run --locked --only-group security bandit -r python tools -ll -ii`) when `python/` or `tools/` Python files change.

```bash
# One-time setup (installs git hooks and builds hook environments)
uv run pre-commit install --install-hooks

# Manual full-repository check
uv run pre-commit run --all-files
```

### Command Reference

```bash
# Full CI Parity (matches .github/workflows/ci.yml)
npm run lint                    # runs lint:python + lint:frontend
npm run check:css               # verifies Tailwind CSS bundle has no drift
npm run check:js                # checks minified JS freshness and LibreJS headers and footers
npm run check:i18n              # verifies .pot extraction parity and .po/.json translation catalogs
npm run check:icons             # verifies Ionicons subset font, CSS partial, main.css, and base.html
npm run check:static            # verifies vendored static/ assets match node_modules
npm run check:compile           # bytecode compilation check
npm test -- --fail-on-skip      # Python unit test suite (requires redis-server on PATH)

# Python Test Suite (Run ONLY when python/* or tests/* change)
# tests/test_audio_cache.py requires `redis-server` on PATH (skipped otherwise).
uv run python tools/run_tests.py
uv run python tools/run_tests.py --fail-on-skip   # CI-strict mode: fails if any test is skipped

# Bytecode Compilation Check (Syntax Errors; Does Not Verify Imports)
# Verify affected imports separately in the configured application environment.
uv run python -m compileall -f python tests tools

# Python Linting & Formatting (also available via npm run lint:python / format:python)
uv run ruff check python tests tools
uv run ruff format --check python tests tools
uv run ruff format python tests tools

# Frontend Linting & Formatting (ESLint, Prettier, djlint --check --lint; static JS/CSS/templates, tools/*.js, eslint.config.js)
npm run lint:frontend
npx eslint .
uv run djlint templates --lint
npm run format:frontend
npm run format        # runs format:python + format:frontend

# CSS, JS & Static Asset Check & Rebuild (When tailwind styles, ion-* icons, modern JS, templates/JS classes, or vendored libs change)
# Run `npm run build:icons && npm run build:css` when `ion-*` classes change because static/themes/modern/css/tailwind-input.css imports ./ionicons-subset.css.
npm run build:icons   # rebuild subsetted ionicons.woff2 and ionicons-subset.css (requires node_modules/ionicons from `npm ci`)
npm run check:icons   # verify ionicons.woff2, ionicons-subset.css, main.css, and base.html stay in sync
npm run check:css     # verify static/themes/modern/css/main.css is up to date
npm run build:css     # after editing static/themes/modern/css/tailwind-input.css, ion-* icons, or Tailwind classes in templates/JS
npm run build:js      # after editing static/themes/modern/js/*.js (minifies into static/themes/modern/dist/js/*.min.js)
npm run check:js      # verify static/themes/modern/dist/js/*.min.js freshness, size reduction, and LibreJS headers and footers
npm run sync:static   # after bumping packages in package.json
npm run check:static  # verify vendored static/ assets match node_modules

# i18n Translation Check & Build
npm run check:i18n
npm run build:i18n

# Security Audit Parity (locked `security` dependency group, matches .github/workflows/review.yml)
uv export --frozen --no-dev --all-extras --no-emit-project -o /tmp/requirements-frozen.txt && uv run --locked --only-group security pip-audit --disable-pip -r /tmp/requirements-frozen.txt --desc on
npm audit --omit=dev --audit-level=high
npm audit signatures
uv run --locked --only-group security bandit -r python tools -ll -ii
docker run --rm -w /repo -v "$PWD:/repo:ro" ghcr.io/gitleaks/gitleaks:v8.30.1@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f dir --redact -v .
```

---

## Codebase Map

- `python/main.py`: Granian ASGI production launcher (`miku.app:app`, 1 worker).
- `python/miku/app.py`: Quart app initialization, error handlers, and blueprint registration.
- `python/miku/state.py`: Shared singleton runtime state (`appredis`, HTTPX client, template renderer).
- `python/miku/core/`: Config (`config.py`), app factory (`app.py`), Bilibili locale registry (`bili_locale.py`), integer coercion (`coercion.py`), CSRF (`csrf.py`), rate limiting (`rate_limit.py`), DNS cache (`dns_cache.py`), fingerprints (`fingerprints.py`), IP slots (`ip_slots.py`), secrets encryption (`secrets_encryption.py`), singleflight/negative cache (`singleflight.py`), and HMAC URL signing (`url_signing.py`).
- `python/miku/services/`: Cache (`cache.py`), comments (`comments.py`), credentials (`credential.py`), network (`network.py`), PGC season cache (`pgc.py`), Redis (`redis.py`), and ticket lifecycle (`ticket.py`).
- `python/miku/views/`: View blueprints, route handlers (`home.py`, `video.py`, `space.py`, `bangumi.py`, `live.py`, `audio.py`), and shared SWR cache helpers (`cache_helpers.py`) imported directly by `miku.app`.
- `python/miku/dash/`: DASH streaming & download engine:
  - `common.py`: Constants, pool-diverse CDN presets (never synthesizing `akamaized.net`), mirror health & range-shy caches.
  - `fetch.py`: Playurl retrieval, Redis caching, signature freshness.
  - `tracks.py`: Shared playback track helpers (video codec priority sorting, three-step audio fallback) for `mpd.py` and `warmup.py`.
  - `mpd.py`: Dynamic ISO/IEC 23009-1 MPD manifest generation.
  - `probe.py`: Self-calibrating background pool prober when `cdn_region = "auto"`.
  - `stream.py`: HTTP Range track proxying (`Network.get_media_proxy()`), hedged opens, overlap-verified multi-mirror failover, watchdog.
  - `warmup.py`: Bounded in-memory `init+sidx` & first-segment startup pre-warming cache and opportunistic next-segment prefetch.
  - `download_track.py`: Segmented downloading, adaptive pacing, ffmpeg muxing.
  - `download_job.py`: Background job registry, queue concurrency, REST API.
- `python/miku/media/`: Stateless CDN host classification & bilivideo mirror synthesis (`cdn.py`), progressive media & HLS backup proxy (`proxy.py`), live FLV raw-socket buffering & `gotcha` failover (`live_manager.py`, `stream.py`), danmaku (`danmaku.py`), image cache (`image_cache.py`), transformers (`transformers.py`), and resolvers (`b23_resolver.py`, `nyaa.py`, `extra.py`, `res.py`, `refresher.py`).
- `python/miku/api/`: Local async Bilibili API wrapper (`client.py`, `cooldown.py`, `wbi.py`, `bvid.py`, `video.py`, `user.py`, `live.py`, `bangumi.py`, etc.).
- `python/miku/ui/`: Safe error catalog (`errors.py`), Jinja2 filters (`filters.py`), i18n (`i18n.py`, `i18n_strings.py`), theme renderer (`renderer.py`), and HTML sanitizer (`sanitizer.py`).

---

## Conventions & Infrastructure

- **License:** GNU AGPL-3.0.
- **Theming:** Jinja2 templates in `templates/themes/`. Active theme is `modern` (Tailwind CSS, mobile-first, light/dark).
- **No Shims or Flat-File Sprawl:** Place new Python modules in the appropriate `python/miku/*` package; never leave flat files in `python/` or backward-compatibility re-export shims—update callers and tests directly.
- **Clean Frontend Assets:** Keep JS/CSS out of Jinja2 templates (use `static/themes/modern/js/` and `tailwind-input.css`); remove dead CSS/JS rather than leaving unused rules.
- **Test-Driven Development (TDD):** Follow Red-Green-Refactor for Python bug fixes and new logic—write a failing test first, implement the minimal change to make it pass, then refactor while keeping tests green.
- **Focused Tests & Code:** Organize tests by module/feature in `tests/` (never grab-bag files like `test_review_fixes.py`); avoid speculative single-use wrappers, dead fallbacks, and swallowed exceptions.
- **No Comments Unless Requested & Synced Docs:** Do not add comments in code unless explicitly instructed by the user—write clear, self-explanatory code and encourage reading the code itself; update `AGENTS.md` and `doc/*.md` whenever module paths or architecture change.
- **Strict URL Host Validation:** Never check URLs via substring matching (e.g., `"example.com" in url`); always parse with `urlparse(url).hostname` and verify exact host or `.domain` suffix.
- **Docker (`compose.yml`):**
  - `app`: Granian running Quart (`:8080`) on pinned bridge subnet `172.30.0.0/24` with `TRUSTED_PROXIES` configured for Caddy.
  - `caddy`: Reverse proxy & static server (`:8000`).
  - `redis`: Session and cache persistence.
  - Optional Cloudflare WARP SOCKS5 proxy (`:1080`, for datacenter IPs) can be configured via `tools/warp/`.
- **Config:** Managed via `config.toml` (sample: `config.toml.sample`) or environment variables. `site_url` defaults to `http://localhost:8888`.

---

## MCP Tool Usage

Use `call_mcp_tool(ServerName, ToolName, Arguments)`:

- **Web Fetching:** Prefer `webfetch` (`fetch`) or `exa` (`web_fetch_exa`) over shell curls.
- **Library Docs:** Use `context7_context7` (`query-docs`) for Quart, Tailwind, Redis, Caddy.
- **Web Standards:** Use `mdn` (`get-doc`, `get-compat`) for Web APIs/CSS.
- **Complex Tasks:** Use `sequential-thinking` (`sequentialthinking`) for multi-step reasoning.
