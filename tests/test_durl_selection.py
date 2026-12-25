# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for DURL fallback and progressive stream selection."""

import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import miku.dash.fetch as dash_fetch
from miku.dash.fetch import _is_final_play_data, _parse_pgc_playurl, _select_durl_results


def durl_result(actual, requested, description):
    return {"quality": actual, "_requested_qn": requested, "new_description": description, "ext": ".mp4"}


class DurlSelectionTests(unittest.TestCase):
    def test_mixed_results_keep_distinct_qualities_and_prefer_exact(self):
        for exact_first in (True, False):
            with self.subTest(exact_first=exact_first):
                exact = durl_result(64, 64, "720p exact")
                duplicate = durl_result(64, 80, "1080p requested")
                results = [exact, duplicate] if exact_first else [duplicate, exact]
                results.extend([durl_result(32, 16, "360p requested"), None])
                picked = _select_durl_results(results, {"support_formats": [{"quality": "32", "display_desc": "480p"}]})
                self.assertEqual([r["quality"] for r in picked], [64, 32])
                self.assertIs(picked[0], exact)
                self.assertEqual([r["new_description"] for r in picked], ["720p exact", "480p"])
                self.assertTrue(all("_requested_qn" not in r for r in picked))

    def test_all_mismatches_keep_single_best_with_malformed_formats(self):
        picked = _select_durl_results(
            [durl_result(32, 16, "360p"), durl_result(64, 80, "1080p")],
            {
                "support_formats": [
                    None,
                    "bad",
                    42,
                    [],
                    {},
                    {"quality": "invalid", "new_description": "bad"},
                    {"quality": "64", "new_description": "720p", "display_desc": "alternate"},
                ]
            },
        )
        self.assertEqual(picked, [{"quality": 64, "new_description": "720p", "ext": ".mp4"}])

    def test_missing_description_preserves_existing_fallback(self):
        self.assertEqual(
            _select_durl_results([durl_result(32, 80, "existing")], None),
            [{"quality": 32, "new_description": "existing", "ext": ".mp4"}],
        )

    def test_empty_results(self):
        self.assertEqual(_select_durl_results([None], None), [])

    def test_parse_pgc_playurl_preserves_durls_and_normalizes_backup_url(self):
        payload = {
            "code": 0,
            "result": {
                "video_info": {
                    "quality": 80,
                    "support_formats": [
                        {"quality": 80, "new_description": "1080P"},
                        {"quality": 64, "new_description": "720P"},
                    ],
                    "durls": [
                        {
                            "quality": 80,
                            "durl": [
                                {"url": "https://cdn.example/80.mp4", "backupUrl": ["https://bak.example/80.mp4"]}
                            ],
                        },
                        {
                            "quality": 64,
                            "durl": [
                                {"url": "https://cdn.example/64.mp4", "backup_url": ["https://bak.example/64.mp4"]}
                            ],
                        },
                    ],
                }
            },
        }
        parsed = _parse_pgc_playurl(payload)
        self.assertIsNotNone(parsed)
        self.assertEqual(len(parsed["durls"]), 2)
        self.assertEqual(parsed["durls"][0]["durl"][0]["backup_url"], ["https://bak.example/80.mp4"])
        self.assertEqual(parsed["durls"][1]["durl"][0]["backup_url"], ["https://bak.example/64.mp4"])
        self.assertTrue(_is_final_play_data(parsed))


class PgcDurlsFallbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_fetch_durl_supported_src_reuses_pgc_durls_without_per_quality_fetches(self):
        play_data = {
            "support_formats": [
                {"quality": 80, "new_description": "1080P 高清"},
                {"quality": 64, "display_desc": "720P"},
            ],
            "durls": [
                {
                    "quality": 80,
                    "durl": [{"url": "https://cdn.example/80.mp4", "backupUrl": ["https://bak.example/80.mp4"]}],
                },
                {"quality": "bad", "durl": [{"url": "https://cdn.example/bad.mp4"}]},
                {"quality": True, "durl": [{"url": "https://cdn.example/bool.mp4"}]},
                {"quality": 32, "durl": [{"url": ""}]},
                {"quality": 64, "durl": [{"url": "https://cdn.example/64.flv"}]},
            ],
        }
        fake_redis = MagicMock()
        fake_redis.get = AsyncMock(return_value=None)
        fake_redis.setex = AsyncMock(return_value=True)
        pipe = MagicMock()
        pipe.__aenter__ = AsyncMock(return_value=pipe)
        pipe.__aexit__ = AsyncMock(return_value=False)
        pipe.setex = MagicMock()
        pipe.execute = AsyncMock(return_value=[True, True])
        fake_redis.pipeline = MagicMock(return_value=pipe)

        dash_fetch._durl_mem.clear()
        with (
            patch.object(dash_fetch, "appredis", fake_redis),
            patch.object(
                dash_fetch, "_fetch_single_durl", AsyncMock(side_effect=AssertionError("must not fetch"))
            ) as mock_single,
        ):
            supported = await dash_fetch.fetch_durl_supported_src(
                MagicMock(), "BV1xx411c7mD", 0, play_data=play_data, ep_id=12345
            )

        mock_single.assert_not_called()
        self.assertEqual(
            supported,
            [
                {"quality": 80, "new_description": "1080P 高清", "ext": ".mp4"},
                {"quality": 64, "new_description": "720P", "ext": ".flv"},
            ],
        )
        self.assertEqual(dash_fetch._durl_mem_get("mikuinv_BV1xx411c7mD_0_80"), "https://cdn.example/80.mp4")
        self.assertEqual(dash_fetch._durl_mem_get("mikuinv_BV1xx411c7mD_0_64"), "https://cdn.example/64.flv")

    async def test_fetch_single_durl_pgc_matches_qn_from_durls_and_falls_back_to_durl(self):
        fake_v = MagicMock()
        fake_v.credential = None
        pgc_resp = {
            "code": 0,
            "result": {
                "video_info": {
                    "quality": 32,
                    "durl": [{"url": "https://cdn.example/fallback32.mp4"}],
                    "durls": [
                        {"quality": 80, "durl": [{"url": "https://cdn.example/80.mp4"}]},
                        {"quality": 64, "durl": [{"url": "https://cdn.example/64.mp4"}]},
                    ],
                }
            },
        }
        with patch.object(dash_fetch, "_fetch_pgc_playurl", AsyncMock(return_value=pgc_resp)):
            matched = await dash_fetch._fetch_single_durl_pgc(fake_v, {"avid": 1, "qn": 64}, ep_id=999)
            fallback = await dash_fetch._fetch_single_durl_pgc(fake_v, {"avid": 1, "qn": 16}, ep_id=999)

        self.assertIsNotNone(matched)
        self.assertEqual(matched["quality"], 64)
        self.assertEqual(matched["durl"][0]["url"], "https://cdn.example/64.mp4")
        self.assertIsNotNone(fallback)
        self.assertEqual(fallback["quality"], 32)
        self.assertEqual(fallback["durl"][0]["url"], "https://cdn.example/fallback32.mp4")

    async def test_resolve_durl_download_clears_both_durl_and_durls_on_force_retry(self):
        seen_play_data = []

        async def fake_fetch_supported(v, vid, idx, play_data=None, force=False, **kwargs):
            seen_play_data.append((force, play_data))
            if force:
                dash_fetch._durl_mem_put("mikuinv_BV1xx411c7mD_0_64", "https://cdn.example/fresh64.mp4")
            return [{"quality": 64, "new_description": "720P", "ext": ".mp4"}]

        dash_fetch._durl_mem.clear()
        with (
            patch.object(dash_fetch, "fetch_durl_supported_src", side_effect=fake_fetch_supported),
            patch.object(dash_fetch, "_dash_redis_get", AsyncMock(return_value=None)),
        ):
            url, qn, ext = await dash_fetch._resolve_durl_download(
                MagicMock(),
                "BV1xx411c7mD",
                0,
                64,
                play_data={
                    "durl": [{"url": "https://stale/64.mp4"}],
                    "durls": [{"quality": 64, "durl": [{"url": "https://stale/64.mp4"}]}],
                    "support_formats": [{"quality": 64, "new_description": "720P"}],
                },
            )

        self.assertEqual((url, qn, ext), ("https://cdn.example/fresh64.mp4", 64, ".mp4"))
        self.assertEqual(len(seen_play_data), 2)
        self.assertFalse(seen_play_data[0][0])
        self.assertTrue(seen_play_data[1][0])
        self.assertIsNone(seen_play_data[1][1]["durl"])
        self.assertIsNone(seen_play_data[1][1]["durls"])

    async def test_fetch_single_durl_pgc_accepts_downgraded_durls_when_no_top_level_durl(self):
        fake_v = MagicMock()
        fake_v.credential = None
        pgc_resp = {
            "code": 0,
            "result": {
                "video_info": {
                    "quality": 64,
                    "durls": [
                        {"quality": True, "durl": [{"url": "https://cdn.example/bool.mp4"}]},
                        {"quality": 80, "durl": [{"url": ""}]},
                        {"quality": 32, "durl": [{"url": "https://cdn.example/32.mp4"}]},
                        {"quality": 64, "durl": [{"url": "https://cdn.example/64.mp4"}]},
                    ],
                }
            },
        }
        with patch.object(dash_fetch, "_fetch_pgc_playurl", AsyncMock(return_value=pgc_resp)):
            downgraded = await dash_fetch._fetch_single_durl_pgc(fake_v, {"avid": 1, "qn": 80}, ep_id=999)
            all_above = await dash_fetch._fetch_single_durl_pgc(fake_v, {"avid": 1, "qn": 16}, ep_id=999)
            no_target = await dash_fetch._fetch_single_durl_pgc(fake_v, {"avid": 1}, ep_id=999)

        self.assertEqual(downgraded["quality"], 64)
        self.assertEqual(downgraded["durl"][0]["url"], "https://cdn.example/64.mp4")
        self.assertEqual(all_above["quality"], 64)
        self.assertEqual(no_target["quality"], 64)

    def test_durl_quality_list_prioritizes_accept_quality_and_includes_reported_quality(self):
        play_data = {
            "quality": 16,
            "accept_quality": [64, 32],
            "support_formats": [
                {"quality": 120, "new_description": "4K"},
                {"quality": 116, "new_description": "1080P60"},
                {"quality": 112, "new_description": "1080P+"},
                {"quality": 80, "new_description": "1080P"},
                {"quality": 64, "new_description": "720P"},
                {"quality": 32, "new_description": "480P"},
                {"quality": 16, "new_description": "360P"},
            ],
        }
        picked = dash_fetch._durl_quality_list(play_data, max_qualities=4)
        qns = [qn for qn, _ in picked]
        self.assertEqual(len(picked), 4)
        self.assertIn(64, qns)
        self.assertIn(32, qns)
        self.assertIn(16, qns)

    async def test_durl_and_dash_helpers_guard_malformed_payload_types(self):
        # _cache_durl_entry guards non-list durl, non-str url, and non-list/non-str backup_url
        for bad_node in (
            {"durl": {"url": "https://cdn.example/a.mp4"}},
            {"durl": 123},
            {"durl": [{"url": 12345}]},
            {"durl": [{"url": ["https://cdn.example/a.mp4"]}]},
        ):
            with self.subTest(bad_node=bad_node):
                res = await dash_fetch._cache_durl_entry("BV1bad", 0, 64, "720P", bad_node)
                self.assertIsNone(res)

        with patch.object(dash_fetch, "run_with_breaker", AsyncMock(return_value=None)):
            ok_res = await dash_fetch._cache_durl_entry(
                "BV1badbak",
                0,
                64,
                "720P",
                {"quality": 64, "durl": [{"url": "https://cdn.example/ok.mp4", "backup_url": "not-a-list"}]},
            )
            self.assertIsNotNone(ok_res)
            self.assertEqual(ok_res["quality"], 64)

        # _choose_durl_entry ignores None, non-int, and bool quality entries
        self.assertIsNone(dash_fetch._choose_durl_entry([{"quality": None}, {"quality": "80"}, {"quality": True}], 64))
        self.assertEqual(
            dash_fetch._choose_durl_entry(
                [{"quality": True, "ext": ".flv"}, {"quality": None}, {"quality": 64, "ext": ".mp4"}],
                80,
            ),
            (64, ".mp4"),
        )

        # _resolve_durl_download retries with force=True when cached supported_src has only invalid qualities
        dash_fetch._durl_mem.clear()
        dash_fetch._durl_mem_put("mikuinv_BV1badqual_0_64", "https://cdn.example/fresh.mp4")
        self.addCleanup(dash_fetch._durl_mem_delete, "mikuinv_BV1badqual_0_64")
        with (
            patch.object(
                dash_fetch,
                "fetch_durl_supported_src",
                AsyncMock(side_effect=[[{"quality": None}], [{"quality": 64, "ext": ".mp4"}]]),
            ),
            patch.object(dash_fetch, "run_with_breaker", AsyncMock(return_value=dash_fetch._DASH_REDIS_UNAVAILABLE)),
        ):
            url, qn, ext = await dash_fetch._resolve_durl_download(MagicMock(), "BV1badqual", 0, 64)
        self.assertEqual((url, qn, ext), ("https://cdn.example/fresh.mp4", 64, ".mp4"))

        # _lookup_track returns None when dash is a truthy non-dict
        for bad_dash in (["bad"], "bad", 123):
            with self.subTest(bad_dash=bad_dash):
                self.assertIsNone(dash_fetch._lookup_track({"dash": bad_dash}, "video", 80, 7))

    async def test_fetch_single_durl_ugc_passes_active_operator_credentials_and_keeps_pgc_fallback(self):
        from miku.api.credential import Credential
        from miku.api.exceptions import ResponseCodeException

        active_cred = Credential(sessdata="sess123", bili_jct="jct456")
        inactive_cred = Credential()

        captured_api_calls: list[dict] = []

        class _FakeApi:
            def __init__(self, url, method, **kwargs):
                self.url = url
                self.method = method
                self.kwargs = kwargs
                self.params = {}
                captured_api_calls.append(kwargs)

            async def request(self):
                return {"durl": [{"url": "https://cdn.example/ugc.mp4"}], "quality": 80}

        fake_v = MagicMock()
        fake_v.get_aid.return_value = 12345
        fake_v.credential = active_cred

        with (
            patch("miku.api.client.Api", _FakeApi),
            patch.object(dash_fetch, "is_cred_active", return_value=True),
        ):
            res_active = await dash_fetch._fetch_single_durl_ugc(fake_v, 999, 80)

        self.assertIsNotNone(res_active)
        self.assertEqual(len(captured_api_calls), 1)
        self.assertFalse(captured_api_calls[0]["verify"])
        self.assertTrue(captured_api_calls[0]["use_credential"])
        self.assertIs(captured_api_calls[0]["credential"], active_cred)

        # Inactive credential sets use_credential=False and credential=None
        captured_api_calls.clear()
        fake_v.credential = inactive_cred
        with (
            patch("miku.api.client.Api", _FakeApi),
            patch.object(dash_fetch, "is_cred_active", return_value=False),
        ):
            res_inactive = await dash_fetch._fetch_single_durl_ugc(fake_v, 999, 64)

        self.assertIsNotNone(res_inactive)
        self.assertEqual(len(captured_api_calls), 1)
        self.assertFalse(captured_api_calls[0]["verify"])
        self.assertFalse(captured_api_calls[0]["use_credential"])
        self.assertIsNone(captured_api_calls[0]["credential"])

        # -404 triggers PGC fallback when fallback_pgc_on_404=True
        class _Fake404Api:
            def __init__(self, *args, **kwargs):
                self.params = {}

            async def request(self):
                raise ResponseCodeException(-404, "not found")

        pgc_fallback = AsyncMock(return_value={"durl": [{"url": "https://cdn.example/pgc.mp4"}], "quality": 64})
        with (
            patch("miku.api.client.Api", _Fake404Api),
            patch.object(dash_fetch, "_fetch_single_durl_pgc", pgc_fallback),
        ):
            res_pgc = await dash_fetch._fetch_single_durl_ugc(fake_v, 999, 64, fallback_pgc_on_404=True, ep_id=777)

        self.assertEqual(res_pgc["durl"][0]["url"], "https://cdn.example/pgc.mp4")
        pgc_fallback.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
