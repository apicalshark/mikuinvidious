# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import contextlib
import re
import struct
import time
from collections import deque
from urllib.parse import urljoin, urlparse, urlsplit, urlunparse

from miku.state import Network

MAX_LIVE_REDIRECTS = 3
LIVE_CDN_ROUTES = ("ov", "ovb", "cn", "cnb")
_GOTCHA_HOST_RE = re.compile(r"^((?:[a-z0-9]+--)?)(ov|cn)-gotcha(\d+)(b?)(\.bilivideo\.(?:com|cn))$")
_VIDEO_SEQ_HEADER_MARKERS = (
    b"\x17\x00\x00\x00\x00",
    b"\x1c\x00\x00\x00\x00",
    b"\x90hvc1",
    b"\x90av01",
    b"\x90avc1",
)


def normalize_live_cdn_route(route: str | None) -> str:
    val = (route or "auto").strip().lower()
    if val in LIVE_CDN_ROUTES:
        return val
    return "auto"


def has_gotcha_backups(url: str) -> bool:
    """Return True iff *url* matches a gotcha live host eligible for route synthesis."""
    if not url or not isinstance(url, str):
        return False
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https") or parsed.username or parsed.password:
        return False
    host = (parsed.hostname or "").lower()
    if not _GOTCHA_HOST_RE.match(host):
        return False
    try:
        _ = parsed.port
    except ValueError:
        return False
    return True


def synthesize_gotcha_urls(url: str, *, preferred_route: str | None = None) -> list[str]:
    """Return gotcha route variants (ov/ovb/cn/cnb) for a cluster-bound live URL."""
    if not url or not isinstance(url, str):
        return []
    try:
        parsed = urlparse(url)
    except ValueError:
        return []
    if parsed.scheme not in ("http", "https") or parsed.username or parsed.password:
        return []
    host = (parsed.hostname or "").lower()
    m = _GOTCHA_HOST_RE.match(host)
    if not m:
        return []
    prefix, _region, cluster, _b_flag, suffix = m.groups()
    route = normalize_live_cdn_route(preferred_route)
    if route in LIVE_CDN_ROUTES:
        route_order = (route, *(r for r in LIVE_CDN_ROUTES if r != route))
    else:
        route_order = LIVE_CDN_ROUTES
    try:
        port = parsed.port
    except ValueError:
        return []
    variants: list[str] = []
    for r in route_order:
        region_part = "cn" if r.startswith("cn") else "ov"
        b_part = "b" if r.endswith("b") else ""
        new_host = f"{prefix}{region_part}-gotcha{cluster}{b_part}{suffix}"
        netloc = f"{new_host}:{port}" if port else new_host
        variants.append(urlunparse(parsed._replace(netloc=netloc)))
    return variants


def expand_live_url_candidates(
    urls: list[str] | tuple[str, ...],
    *,
    preferred_route: str | None = None,
) -> list[str]:
    """Build ordered, deduplicated [primary, *backups] from raw live URLs and gotcha synthesis."""
    route = normalize_live_cdn_route(preferred_route)
    cleaned: list[str] = []
    seen: set[str] = set()
    for u in urls:
        if isinstance(u, str) and u and u not in seen:
            seen.add(u)
            cleaned.append(u)
    if not cleaned:
        return []

    ordered: list[str] = []
    out_seen: set[str] = set()

    def _add(cand: str) -> None:
        if cand and cand not in out_seen:
            out_seen.add(cand)
            ordered.append(cand)

    if route in LIVE_CDN_ROUTES:
        for u in cleaned:
            variants = synthesize_gotcha_urls(u, preferred_route=route)
            _add(variants[0] if variants else u)
        for u in cleaned:
            _add(u)
            for v in synthesize_gotcha_urls(u, preferred_route=route):
                _add(v)
    else:
        for u in cleaned:
            _add(u)
        for u in cleaned:
            for v in synthesize_gotcha_urls(u, preferred_route="auto"):
                _add(v)

    return ordered


class LiveStream:
    MAX_CLIENT_OVERFLOWS = 3
    FLV_HEADER_SCAN_LIMIT = 256 * 1024
    MAX_FLV_TAG_BYTES = 4 * 1024 * 1024
    CHUNK_READ_SIZE = 16384
    CHUNK_READ_TIMEOUT = 5.0
    CHUNK_BUFFER_MAXLEN = 1024
    CHUNK_BUFFER_MAX_BYTES = 1536 * 1024
    CLIENT_QUEUE_HEADROOM = 64
    CLIENT_QUEUE_MAXLEN = CHUNK_BUFFER_MAXLEN + 4 + CLIENT_QUEUE_HEADROOM

    def __init__(self, url, headers, cookies, backup_urls=None, *, on_client_added=None, on_client_removed=None):
        self.url = url
        self.headers = headers
        self.cookies = cookies
        self._on_client_added = on_client_added
        self._on_client_removed = on_client_removed
        self._candidates: list[str] = []
        seen: set[str] = set()
        for candidate in (url, *(backup_urls or ())):
            if isinstance(candidate, str) and candidate and candidate not in seen:
                seen.add(candidate)
                self._candidates.append(candidate)
        self._dead_urls: set[str] = set()
        self._blocked_urls: set[str] = set()
        self._has_connected_once = False
        self.clients = {}  # client_id -> Queue
        self._client_overflows: dict[str, int] = {}
        self._client_prev_qsize: dict[str, int] = {}
        self.chunk_buffer = deque()
        self._chunk_buffer_bytes = 0
        self._flv_scan_bytes = 0
        self._flv_scan_buf = bytearray()
        self._flv_mode = "init"
        self._flv_parse_buf = bytearray()
        self.flv_header = b""
        self.metadata_tag = b""
        self.video_seq_header = b""
        self.audio_seq_header = b""
        self.is_running = False
        self.task = None
        self.status_code = None
        self.header_ready = asyncio.Event()
        self.client_joined = asyncio.Event()

    def _next_candidate(self) -> str | None:
        for candidate in self._candidates:
            if candidate not in self._dead_urls and candidate not in self._blocked_urls:
                return candidate
        return None

    def _extend_backups(self, backup_urls) -> None:
        if not backup_urls:
            return
        existing = set(self._candidates)
        for candidate in backup_urls:
            if isinstance(candidate, str) and candidate and candidate not in existing:
                existing.add(candidate)
                self._candidates.append(candidate)

    async def start(self):
        if self.is_running:
            return
        self.is_running = True
        print(f"[LiveManager] Starting stream task for: {self.url[:50]}...")
        self.task = asyncio.create_task(self._stream_loop())

    def _append_chunk_buffer(self, chunk: bytes) -> None:
        self.chunk_buffer.append(chunk)
        self._chunk_buffer_bytes += len(chunk)
        while len(self.chunk_buffer) > self.CHUNK_BUFFER_MAXLEN or (
            len(self.chunk_buffer) > 1 and self._chunk_buffer_bytes > self.CHUNK_BUFFER_MAX_BYTES
        ):
            dropped = self.chunk_buffer.popleft()
            self._chunk_buffer_bytes -= len(dropped)

    @staticmethod
    def _is_video_seq_header(payload: memoryview | bytes) -> bool:
        if len(payload) < 2:
            return False
        first = payload[0]
        if first & 0x80:
            packet_type = first & 0x0F
            return packet_type == 0 and len(payload) >= 5
        frame_type = (first >> 4) & 0x0F
        codec_id = first & 0x0F
        return frame_type == 1 and codec_id in (7, 12) and payload[1] == 0x00

    @staticmethod
    def _is_video_keyframe(payload: memoryview | bytes) -> bool:
        if not payload:
            return False
        first = payload[0]
        if first & 0x80:
            frame_type = (first >> 4) & 0x07
            packet_type = first & 0x0F
            return frame_type == 1 and packet_type != 0
        frame_type = (first >> 4) & 0x0F
        codec_id = first & 0x0F
        if frame_type != 1:
            return False
        if codec_id in (7, 12) and len(payload) >= 2 and payload[1] == 0x00:
            return False
        return True

    @staticmethod
    def _is_audio_seq_header(payload: memoryview | bytes) -> bool:
        return len(payload) >= 2 and (payload[0] >> 4) == 10 and payload[1] == 0x00

    def _record_flv_tag(self, tag: bytes) -> None:
        tag_type = tag[0]
        payload = memoryview(tag)[11:-4]
        if tag_type == 0x12:
            if b"onMetaData" in bytes(payload):
                self.metadata_tag = tag
            return
        if tag_type == 0x09:
            if self._is_video_seq_header(payload):
                self.video_seq_header = tag
                return
            if self._is_video_keyframe(payload):
                self.chunk_buffer.clear()
                self._chunk_buffer_bytes = 0
                self._append_chunk_buffer(tag)
                return
            if self.chunk_buffer or not self.video_seq_header:
                self._append_chunk_buffer(tag)
            return
        if tag_type == 0x08:
            if self._is_audio_seq_header(payload):
                self.audio_seq_header = tag
                return
            if self.chunk_buffer or not self.video_seq_header:
                self._append_chunk_buffer(tag)

    def _ingest_upstream_chunk(self, chunk: bytes) -> list[bytes]:
        if self._flv_mode == "passthrough":
            self._parse_flv_tags(chunk)
            self._append_chunk_buffer(chunk)
            return [chunk]

        buf = self._flv_parse_buf
        buf.extend(chunk)
        emitted: list[bytes] = []

        if self._flv_mode == "init":
            if len(buf) < 3:
                return emitted
            if buf[:3] != b"FLV":
                self._flv_mode = "passthrough"
                raw = bytes(buf)
                buf.clear()
                self._parse_flv_tags(raw)
                self._append_chunk_buffer(raw)
                return [raw]
            if len(buf) < 9:
                return emitted
            data_offset = int.from_bytes(buf[5:9], "big")
            if data_offset < 9 or data_offset > 1024:
                self._flv_mode = "passthrough"
                raw = bytes(buf)
                buf.clear()
                self._parse_flv_tags(raw)
                self._append_chunk_buffer(raw)
                return [raw]
            hdr_len = data_offset + 4
            if len(buf) < hdr_len:
                return emitted
            if len(buf) > hdr_len and buf[hdr_len] not in (0x08, 0x09, 0x12):
                self._flv_mode = "passthrough"
                raw = bytes(buf)
                buf.clear()
                self._parse_flv_tags(raw)
                self._append_chunk_buffer(raw)
                return [raw]
            hdr = bytes(buf[:hdr_len])
            del buf[:hdr_len]
            self._flv_mode = "flv"
            if not self.flv_header:
                self.flv_header = hdr
                emitted.append(hdr)

        while len(buf) >= 11:
            tag_type = buf[0]
            data_size = int.from_bytes(buf[1:4], "big")
            if tag_type not in (0x08, 0x09, 0x12) or data_size > self.MAX_FLV_TAG_BYTES:
                self._flv_mode = "passthrough"
                raw = bytes(buf)
                buf.clear()
                if raw:
                    self._parse_flv_tags(raw)
                    self._append_chunk_buffer(raw)
                    emitted.append(raw)
                break
            total_len = 11 + data_size + 4
            if len(buf) < total_len:
                break
            prev_tag_size = int.from_bytes(buf[11 + data_size : total_len], "big")
            if prev_tag_size not in (11 + data_size, 0):
                self._flv_mode = "passthrough"
                raw = bytes(buf)
                buf.clear()
                if raw:
                    self._parse_flv_tags(raw)
                    self._append_chunk_buffer(raw)
                    emitted.append(raw)
                break
            tag = bytes(buf[:total_len])
            del buf[:total_len]
            self._record_flv_tag(tag)
            emitted.append(tag)

        return emitted

    def _broadcast_unit(self, unit: bytes, *, overflowed_in_batch: set[str] | None = None) -> None:
        disconnected_client_ids: list[str] | None = None
        for cid, q in self.clients.items():
            cur_size = q.qsize()
            if cur_size < self._client_prev_qsize.get(cid, 0):
                self._client_overflows.pop(cid, None)
            try:
                q.put_nowait(unit)
                self._client_prev_qsize[cid] = cur_size + 1
            except asyncio.QueueFull:
                if overflowed_in_batch is not None and cid in overflowed_in_batch:
                    self._drain_queue(q)
                    self._send_burst(q, send_flv_header=False)
                    self._client_prev_qsize[cid] = q.qsize()
                    continue
                if overflowed_in_batch is not None:
                    overflowed_in_batch.add(cid)
                overflows = self._client_overflows.get(cid, 0) + 1
                if overflows >= self.MAX_CLIENT_OVERFLOWS:
                    if disconnected_client_ids is None:
                        disconnected_client_ids = [cid]
                    else:
                        disconnected_client_ids.append(cid)
                else:
                    self._client_overflows[cid] = overflows
                    self._drain_queue(q)
                    self._send_burst(q, send_flv_header=False)
                    self._client_prev_qsize[cid] = q.qsize()
            except Exception:
                if disconnected_client_ids is None:
                    disconnected_client_ids = [cid]
                else:
                    disconnected_client_ids.append(cid)

        if disconnected_client_ids:
            for cid in disconnected_client_ids:
                self.remove_client(cid, reason="Stalled consumer")

    def _parse_flv_tags(self, data):
        """Refined FLV parser to extract exact headers and tags."""
        if self.flv_header and self.metadata_tag and self.video_seq_header and self.audio_seq_header:
            if self._flv_scan_buf:
                self._flv_scan_buf.clear()
            return
        if self._flv_scan_bytes >= self.FLV_HEADER_SCAN_LIMIT:
            if self._flv_scan_buf:
                self._flv_scan_buf.clear()
            return
        if self._flv_scan_bytes == 0 and self._flv_scan_buf:
            self._flv_scan_buf.clear()
        remaining = self.FLV_HEADER_SCAN_LIMIT - self._flv_scan_bytes
        self._flv_scan_bytes += len(data)
        self._flv_scan_buf.extend(data[:remaining])
        buf = self._flv_scan_buf
        try:
            # 1. FLV Header & PreviousTagSize0 (13 bytes total)
            if not self.flv_header and b"FLV" in buf:
                idx = buf.find(b"FLV")
                if len(buf) >= idx + 13:
                    self.flv_header = bytes(buf[idx : idx + 13])
                    print(f"[LiveManager] Found FLV Header for {self.url[:30]}...")

            # 2. Metadata Tag (Type 18)
            if not self.metadata_tag and b"onMetaData" in buf:
                idx = buf.find(b"onMetaData")
                # Look back for the tag start (Type 18)
                for i in range(idx - 1, max(-1, idx - 32), -1):
                    if buf[i] == 0x12:
                        size = int.from_bytes(buf[i + 1 : i + 4], "big")
                        if len(buf) >= i + 11 + size + 4:
                            self.metadata_tag = bytes(buf[i : i + 11 + size + 4])
                            print(f"[LiveManager] Found Metadata Tag for {self.url[:30]}...")
                            break

            # 3. Video Sequence Header (AVC, legacy HEVC CodecID 12, or Enhanced-FLV FourCC)
            if not self.video_seq_header:
                for marker in _VIDEO_SEQ_HEADER_MARKERS:
                    idx = buf.find(marker)
                    if idx >= 11 and buf[idx - 11] == 0x09:
                        size = int.from_bytes(buf[idx - 10 : idx - 7], "big")
                        if len(buf) >= idx - 11 + 11 + size + 4:
                            self.video_seq_header = bytes(buf[idx - 11 : idx - 11 + 11 + size + 4])
                            print(f"[LiveManager] Found Video Seq Header for {self.url[:30]}...")
                            break

            # 4. Audio Sequence Header (Type 8, SoundFormat 10, AACPacketType 0)
            if not self.audio_seq_header and b"\xaf\x00" in buf:
                idx = buf.find(b"\xaf\x00")
                if idx >= 11 and buf[idx - 11] == 0x08:
                    size = int.from_bytes(buf[idx - 10 : idx - 7], "big")
                    if len(buf) >= idx - 11 + 11 + size + 4:
                        self.audio_seq_header = bytes(buf[idx - 11 : idx - 11 + 11 + size + 4])
                        print(f"[LiveManager] Found Audio Seq Header for {self.url[:30]}...")
        except Exception:
            pass
        finally:
            if (
                self.flv_header and self.metadata_tag and self.video_seq_header and self.audio_seq_header
            ) or self._flv_scan_bytes >= self.FLV_HEADER_SCAN_LIMIT:
                self._flv_scan_buf.clear()

    def _create_stream_ended_tag(self):
        """Create an FLV Script Data tag indicating stream has ended."""
        amf_data = bytearray()

        # Name: "onMetaData" (AMF0 string)
        amf_data.extend(b"\x02")  # AMF0 String marker
        amf_data.extend(struct.pack(">H", 10))  # String length
        amf_data.extend(b"onMetaData")  # String value

        # Value: ECMA array with __stream_ended__=true
        amf_data.extend(b"\x08")  # AMF0 ECMA array marker
        amf_data.extend(struct.pack(">I", 1))  # Number of properties

        # Property: "__stream_ended__" = true
        prop_name = b"__stream_ended__"
        amf_data.extend(struct.pack(">H", len(prop_name)))  # Property name length
        amf_data.extend(prop_name)  # Property name
        amf_data.extend(b"\x01")  # AMF0 Boolean marker
        amf_data.extend(b"\x01")  # Boolean value (true)

        # End of object marker
        amf_data.extend(b"\x00\x00\x09")

        # FLV Tag header
        tag_type = b"\x12"  # Script Data (18)
        data_size = len(amf_data).to_bytes(3, "big")
        timestamp = b"\x00\x00\x00\x00"  # 0
        stream_id = b"\x00\x00\x00"  # 0

        # Previous tag size
        prev_tag_size = (11 + len(amf_data)).to_bytes(4, "big")

        return bytes(tag_type + data_size + timestamp + stream_id + bytes(amf_data) + prev_tag_size)

    async def _stream_loop(self):
        retry_count = 0
        max_retries = 5
        stream_ended_naturally = False

        try:
            while self.is_running:
                candidate_url: str | None = None
                try:
                    # Wait for clients if none
                    if not self.clients:
                        self.header_ready.clear()
                        try:
                            async with asyncio.timeout(5.0):
                                await self.client_joined.wait()
                            self.client_joined.clear()
                        except TimeoutError:
                            if not self.clients:
                                print(f"[LiveManager] No clients for 5s, self-destructing: {self.url[:50]}")
                                return

                    if not self.is_running:
                        break

                    candidate_url = self._next_candidate()
                    if candidate_url is None:
                        if not self._has_connected_once or not self._dead_urls:
                            print(f"[LiveManager] All live candidates exhausted: {self.url[:50]}")
                            return
                        retry_count += 1
                        if retry_count >= max_retries:
                            print(
                                f"[LiveManager] All live candidates exhausted after {max_retries} retries: {self.url[:50]}"
                            )
                            return
                        self._dead_urls.clear()
                        await asyncio.sleep(min(retry_count * 2, 10))
                        continue

                    pinned_host: str | None = None
                    pinned_ips: tuple[str, ...] | None = None
                    if candidate_url != self.url:
                        import miku.media.proxy as media_proxy

                        ok, pinned_host, pinned_ips = await media_proxy._resolve_safe_proxy_ips(
                            candidate_url, use_dns_cache=True
                        )
                        if not ok:
                            print(f"[LiveManager] Unsafe backup URL skipped: {candidate_url[:80]}")
                            self._blocked_urls.add(candidate_url)
                            continue

                    client = await Network.get_media_async_client()
                    stream_headers = dict(self.headers)
                    if self.cookies:
                        stream_headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items() if v)

                    current_url = candidate_url
                    redirects = 0
                    retry_delay = 0
                    from miku.core.dns_cache import pinned_dns_context

                    while self.is_running:
                        redirect_next: str | None = None
                        next_pinned_host: str | None = None
                        next_pinned_ips: tuple[str, ...] | None = None
                        with pinned_dns_context(pinned_host, pinned_ips):
                            async with client.stream(
                                "GET", current_url, headers=stream_headers, follow_redirects=False
                            ) as resp:
                                if resp.status_code in (301, 302, 303, 307, 308) and "location" in resp.headers:
                                    if redirects >= MAX_LIVE_REDIRECTS:
                                        print(f"[LiveManager] Too many redirects: {current_url[:50]}")
                                        self.status_code = 502
                                        if len(self._candidates) > 1:
                                            self._dead_urls.add(candidate_url)
                                            if self._next_candidate() is not None or self._has_connected_once:
                                                break
                                        return
                                    try:
                                        next_url = urljoin(current_url, resp.headers["location"])
                                    except ValueError:
                                        print(
                                            f"[LiveManager] Invalid redirect location: {str(resp.headers['location'])[:80]}"
                                        )
                                        self.status_code = 502
                                        if len(self._candidates) > 1:
                                            self._dead_urls.add(candidate_url)
                                            if self._next_candidate() is not None or self._has_connected_once:
                                                break
                                        return
                                    import miku.media.proxy as media_proxy

                                    ok, next_pinned_host, next_pinned_ips = await media_proxy._resolve_safe_proxy_ips(
                                        next_url, use_dns_cache=True
                                    )
                                    if not ok:
                                        print(f"[LiveManager] Unsafe redirect blocked: {next_url[:80]}")
                                        self.status_code = 403
                                        if len(self._candidates) > 1:
                                            self._blocked_urls.add(candidate_url)
                                            if self._next_candidate() is not None:
                                                break
                                            if self._has_connected_once and self._dead_urls:
                                                break
                                        return
                                    try:
                                        current = urlsplit(current_url)
                                        target = urlsplit(next_url)
                                        current_origin = (
                                            current.scheme,
                                            current.hostname,
                                            current.port or (443 if current.scheme == "https" else 80),
                                        )
                                        target_origin = (
                                            target.scheme,
                                            target.hostname,
                                            target.port or (443 if target.scheme == "https" else 80),
                                        )
                                    except ValueError:
                                        print(f"[LiveManager] Invalid redirect URL: {next_url[:80]}")
                                        self.status_code = 502
                                        if len(self._candidates) > 1:
                                            self._dead_urls.add(candidate_url)
                                            if self._next_candidate() is not None or self._has_connected_once:
                                                break
                                        return
                                    if current_origin != target_origin:
                                        stream_headers = {
                                            k: v for k, v in stream_headers.items() if k.lower() != "cookie"
                                        }
                                    redirects += 1
                                    redirect_next = next_url
                                else:
                                    self.status_code = resp.status_code

                                    if self.status_code >= 400:
                                        print(f"[LiveManager] Origin returned {self.status_code}: {current_url[:50]}")
                                        if len(self._candidates) > 1:
                                            self._dead_urls.add(candidate_url)
                                            break
                                        retry_count += 1
                                        if retry_count >= max_retries:
                                            return
                                        retry_delay = 5
                                        break

                                    print(
                                        f"[LiveManager] Stream connected (Attempt {retry_count + 1}): {current_url[:50]}"
                                    )
                                    self._has_connected_once = True
                                    self._flv_scan_bytes = 0
                                    self._flv_scan_buf.clear()
                                    self._flv_mode = "init"
                                    self._flv_parse_buf.clear()
                                    retry_count = 0

                                    last_signal_time = time.time()
                                    resp_iter = resp.aiter_bytes(chunk_size=None)
                                    next_chunk_task: asyncio.Task[bytes] | None = None
                                    try:
                                        while self.is_running:
                                            if next_chunk_task is None:
                                                next_chunk_task = asyncio.create_task(anext(resp_iter))
                                            done, _ = await asyncio.wait(
                                                {next_chunk_task}, timeout=self.CHUNK_READ_TIMEOUT
                                            )
                                            if not done:
                                                if not self.clients and (time.time() - last_signal_time > 5.0):
                                                    print(
                                                        "[LiveManager] No clients for 5s during silence. Killing upstream."
                                                    )
                                                    return
                                                if len(self._candidates) > 1 and not self.header_ready.is_set():
                                                    self._dead_urls.add(candidate_url)
                                                    if self._next_candidate() is not None:
                                                        break
                                                continue

                                            task = next_chunk_task
                                            next_chunk_task = None
                                            try:
                                                chunk = task.result()
                                            except StopAsyncIteration:
                                                print(f"[LiveManager] Upstream reached EOF: {current_url[:50]}")
                                                stream_ended_naturally = True
                                                self.is_running = False
                                                break

                                            if not chunk:
                                                continue

                                            if self.clients:
                                                last_signal_time = time.time()

                                            if not self.clients and (time.time() - last_signal_time > 5.0):
                                                print("[LiveManager] No clients for 5s. Killing upstream.")
                                                return

                                            units = self._ingest_upstream_chunk(chunk)
                                            if not units:
                                                continue

                                            if not self.header_ready.is_set():
                                                self.header_ready.set()

                                            overflowed_in_batch: set[str] = set()
                                            for unit in units:
                                                self._broadcast_unit(unit, overflowed_in_batch=overflowed_in_batch)
                                    finally:
                                        if next_chunk_task is not None and not next_chunk_task.done():
                                            next_chunk_task.cancel()
                                            with contextlib.suppress(BaseException):
                                                await next_chunk_task

                        if redirect_next is not None:
                            current_url = redirect_next
                            pinned_host, pinned_ips = next_pinned_host, next_pinned_ips
                            continue
                        break

                    if retry_delay:
                        await asyncio.sleep(retry_delay)
                        continue

                except Exception as e:
                    if len(self._candidates) > 1 and candidate_url is not None:
                        self._dead_urls.add(candidate_url)
                        print(f"[LiveManager] Candidate failed ({candidate_url[:50]}): {e}")
                        continue
                    retry_count += 1
                    print(f"[LiveManager] Connection error (Retry {retry_count}/{max_retries}): {e}")
                    if retry_count >= max_retries:
                        break
                    await asyncio.sleep(min(retry_count * 2, 10))
        finally:
            print(f"[LiveManager] Stream task terminating: {self.url[:50]}")
            self.is_running = False
            self.header_ready.set()

            # Send stream ended signal to all clients only if stream ended naturally
            if stream_ended_naturally and self.clients:
                stream_ended_tag = self._create_stream_ended_tag()
                for q in list(self.clients.values()):
                    self._force_put_nowait(q, stream_ended_tag)
                # Give frontend time to process the signal before closing
                try:
                    await asyncio.sleep(0.1)
                except asyncio.CancelledError:
                    pass

            remaining_cids = list(self.clients.keys())
            for q in list(self.clients.values()):
                self._force_put_nowait(q, None)
            self.clients.clear()
            self._client_overflows.clear()
            self._client_prev_qsize.clear()
            if self._on_client_removed is not None:
                for cid in remaining_cids:
                    self._on_client_removed(cid, self)

    @staticmethod
    def _drain_queue(q):
        while not q.empty():
            try:
                q.get_nowait()
            except asyncio.QueueEmpty:
                break

    @staticmethod
    def _force_put_nowait(q, item):
        try:
            q.put_nowait(item)
        except asyncio.QueueFull:
            LiveStream._drain_queue(q)
            try:
                q.put_nowait(item)
            except Exception:
                pass
        except Exception:
            pass

    def _send_burst(self, q, send_flv_header=True):
        """Sends the latest headers and buffer to a client."""
        try:
            headers = []
            if send_flv_header and self.flv_header:
                headers.append(self.flv_header)
            for h in (self.metadata_tag, self.video_seq_header, self.audio_seq_header):
                if h:
                    headers.append(h)
            for h in headers:
                q.put_nowait(h)
            if q.maxsize > 0:
                headroom = self.CLIENT_QUEUE_HEADROOM if q.maxsize > self.CLIENT_QUEUE_HEADROOM + len(headers) else 0
                chunk_budget = max(0, q.maxsize - headroom - q.qsize())
                chunks = list(self.chunk_buffer)[-chunk_budget:] if chunk_budget > 0 else []
            else:
                chunks = list(self.chunk_buffer)
            for chunk in chunks:
                q.put_nowait(chunk)
        except asyncio.QueueFull:
            print("[LiveManager] Burst delivery failed: queue full again.")

    def add_client(self, client_id):
        prev_q = self.clients.pop(client_id, None)
        if prev_q is not None:
            self._force_put_nowait(prev_q, None)
            self._client_overflows.pop(client_id, None)
            self._client_prev_qsize.pop(client_id, None)
        q = asyncio.Queue(maxsize=self.CLIENT_QUEUE_MAXLEN)
        self._send_burst(q, send_flv_header=True)
        self.clients[client_id] = q
        if self._on_client_added is not None:
            self._on_client_added(client_id, self)
        self._client_overflows.pop(client_id, None)
        self._client_prev_qsize[client_id] = q.qsize()
        print(f"[LiveManager] Client connected: {client_id}. Total clients: {len(self.clients)}")
        self.client_joined.set()  # Wake up the loop
        return q

    def remove_client(self, client_id, reason="Unknown", expected_queue=None):
        if expected_queue is not None and self.clients.get(client_id) is not expected_queue:
            return
        self._client_overflows.pop(client_id, None)
        self._client_prev_qsize.pop(client_id, None)
        if client_id in self.clients:
            q = self.clients.pop(client_id)
            if self._on_client_removed is not None:
                self._on_client_removed(client_id, self)
            self._force_put_nowait(q, None)
            print(
                f"[LiveManager] Client disconnected: {client_id} (Reason: {reason}). Total clients: {len(self.clients)}"
            )


class LiveStreamManager:
    def __init__(self):
        self.streams = {}  # url -> LiveStream
        self._client_streams: dict[str, LiveStream] = {}
        self.lock = asyncio.Lock()
        self._cleanup_task = None

    def _register_client(self, client_id: str, stream: LiveStream) -> None:
        self._client_streams[client_id] = stream

    def _unregister_client(self, client_id: str, stream: LiveStream) -> None:
        if self._client_streams.get(client_id) is stream:
            self._client_streams.pop(client_id, None)

    def disconnect_client(self, client_id: str, reason: str = "Client Ping") -> bool:
        stream = self._client_streams.get(client_id)
        if stream is not None:
            if client_id in stream.clients:
                stream.remove_client(client_id, reason=reason)
                return True
            if self._client_streams.get(client_id) is stream:
                self._client_streams.pop(client_id, None)
        for candidate in list(self.streams.values()):
            if client_id in candidate.clients:
                candidate.remove_client(client_id, reason=reason)
                return True
        return False

    async def _cleanup_loop(self):
        """Periodically remove inactive streams from the manager."""
        while True:
            await asyncio.sleep(60)
            async with self.lock:
                to_remove = [url for url, s in self.streams.items() if not s.is_running]
                for url in to_remove:
                    print(f"[LiveManager] Cleaning up stale stream: {url[:50]}")
                    stale_stream = self.streams.pop(url, None)
                    if stale_stream is not None:
                        stale_cids = [cid for cid, s in self._client_streams.items() if s is stale_stream]
                        for cid in stale_cids:
                            self._client_streams.pop(cid, None)

    async def subscribe(self, url, headers, cookies, client_id, backup_urls=None):
        async with self.lock:
            if self._cleanup_task is None:
                self._cleanup_task = asyncio.create_task(self._cleanup_loop())

            if url not in self.streams or not self.streams[url].is_running:
                print(f"[LiveManager] Creating new LiveStream instance for: {url[:50]}...")
                stream = LiveStream(
                    url,
                    headers,
                    cookies,
                    backup_urls=backup_urls,
                    on_client_added=self._register_client,
                    on_client_removed=self._unregister_client,
                )
                self.streams[url] = stream
                await stream.start()
            else:
                stream = self.streams[url]
                if backup_urls:
                    stream._extend_backups(backup_urls)

            prev_stream = self._client_streams.get(client_id)
            if prev_stream is not None and prev_stream is not stream:
                prev_stream.remove_client(client_id, reason="Client switched stream")

            print(f"[LiveManager] Subscribing client to: {url[:50]}")
            q = stream.add_client(client_id)

        timed_out = False
        try:
            print(f"[LiveManager] Waiting for headers from upstream: {url[:50]}...")
            async with asyncio.timeout(20.0):
                await stream.header_ready.wait()
        except TimeoutError:
            timed_out = True
            print(f"[LiveManager] Timeout waiting for headers: {url[:50]}")
        except BaseException:
            stream.remove_client(client_id, reason="Subscription cancelled", expected_queue=q)
            raise

        status_code = stream.status_code or 0
        if (
            timed_out
            or (not stream.is_running and not stream.chunk_buffer)
            or (status_code >= 400 and not stream.chunk_buffer)
        ):
            print("[LiveManager] Subscription failed: Stream unavailable or returned error status.")
            stream.remove_client(client_id, reason="Subscription timeout/failure", expected_queue=q)
            return stream, None

        return stream, q


live_manager = LiveStreamManager()
