# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import unittest

from miku.media.cdn import (
    DEAD_BILIVIDEO_CDN_HOSTS,
    is_akamai_cdn_url,
    is_akamai_host,
    is_dead_bilivideo_host,
    is_mcdn_host,
    is_mcdn_url,
    is_rewritable_bilivideo_host,
    synthesize_bilivideo_mirrors,
)


class TestMediaCdnHelpers(unittest.TestCase):
    def test_mcdn_and_akamai_host_and_url_classification(self):
        self.assertTrue(is_mcdn_host("xy1.mcdn.bilivideo.cn"))
        self.assertTrue(is_mcdn_host("edge.mountaintoys.cn"))
        self.assertTrue(is_mcdn_host("node.szbdyd.com"))
        self.assertFalse(is_mcdn_host("evil-szbdyd.com"))
        self.assertFalse(is_mcdn_host("upos-sz-mirrorcos.bilivideo.com"))

        self.assertTrue(is_mcdn_url("https://upos-sz-mirrorcos.bilivideo.com/v1/resource/123.m4s"))
        self.assertTrue(is_mcdn_url("https://upos-sz-mirrorcos.bilivideo.com/video.m4s?os=mcdn"))
        self.assertFalse(is_mcdn_url("https://evil.com/video.m4s?ref=mcdn.bilivideo.cn"))

        self.assertTrue(is_akamai_host("akamaized.net"))
        self.assertTrue(is_akamai_host("upos-hz-mirrorakam.akamaized.net"))
        self.assertFalse(is_akamai_host("evil-akamaized.net"))
        self.assertTrue(is_akamai_cdn_url("https://upos-hz-mirrorakam.akamaized.net/track.m4s"))
        self.assertFalse(is_akamai_cdn_url("https://upos-hz-mirrorakam.akamaized.net/v1/resource/track.m4s"))

    def test_synthesize_bilivideo_mirrors_preserves_port_rejects_credentials_and_excludes_dead_hosts(self):
        dead_host = next(iter(DEAD_BILIVIDEO_CDN_HOSTS))
        self.assertTrue(is_dead_bilivideo_host(dead_host))
        self.assertFalse(is_rewritable_bilivideo_host(dead_host))

        mirrors = synthesize_bilivideo_mirrors(
            "https://upos-sz-mirrorcos.bilivideo.com:8443/upgcxcode/1.m4s?os=upos",
            [
                "upos-sz-mirrorcos.bilivideo.com",
                dead_host,
                "upos-hz-mirrorakam.akamaized.net",
                "d1.mcdn.bilivideo.cn",
                "cn-hk-eq-01-03.bilivideo.com",
            ],
        )
        self.assertEqual(
            mirrors,
            ["https://cn-hk-eq-01-03.bilivideo.com:8443/upgcxcode/1.m4s?os=upos"],
        )

        self.assertEqual(
            synthesize_bilivideo_mirrors(
                "https://user:pass@upos-sz-mirrorcos.bilivideo.com/upgcxcode/1.m4s",
                ["cn-hk-eq-01-03.bilivideo.com"],
            ),
            [],
        )
        self.assertEqual(
            synthesize_bilivideo_mirrors(
                "ftp://upos-sz-mirrorcos.bilivideo.com/upgcxcode/1.m4s",
                ["cn-hk-eq-01-03.bilivideo.com"],
            ),
            [],
        )
        self.assertEqual(
            synthesize_bilivideo_mirrors(
                f"https://{dead_host}/upgcxcode/1.m4s",
                ["cn-hk-eq-01-03.bilivideo.com"],
            ),
            [],
        )


if __name__ == "__main__":
    unittest.main()
