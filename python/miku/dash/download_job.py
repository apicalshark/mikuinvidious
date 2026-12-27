# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import os
import shutil
import tempfile
import time
import uuid
import weakref
from collections import deque
from urllib.parse import urlparse

from quart import Response, jsonify, redirect, request
from quart.wrappers.response import IterableBody

from miku import state as shared
from miku.core.config import downloads_allowed
from miku.core.csrf import csrf_protect
from miku.core.rate_limit import RATE_LIMITS, get_client_ip, ip_family_key, rate_limit
from miku.core.url_signing import verify_download_ticket
from miku.dash.common import (
    _DOWNLOAD_CANCELLED,
    _FREE_DOWNLOAD_MAX_QN,
    DASH_ATTEMPT_TIMEOUT,
    DASH_FETCH_TIMEOUT,
    _build_content_disposition,
    _build_dash_cdn_headers,
    _is_safe_dash_url,
    _is_safe_dash_url_async,
    _is_valid_vid,
    _JobCancelled,
    _max_download_size_mb,
    _max_download_track_bytes,
    _note_mirror_bad,
    _note_mirror_ok,
    _order_urls_by_health,
    _parse_content_range_full,
    _safe_download_filename,
    dash_proxy_bp,
)
from miku.dash.download_track import (
    _audio_codec_label,
    _download_track_file,
    _mux_tracks,
    _open_cdn_track,
    _pick_audio_track,
    _pick_download_tracks,
    _remux_audio_track,
    _remux_video_track,
    _video_codec_label,
)
from miku.dash.fetch import (
    _DurlResolveError,
    _load_dash_data,
    _lookup_track,
    _make_video,
    _refresh_dash_data,
    _resolve_durl_download,
    has_valid_dash_tracks,
    video_get_dash_for_qn,
)
from miku.dash.stream import _dash_candidate_urls, _filter_eager_safe_dash_urls
from miku.services.cache import run_with_breaker
from miku.services.credential import is_cred_active
from miku.state import Network, appconf, appredis


async def _proxy_download_durl_fallback(vid: str, idx: int, qual: int):
    """Download fallback for durl-only videos (no playable DASH tracks).

    Progressive MP4s are already muxed (video + audio in one file), so no
    ffmpeg step is needed: resolve the best progressive URL at or below the
    requested quality and redirect to the native ``/proxy/video/`` path with
    ``?dl=1`` (attachment), reusing its ticket-refresh + backup-URL +
    lower-quality fallbacks.
    """
    try:
        cred = shared.appcred if is_cred_active(shared.appcred) else None
        v = _make_video(vid, cred)
    except Exception:
        return Response("Bad Request: invalid video ID", status=400)
    try:
        async with asyncio.timeout(8.0):
            play_data = await video_get_dash_for_qn(v, idx)
    except Exception as exc:
        print(f"[DashProxy] durl download fetch failed for {vid}:{idx}: {exc}")
        play_data = None
    try:
        url, qn, ext = await _resolve_durl_download(v, vid, idx, qual, play_data=play_data)
    except _DurlResolveError as exc:
        if exc.status == 502:
            return Response("Upstream error", status=502)
        return Response("Not Found", status=404)
    return redirect(f"/proxy/video/{vid}_{idx}_{qn}{ext}?dl=1", code=302)


def _parse_optional_int(raw) -> int | None:
    if raw is None or raw == "":
        return None
    try:
        val = int(raw)
        return val if val >= 0 else None
    except TypeError, ValueError:
        return None


def _audio_output_meta(track: dict) -> tuple[bool, str, str, str, int, int]:
    try:
        a_qn = int(track.get("id") or 0)
    except TypeError, ValueError:
        a_qn = 0
    try:
        a_cid = int(track.get("codecid") or 0)
    except TypeError, ValueError:
        a_cid = 0
    codecs = str(track.get("codecs") or "mp4a.40.2")
    codec_label, container = _audio_codec_label(a_qn, codecs)
    is_flac = container == "flac"
    ext = f".{container}"
    mime = "audio/flac" if is_flac else "audio/mp4"
    return is_flac, ext, mime, codec_label, a_qn, a_cid


async def _refresh_track_urls(
    vid: str,
    idx: int,
    media_type: str,
    qn: int,
    cid: int,
    max_qn: int,
    job_id: str | None = None,
):
    """Fresh-playurl mirrors for the *same* track (byte-identical content).

    Returns a safety-checked candidate list, or None. A refreshed
    response that no longer carries this exact track id is declined:
    switching qualities mid-file would corrupt the download.
    """
    fresh = await _refresh_dash_data(vid, idx)
    if not has_valid_dash_tracks(fresh):
        return None
    track = _lookup_track(fresh, media_type, qn, cid)
    if track is None:
        if media_type == "audio":
            track = _pick_audio_track(fresh, audio_qn=qn, audio_cid=cid)
        else:
            track = _pick_download_tracks(fresh, max_qn, video_cid=cid)[0]
    if track is None:
        return None
    try:
        if int(track.get("id") or -1) != qn or int(track.get("codecid") or 0) != cid:
            if job_id is not None:
                print(
                    f"[DashProxy] job {job_id} refresh changed track id "
                    f"(want {qn}/{cid}, got {track.get('id')}/{track.get('codecid')}), declining"
                )
            return None
    except TypeError, ValueError:
        return None
    urls = _dash_candidate_urls(track)
    urls, _ = await _filter_eager_safe_dash_urls(urls, check_url=_is_safe_dash_url_async)
    return urls or None


@dash_proxy_bp.route("/proxy/download/<vid>/<int:idx>/<int:qual>")
@rate_limit(**RATE_LIMITS["strict"], key_func=ip_family_key("dash_download"))
async def proxy_download(vid, idx, qual):
    """Mux the best DASH video (<=1080p anonymous cap) + audio into one MP4, or remux audio-only."""
    if not downloads_allowed(appconf):
        return Response("Forbidden: downloads are disabled on this instance", status=403)
    if not _is_valid_vid(vid):
        return Response("Bad Request: invalid video ID", status=400)

    raw_mode = request.args.get("mode")
    mode = raw_mode if raw_mode in ("audio", "video_only") else "video"
    v_cid = _parse_optional_int(request.args.get("v_cid"))
    a_qn_req = _parse_optional_int(request.args.get("a_qn"))
    a_cid_req = _parse_optional_int(request.args.get("a_cid"))
    title = request.args.get("title")
    if not verify_download_ticket(
        request.args.get("sig"),
        request.args.get("exp"),
        vid,
        idx,
        qual,
        mode=mode,
        v_cid=v_cid,
        a_qn=a_qn_req,
        a_cid=a_cid_req,
        title=title,
    ):
        return Response("Forbidden: invalid or expired download ticket", status=403)

    max_qn = min(qual, _FREE_DOWNLOAD_MAX_QN) if qual > 0 else _FREE_DOWNLOAD_MAX_QN
    dash_data = await _load_dash_data(vid, idx)
    if not has_valid_dash_tracks(dash_data):
        if mode != "video":
            return Response(
                "Bad Request: audio-only and video-only downloads require DASH streams",
                status=400,
            )
        return await _proxy_download_durl_fallback(vid, idx, qual)

    if mode == "audio":
        audio = _pick_audio_track(
            dash_data,
            audio_qn=a_qn_req or (qual if qual >= 30000 else None),
            audio_cid=a_cid_req,
        )
        if not audio:
            return Response("Not Found: no suitable DASH tracks", status=404)
        aurls = _dash_candidate_urls(audio)
        if not aurls:
            return Response("Not Found: track has no URL", status=404)
        aurls, a_verified = await _filter_eager_safe_dash_urls(aurls, check_url=_is_safe_dash_url_async)
        if not aurls:
            return Response("Forbidden: Invalid proxy target", status=403)
        video = None
        vurls = []
        v_verified: set[str] = set()
    elif mode == "video_only":
        video, _ = _pick_download_tracks(dash_data, max_qn, video_cid=v_cid)
        if not video:
            return Response("Not Found: no suitable DASH tracks", status=404)
        vurls = _dash_candidate_urls(video)
        if not vurls:
            return Response("Not Found: track has no URL", status=404)
        vurls, v_verified = await _filter_eager_safe_dash_urls(vurls, check_url=_is_safe_dash_url_async)
        if not vurls:
            return Response("Forbidden: Invalid proxy target", status=403)
        audio = None
        aurls = []
        a_verified: set[str] = set()
    else:
        video, audio = _pick_download_tracks(dash_data, max_qn, video_cid=v_cid, audio_qn=a_qn_req, audio_cid=a_cid_req)
        if not video or not audio:
            return Response("Not Found: no suitable DASH tracks", status=404)
        vurls = _dash_candidate_urls(video)
        aurls = _dash_candidate_urls(audio)
        if not vurls or not aurls:
            return Response("Not Found: track has no URL", status=404)
        (vurls, v_verified), (aurls, a_verified) = await asyncio.gather(
            _filter_eager_safe_dash_urls(vurls, check_url=_is_safe_dash_url_async),
            _filter_eager_safe_dash_urls(aurls, check_url=_is_safe_dash_url_async),
        )
        if not vurls or not aurls:
            return Response("Forbidden: Invalid proxy target", status=403)

    client_ip = get_client_ip(request)
    if not await _try_acquire_legacy_ip_admission(client_ip):
        return Response("Too many active downloads from this address; please try again later", status=429)

    tmpdir = None
    response_owns_cleanup = False
    cancel_event = asyncio.Event()
    try:
        proxy_url = Network.get_media_proxy()
        headers = await _build_dash_cdn_headers()
        tmpdir = await asyncio.to_thread(tempfile.mkdtemp, prefix="miku_dl_")
        vpath = os.path.join(tmpdir, "video.m4s")
        apath = os.path.join(tmpdir, "audio.m4s")
        if audio is not None:
            is_flac, out_ext, out_mime, _, a_qn, a_cid = _audio_output_meta(audio)
        else:
            is_flac, out_ext, out_mime, a_qn, a_cid = False, ".mp4", "video/mp4", 0, 0
        if mode == "video":
            out_ext, out_mime = (".mkv", "video/x-matroska") if is_flac else (".mp4", "video/mp4")
        elif mode == "video_only":
            out_ext, out_mime = ".mp4", "video/mp4"
        outpath = os.path.join(tmpdir, f"out{out_ext}")
        try:
            if mode == "video":
                peek_results = await asyncio.gather(
                    _peek_content_length(
                        vurls,
                        headers,
                        proxy_url,
                        cancel_event=cancel_event,
                        verified_safe_urls=v_verified,
                    ),
                    _peek_content_length(
                        aurls,
                        headers,
                        proxy_url,
                        cancel_event=cancel_event,
                        verified_safe_urls=a_verified,
                    ),
                    return_exceptions=True,
                )
                for res in peek_results:
                    if isinstance(res, BaseException):
                        raise res
                vsize, asize = peek_results
            elif mode == "video_only":
                vsize = await _peek_content_length(
                    vurls,
                    headers,
                    proxy_url,
                    cancel_event=cancel_event,
                    verified_safe_urls=v_verified,
                )
                asize = 0
            else:
                vsize = 0
                asize = await _peek_content_length(
                    aurls,
                    headers,
                    proxy_url,
                    cancel_event=cancel_event,
                    verified_safe_urls=a_verified,
                )
        except RuntimeError as exc:
            return Response(str(exc), status=413)

        try:
            v_qn = int(video.get("id") or 0) if video else 0
        except TypeError, ValueError:
            v_qn = 0
        try:
            v_cid_picked = int(video.get("codecid") or 0) if video else 0
        except TypeError, ValueError:
            v_cid_picked = 0

        async def _refresh_legacy_video_urls():
            return await _refresh_track_urls(vid, idx, "video", v_qn, v_cid_picked, max_qn)

        async def _refresh_legacy_audio_urls():
            return await _refresh_track_urls(vid, idx, "audio", a_qn, a_cid, max_qn)

        async with _job_slots:
            if mode == "audio":
                an = await _download_track_file(
                    aurls,
                    headers,
                    proxy_url,
                    apath,
                    asize,
                    f"{vid}:{idx} audio",
                    cancel_event=cancel_event,
                    refresh_cb=_refresh_legacy_audio_urls,
                    verified_safe_urls=a_verified,
                )
                if an < 0:
                    return Response("Upstream error (audio track)", status=502)
                try:
                    await _remux_audio_track(apath, outpath, is_flac=is_flac)
                except RuntimeError as exc:
                    print(f"[DashProxy] audio remux failed for {vid}:{idx}: {exc}")
                    return Response("Mux failed", status=502)
                actual_qn = a_qn
            elif mode == "video_only":
                vn = await _download_track_file(
                    vurls,
                    headers,
                    proxy_url,
                    vpath,
                    vsize,
                    f"{vid}:{idx} video",
                    cancel_event=cancel_event,
                    refresh_cb=_refresh_legacy_video_urls,
                    verified_safe_urls=v_verified,
                )
                if vn < 0:
                    return Response("Upstream error (video track)", status=502)
                try:
                    await _remux_video_track(vpath, outpath)
                except RuntimeError as exc:
                    print(f"[DashProxy] video remux failed for {vid}:{idx}: {exc}")
                    return Response("Mux failed", status=502)
                actual_qn = int(video.get("id") or max_qn)
            else:
                vn, an = await asyncio.gather(
                    _download_track_file(
                        vurls,
                        headers,
                        proxy_url,
                        vpath,
                        vsize,
                        f"{vid}:{idx} video",
                        cancel_event=cancel_event,
                        refresh_cb=_refresh_legacy_video_urls,
                        verified_safe_urls=v_verified,
                    ),
                    _download_track_file(
                        aurls,
                        headers,
                        proxy_url,
                        apath,
                        asize,
                        f"{vid}:{idx} audio",
                        cancel_event=cancel_event,
                        refresh_cb=_refresh_legacy_audio_urls,
                        verified_safe_urls=a_verified,
                    ),
                )
                if vn < 0:
                    return Response("Upstream error (video track)", status=502)
                if an < 0:
                    return Response("Upstream error (audio track)", status=502)
                try:
                    await _mux_tracks(vpath, apath, outpath, is_mkv=is_flac)
                except RuntimeError as exc:
                    print(f"[DashProxy] download mux failed for {vid}:{idx}: {exc}")
                    return Response("Mux failed", status=502)
                actual_qn = int(video.get("id") or max_qn)

        cleaned = False
        loop = asyncio.get_running_loop()
        delivery_task = asyncio.current_task()
        finalizer = None

        async def cleanup_async():
            nonlocal cleaned
            if cleaned:
                return
            cleaned = True
            if delivery_task is not None:
                delivery_task.remove_done_callback(cleanup_sync)
            if finalizer is not None:
                finalizer.detach()
            await asyncio.shield(asyncio.to_thread(shutil.rmtree, tmpdir, ignore_errors=True))

        def cleanup_sync(_task=None):
            nonlocal cleaned
            if cleaned:
                return
            cleaned = True
            if delivery_task is not None:
                delivery_task.remove_done_callback(cleanup_sync)
            if finalizer is not None:
                finalizer.detach()
            if not loop.is_closed():
                loop.run_in_executor(None, shutil.rmtree, tmpdir, True)
            else:
                shutil.rmtree(tmpdir, ignore_errors=True)

        async def generate():
            try:
                f = await asyncio.to_thread(open, outpath, "rb")
                try:
                    while True:
                        chunk = await asyncio.to_thread(f.read, 512 * 1024)
                        if not chunk:
                            break
                        yield chunk
                finally:
                    await asyncio.to_thread(f.close)
            finally:
                await cleanup_async()

        class ProxyDownloadBody(IterableBody):
            async def __aexit__(self, exc_type, exc_value, tb):
                try:
                    await super().__aexit__(exc_type, exc_value, tb)
                finally:
                    await cleanup_async()

        gen = generate()
        if delivery_task is not None:
            delivery_task.add_done_callback(cleanup_sync)
        finalizer = weakref.finalize(gen, cleanup_sync)

        resp = Response(ProxyDownloadBody(gen))
        resp.headers["Content-Type"] = out_mime
        resp.headers["Content-Disposition"] = _build_content_disposition(vid, idx, actual_qn, ext=out_ext, title=title)
        resp.headers["X-Accel-Buffering"] = "no"
        response_owns_cleanup = True
        return resp
    except asyncio.CancelledError:
        cancel_event.set()
        raise
    except Exception as exc:
        print(f"[DashProxy] proxy_download error: {exc}")
        return Response("Upstream error", status=502)
    finally:
        _release_legacy_ip_admission(client_ip)
        if tmpdir and not response_owns_cleanup:
            await asyncio.shield(asyncio.to_thread(shutil.rmtree, tmpdir, ignore_errors=True))
        # NOTE: no manual _job_slots.release() — the `async with` above
        # already released it; a manual release would corrupt the semaphore.


# ---------------------------------------------------------------------------
# Background download jobs (floating progress dialog + cancel)
# ---------------------------------------------------------------------------
# POST /download (fetch/XHR branch in app.py) creates a job and returns
# immediately with a job_id; the browser then polls
# GET /download/status/<job_id> for live progress ("downloading %", "muxing",
# server speed) and finally downloads GET /download/file/<job_id>.
# POST /download/cancel/<job_id> (or closing the page) aborts the server-side
# fetch/mux and deletes the temp files.
#
# Job IDs are unguessable (uuid4), so concurrent downloads from many users are
# isolated from each other. The registry is in-memory: Granian runs a single
# worker (see python/main.py — no workers= arg), so no cross-process state or
# Redis coordination is needed for the task handles.

# Max concurrent actively-downloading/muxing jobs server-wide; extras queue.
_JOB_SLOTS = 3
# Bound active workers (running or queued) so overload is rejected before a
# task is registered. Completed jobs retained for download do not count.
_MAX_ACTIVE_JOBS = _JOB_SLOTS * 4
_MAX_ACTIVE_JOBS_PER_IP = 2
_DEFAULT_MAX_DOWNLOAD_DISK_MB = 4096
# Finished files stay available for re-download (retry link) this long.
_JOB_READY_TTL = 15 * 60
# Error/cancelled job records are swept after this long.
_JOB_END_TTL = 5 * 60
# Active jobs with no progress update for this long are treated as stalled.
_JOB_STALL_TIMEOUT = 30 * 60

# Job states: queued -> resolving -> downloading -> muxing -> ready
#                                                 \-> error / cancelled


def _max_download_disk_bytes() -> int:
    try:
        mb = int((appconf.get("site") or {}).get("max_download_disk_mb", _DEFAULT_MAX_DOWNLOAD_DISK_MB))
    except TypeError, ValueError:
        mb = _DEFAULT_MAX_DOWNLOAD_DISK_MB
    return max(mb, 1) * 1024 * 1024


class DownloadCapacityError(RuntimeError):
    """Raised when the server-wide active download queue is full."""


class _DownloadJob:
    """Mutable per-download state. Only touched from the single event loop."""

    def __init__(
        self,
        vid: str,
        idx: int,
        qual: int,
        client_ip: str | None = None,
        *,
        mode: str = "video",
        video_cid: int | None = None,
        audio_qn: int | None = None,
        audio_cid: int | None = None,
        title: str | None = None,
    ):
        self.job_id = uuid.uuid4().hex
        self.vid = vid
        self.idx = idx
        self.qual = qual
        self.client_ip = client_ip
        self.mode = mode if mode in ("audio", "video_only") else "video"
        self.video_cid = video_cid
        self.audio_qn = audio_qn
        self.audio_cid = audio_cid
        self.title = title
        self.actual_qn = None  # quality actually being fetched (fallback of qual)
        self.resolved = None
        self.state = "queued"
        self.total_bytes = 0
        self.done_bytes = 0
        self.disk_bytes = 0
        self.active_streams = 0
        self.speed_bps = 0.0
        self.status_note = None  # transient user-facing note (e.g. retry backoff)
        self.filename = _safe_download_filename(
            vid, idx, audio_qn or qual, ext=".m4a" if self.mode == "audio" else ".mp4"
        )
        self.tmpdir = None
        self.outpath = None
        self.error = None
        self.updated_at = time.time()
        self.cancel_event = asyncio.Event()
        self.ffmpeg_proc = None
        self.task = None
        self._samples = deque()  # (monotonic_ts, done_bytes) for speed calc

    def touch(self):
        self.updated_at = time.time()

    def throw_if_cancelled(self):
        if self.cancel_event.is_set():
            raise _JobCancelled()

    def set_note(self, msg: str | None):
        """Set/clear the transient user-facing status note (sync callback)."""
        self.status_note = msg
        self.touch()

    def rewind_progress(self, n: int):
        """Rewind progress accounting (server ignored our resume Range)."""
        self.done_bytes = max(0, self.done_bytes - n)
        self._samples.clear()
        self.speed_bps = 0.0
        self.touch()

    def add_progress(self, n: int):
        """Sync per-chunk progress callback: updates bytes + rolling speed."""
        self.done_bytes += n
        now = time.monotonic()
        samples = self._samples
        samples.append((now, self.done_bytes))
        while samples and now - samples[0][0] > 4.0:
            samples.popleft()
        if len(samples) >= 2:
            dt = samples[-1][0] - samples[0][0]
            if dt > 0.2:
                self.speed_bps = (samples[-1][1] - samples[0][1]) / dt
        self.updated_at = time.time()

    def to_status(self) -> dict:
        percent = None
        if self.total_bytes > 0:
            percent = round(min(self.done_bytes / self.total_bytes, 1.0) * 100, 1)
        return {
            "job_id": self.job_id,
            "mode": self.mode,
            "state": self.state,
            "percent": percent,
            "done_bytes": self.done_bytes,
            "total_bytes": self.total_bytes,
            "speed_bps": round(self.speed_bps, 1),
            "actual_qn": self.actual_qn,
            "resolved": self.resolved,
            "filename": self.filename,
            "note": self.status_note,
            "error": self.error,
        }


_download_jobs: dict[str, _DownloadJob] = {}
_legacy_ip_active: dict[str, int] = {}
_jobs_lock = asyncio.Lock()
_job_slots = asyncio.Semaphore(_JOB_SLOTS)


def _active_downloads_for_ip_locked(client_ip: str) -> int:
    job_count = sum(
        job.client_ip == client_ip
        for job in _download_jobs.values()
        if job.state not in ("ready", "error", "cancelled")
    )
    return job_count + _legacy_ip_active.get(client_ip, 0)


async def _try_acquire_legacy_ip_admission(client_ip: str | None) -> bool:
    if not client_ip:
        return True
    async with _jobs_lock:
        if _active_downloads_for_ip_locked(client_ip) >= _MAX_ACTIVE_JOBS_PER_IP:
            return False
        _legacy_ip_active[client_ip] = _legacy_ip_active.get(client_ip, 0) + 1
        return True


def _release_legacy_ip_admission(client_ip: str | None) -> None:
    if not client_ip:
        return
    remaining = _legacy_ip_active.get(client_ip, 0) - 1
    if remaining > 0:
        _legacy_ip_active[client_ip] = remaining
    else:
        _legacy_ip_active.pop(client_ip, None)


def _detach_job_tmpdir(job: _DownloadJob) -> str | None:
    tmpdir = job.tmpdir
    job.tmpdir = None
    job.disk_bytes = 0
    return tmpdir


def _remove_job_tmpdir(job: _DownloadJob):
    tmpdir = _detach_job_tmpdir(job)
    if tmpdir:
        shutil.rmtree(tmpdir, ignore_errors=True)


def _remove_tmpdirs_sync(tmpdirs: list[str]) -> None:
    for tmpdir in tmpdirs:
        shutil.rmtree(tmpdir, ignore_errors=True)


def _measure_job_sizes_sync(items: list[tuple[str, str]]) -> list[tuple[str, str, int]]:
    measured: list[tuple[str, str, int]] = []
    for jid, outpath in items:
        try:
            size = os.path.getsize(outpath)
        except OSError:
            size = 0
        measured.append((jid, outpath, size))
    return measured


def _close_file_quietly(fh) -> None:
    try:
        fh.close()
    except OSError:
        pass


def _cleanup_orphaned_download_dirs_sync(active_tmpdirs: set[str]) -> int:
    tmp_root = tempfile.gettempdir()
    removed = 0
    try:
        entries = list(os.scandir(tmp_root))
    except OSError:
        return 0
    for entry in entries:
        if not entry.name.startswith("miku_dl_"):
            continue
        if not entry.is_dir(follow_symlinks=False):
            continue
        resolved = os.path.abspath(entry.path)
        if resolved in active_tmpdirs:
            continue
        shutil.rmtree(entry.path, ignore_errors=True)
        removed += 1
    return removed


async def cleanup_orphaned_download_dirs() -> int:
    async with _jobs_lock:
        active_tmpdirs = {os.path.abspath(j.tmpdir) for j in _download_jobs.values() if j.tmpdir}
    removed = await asyncio.to_thread(_cleanup_orphaned_download_dirs_sync, active_tmpdirs)
    if removed:
        print(f"[DashProxy] cleaned up {removed} orphaned download temp dir(s)")
    return removed


def _evict_jobs_locked() -> list[str]:
    now = time.time()
    detached_tmpdirs: list[str] = []

    def _evict(jid: str) -> None:
        tmpdir = _detach_job_tmpdir(_download_jobs.pop(jid))
        if tmpdir:
            detached_tmpdirs.append(tmpdir)

    for jid, job in list(_download_jobs.items()):
        age = now - job.updated_at
        if job.state == "ready" and age > _JOB_READY_TTL and job.active_streams == 0:
            _evict(jid)
        elif job.state in ("error", "cancelled") and age > _JOB_END_TTL:
            _evict(jid)
        elif job.state in ("queued", "resolving", "downloading", "muxing") and age > _JOB_STALL_TIMEOUT:
            job.cancel_event.set()
            proc = job.ffmpeg_proc
            if proc is not None and proc.returncode is None:
                try:
                    proc.kill()
                except Exception:
                    pass
            if job.task is not None and not job.task.done():
                job.task.cancel()
            if job.task is not None and job.task.done():
                _evict(jid)

    if len(_download_jobs) > 100:
        terminal = sorted(
            (
                (j.updated_at, jid)
                for jid, j in _download_jobs.items()
                if j.state in ("ready", "error", "cancelled") and j.active_streams == 0
            )
        )
        for _, jid in terminal[: len(_download_jobs) - 100]:
            _evict(jid)

    disk_budget = _max_download_disk_bytes()
    ready_jobs = sorted(
        ((j.updated_at, jid, max(0, j.disk_bytes)) for jid, j in _download_jobs.items() if j.state == "ready")
    )
    total_disk = sum(size for _, _, size in ready_jobs)
    for _, jid, size in ready_jobs:
        if total_disk <= disk_budget:
            break
        if _download_jobs[jid].active_streams > 0:
            continue
        _evict(jid)
        total_disk -= size

    return detached_tmpdirs


async def _sweep_jobs():
    """Drop expired/terminal jobs and reap stalled ones. Called on every job endpoint hit."""
    detached_tmpdirs: list[str] = []
    async with _jobs_lock:
        missing_sizes = [
            (jid, job.outpath)
            for jid, job in _download_jobs.items()
            if job.state == "ready" and job.disk_bytes <= 0 and job.outpath
        ]
        if not missing_sizes:
            detached_tmpdirs = _evict_jobs_locked()
    if missing_sizes:
        resolved_sizes = await asyncio.to_thread(_measure_job_sizes_sync, missing_sizes)
        async with _jobs_lock:
            for jid, outpath, size in resolved_sizes:
                job = _download_jobs.get(jid)
                if job is not None and job.state == "ready" and job.disk_bytes <= 0 and job.outpath == outpath:
                    job.disk_bytes = size
            detached_tmpdirs = _evict_jobs_locked()
    if detached_tmpdirs:
        await asyncio.shield(asyncio.to_thread(_remove_tmpdirs_sync, detached_tmpdirs))


async def _get_job(job_id: str) -> _DownloadJob | None:
    if not job_id or len(job_id) > 64:
        return None
    async with _jobs_lock:
        return _download_jobs.get(job_id)


async def create_download_job(
    vid: str,
    idx: int,
    qual: int,
    client_ip: str | None = None,
    *,
    mode: str = "video",
    video_cid: int | None = None,
    audio_qn: int | None = None,
    audio_cid: int | None = None,
    title: str | None = None,
) -> str:
    """Register a download job and launch its background worker. Returns job_id."""
    if not downloads_allowed(appconf):
        raise RuntimeError("Downloads are disabled on this instance")
    if not _is_valid_vid(vid):
        raise RuntimeError("invalid video ID")
    await _sweep_jobs()
    async with _jobs_lock:
        active_list = [job for job in _download_jobs.values() if job.state not in ("ready", "error", "cancelled")]
        if len(active_list) >= _MAX_ACTIVE_JOBS:
            raise DownloadCapacityError("Download queue is full; please try again later")
        if client_ip and _active_downloads_for_ip_locked(client_ip) >= _MAX_ACTIVE_JOBS_PER_IP:
            raise DownloadCapacityError("Too many active downloads from this address; please try again later")
        job = _DownloadJob(
            vid,
            idx,
            qual,
            client_ip=client_ip,
            mode=mode,
            video_cid=video_cid,
            audio_qn=audio_qn,
            audio_cid=audio_cid,
            title=title,
        )
        job.task = asyncio.ensure_future(_run_download_job(job))
        _download_jobs[job.job_id] = job
    return job.job_id


async def cancel_download_job(job_id: str) -> dict | None:
    """Signal a job to abort. Returns its status dict, or None if unknown."""
    job = await _get_job(job_id)
    if job is None:
        return None
    if job.state not in ("ready", "error", "cancelled"):
        job.cancel_event.set()
        proc = job.ffmpeg_proc
        if proc is not None and proc.returncode is None:
            try:
                proc.kill()
            except Exception:
                pass
        if job.task is not None and not job.task.done():
            job.task.cancel()
    return job.to_status()


_PEEK_TOTAL_BUDGET = 15.0
_PEEK_MIN_MIRRORS = 2


async def _open_cdn_track_cancellable(
    url: str,
    headers: dict,
    proxy_url: str,
    cancel_event: asyncio.Event | None,
    *,
    attempt_timeout: float = DASH_ATTEMPT_TIMEOUT,
):
    async def _bounded_open():
        async with asyncio.timeout(attempt_timeout):
            return await _open_cdn_track(url, headers, proxy_url)

    if cancel_event is None:
        return await _bounded_open()
    if cancel_event.is_set():
        return None
    open_task = asyncio.ensure_future(_bounded_open())
    cancel_task = asyncio.ensure_future(cancel_event.wait())
    try:
        done, _ = await asyncio.wait({open_task, cancel_task}, return_when=asyncio.FIRST_COMPLETED)
        if open_task not in done:
            open_task.cancel()
            try:
                conn, _ = await open_task
            except asyncio.CancelledError, Exception:
                pass
            else:
                await conn.close()
            return None
        return await open_task
    except asyncio.CancelledError:
        open_task.cancel()
        try:
            conn, _ = await open_task
        except asyncio.CancelledError, Exception:
            pass
        else:
            await conn.close()
        raise
    finally:
        if not cancel_task.done():
            cancel_task.cancel()
            try:
                await cancel_task
            except asyncio.CancelledError:
                pass


async def _peek_content_length(
    url: str | list,
    headers: dict,
    proxy_url: str,
    cancel_event: asyncio.Event | None = None,
    *,
    verified_safe_urls: set[str] | None = None,
) -> int:
    """Fetch only response headers to learn a track's size (0 if unknown).

    ``url`` may be a single URL or a candidate mirror list; each mirror is
    tried in order until one answers 200/206 with a Content-Length or
    Content-Range. Opens a throwaway connection per attempt and closes it
    without reading the body. Uses Range: bytes=0-0 to prevent EdgeOne WAF 567
    rejections on .m4s fragments. Raises RuntimeError if the track exceeds the
    per-track size cap.
    """
    if isinstance(url, (list, tuple)):
        candidates = [u for u in url if isinstance(u, str) and u]
    else:
        candidates = [url] if isinstance(url, str) and url else []
    candidates = _order_urls_by_health(candidates)
    last_exc: Exception | None = None
    req_headers = dict(headers)
    req_headers.setdefault("range", "bytes=0-0")
    started = time.monotonic()
    tried = 0
    for cand in candidates:
        if cancel_event is not None and cancel_event.is_set():
            return 0
        elapsed = time.monotonic() - started
        if tried >= _PEEK_MIN_MIRRORS and elapsed >= _PEEK_TOTAL_BUDGET:
            break
        if verified_safe_urls is not None and cand not in verified_safe_urls:
            if not await _is_safe_dash_url_async(cand):
                continue
            verified_safe_urls.add(cand)
        if cancel_event is not None and cancel_event.is_set():
            return 0
        cand_host = urlparse(cand).hostname or ""
        tried += 1
        remaining = _PEEK_TOTAL_BUDGET - (time.monotonic() - started)
        attempt_timeout = (
            DASH_ATTEMPT_TIMEOUT if tried <= _PEEK_MIN_MIRRORS else min(DASH_ATTEMPT_TIMEOUT, max(remaining, 0.1))
        )
        try:
            opened = await _open_cdn_track_cancellable(
                cand,
                req_headers,
                proxy_url,
                cancel_event,
                attempt_timeout=attempt_timeout,
            )
        except Exception as exc:
            _note_mirror_bad(cand_host)
            last_exc = exc
            continue
        if opened is None:
            return 0
        conn, resp_headers = opened
        try:
            if cancel_event is not None and cancel_event.is_set():
                return 0
            if resp_headers.status_code not in (200, 206):
                if resp_headers.status_code not in (403, 412, 514):
                    _note_mirror_bad(cand_host)
                last_exc = RuntimeError(f"HTTP {resp_headers.status_code}")
                continue
            _note_mirror_ok(cand_host)
            resp_hdrs = resp_headers.headers or {}
            size = 0
            if resp_headers.status_code == 206:
                _, _, total = _parse_content_range_full(resp_hdrs.get("content-range"))
                if not total or total <= 0:
                    continue
                size = total
            else:
                cl = resp_hdrs.get("content-length")
                if not cl:
                    return 0
                try:
                    size = int(cl)
                except TypeError, ValueError:
                    return 0
            if size > _max_download_track_bytes():
                raise RuntimeError(f"this instance maximum allowed download size is {_max_download_size_mb()} MB")
            return max(size, 0)
        finally:
            await conn.close()
    if last_exc is not None:
        print(f"[DashProxy] size peek failed on all mirrors: {last_exc}")
    return 0


async def _download_job_track(
    job: _DownloadJob,
    urls: list[str],
    headers: dict,
    proxy_url: str | None,
    dest_path: str,
    expected_size: int,
    label: str,
    refresh_cb,
    *,
    verified_safe_urls: set[str] | None = None,
) -> int:
    return await _download_track_file(
        urls,
        headers,
        proxy_url,
        dest_path,
        expected_size,
        f"{job.vid}:{job.idx} {label}",
        progress_cb=job.add_progress,
        cancel_event=job.cancel_event,
        note_cb=job.set_note,
        rewind_cb=job.rewind_progress,
        refresh_cb=refresh_cb,
        verified_safe_urls=verified_safe_urls,
    )


def _check_job_download_results(job: _DownloadJob, *results: tuple[int, str]):
    if any(n == _DOWNLOAD_CANCELLED for n, _ in results):
        raise _JobCancelled()
    job.throw_if_cancelled()
    for n, label in results:
        if n < 0:
            raise RuntimeError(f"{label} download failed")


async def _mux_and_cleanup_job(job: _DownloadJob, mux_cb, *temp_paths: str):
    job.state = "muxing"
    job.set_note(None)
    job.speed_bps = 0.0
    job.touch()
    await mux_cb()
    for p in temp_paths:
        try:
            await asyncio.to_thread(os.remove, p)
        except Exception:
            pass


async def _run_dash_job(job: _DownloadJob, dash_data: dict):
    """Download video + audio tracks, audio-only, or video-only, then ffmpeg remux."""
    max_qn = min(job.qual, _FREE_DOWNLOAD_MAX_QN) if job.qual > 0 else _FREE_DOWNLOAD_MAX_QN
    if job.mode == "audio":
        video = None
        audio = _pick_audio_track(
            dash_data,
            audio_qn=job.audio_qn or (job.qual if job.qual >= 30000 else None),
            audio_cid=job.audio_cid,
        )
        if not audio:
            raise RuntimeError("no suitable DASH audio track for download")
        vurls = []
        v_verified: set[str] = set()
        aurls = _dash_candidate_urls(audio)
        if not aurls:
            raise RuntimeError("track has no URL")
        aurls, a_verified = await _filter_eager_safe_dash_urls(aurls, check_url=_is_safe_dash_url_async)
        if not aurls:
            raise RuntimeError("invalid CDN target")
    elif job.mode == "video_only":
        video, _ = _pick_download_tracks(dash_data, max_qn, video_cid=job.video_cid)
        if not video:
            raise RuntimeError("no suitable DASH video track for download")
        vurls = _dash_candidate_urls(video)
        if not vurls:
            raise RuntimeError("track has no URL")
        vurls, v_verified = await _filter_eager_safe_dash_urls(vurls, check_url=_is_safe_dash_url_async)
        if not vurls:
            raise RuntimeError("invalid CDN target")
        audio = None
        aurls = []
        a_verified: set[str] = set()
    else:
        video, audio = _pick_download_tracks(
            dash_data,
            max_qn,
            video_cid=job.video_cid,
            audio_qn=job.audio_qn,
            audio_cid=job.audio_cid,
        )
        if not video or not audio:
            raise RuntimeError("no suitable DASH tracks for download")
        vurls = _dash_candidate_urls(video)
        aurls = _dash_candidate_urls(audio)
        if not vurls or not aurls:
            raise RuntimeError("track has no URL")
        (vurls, v_verified), (aurls, a_verified) = await asyncio.gather(
            _filter_eager_safe_dash_urls(vurls, check_url=_is_safe_dash_url_async),
            _filter_eager_safe_dash_urls(aurls, check_url=_is_safe_dash_url_async),
        )
        if not vurls or not aurls:
            raise RuntimeError("invalid CDN target")

    proxy_url = Network.get_media_proxy()
    headers = await _build_dash_cdn_headers()

    tmpdir = await asyncio.to_thread(tempfile.mkdtemp, prefix=f"miku_dl_{job.job_id}_")
    job.tmpdir = tmpdir
    vpath = os.path.join(tmpdir, "video.m4s")
    apath = os.path.join(tmpdir, "audio.m4s")
    if audio is not None:
        is_flac, out_ext, _, audio_codec_label, a_qn, a_cid = _audio_output_meta(audio)
        try:
            a_bw = int(audio.get("bandwidth") or 0)
        except TypeError, ValueError:
            a_bw = 0
    else:
        is_flac, out_ext, audio_codec_label, a_qn, a_cid, a_bw = False, ".mp4", "", 0, 0, 0

    if job.mode == "audio":
        outpath = os.path.join(tmpdir, f"out{out_ext}")
        job.outpath = outpath
        job.actual_qn = a_qn
        job.filename = _safe_download_filename(job.vid, job.idx, a_qn, ext=out_ext)
        job.resolved = {
            "mode": "audio",
            "bitrate": round(a_bw / 1000) if a_bw > 0 else None,
            "codec": audio_codec_label,
            "container": out_ext.lstrip("."),
        }
        vsize = 0
        asize = await _peek_content_length(
            aurls,
            headers,
            proxy_url,
            cancel_event=job.cancel_event,
            verified_safe_urls=a_verified,
        )
        job.throw_if_cancelled()
    elif job.mode == "video_only":
        outpath = os.path.join(tmpdir, "out.mp4")
        job.outpath = outpath
        actual_qn = int(video.get("id") or max_qn)
        job.actual_qn = actual_qn
        job.filename = _safe_download_filename(job.vid, job.idx, actual_qn, ext=".mp4")
        try:
            v_height = int(video.get("height") or 0)
        except TypeError, ValueError:
            v_height = 0
        try:
            v_cid_resolved = int(video.get("codecid") or 0)
        except TypeError, ValueError:
            v_cid_resolved = 0
        job.resolved = {
            "mode": "video_only",
            "height": v_height or None,
            "codec": _video_codec_label(v_cid_resolved, str(video.get("codecs") or "")),
            "container": "mp4",
        }
        vsize = await _peek_content_length(
            vurls,
            headers,
            proxy_url,
            cancel_event=job.cancel_event,
            verified_safe_urls=v_verified,
        )
        job.throw_if_cancelled()
        asize = 0
    else:
        video_ext = ".mkv" if is_flac else ".mp4"
        outpath = os.path.join(tmpdir, f"out{video_ext}")
        job.outpath = outpath
        actual_qn = int(video.get("id") or max_qn)
        job.actual_qn = actual_qn
        job.filename = _safe_download_filename(job.vid, job.idx, actual_qn, ext=video_ext)
        try:
            v_height = int(video.get("height") or 0)
        except TypeError, ValueError:
            v_height = 0
        try:
            v_cid_resolved = int(video.get("codecid") or 0)
        except TypeError, ValueError:
            v_cid_resolved = 0
        job.resolved = {
            "mode": "video",
            "height": v_height or None,
            "codec": _video_codec_label(v_cid_resolved, str(video.get("codecs") or "")),
            "audio_bitrate": round(a_bw / 1000) if a_bw > 0 else None,
            "audio_codec": audio_codec_label,
            "container": video_ext.lstrip("."),
        }
        peek_results = await asyncio.gather(
            _peek_content_length(
                vurls,
                headers,
                proxy_url,
                cancel_event=job.cancel_event,
                verified_safe_urls=v_verified,
            ),
            _peek_content_length(
                aurls,
                headers,
                proxy_url,
                cancel_event=job.cancel_event,
                verified_safe_urls=a_verified,
            ),
            return_exceptions=True,
        )
        job.throw_if_cancelled()
        for res in peek_results:
            if isinstance(res, BaseException):
                raise res
        vsize, asize = peek_results

    job.total_bytes = vsize + asize
    job.state = "downloading"
    job.touch()

    try:
        v_qn = int(video.get("id") or 0) if video else 0
    except TypeError, ValueError:
        v_qn = 0
    try:
        v_cid = int(video.get("codecid") or 0) if video else 0
    except TypeError, ValueError:
        v_cid = 0

    async def _refresh_video_urls():
        return await _refresh_track_urls(job.vid, job.idx, "video", v_qn, v_cid, max_qn, job_id=job.job_id)

    async def _refresh_audio_urls():
        return await _refresh_track_urls(job.vid, job.idx, "audio", a_qn, a_cid, max_qn, job_id=job.job_id)

    if job.mode == "audio":
        an = await _download_job_track(
            job,
            aurls,
            headers,
            proxy_url,
            apath,
            asize,
            "audio",
            _refresh_audio_urls,
            verified_safe_urls=a_verified,
        )
        _check_job_download_results(job, (an, "audio track"))
        await _mux_and_cleanup_job(
            job,
            lambda: _remux_audio_track(apath, outpath, is_flac=is_flac, job=job),
            apath,
        )
    elif job.mode == "video_only":
        vn = await _download_job_track(
            job,
            vurls,
            headers,
            proxy_url,
            vpath,
            vsize,
            "video",
            _refresh_video_urls,
            verified_safe_urls=v_verified,
        )
        _check_job_download_results(job, (vn, "video track"))
        await _mux_and_cleanup_job(
            job,
            lambda: _remux_video_track(vpath, outpath, job=job),
            vpath,
        )
    else:
        # Video + audio fetch concurrently (like dash.js's two adaptation sets):
        # independent files, shared progress/cancel accounting. All shared-state
        # updates are synchronous (no awaits inside), so coroutines cannot
        # interleave mid-update on the single event loop. Callees never raise
        # (they return byte counts / _DOWNLOAD_CANCELLED), so gather is safe.
        vn, an = await asyncio.gather(
            _download_job_track(
                job,
                vurls,
                headers,
                proxy_url,
                vpath,
                vsize,
                "video",
                _refresh_video_urls,
                verified_safe_urls=v_verified,
            ),
            _download_job_track(
                job,
                aurls,
                headers,
                proxy_url,
                apath,
                asize,
                "audio",
                _refresh_audio_urls,
                verified_safe_urls=a_verified,
            ),
        )
        _check_job_download_results(job, (vn, "video track"), (an, "audio track"))
        await _mux_and_cleanup_job(
            job,
            lambda: _mux_tracks(vpath, apath, outpath, is_mkv=is_flac, job=job),
            vpath,
            apath,
        )


async def _run_durl_job(job: _DownloadJob):
    """Download fallback for durl-only videos: progressive MP4, no mux step."""
    if job.mode != "video":
        raise RuntimeError("Audio-only and video-only downloads require DASH streams")
    try:
        cred = shared.appcred if is_cred_active(shared.appcred) else None
        v = _make_video(job.vid, cred)
    except Exception:
        raise RuntimeError("invalid video ID") from None
    try:
        async with asyncio.timeout(DASH_FETCH_TIMEOUT):
            play_data = await video_get_dash_for_qn(v, job.idx)
    except Exception as exc:
        print(f"[DashProxy] job {job.job_id} durl fetch failed: {exc}")
        play_data = None
    job.throw_if_cancelled()
    try:
        url, qn, ext = await _resolve_durl_download(v, job.vid, job.idx, job.qual, play_data=play_data)
    except _DurlResolveError as exc:
        raise RuntimeError(str(exc)) from None
    job.actual_qn = qn
    durl_urls = [url]
    bak = await run_with_breaker(appredis, lambda: appredis.get(f"mikuinv_{job.vid}_{job.idx}_{qn}_bak"))
    if bak:
        if isinstance(bak, bytes):
            bak = bak.decode()
        if bak and bak != url and _is_safe_dash_url(bak):
            durl_urls.append(bak)
    safe_checks = await asyncio.gather(*(_is_safe_dash_url_async(u) for u in durl_urls))
    durl_urls = [u for u, ok in zip(durl_urls, safe_checks, strict=False) if ok]
    if not durl_urls:
        raise RuntimeError("invalid CDN target")

    tmpdir = await asyncio.to_thread(tempfile.mkdtemp, prefix=f"miku_dl_{job.job_id}_")
    job.tmpdir = tmpdir
    outpath = os.path.join(tmpdir, f"out{ext}")
    job.outpath = outpath
    job.filename = _safe_download_filename(job.vid, job.idx, qn, ext)

    headers = await _build_dash_cdn_headers()
    proxy_url = Network.get_media_proxy()
    job.total_bytes = await _peek_content_length(durl_urls, headers, proxy_url, cancel_event=job.cancel_event)
    job.throw_if_cancelled()
    job.state = "downloading"
    job.touch()

    async def _refresh_durl_urls():
        """Re-resolve fresh progressive URLs for the *same* quality.

        Drops the quality-list cache so every quality is re-fetched (never
        reusing the possibly-stale initial ``durl``), then resolves again.
        A refreshed response pointing at a different quality is declined:
        switching files mid-download would corrupt it.
        """
        await run_with_breaker(appredis, lambda: appredis.delete(f"mikuinv_{job.vid}_{job.idx}"))
        ladder = {
            "support_formats": (play_data or {}).get("support_formats") or [],
            "quality": job.qual,
            "durl": None,
        }
        try:
            url2, qn2, _ext2 = await _resolve_durl_download(v, job.vid, job.idx, job.qual, play_data=ladder)
        except _DurlResolveError:
            return None
        if qn2 != qn:
            print(f"[DashProxy] job {job.job_id} refresh changed quality (want {qn}, got {qn2}), declining")
            return None
        urls2 = [url2]
        bak2 = await run_with_breaker(appredis, lambda: appredis.get(f"mikuinv_{job.vid}_{job.idx}_{qn2}_bak"))
        if bak2:
            if isinstance(bak2, bytes):
                bak2 = bak2.decode()
            if bak2 and bak2 != url2 and _is_safe_dash_url(bak2):
                urls2.append(bak2)
        checks = await asyncio.gather(*(_is_safe_dash_url_async(u) for u in urls2))
        urls2 = [u for u, ok in zip(urls2, checks, strict=False) if ok]
        return urls2 or None

    n = await _download_track_file(
        durl_urls,
        headers,
        proxy_url,
        outpath,
        job.total_bytes,
        f"{job.vid}:{job.idx} progressive",
        progress_cb=job.add_progress,
        cancel_event=job.cancel_event,
        note_cb=job.set_note,
        rewind_cb=job.rewind_progress,
        refresh_cb=_refresh_durl_urls,
    )
    if n == _DOWNLOAD_CANCELLED:
        raise _JobCancelled()
    if n < 0:
        raise RuntimeError("progressive download failed")


async def _run_download_job(job: _DownloadJob):
    """Background worker: resolve -> download (-> mux) -> ready. Never raises."""
    acquired = False
    try:
        await _job_slots.acquire()
        acquired = True
        job.throw_if_cancelled()
        job.state = "resolving"
        job.touch()
        dash_data = await _load_dash_data(job.vid, job.idx)
        job.throw_if_cancelled()
        if has_valid_dash_tracks(dash_data):
            await _run_dash_job(job, dash_data)
        else:
            await _run_durl_job(job)
        job.throw_if_cancelled()
        if not job.outpath:
            raise RuntimeError("finished file missing")
        try:
            job.disk_bytes = await asyncio.to_thread(os.path.getsize, job.outpath)
        except FileNotFoundError:
            raise RuntimeError("finished file missing") from None
        except OSError:
            job.disk_bytes = 0
        job.throw_if_cancelled()
        disk_budget = _max_download_disk_bytes()
        if job.disk_bytes > disk_budget:
            raise RuntimeError(
                f"Download exceeds disk quota ({job.disk_bytes // (1024 * 1024)} MB > {disk_budget // (1024 * 1024)} MB)"
            )
        job.state = "ready"
        job.set_note(None)
        job.speed_bps = 0.0
        job.touch()
        await _sweep_jobs()
        print(f"[DashProxy] download job {job.job_id} ready: {job.filename}")
    except _JobCancelled, asyncio.CancelledError:
        job.cancel_event.set()
        proc = job.ffmpeg_proc
        if proc is not None and proc.returncode is None:
            try:
                proc.kill()
            except Exception:
                pass
        job.state = "cancelled"
        job.touch()
        print(f"[DashProxy] download job {job.job_id} cancelled")
    except Exception as exc:
        job.state = "error"
        job.error = str(exc)[:300]
        job.touch()
        print(f"[DashProxy] download job {job.job_id} error: {exc}")
    finally:
        if acquired:
            _job_slots.release()
        if job.state in ("error", "cancelled"):
            await asyncio.shield(asyncio.to_thread(_remove_job_tmpdir, job))
        job.touch()


@dash_proxy_bp.route("/download/status/<job_id>")
@rate_limit(**RATE_LIMITS["proxy"])
async def download_status(job_id):
    """Live progress for a download job (polled by the floating dialog)."""
    await _sweep_jobs()
    job = await _get_job(job_id)
    if job is None:
        return jsonify({"error": "job not found or expired"}), 404
    return jsonify(job.to_status())


@dash_proxy_bp.route("/download/file/<job_id>")
@rate_limit(**RATE_LIMITS["proxy"])
async def download_file(job_id):
    """Stream the finished file as an attachment. Kept until TTL for retries."""
    await _sweep_jobs()
    if not job_id or len(job_id) > 64:
        return jsonify({"error": "job not found or expired"}), 404
    async with _jobs_lock:
        job = _download_jobs.get(job_id)
        if job is None:
            return jsonify({"error": "job not found or expired"}), 404
        if job.state != "ready":
            return jsonify(job.to_status()), 409
        outpath = job.outpath
        if not outpath:
            return jsonify({"error": "file no longer available"}), 410
        job.active_streams += 1

    loop = asyncio.get_running_loop()
    f = None
    try:
        size = await asyncio.to_thread(os.path.getsize, outpath)
        f = await asyncio.to_thread(open, outpath, "rb")
    except OSError:
        if f is not None:
            await asyncio.to_thread(_close_file_quietly, f)
        job.active_streams = max(0, job.active_streams - 1)
        return jsonify({"error": "file no longer available"}), 410
    except BaseException:
        if f is not None:
            if not loop.is_closed():
                loop.run_in_executor(None, _close_file_quietly, f)
            else:
                _close_file_quietly(f)
        job.active_streams = max(0, job.active_streams - 1)
        raise

    released = False
    delivery_task = asyncio.current_task()

    async def cleanup_async():
        nonlocal released
        if released:
            return
        released = True
        if delivery_task is not None:
            delivery_task.remove_done_callback(cleanup_sync)
        try:
            await asyncio.shield(asyncio.to_thread(_close_file_quietly, f))
        finally:
            job.active_streams = max(0, job.active_streams - 1)

    def cleanup_sync(_task=None):
        nonlocal released
        if released:
            return
        released = True
        if delivery_task is not None:
            delivery_task.remove_done_callback(cleanup_sync)
        job.active_streams = max(0, job.active_streams - 1)
        if not loop.is_closed():
            loop.run_in_executor(None, _close_file_quietly, f)
        else:
            _close_file_quietly(f)

    async def generate():
        try:
            while True:
                chunk = await asyncio.to_thread(f.read, 512 * 1024)
                if not chunk:
                    break
                yield chunk
        finally:
            await cleanup_async()

    class DownloadBody(IterableBody):
        async def __aexit__(self, exc_type, exc_value, tb):
            try:
                await super().__aexit__(exc_type, exc_value, tb)
            finally:
                await cleanup_async()

    if delivery_task is not None:
        delivery_task.add_done_callback(cleanup_sync)

    lower_out = outpath.lower()
    if lower_out.endswith(".flv"):
        ext, content_type = ".flv", "video/x-flv"
    elif lower_out.endswith(".mkv"):
        ext, content_type = ".mkv", "video/x-matroska"
    elif lower_out.endswith(".m4a"):
        ext, content_type = ".m4a", "audio/mp4"
    elif lower_out.endswith(".flac"):
        ext, content_type = ".flac", "audio/flac"
    else:
        ext, content_type = ".mp4", "video/mp4"
    resp = Response(DownloadBody(generate()))
    resp.headers["Content-Type"] = content_type
    resp.headers["Content-Length"] = str(size)
    resp.headers["Content-Disposition"] = _build_content_disposition(
        job.vid, job.idx, job.actual_qn or job.qual, ext=ext, title=job.title
    )
    resp.headers["X-Accel-Buffering"] = "no"
    return resp


async def shutdown_download_jobs() -> None:
    """Cancel active download jobs, kill ffmpeg subprocesses, and remove all tmpdirs."""
    async with _jobs_lock:
        jobs = list(_download_jobs.values())
        _download_jobs.clear()
        _legacy_ip_active.clear()
    tasks = []
    for job in jobs:
        if job.state not in ("ready", "error", "cancelled"):
            job.state = "cancelled"
        job.cancel_event.set()
        proc = job.ffmpeg_proc
        if proc is not None and proc.returncode is None:
            try:
                proc.kill()
            except Exception:
                pass
        if job.task is not None and not job.task.done():
            job.task.cancel()
            tasks.append(job.task)
    if tasks:
        done, _ = await asyncio.wait(tasks, timeout=5.0)
        for task in done:
            if not task.cancelled():
                try:
                    task.exception()
                except Exception:
                    pass
    for job in jobs:
        await asyncio.to_thread(_remove_job_tmpdir, job)


@dash_proxy_bp.route("/download/cancel/<job_id>", methods=["POST"])
@csrf_protect()
@rate_limit(**RATE_LIMITS["normal"])
async def download_cancel(job_id):
    """Abort a running/queued job and delete its temp files."""
    await _sweep_jobs()
    status = await cancel_download_job(job_id)
    if status is None:
        return jsonify({"error": "job not found or expired"}), 404
    return jsonify(status)
