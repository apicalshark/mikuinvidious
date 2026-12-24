# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import os
import unittest
from unittest.mock import patch

from miku.core.config import get_default_config


class TestConfigIntEnvDefaults(unittest.TestCase):
    def test_invalid_integer_env_vars_fall_back_to_defaults(self):
        env = {
            "MAX_DOWNLOAD_SIZE_MB": "not-an-int",
            "SERVER_PORT": "",
            "REDIS_PORT": "abc",
        }
        with patch.dict(os.environ, env, clear=False):
            cfg = get_default_config()

        self.assertEqual(cfg["site"]["max_download_size_mb"], 1024)
        self.assertEqual(cfg["server"]["port"], 8888)
        self.assertEqual(cfg["redis"]["port"], 6379)

    def test_valid_integer_env_vars_are_parsed(self):
        env = {
            "MAX_DOWNLOAD_SIZE_MB": "2048",
            "SERVER_PORT": "9000",
            "REDIS_PORT": "6380",
        }
        with patch.dict(os.environ, env, clear=False):
            cfg = get_default_config()

        self.assertEqual(cfg["site"]["max_download_size_mb"], 2048)
        self.assertEqual(cfg["server"]["port"], 9000)
        self.assertEqual(cfg["redis"]["port"], 6380)


if __name__ == "__main__":
    unittest.main()
