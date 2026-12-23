# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import unittest
from unittest.mock import AsyncMock, patch

import miku.app
import miku.views.bangumi as views_bangumi
from fake_api import FakeApi


class BangumiNullFieldTests(unittest.IsolatedAsyncioTestCase):
    async def test_bangumi_home_handles_null_list(self):
        client = miku.app.app.test_client()
        with (
            patch("miku.api.client.Api", FakeApi.factory(response={"list": None, "has_next": 0})),
            patch.object(views_bangumi.shared, "cache_minutes", return_value=0),
        ):
            resp = await client.get("/bangumi/")

        self.assertEqual(resp.status_code, 200)

    async def test_bangumi_view_falls_back_to_section_when_main_section_is_null(self):
        class FakeBangumi:
            def __init__(self, *args, **kwargs):
                pass

            async def get_meta(self):
                return {
                    "media": {
                        "title": "Test Season",
                        "cover": "http://i0.hdslb.com/bfs/bangumi/cover.jpg",
                        "evaluate": "Desc",
                        "areas": [],
                        "styles": [],
                        "new_ep": {"index_show": "1 ep"},
                        "rating": {"score": 9.5, "count": 100},
                        "stat": {"views": 1000, "favorites": 50},
                    }
                }

            async def get_episode_list(self):
                return {
                    "main_section": None,
                    "section": [
                        None,
                        {
                            "episodes": [
                                {
                                    "id": 999,
                                    "title": "1",
                                    "long_title": "Fallback Episode",
                                    "bvid": "BV1xx411c7mD",
                                    "aid": 170001,
                                }
                            ]
                        },
                    ],
                }

        client = miku.app.app.test_client()
        with (
            patch.object(views_bangumi.bangumi, "Bangumi", FakeBangumi),
            patch.object(views_bangumi.shared, "cache_minutes", return_value=0),
        ):
            resp = await client.get("/bangumi/view/12345")

        self.assertEqual(resp.status_code, 200)
        body = await resp.get_data(as_text=True)
        self.assertIn("Test Season", body)
        self.assertIn("Fallback Episode", body)

    async def test_bangumi_view_handles_null_media_episodes(self):
        class FakeBangumi:
            def __init__(self, *args, **kwargs):
                pass

            async def get_meta(self):
                return {
                    "media": {
                        "title": "Season With Null Episodes",
                        "cover": "http://i0.hdslb.com/bfs/bangumi/cover.jpg",
                        "evaluate": "Desc",
                        "episodes": None,
                        "areas": [],
                        "styles": [],
                        "new_ep": {"index_show": "0 eps"},
                        "rating": {"score": 9.0, "count": 10},
                        "stat": {"views": 500, "favorites": 20},
                    }
                }

            async def get_episode_list(self):
                return {"main_section": None, "section": None}

        client = miku.app.app.test_client()
        with (
            patch.object(views_bangumi.bangumi, "Bangumi", FakeBangumi),
            patch.object(views_bangumi.shared, "cache_minutes", return_value=0),
            patch.object(views_bangumi.shared, "cache_set", AsyncMock()),
        ):
            resp = await client.get("/bangumi/view/12346")

        self.assertEqual(resp.status_code, 200)
        body = await resp.get_data(as_text=True)
        main_body = body.split("<main", 1)[1]
        self.assertIn("Season With Null Episodes", main_body)
        self.assertNotIn("Bangumi load failed", main_body)


if __name__ == "__main__":
    unittest.main()
