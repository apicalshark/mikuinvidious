# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import weakref

import pydantic_core
from quart import Response, request

import miku.media.transformers as transformers
from miku.api import live, live_area
from miku.core.ip_slots import PerIpSlotLimiter
from miku.core.rate_limit import RATE_LIMITS, get_client_ip, rate_limit
from miku.core.singleflight import SingleflightGroup
from miku.media.live_manager import expand_live_url_candidates, normalize_live_cdn_route
from miku.services.cache import run_with_breaker
from miku.state import (
    app,
    appconf,
    appcred,
    appredis,
    cache_get,
    cache_get_stale,
    cache_minutes,
    cache_set,
    render_template_with_theme,
)
from miku.views.cache_helpers import cached_singleflight_load, html_cache_response, is_nonempty_list_payload

_background_tasks = set()

LIVE_CHAT_HANDSHAKE_DELAY = 1.0
LIVE_CHAT_IDLE_GRACE = 30.0
LIVE_CHAT_HEARTBEAT_INTERVAL = 20.0
LIVE_CHAT_QUEUE_MAXSIZE = 100
# Optional global room ceiling (None by default so a multi-IP botnet cannot
# starve legitimate users across distinct IPs; per-IP concurrency is enforced
# via ``live_chat_slots``).
LIVE_CHAT_MAX_ROOMS: int | None = None
LIVE_CHAT_MAX_PER_IP = 4
LIVE_ROOM_CACHE_TTL = 60
LIVE_CHAT_LOOKUP_TIMEOUT = 5.0

live_chat_slots = PerIpSlotLimiter(LIVE_CHAT_MAX_PER_IP)


def _live_cache_prefix(room_id, live_format: str | None = None) -> str:
    return f"miku_live_{live_format}_{room_id}" if live_format in ("flv", "hls") else f"miku_live_{room_id}"


async def _cache_live_default(
    room_id,
    url: str,
    backup_urls: list[str] | None = None,
    *,
    live_format: str | None = None,
) -> None:
    prefix = _live_cache_prefix(room_id, live_format)

    async def _write() -> None:
        pipe = appredis.pipeline(transaction=True)
        pipe.setex(prefix, 1800, url)
        pipe.setex(f"{prefix}_bak", 1800, pydantic_core.to_json(backup_urls or []).decode("utf-8"))
        await pipe.execute()

    await run_with_breaker(appredis, _write)


async def _cache_live_quality(
    room_id,
    quality,
    url,
    default_url,
    *,
    live_format: str | None = None,
    backup_urls: list[str] | None = None,
    default_backup_urls: list[str] | None = None,
):
    """Keep the default URL alive for at least as long as each quality URL."""
    prefix = _live_cache_prefix(room_id, live_format)

    async def _write() -> None:
        pipe = appredis.pipeline(transaction=True)
        pipe.setex(f"{prefix}_{quality}", 1800, url)
        pipe.setex(prefix, 1800, default_url)
        pipe.setex(f"{prefix}_{quality}_bak", 1800, pydantic_core.to_json(backup_urls or []).decode("utf-8"))
        pipe.setex(f"{prefix}_bak", 1800, pydantic_core.to_json(default_backup_urls or []).decode("utf-8"))
        await pipe.execute()

    await run_with_breaker(appredis, _write)


class LiveChatCapacityError(RuntimeError):
    """Raised when LiveChatManager has reached its maximum concurrent room limit."""


class LiveChatRoom:
    """Multiplexes a single upstream Bilibili LiveDanmaku connection across all SSE clients in a room."""

    def __init__(
        self,
        room_id: int,
        manager: LiveChatManager,
        idle_grace: float = LIVE_CHAT_IDLE_GRACE,
        queue_maxsize: int = LIVE_CHAT_QUEUE_MAXSIZE,
        real_room_id: int | None = None,
    ):
        self.room_id = room_id
        self.manager = manager
        self.idle_grace = idle_grace
        self.queue_maxsize = queue_maxsize
        self._real_room_id = (
            real_room_id
            if isinstance(real_room_id, int) and not isinstance(real_room_id, bool) and real_room_id > 0
            else None
        )
        self.subscribers: set[asyncio.Queue] = set()
        self._stop_event = asyncio.Event()
        self._conn_task: asyncio.Task | None = None
        self._idle_task: asyncio.Task | None = None

    def start(self) -> None:
        if self._conn_task is None or self._conn_task.done():
            self._stop_event.clear()
            self._conn_task = asyncio.create_task(self._run_upstream())

    def broadcast(self, msg: dict | str) -> None:
        if not self.subscribers:
            return
        frame = msg if isinstance(msg, str) else f"data: {pydantic_core.to_json(msg).decode('utf-8')}\n\n"
        for q in list(self.subscribers):
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                q.put_nowait(frame)
            except asyncio.QueueFull:
                pass

    def add_subscriber(self) -> asyncio.Queue:
        if self._idle_task is not None and not self._idle_task.done():
            self._idle_task.cancel()
            self._idle_task = None
        q: asyncio.Queue = asyncio.Queue(maxsize=self.queue_maxsize)
        self.subscribers.add(q)
        self.start()
        return q

    def remove_subscriber(self, q: asyncio.Queue) -> None:
        self.subscribers.discard(q)
        if not self.subscribers and not self._stop_event.is_set():
            if self._idle_task is None or self._idle_task.done():
                self._idle_task = asyncio.create_task(self._idle_watchdog())

    async def _idle_watchdog(self) -> None:
        try:
            await asyncio.sleep(self.idle_grace)
            if not self.subscribers:
                await self.shutdown()
        except asyncio.CancelledError:
            pass

    async def _run_upstream(self) -> None:
        from miku.api import Credential
        from miku.api import live as b_live

        cred = appcred if isinstance(appcred, Credential) else None
        resolved_real_id = self._real_room_id
        while not self._stop_event.is_set():
            dm_client = None
            try:
                dm_client = b_live.LiveDanmaku(self.room_id, credential=cred, real_room_id=resolved_real_id)

                @dm_client.on("DANMU_MSG")
                def on_danmaku(event):
                    try:
                        info = event["data"]["info"]
                        self.broadcast({"user": info[2][1], "text": info[1]})
                    except Exception:
                        pass

                await dm_client.connect()
            except asyncio.CancelledError:
                break
            except Exception as e:
                print(f"[LiveChat] Connection error for room {self.room_id}: {e}")
            finally:
                if dm_client:
                    learned_id = getattr(dm_client, "_real_id", None)
                    if isinstance(learned_id, int) and not isinstance(learned_id, bool) and learned_id > 0:
                        resolved_real_id = learned_id
                        self._real_room_id = learned_id
                    try:
                        await dm_client.disconnect()
                    except Exception:
                        pass

            if not self._stop_event.is_set():
                try:
                    await asyncio.sleep(5)
                except asyncio.CancelledError:
                    break
                if not self._stop_event.is_set():
                    print(f"[LiveChat] Attempting reconnection for room {self.room_id}...")

    async def shutdown(self) -> None:
        self._stop_event.set()
        self.manager._remove_room(self.room_id, self)
        if self._idle_task is not None and not self._idle_task.done() and self._idle_task is not asyncio.current_task():
            self._idle_task.cancel()
        if self._conn_task is not None and not self._conn_task.done():
            self._conn_task.cancel()
            try:
                await asyncio.gather(self._conn_task, return_exceptions=True)
            except Exception:
                pass


async def _lookup_real_room_id(room_id: int) -> int | None:
    from miku.api import Credential
    from miku.api import live as b_live

    try:
        cred = appcred if isinstance(appcred, Credential) else None
        real_id = await b_live.LiveRoom(room_id, credential=cred).get_room_id()
        if isinstance(real_id, int) and real_id > 0:
            return real_id
    except Exception:
        pass
    return None


class LiveChatManager:
    """Registry of active LiveChatRoom instances keyed by canonical room_id."""

    def __init__(
        self,
        idle_grace: float = LIVE_CHAT_IDLE_GRACE,
        queue_maxsize: int = LIVE_CHAT_QUEUE_MAXSIZE,
        max_rooms: int | None = LIVE_CHAT_MAX_ROOMS,
        lookup_real_room_id=None,
    ):
        self.rooms: dict[int, LiveChatRoom] = {}
        self._canonical_ids: dict[int, int] = {}
        self._lookup_sf: SingleflightGroup[int | None] = SingleflightGroup()
        self.idle_grace = idle_grace
        self.queue_maxsize = queue_maxsize
        self.max_rooms = max_rooms
        self._lookup_real_room_id = lookup_real_room_id

    async def _resolve_room_id(self, room_id: int) -> int:
        room_id = int(room_id)
        cached = self._canonical_ids.get(room_id)
        if cached is not None:
            return cached
        existing = self.rooms.get(room_id)
        if existing is not None and not existing._stop_event.is_set():
            return room_id

        async def _do_lookup() -> int | None:
            lookup = self._lookup_real_room_id or _lookup_real_room_id
            try:
                async with asyncio.timeout(LIVE_CHAT_LOOKUP_TIMEOUT):
                    real_id = await lookup(room_id)
                if isinstance(real_id, int) and not isinstance(real_id, bool) and real_id > 0:
                    self._canonical_ids[room_id] = real_id
                    self._canonical_ids[real_id] = real_id
                    return real_id
            except Exception:
                pass
            return None

        real_id = await self._lookup_sf.do(room_id, _do_lookup)
        return real_id if real_id is not None else room_id

    async def subscribe(self, room_id: int) -> asyncio.Queue:
        canonical_id = await self._resolve_room_id(room_id)
        room = self.rooms.get(canonical_id)
        if room is None or room._stop_event.is_set():
            if self.max_rooms is not None:
                active_rooms = sum(1 for r in self.rooms.values() if not r._stop_event.is_set())
                if active_rooms >= self.max_rooms:
                    raise LiveChatCapacityError("Too many active live chat rooms")
            room = LiveChatRoom(
                canonical_id,
                manager=self,
                idle_grace=self.idle_grace,
                queue_maxsize=self.queue_maxsize,
                real_room_id=canonical_id if canonical_id in self._canonical_ids else None,
            )
            self.rooms[canonical_id] = room
        return room.add_subscriber()

    async def unsubscribe(self, room_id: int, queue: asyncio.Queue) -> None:
        canonical_id = self._canonical_ids.get(int(room_id), int(room_id))
        room = self.rooms.get(canonical_id) or self.rooms.get(int(room_id))
        if room is not None:
            room.remove_subscriber(queue)

    def _remove_room(self, room_id: int, room: LiveChatRoom) -> None:
        if self.rooms.get(room_id) is room:
            del self.rooms[room_id]
        stale_aliases = [alias for alias, cid in self._canonical_ids.items() if cid == room_id]
        for alias in stale_aliases:
            del self._canonical_ids[alias]

    async def shutdown_all(self) -> None:
        for room in list(self.rooms.values()):
            await room.shutdown()


live_chat_manager = LiveChatManager()


async def _live_chat_rate_key(req) -> str:
    """Per-IP bucket shared across all /live/chat/<room_id> rooms."""
    return f"{get_client_ip(req)}:live_chat"


@app.route("/live/chat/<int:room_id>")
@rate_limit(**RATE_LIMITS["strict"], key_func=_live_chat_rate_key)
async def live_chat_sse(room_id):
    slot = live_chat_slots.try_acquire(get_client_ip(request))
    if slot is None:
        return Response("Too Many Requests", status=429, headers={"Retry-After": "1"})

    async def event_stream():
        queue = None
        try:
            yield f"data: {pydantic_core.to_json({'user': 'SYSTEM', 'text': 'Chat connected'}).decode('utf-8')}\n\n"

            # Layer 1: Handshake gate — drop instant scanner/probe disconnects
            # before allocating room state or opening an upstream Bilibili WebSocket.
            if LIVE_CHAT_HANDSHAKE_DELAY > 0:
                await asyncio.sleep(LIVE_CHAT_HANDSHAKE_DELAY)

            # Layer 2: Subscribe to shared room multiplexer.
            try:
                queue = await live_chat_manager.subscribe(room_id)
            except LiveChatCapacityError:
                yield f"data: {pydantic_core.to_json({'user': 'SYSTEM', 'text': 'Chat capacity reached, please try again later'}).decode('utf-8')}\n\n"
                return

            while True:
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=LIVE_CHAT_HEARTBEAT_INTERVAL)
                    if isinstance(msg, str):
                        yield msg
                    else:
                        yield f"data: {pydantic_core.to_json(msg).decode('utf-8')}\n\n"
                except TimeoutError:
                    yield ": heartbeat\n\n"
        except asyncio.CancelledError, GeneratorExit:
            raise
        except Exception as e:
            print(f"[LiveChat] Unexpected error in event_stream for room {room_id}: {e}")
        finally:
            slot.release()
            if queue is not None:
                await asyncio.shield(live_chat_manager.unsubscribe(room_id, queue))

    gen = event_stream()
    weakref.finalize(gen, slot.release)
    return Response(
        gen,
        content_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "Transfer-Encoding": "chunked",
            "X-Accel-Buffering": "no",
        },
    )


_live_list_sf = SingleflightGroup()


@app.route("/live")
@rate_limit(**RATE_LIMITS["normal"])
async def live_list_view():
    try:
        page = max(int(request.args.get("i") or 1), 1)
    except TypeError, ValueError:
        page = 1
    cache_key = f"live:list:9:{page}"
    cache_ttl = cache_minutes("live_list_minutes", 2) * 60

    def _normalize_live_list(loaded):
        if not isinstance(loaded, dict):
            return {"list": [], "has_more": 0}
        if not isinstance(loaded.get("list"), list):
            return {**loaded, "list": []}
        return loaded

    try:
        data, cache_hit = await cached_singleflight_load(
            _live_list_sf,
            cache_key,
            cache_ttl,
            lambda: live_area.get_list_by_area(area_id=9, page=page),
            is_valid_cached=is_nonempty_list_payload,
            normalize_loaded=_normalize_live_list,
            cache_get_fn=cache_get,
            cache_get_stale_fn=cache_get_stale,
            cache_set_fn=cache_set,
        )

        rooms = []
        raw_list = data.get("list") if isinstance(data, dict) else None
        if not isinstance(raw_list, list):
            raw_list = []
        for item in raw_list:
            card = transformers.transform_live_card(item)
            if card:
                rooms.append(card)
        raw_has_more = data.get("has_more") if isinstance(data, dict) else None
        has_next = bool(raw_has_more) if raw_has_more is not None else bool(rooms)
        html = await render_template_with_theme("live_index.html", videos=rooms, page=page, has_next=has_next)
        return html_cache_response(html, cache_ttl, cache_hit)
    except Exception as e:
        import traceback

        traceback.print_exc()
        print(f"[ERROR] Live list error: {e}")
        return await render_template_with_theme(
            "error.html", status="Live list load failed", desc="Failed to fetch the live list. Please try again later."
        ), 500


def _resolve_prefer_hls(cookie_val: str | None) -> bool:
    normalized = (cookie_val or "").strip().lower()
    if normalized == "hls":
        return True
    if normalized == "mpegts":
        return False
    return bool(appconf["live"]["prefer_hls"])


def _pick_live_url(flv_url, hls_url, *, prefer_hls: bool | None = None):
    """Server-side live format policy: FLV first, HLS master fallback.

    Reversed when ``LIVE_PREFER_HLS`` is set or overridden by ``prefer_hls``.
    One format per room — the player never switches, so there is nothing to
    negotiate client-side.
    """
    use_hls = appconf["live"]["prefer_hls"] if prefer_hls is None else prefer_hls
    if use_hls:
        return hls_url or flv_url
    return flv_url or hls_url


def _live_fetchable_qualities(qn_list, default_qn):
    """Qualities worth resolving: all when logged in, default-only anonymously.

    Per-quality live ladders require login, so anonymous sessions only ever
    play the default entry — skip the extra (doomed, -400-risking) fetches.
    """
    valid_qn = [d for d in qn_list if isinstance(d, dict)] if isinstance(qn_list, list) else []
    if appcred and appcred.sessdata:
        return valid_qn
    print("[Live] Anonymous session: default quality only")
    return [d for d in valid_qn if d.get("qn") == default_qn] or valid_qn[:1]


def _assemble_codec_urls(codec) -> list[str]:
    urls: list[str] = []
    if not isinstance(codec, dict):
        return urls
    direct = codec.get("url")
    if isinstance(direct, str) and direct:
        urls.append(direct)
    base = codec.get("base_url") or ""
    infos = codec.get("url_info") or []
    if base and isinstance(infos, list):
        for entry in infos:
            if not isinstance(entry, dict):
                continue
            assembled = f"{entry.get('host', '')}{base}{entry.get('extra', '')}"
            if assembled:
                urls.append(assembled)
    if not urls and isinstance(base, str) and base:
        urls.append(base)
    return urls


def _get_live_cdn_route() -> str:
    live_conf = appconf.get("live") if isinstance(appconf, dict) else None
    if isinstance(live_conf, dict):
        return normalize_live_cdn_route(live_conf.get("cdn_route"))
    return "auto"


def _extract_streams(play_data) -> list:
    try:
        if isinstance(play_data, dict):
            node = play_data.get("play_url")
            if not isinstance(node, dict) or not node:
                playurl_info = play_data.get("playurl_info")
                playurl = playurl_info.get("playurl") if isinstance(playurl_info, dict) else None
                node = playurl if isinstance(playurl, dict) else {}
            streams = node.get("stream")
            if isinstance(streams, list) and streams:
                return streams
            top_streams = play_data.get("stream")
            if isinstance(top_streams, list):
                return top_streams
    except Exception:
        pass
    return []


def _extract_codec_ladder(fmt_obj) -> tuple[list[str], list[str]]:
    avc_urls: list[str] = []
    hevc_urls: list[str] = []
    if not isinstance(fmt_obj, dict):
        return avc_urls, hevc_urls
    codecs = fmt_obj.get("codec")
    if not isinstance(codecs, list):
        return avc_urls, hevc_urls
    for c in codecs:
        if not isinstance(c, dict):
            continue
        urls = _assemble_codec_urls(c)
        if not urls:
            continue
        if c.get("codec_name") == "avc":
            avc_urls.extend(urls)
        else:
            hevc_urls.extend(urls)
    return avc_urls, hevc_urls


def _extract_live_candidates(play_data, *, cdn_route: str | None = None) -> tuple[list[str], list[str]]:
    """Return (flv_candidates, hls_candidates) ordered with gotcha route synthesis."""
    flv_avc: list[str] = []
    flv_hevc: list[str] = []
    hls_raw: list[str] = []
    for s in _extract_streams(play_data):
        if not isinstance(s, dict):
            continue
        pname = s.get("protocol_name", "")
        formats = s.get("format")
        if not isinstance(formats, list):
            continue
        for f in formats:
            if not isinstance(f, dict):
                continue
            fname = f.get("format_name", "")
            if pname == "http_hls" and fname == "fmp4":
                mu = f.get("master_url")
                if isinstance(mu, str) and mu:
                    hls_raw.append(mu)
                hls_avc, hls_hevc = _extract_codec_ladder(f)
                hls_raw.extend(hls_avc or hls_hevc)
            elif pname == "http_stream" and fname == "flv":
                c_avc, c_hevc = _extract_codec_ladder(f)
                flv_avc.extend(c_avc)
                flv_hevc.extend(c_hevc)
    route = cdn_route if cdn_route is not None else _get_live_cdn_route()
    flv_cands = expand_live_url_candidates(flv_avc or flv_hevc, preferred_route=route)
    hls_cands = expand_live_url_candidates(hls_raw, preferred_route=route)
    return flv_cands, hls_cands


_live_room_sf: SingleflightGroup[dict] = SingleflightGroup(cancel_on_empty=False)


def _is_valid_live_room_payload(payload) -> bool:
    return (
        isinstance(payload, dict)
        and isinstance(payload.get("vinfo"), dict)
        and isinstance(payload.get("supported_src"), list)
        and bool(payload.get("supported_src"))
    )


async def _build_live_room_data(
    room_id: int, cache_key: str, *, prefer_hls: bool | None = None, check_cache: bool = True
) -> dict:
    """Fetch and assemble live room metadata and stream URLs (singleflight)."""
    use_hls = bool(appconf["live"]["prefer_hls"]) if prefer_hls is None else bool(prefer_hls)
    cdn_route = _get_live_cdn_route()
    if check_cache and LIVE_ROOM_CACHE_TTL > 0:
        cached = await cache_get(cache_key, LIVE_ROOM_CACHE_TTL)
        if _is_valid_live_room_payload(cached):
            return cached

    room = live.LiveRoom(room_id, credential=appcred)

    # Get basic room info first (getInfoByRoom, fallback to getRoomBaseInfo
    # when WBI/risk-control rejects the primary — PipePipe 1e330b87).
    try:
        info_data = await room.get_room_info()
    except Exception:
        info_data = await room.get_room_base_info()

    # Single DEFAULT request carries both ladders (PipePipe fetchLivePlaybackUrls).
    try:
        play_data = await room.get_room_play_info_v2()
    except Exception:
        fallback_attempts = (
            (
                (live.LiveProtocol.HLS, live.LiveFormat.FMP4),
                (live.LiveProtocol.FLV, live.LiveFormat.FLV),
            )
            if use_hls
            else (
                (live.LiveProtocol.FLV, live.LiveFormat.FLV),
                (live.LiveProtocol.HLS, live.LiveFormat.FMP4),
            )
        )
        try:
            play_data = await room.get_room_play_info_v2(
                live_protocol=fallback_attempts[0][0], live_format=fallback_attempts[0][1]
            )
        except Exception:
            play_data = await room.get_room_play_info_v2(
                live_protocol=fallback_attempts[1][0], live_format=fallback_attempts[1][1]
            )

    info = transformers.transform_live_room(info_data)
    _qn_node: dict = {}
    if isinstance(play_data, dict):
        play_url = play_data.get("play_url")
        if isinstance(play_url, dict) and isinstance(play_url.get("g_qn_desc"), list) and play_url.get("g_qn_desc"):
            _qn_node = play_url
        else:
            playurl_info = play_data.get("playurl_info")
            playurl = playurl_info.get("playurl") if isinstance(playurl_info, dict) else None
            if isinstance(playurl, dict):
                _qn_node = playurl
    raw_qn_desc = _qn_node.get("g_qn_desc")
    qn_list = ([d for d in raw_qn_desc if isinstance(d, dict)] if isinstance(raw_qn_desc, list) else []) or [
        {"qn": 0, "desc": "Default"}
    ]

    # Reuse the initial (qn=10000) response for the default quality instead
    # of refetching it: Bilibili -400s rapid parallel getRoomPlayInfo calls
    # from one IP, so per-QN URLs are fetched sequentially below.
    _default_flv_cands, _default_hls_cands = _extract_live_candidates(play_data, cdn_route=cdn_route)
    _default_flv = _default_flv_cands[0] if _default_flv_cands else None
    _default_hls = _default_hls_cands[0] if _default_hls_cands else None
    _default_url = _pick_live_url(_default_flv, _default_hls, prefer_hls=use_hls)
    _default_qn = live.ScreenResolution.ORIGINAL.value
    live_format: str | None = None
    supported_src = []
    default_stream_url: str | None = _default_url
    default_backups: list[str] = []
    if _default_url:
        live_format = "hls" if _default_hls and _default_url == _default_hls else "flv"
        default_cands = _default_hls_cands if live_format == "hls" else _default_flv_cands
        default_backups = default_cands[1:]
        print(f"[Live] Default room {room_id} QN {_default_qn}: {_default_url[:50]}...")
        if default_backups:
            await _cache_live_quality(
                room_id,
                _default_qn,
                _default_url,
                _default_url,
                live_format=live_format,
                backup_urls=default_backups,
                default_backup_urls=default_backups,
            )
        else:
            await _cache_live_quality(room_id, _default_qn, _default_url, _default_url, live_format=live_format)
        _default_desc = next((d.get("desc", "Default") for d in qn_list if d.get("qn") == _default_qn), "Default")
        supported_src.append({"quality": _default_qn, "new_description": _default_desc})

    async def get_and_cache_qn(qn_val, qn_name):
        nonlocal live_format, default_backups, default_stream_url
        try:
            wrapped_qn = type("QN", (), {"value": qn_val})()
            try:
                q_data = await room.get_room_play_info_v2(live_qn=wrapped_qn)
            except Exception:
                q_data = await room.get_room_play_info_v2(
                    live_protocol=live.LiveProtocol.FLV,
                    live_format=live.LiveFormat.FLV,
                    live_qn=wrapped_qn,
                )
            flv_cands, hls_cands = _extract_live_candidates(q_data, cdn_route=cdn_route)
            flv_url = flv_cands[0] if flv_cands else None
            hls_master = hls_cands[0] if hls_cands else None
            if live_format == "hls":
                cands = hls_cands
            elif live_format == "flv":
                cands = flv_cands
            else:
                picked = _pick_live_url(flv_url, hls_master, prefer_hls=use_hls)
                cands = hls_cands if hls_master and picked == hls_master else flv_cands

            if not cands and live_format in (None, "hls"):
                q_data = await room.get_room_play_info_v2(
                    live_protocol=live.LiveProtocol.HLS, live_format=live.LiveFormat.FMP4, live_qn=wrapped_qn
                )
                _, hls_cands = _extract_live_candidates(q_data, cdn_route=cdn_route)
                hls_master = hls_cands[0] if hls_cands else None
                cands = hls_cands

            if cands:
                url = cands[0]
                q_backups = cands[1:]
                if live_format is None:
                    live_format = "hls" if hls_master and url == hls_master else "flv"
                print(f"[Live] Cached room {room_id} QN {qn_val}: {url[:50]}...")
                default_url = default_stream_url or url
                if default_stream_url is None:
                    default_stream_url = url
                    default_backups = q_backups
                if q_backups or default_backups:
                    await _cache_live_quality(
                        room_id,
                        qn_val,
                        url,
                        default_url,
                        live_format=live_format,
                        backup_urls=q_backups,
                        default_backup_urls=default_backups,
                    )
                else:
                    await _cache_live_quality(room_id, qn_val, url, default_url, live_format=live_format)
                return {"quality": qn_val, "new_description": qn_name}
        except Exception as e:
            print(f"[Live] Error fetching QN {qn_val} for {room_id}: {e}")
        return None

    # Sequential, not parallel: Bilibili answers one getRoomPlayInfo fine
    # but -400s a burst of them (even qn=10000, which just succeeded).
    # Anonymous sessions only resolve the default quality (see helper).
    for d in _live_fetchable_qualities(qn_list, _default_qn):
        qn_val, qn_name = d.get("qn"), d.get("desc", "")
        if qn_val == _default_qn and _default_url:
            continue  # already resolved from the initial response
        try:
            await asyncio.sleep(0.4)
            r = await get_and_cache_qn(qn_val, qn_name)
        except Exception as e:
            print(f"[Live] Error fetching QN {qn_val} for {room_id}: {e}")
            r = None
        if r:
            supported_src.append(r)

    if supported_src and default_stream_url:
        # Default entry is first; keep the default key in sync.
        try:
            await _cache_live_default(room_id, default_stream_url, default_backups, live_format=live_format)
        except Exception:
            pass
    elif not supported_src:
        # Final desperate fallback
        try:
            fb_info = await room.get_room_play_url()
            if "durl" in fb_info and fb_info["durl"]:
                durl_urls = [item["url"] for item in fb_info["durl"] if isinstance(item, dict) and item.get("url")]
                fb_cands = expand_live_url_candidates(durl_urls, preferred_route=cdn_route)
                if fb_cands:
                    u = fb_cands[0]
                    live_format = "flv"
                    await _cache_live_default(room_id, u, fb_cands[1:], live_format=live_format)
                    supported_src = [{"quality": "default", "new_description": "Default"}]
        except Exception:
            pass

    vinfo = {
        "title": info["title"],
        "desc": info["description"],
        "pic": info["pic"],
        "owner": {"name": info["uname"], "mid": info["uid"], "face": info["face"]},
        "stat": {"view": info["online"], "like": 0, "coin": 0, "favorite": 0, "share": 0},
        "pubdate": info["start_time"],
        "bvid": str(room_id),
        "tid": 0,
        "tname": info["area_name"],
    }
    payload = {
        "vinfo": vinfo,
        "supported_src": supported_src,
        "live_format": live_format or "flv",
    }
    if LIVE_ROOM_CACHE_TTL > 0 and supported_src:
        await cache_set(cache_key, payload, LIVE_ROOM_CACHE_TTL)
    return payload


def _sanitize_supported_src(sources: list) -> list[dict]:
    return [{k: v for k, v in item.items() if k != "url"} if isinstance(item, dict) else item for item in sources]


@app.route("/live/<int:room_id>")
@rate_limit(**RATE_LIMITS["normal"])
async def live_room_view(room_id):
    try:
        prefer_hls = _resolve_prefer_hls(request.cookies.get("live_backend"))
        cache_key = f"live:room:{room_id}:{'hls' if prefer_hls else 'flv'}"
        cache_hit = False
        room_data = None
        if LIVE_ROOM_CACHE_TTL > 0:
            cached = await cache_get(cache_key, LIVE_ROOM_CACHE_TTL)
            if _is_valid_live_room_payload(cached):
                room_data = cached
                cache_hit = True

        if room_data is None:
            inflight_key = (room_id, prefer_hls)
            room_data = await _live_room_sf.do(
                inflight_key,
                lambda: _build_live_room_data(room_id, cache_key, prefer_hls=prefer_hls, check_cache=False),
            )

        html = await render_template_with_theme(
            "video.html",
            vid=str(room_id),
            vinfo=room_data["vinfo"],
            vcomments={"page": {"count": 0}, "replies": []},
            vrelated=[],
            keywords="",
            supported_src=_sanitize_supported_src(room_data["supported_src"]),
            ato=False,
            idx=0,
            vset=[],
            is_live=True,
            live_format=room_data.get("live_format", "flv"),
        )
        return html_cache_response(html, LIVE_ROOM_CACHE_TTL, cache_hit)
    except Exception as e:
        import traceback

        traceback.print_exc()
        print(f"[ERROR] Live room error: {e}")
        return await render_template_with_theme(
            "error.html",
            status="Live load failed",
            desc="Failed to load the live room. Please check your network or try again later.",
        ), 500
