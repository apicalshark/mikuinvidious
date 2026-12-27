# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Bilibili live module.

Minimal drop-in for ``bilibili_api.live`` + ``bilibili_api.live_area`` covering
LiveRoom (get_room_info, get_room_play_info_v2, get_room_play_url),
LiveDanmaku (SSE chat via WebSocket), and live_area.get_list_by_area.
"""

import asyncio
import json
import logging
import re
import struct
from enum import Enum
from urllib.parse import urlsplit, urlunsplit

import aiohttp
import brotli
from aiohttp_socks import ProxyConnector

from miku.core.coercion import coerce_int

from .client import (
    HEADERS,
    Api,
    _get_anonymous_cookies,
    build_chrome_headers,
    request_settings,
)
from .credential import Credential
from .exceptions import ResponseCodeException

__all__ = [
    "LiveRoom",
    "LiveDanmaku",
    "ScreenResolution",
    "LiveProtocol",
    "LiveFormat",
    "LiveCodec",
]


class ScreenResolution(Enum):
    FOUR_K = 20000
    ORIGINAL = 10000
    BLU_RAY_DOLBY = 401
    BLU_RAY = 400
    ULTRA_HD = 250
    HD = 150
    FLUENCY = 80


class LiveProtocol(Enum):
    FLV = 0
    HLS = 1
    DEFAULT = "0,1"


class LiveFormat(Enum):
    FLV = 0
    TS = 1
    FMP4 = 2
    HLS = "1,2"
    DEFAULT = "0,1,2"


class LiveCodec(Enum):
    AVC = 0
    HEVC = 1
    DEFAULT = "0,1"


# getInfoByRoom started enforcing WBI signing + browser TLS fingerprint in
# Aug 2026 (Bilibili's web client sends wbiSign({room_id, web_location}));
# unsigned httpx requests now get -352 risk control. Same curl_cffi Chrome
# impersonation pattern as search.py / comment.py. Sep 2026 probe: full
# ordered Chrome headers (not just TLS impersonation) are what clears -352.
_LIVE_ORIGIN = "https://live.bilibili.com"


class LiveRoom:
    def __init__(self, room_display_id, credential=None, *, real_room_id: int | None = None):
        self.room_display_id = room_display_id
        self.credential = credential if credential is not None else Credential()
        self._real_id = (
            real_room_id
            if isinstance(real_room_id, int) and not isinstance(real_room_id, bool) and real_room_id > 0
            else None
        )

    def _live_headers(self) -> dict:
        """Browser-exact headers for live pages (origin + room referer)."""
        return build_chrome_headers(origin=_LIVE_ORIGIN, referer=f"{_LIVE_ORIGIN}/{self.room_display_id}")

    async def get_room_play_info(self) -> dict:
        params = {"room_id": self.room_display_id}
        api = {
            "url": "https://api.live.bilibili.com/xlive/web-room/v1/index/getRoomPlayInfo",
            "method": "GET",
            "verify": False,
            "headers": self._live_headers(),
            "curl": True,
        }
        resp = await Api(**api, credential=self.credential).update_params(**params).result
        if not isinstance(resp, dict):
            return {}
        room_id = resp.get("room_id")
        if isinstance(room_id, int) and not isinstance(room_id, bool) and room_id > 0:
            self._real_id = room_id
        return resp

    async def get_room_id(self) -> int:
        if self._real_id is None:
            await self.get_room_play_info()
        return self._real_id

    async def get_danmu_info(self, use_credential: bool = False) -> dict:
        room_id = await self.get_room_id()
        if not isinstance(room_id, int) or isinstance(room_id, bool) or room_id <= 0:
            return {}
        params = {"id": room_id, "type": 0, "web_location": "444.8"}
        api = {
            "url": "https://api.live.bilibili.com/xlive/web-room/v1/index/getDanmuInfo",
            "method": "GET",
            "verify": False,
            "wbi": True,
            "headers": self._live_headers(),
            "curl": True,
            "use_credential": bool(use_credential),
        }
        return await Api(**api, credential=self.credential).update_params(**params).result

    async def get_room_info(self) -> dict:
        # WBI-signed via curl_cffi: Bilibili's web client calls this endpoint
        # as wbiSign({room_id, web_location: "444.8"}); anything else gets -352.
        # Referer is the room page itself, matching the browser call.
        params = {"room_id": self.room_display_id, "web_location": "444.8"}
        api = {
            "url": "https://api.live.bilibili.com/xlive/web-room/v1/index/getInfoByRoom",
            "method": "GET",
            "verify": False,
            "wbi": True,
            "headers": self._live_headers(),
            "curl": True,
            "send_cookies": False,
            "timeout": 10.0,
        }
        return await Api(**api, credential=self.credential).update_params(**params).result

    async def get_room_base_info(self) -> dict:
        """Fallback room metadata via getRoomBaseInfo (PipePipe 1e330b87).

        Uses ``by_room_ids`` instead of the WBI ``getInfoByRoom`` path, so a
        ``-352``/``412`` on the primary endpoint does not kill the live page.
        Returns the per-room dict (raises ResponseCodeException on error).
        """
        params = {"room_ids": self.room_display_id, "req_biz": "web_room_componet"}
        api = {
            "url": "https://api.live.bilibili.com/xlive/web-room/v1/index/getRoomBaseInfo",
            "method": "GET",
            "verify": False,
            "wbi": False,
            "headers": self._live_headers(),
            "curl": True,
            "send_cookies": False,
            "timeout": 10.0,
        }
        data = await Api(**api, credential=self.credential).update_params(**params).result
        rooms = data.get("by_room_ids") if isinstance(data, dict) else None
        room = None
        if isinstance(rooms, dict):
            room = rooms.get(str(self.room_display_id))
            if room is None:
                try:
                    room = rooms.get(int(str(self.room_display_id)))
                except TypeError, ValueError:
                    room = None
            if not room and len(rooms) == 1:
                room = next(iter(rooms.values()))
        if not room:
            raise ResponseCodeException(-1, "Failed to get live room info")
        return room

    async def get_room_play_url(self, screen_resolution=ScreenResolution.ORIGINAL) -> dict:
        if isinstance(screen_resolution, ScreenResolution):
            qn = screen_resolution.value
        else:
            qn = screen_resolution
        params = {
            "cid": self.room_display_id,
            "platform": "web",
            "qn": qn,
            "https_url_req": "1",
            "ptype": "16",
        }
        api = {
            "url": "https://api.live.bilibili.com/xlive/web-room/v1/playUrl/playUrl",
            "method": "GET",
            "verify": False,
            "headers": self._live_headers(),
            "curl": True,
            "use_credential": True,
        }
        return await Api(**api, credential=self.credential).update_params(**params).result

    async def get_room_play_info_v2(
        self,
        live_protocol=LiveProtocol.DEFAULT,
        live_format=LiveFormat.DEFAULT,
        live_codec=LiveCodec.DEFAULT,
        live_qn=ScreenResolution.ORIGINAL,
    ) -> dict:
        def _v(e, default):
            # Accepts real Enums (.value), the dynamic QN wrapper views.py
            # builds (has .value but is not an Enum), raw ints, and None.
            if isinstance(e, Enum):
                return e.value
            if e is None:
                return default
            return getattr(e, "value", e)

        params = {
            "room_id": self.room_display_id,
            "platform": "web",
            "ptype": "16",
            "protocol": _v(live_protocol, LiveProtocol.DEFAULT.value),
            "format": _v(live_format, LiveFormat.DEFAULT.value),
            "codec": _v(live_codec, LiveCodec.DEFAULT.value),
            "qn": _v(live_qn, ScreenResolution.ORIGINAL.value),
        }
        api = {
            "url": "https://api.live.bilibili.com/xlive/web-room/v2/index/getRoomPlayInfo",
            "method": "GET",
            "verify": False,
            "headers": self._live_headers(),
            "curl": True,
            "use_credential": True,
        }
        return await Api(**api, credential=self.credential).update_params(**params).result


def _base_headers():
    return dict(HEADERS)


def _normalize_live_proxy_url(proxy_url: str) -> tuple[str, bool]:
    parsed = urlsplit(proxy_url)
    scheme = parsed.scheme.lower()
    rdns = False
    if scheme in ("socks5", "socks5h"):
        scheme = "socks5"
        rdns = True
    elif scheme in ("socks4", "socks4a"):
        scheme = "socks4"
        rdns = True

    netloc = parsed.netloc
    if scheme in ("socks5", "socks4") and parsed.hostname and parsed.port is None:
        userinfo, sep, hostport = netloc.rpartition("@")
        host = hostport.rstrip(":") if not hostport.endswith("]") else hostport
        netloc = f"{userinfo}{sep}{host}:1080"

    return urlunsplit((scheme, netloc, parsed.path, parsed.query, parsed.fragment)), rdns


def _build_live_connector(proxy_url: str | None) -> aiohttp.BaseConnector:
    if not proxy_url:
        return aiohttp.TCPConnector(limit=10)
    normalized, rdns = _normalize_live_proxy_url(proxy_url)
    if rdns:
        return ProxyConnector.from_url(normalized, rdns=True, limit=10)
    return ProxyConnector.from_url(normalized, limit=10)


class LiveDanmaku:
    """WebSocket realtime danmaku for a live room.

    Exposes the subset of the bilibili_api.LiveDanmaku interface used by
    MikuInvidious: ``@client.on("DANMU_MSG")``, ``await client.connect()`` and
    ``await client.disconnect()``. Handlers receive ``event`` with the same
    shape as bilibili_api (``event["data"]["info"]``).
    """

    PROTOCOL_VERSION_RAW_JSON = 0
    PROTOCOL_VERSION_HEARTBEAT = 1
    PROTOCOL_VERSION_BROTLI_JSON = 3

    DATAPACK_TYPE_HEARTBEAT = 2
    DATAPACK_TYPE_HEARTBEAT_RESPONSE = 3
    DATAPACK_TYPE_NOTICE = 5
    DATAPACK_TYPE_VERIFY = 7
    DATAPACK_TYPE_VERIFY_SUCCESS_RESPONSE = 8

    def __init__(
        self,
        room_display_id,
        credential=None,
        max_retry=5,
        retry_after=1.0,
        real_room_id: int | None = None,
        use_credential: bool = False,
    ):
        self.room_display_id = room_display_id
        self.credential = credential if credential is not None else Credential()
        self.use_credential = bool(use_credential)
        self.max_retry = max_retry
        self.retry_after = retry_after
        self._handlers = {}
        self._tasks = set()
        self._ws = None
        self._session = None
        self._connector = None
        self._heartbeat_task = None
        self._real_id = (
            real_room_id
            if isinstance(real_room_id, int) and not isinstance(real_room_id, bool) and real_room_id > 0
            else None
        )
        self.err_reason = ""
        self.logger = logging.getLogger(f"LiveDanmaku_{room_display_id}")

    def on(self, event_name: str):
        name = event_name.upper()
        if name not in self._handlers:
            self._handlers[name] = []

        def decorator(func):
            self._handlers[name].append(func)
            return func

        return decorator

    def _on_task_done(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            self.logger.error("live danmaku handler task failed", exc_info=exc)

    def dispatch(self, name: str, *args, **kwargs):
        name = name.upper()
        for handler in self._handlers.get(name, []):
            try:
                result = handler(*args, **kwargs)
            except Exception:
                self.logger.exception("live danmaku handler failed")
                continue
            if asyncio.iscoroutine(result):
                task = asyncio.create_task(result)
                self._tasks.add(task)
                task.add_done_callback(self._on_task_done)

    async def _close_active_ws(self) -> None:
        heartbeat_task = self._heartbeat_task
        self._heartbeat_task = None
        if heartbeat_task is not None:
            heartbeat_task.cancel()
            await asyncio.gather(heartbeat_task, return_exceptions=True)

        ws = self._ws
        self._ws = None
        if ws is not None:
            try:
                await ws.close()
            except Exception:
                pass

    async def connect(self) -> None:
        room = LiveRoom(self.room_display_id, credential=self.credential, real_room_id=self._real_id)
        self._real_id = await room.get_room_id()
        if not isinstance(self._real_id, int) or isinstance(self._real_id, bool) or self._real_id <= 0:
            self.err_reason = "Invalid live room ID"
            return
        conf = await room.get_danmu_info(use_credential=self.use_credential)
        if not isinstance(conf, dict) or not isinstance(conf.get("token"), str):
            self.err_reason = "Invalid live danmaku configuration"
            return
        token = conf["token"]
        raw_hosts = conf.get("host_list")
        if not isinstance(raw_hosts, list):
            self.err_reason = "No live danmaku hosts available"
            return
        hosts: list[tuple[str, int]] = []
        for entry in raw_hosts:
            if not isinstance(entry, dict):
                continue
            host_name = entry.get("host")
            wss_port = entry.get("wss_port")
            if (
                isinstance(host_name, str)
                and host_name
                and isinstance(wss_port, int)
                and not isinstance(wss_port, bool)
                and 1 <= wss_port <= 65535
            ):
                hosts.append((host_name, wss_port))
        if not hosts:
            self.err_reason = "No live danmaku hosts available"
            return

        head = _base_headers()
        if self.use_credential:
            uid = coerce_int(getattr(self.credential, "dedeuserid", 0), 0, min_value=0)
            buvid = self.credential.buvid3 if self.credential.has_buvid3() else ""
        else:
            uid = 0
            try:
                anon_cookies = await _get_anonymous_cookies()
                buvid = str((anon_cookies or {}).get("buvid3") or "")
            except Exception:
                buvid = ""
        verify = json.dumps(
            {
                "uid": uid,
                "roomid": self._real_id,
                "protover": 3,
                "platform": "web",
                "type": 2,
                "buvid": buvid,
                "key": token,
            },
            separators=(",", ":"),
        ).encode()

        max_retries = max(0, int(self.max_retry)) if not isinstance(self.max_retry, bool) else 0
        total_rounds = max_retries + 1
        timeout = aiohttp.ClientTimeout(sock_connect=10.0, sock_read=15.0)
        ws_timeout = aiohttp.ClientWSTimeout(ws_receive=70.0, ws_close=10.0)

        proxy_url = getattr(self.credential, "proxy", None) or request_settings.get_proxy() or None
        ok = False
        try:
            self._connector = _build_live_connector(proxy_url)
            self._session = aiohttp.ClientSession(
                connector=self._connector,
                headers=head,
                timeout=timeout,
                trust_env=False,
            )
            for attempt in range(total_rounds):
                for host_name, wss_port in hosts:
                    uri = f"wss://{host_name}:{wss_port}/sub"
                    try:
                        self._ws = await self._session.ws_connect(uri, timeout=ws_timeout)
                        await self._ws.send_bytes(
                            self._pack(verify, self.PROTOCOL_VERSION_HEARTBEAT, self.DATAPACK_TYPE_VERIFY)
                        )
                        self._heartbeat_task = asyncio.create_task(self._heartbeat())
                        await self._recv_loop()
                        ok = True
                        break
                    except asyncio.CancelledError:
                        raise
                    except Exception as e:
                        self.err_reason = str(e)
                        self.logger.warning(f"live danmaku connect failed: {uri}: {e}")
                        await self._close_active_ws()
                if ok:
                    break
                if attempt < total_rounds - 1 and self.retry_after > 0:
                    await asyncio.sleep(self.retry_after)
        finally:
            # recv_loop exits when the connection closes; setup failures and
            # cancellation must stop the heartbeat and release all resources.
            await self._cleanup()

        if not ok and self._ws is None:
            self.err_reason = self.err_reason or "Unable to connect to live danmaku server"

    async def _recv_loop(self) -> None:
        while True:
            msg = await self._ws.receive()
            if msg.type in (
                aiohttp.WSMsgType.CLOSE,
                aiohttp.WSMsgType.CLOSING,
                aiohttp.WSMsgType.CLOSED,
                aiohttp.WSMsgType.ERROR,
            ):
                break
            if msg.type == aiohttp.WSMsgType.BINARY:
                data = msg.data
                if isinstance(data, (bytes, bytearray)):
                    await self._handle_data(bytes(data))

    async def _heartbeat(self) -> None:
        heartbeat = self._pack(b"[object Object]", self.PROTOCOL_VERSION_HEARTBEAT, self.DATAPACK_TYPE_HEARTBEAT)
        while True:
            try:
                if self._ws is None:
                    break
                await asyncio.wait_for(self._ws.send_bytes(heartbeat), timeout=10.0)
            except asyncio.CancelledError:
                raise
            except Exception:
                ws = self._ws
                if ws is not None and not getattr(ws, "closed", False):
                    try:
                        await ws.close()
                    except Exception:
                        pass
                break
            await asyncio.sleep(30)

    _RAW_CMD_RE = re.compile(rb'^\s*\{\s*"cmd"\s*:\s*"([^"\\]+)"\s*[,}]')

    async def _handle_data(self, data: bytes) -> None:
        active_events = frozenset(name for name, handlers in self._handlers.items() if handlers)
        if not active_events:
            return
        has_all_handlers = "ALL" in active_events
        allowed_events = None if has_all_handlers else active_events
        if len(data) >= 16 and struct.unpack(">H", data[6:8])[0] == self.PROTOCOL_VERSION_BROTLI_JSON:
            infos = await asyncio.to_thread(self._unpack, data, allowed_events=allowed_events)
        else:
            infos = self._unpack(data, allowed_events=allowed_events)
        for info in infos:
            payload = info.get("data")
            if info.get("datapack_type") == self.DATAPACK_TYPE_NOTICE and isinstance(payload, dict):
                cmd = payload.get("cmd")
                if not isinstance(cmd, str) or not cmd:
                    continue
                if "DANMU_MSG" in cmd:
                    event_name = "DANMU_MSG"
                    payload["cmd"] = "DANMU_MSG"
                else:
                    event_name = cmd
                if event_name.upper() in active_events:
                    self.dispatch(
                        event_name,
                        {
                            "room_display_id": self.room_display_id,
                            "room_real_id": self._real_id,
                            "type": event_name,
                            "data": payload,
                        },
                    )
                if has_all_handlers:
                    self.dispatch("ALL", info)

    @staticmethod
    def _pack(data: bytes, protocol_version: int, datapack_type: int) -> bytes:
        body = bytearray()
        body += struct.pack(">H", 16)
        body += struct.pack(">H", protocol_version)
        body += struct.pack(">I", datapack_type)
        body += struct.pack(">I", 1)
        body += data
        body = struct.pack(">I", len(body) + 4) + body
        return bytes(body)

    @staticmethod
    def _iter_packets(content: bytes):
        offset = 0
        while offset + 16 <= len(content):
            inner = struct.unpack(">IHHII", content[offset : offset + 16])
            length = inner[0]
            if length <= 16 or offset + length > len(content):
                return
            yield inner, content[offset + 16 : offset + length]
            offset += length

    def _unpack(self, data: bytes, *, allowed_events: frozenset[str] | None = None) -> list:
        ret = []
        if len(data) < 16:
            return ret
        header = struct.unpack(">IHHII", data[:16])
        if header[2] == self.PROTOCOL_VERSION_HEARTBEAT and header[3] == self.DATAPACK_TYPE_HEARTBEAT_RESPONSE:
            if allowed_events is not None:
                return ret
            view = struct.unpack(">I", data[16:20])[0] if len(data) >= 20 else 0
            ret.append({"protocol_version": header[2], "datapack_type": header[3], "data": {"view": view}})
            return ret

        content = data
        if header[2] == self.PROTOCOL_VERSION_BROTLI_JSON:
            try:
                content = brotli.decompress(data[16:])
            except Exception:
                content = data[16:]

        for inner, chunk in self._iter_packets(content):
            datapack_type = inner[3]
            if allowed_events is not None:
                if datapack_type != self.DATAPACK_TYPE_NOTICE:
                    continue
                cmd_match = self._RAW_CMD_RE.match(chunk)
                if cmd_match is not None:
                    raw_cmd = cmd_match.group(1)
                    if raw_cmd.isascii():
                        cmd_str = raw_cmd.decode("ascii")
                        norm_cmd = "DANMU_MSG" if "DANMU_MSG" in cmd_str else cmd_str.upper()
                        if norm_cmd not in allowed_events:
                            continue
            recv = {"protocol_version": inner[2], "datapack_type": datapack_type, "data": None}
            if datapack_type == self.DATAPACK_TYPE_HEARTBEAT_RESPONSE:
                if len(chunk) < 4:
                    break
                recv["data"] = {"view": struct.unpack(">I", chunk[:4])[0]}
            else:
                try:
                    recv["data"] = json.loads(chunk.decode("utf-8", errors="ignore"))
                except Exception:
                    recv["data"] = None
            ret.append(recv)
        return ret

    async def disconnect(self) -> None:
        if self._heartbeat_task is not None:
            self._heartbeat_task.cancel()
        if self._ws:
            try:
                await self._ws.close()
            except Exception:
                pass
        await self._cleanup()

    async def _cleanup(self) -> None:
        heartbeat_task = self._heartbeat_task
        self._heartbeat_task = None
        if heartbeat_task is not None:
            heartbeat_task.cancel()
            await asyncio.gather(heartbeat_task, return_exceptions=True)

        session = self._session
        self._session = None
        if session:
            try:
                await session.close()
            except Exception:
                pass
        connector = self._connector
        self._connector = None
        if connector:
            try:
                await connector.close()
            except Exception:
                pass
        self._ws = None
        for task in list(self._tasks):
            if not task.done():
                task.cancel()
        self._tasks.clear()
