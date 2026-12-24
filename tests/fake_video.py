"""Shared fake Video API double for unit tests."""

from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import Any


class FakeVideo:
    """Configurable Video stub with a .factory() helper for patching miku.api.video.Video."""

    def __init__(
        self,
        bvid: str | None = None,
        aid: int | None = None,
        credential: Any = None,
        *,
        info: dict[str, Any] | Callable[..., Any] | None = None,
        tags: list[Any] | Callable[..., Any] | None = None,
        related: list[Any] | Callable[..., Any] | None = None,
        pages: list[Any] | Callable[..., Any] | None = None,
        dash_playurl: dict[str, Any] | Callable[..., Any] | None = None,
        danmaku_xml: str | Callable[..., Any] = "",
        subtitle_meta: list[Any] | Callable[..., Any] | None = None,
        default_bvid: str = "BV1xx411c7mD",
        default_aid: int = 170001,
    ) -> None:
        self._bvid = bvid if bvid is not None else default_bvid
        self._aid = aid if aid is not None else default_aid
        self.credential = credential
        self._info = {} if info is None else info
        self._tags = [] if tags is None else tags
        self._related = [] if related is None else related
        self._pages = [] if pages is None else pages
        self._dash_playurl = {"dash": None} if dash_playurl is None else dash_playurl
        self._danmaku_xml = danmaku_xml
        self._subtitle_meta = [] if subtitle_meta is None else subtitle_meta

    @classmethod
    def factory(
        cls,
        *,
        info: dict[str, Any] | Callable[..., Any] | None = None,
        tags: list[Any] | Callable[..., Any] | None = None,
        related: list[Any] | Callable[..., Any] | None = None,
        pages: list[Any] | Callable[..., Any] | None = None,
        dash_playurl: dict[str, Any] | Callable[..., Any] | None = None,
        danmaku_xml: str | Callable[..., Any] = "",
        subtitle_meta: list[Any] | Callable[..., Any] | None = None,
        default_bvid: str = "BV1xx411c7mD",
        default_aid: int = 170001,
        record_init: list[dict[str, Any]] | None = None,
    ) -> type[FakeVideo]:
        """Return a FakeVideo subclass pre-configured with the given fixture responses."""

        class _ConfiguredFakeVideo(cls):
            def __init__(
                self,
                bvid: str | None = None,
                aid: int | None = None,
                credential: Any = None,
                *_args: Any,
                **_kwargs: Any,
            ) -> None:
                if record_init is not None:
                    record_init.append({"bvid": bvid, "aid": aid, "credential": credential})
                super().__init__(
                    bvid=bvid,
                    aid=aid,
                    credential=credential,
                    info=info,
                    tags=tags,
                    related=related,
                    pages=pages,
                    dash_playurl=dash_playurl,
                    danmaku_xml=danmaku_xml,
                    subtitle_meta=subtitle_meta,
                    default_bvid=default_bvid,
                    default_aid=default_aid,
                )

        return _ConfiguredFakeVideo

    def get_bvid(self) -> str:
        return self._bvid

    def get_aid(self) -> int:
        return self._aid

    async def get_info(self, **kwargs: Any) -> dict[str, Any]:
        if callable(self._info):
            res = self._info(**kwargs)
            return await res if inspect.isawaitable(res) else res
        return dict(self._info)

    async def get_tags(self, *args: Any, **kwargs: Any) -> list[Any]:
        if callable(self._tags):
            res = self._tags(*args, **kwargs)
            return await res if inspect.isawaitable(res) else res
        return list(self._tags)

    async def get_related(self, **kwargs: Any) -> list[Any]:
        if callable(self._related):
            res = self._related(**kwargs)
            return await res if inspect.isawaitable(res) else res
        return list(self._related)

    async def get_pages(self, **kwargs: Any) -> list[Any]:
        if callable(self._pages):
            res = self._pages(**kwargs)
            return await res if inspect.isawaitable(res) else res
        return list(self._pages)

    async def get_dash_playurl(self, page_index: int = 0, cid: int | None = None, **kwargs: Any) -> dict[str, Any]:
        if callable(self._dash_playurl):
            res = self._dash_playurl(page_index=page_index, cid=cid, **kwargs)
            return await res if inspect.isawaitable(res) else res
        return self._dash_playurl

    async def get_danmaku_xml(self, idx: int = 0, **kwargs: Any) -> str:
        if callable(self._danmaku_xml):
            res = self._danmaku_xml(idx, **kwargs)
            return await res if inspect.isawaitable(res) else res
        return self._danmaku_xml

    async def get_subtitle_meta(self, page_index: int = 0, **kwargs: Any) -> list[Any]:
        if callable(self._subtitle_meta):
            res = self._subtitle_meta(page_index=page_index, **kwargs)
            return await res if inspect.isawaitable(res) else res
        return list(self._subtitle_meta)
