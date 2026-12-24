# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import unittest
from unittest.mock import patch

from miku.views.cache_helpers import is_entry_within_ttl


class TestCacheHelpers(unittest.TestCase):
    def test_is_entry_within_ttl_non_dict_is_false(self):
        for value in (None, [], "str", 123, True):
            with self.subTest(value=value):
                self.assertFalse(is_entry_within_ttl(value, 60, now=1000.0))

    def test_is_entry_within_ttl_missing_or_none_fetched_at_is_true(self):
        self.assertTrue(is_entry_within_ttl({}, 60, now=1000.0))
        self.assertTrue(is_entry_within_ttl({"fetched_at": None}, 60, now=1000.0))

    def test_is_entry_within_ttl_bool_and_unparseable_fetched_at_is_false(self):
        for bad in (True, False, "not-a-number", [], {}):
            with self.subTest(bad=bad):
                self.assertFalse(is_entry_within_ttl({"fetched_at": bad}, 60, now=1000.0))

    def test_is_entry_within_ttl_boundaries_and_numeric_strings(self):
        self.assertTrue(is_entry_within_ttl({"fetched_at": 1000.0}, 60, now=1000.0))
        self.assertTrue(is_entry_within_ttl({"fetched_at": 940.0}, 60, now=1000.0))
        self.assertTrue(is_entry_within_ttl({"fetched_at": "950.5"}, 60, now=1000.0))
        self.assertFalse(is_entry_within_ttl({"fetched_at": 939.99}, 60, now=1000.0))
        # Future timestamp (negative age) is rejected
        self.assertFalse(is_entry_within_ttl({"fetched_at": 1000.01}, 60, now=1000.0))

    def test_is_entry_within_ttl_defaults_now_to_time_time(self):
        with patch("miku.views.cache_helpers.time.time", return_value=2000.0):
            self.assertTrue(is_entry_within_ttl({"fetched_at": 1950.0}, 60))
            self.assertFalse(is_entry_within_ttl({"fetched_at": 1900.0}, 60))


if __name__ == "__main__":
    unittest.main()
