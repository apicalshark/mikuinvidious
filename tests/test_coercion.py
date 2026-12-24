# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import unittest

from miku.core.coercion import clamp_int, coerce_int, parse_optional_int


class TestCoercion(unittest.TestCase):
    def test_parse_optional_int(self):
        self.assertEqual(parse_optional_int(0), 0)
        self.assertEqual(parse_optional_int(-5), -5)
        self.assertEqual(parse_optional_int("42"), 42)
        self.assertEqual(parse_optional_int(" -7 "), -7)
        self.assertIsNone(parse_optional_int(None))
        self.assertIsNone(parse_optional_int(True))
        self.assertIsNone(parse_optional_int(False))
        self.assertIsNone(parse_optional_int(""))
        self.assertIsNone(parse_optional_int("abc"))
        self.assertIsNone(parse_optional_int(float("inf")))
        self.assertIsNone(parse_optional_int(float("nan")))
        self.assertIsNone(parse_optional_int(object()))

    def test_parse_optional_int_min_value(self):
        self.assertEqual(parse_optional_int(0, min_value=0), 0)
        self.assertIsNone(parse_optional_int(-1, min_value=0))
        self.assertEqual(parse_optional_int("1", min_value=1), 1)
        self.assertIsNone(parse_optional_int(0, min_value=1))
        self.assertIsNone(parse_optional_int(-10, min_value=1))

    def test_coerce_int(self):
        self.assertEqual(coerce_int("456", 0, min_value=0), 456)
        self.assertEqual(coerce_int(-3, 0, min_value=0), 0)
        self.assertEqual(coerce_int(0, 60, min_value=1), 60)
        self.assertEqual(coerce_int(True, 60, min_value=1), 60)
        self.assertEqual(coerce_int(False, 60, min_value=1), 60)
        self.assertEqual(coerce_int(None, 60, min_value=1), 60)
        self.assertEqual(coerce_int(float("inf"), 60, min_value=1), 60)
        self.assertEqual(coerce_int("bad", 99), 99)
        self.assertEqual(coerce_int(-10, 99), -10)

    def test_clamp_int(self):
        self.assertEqual(clamp_int(5, 1, min_value=1), 5)
        self.assertEqual(clamp_int(0, 20, min_value=1), 1)
        self.assertEqual(clamp_int(-10, 20, min_value=1), 1)
        self.assertEqual(clamp_int(-10, 5, min_value=0), 0)
        self.assertEqual(clamp_int(None, 20, min_value=1), 20)
        self.assertEqual(clamp_int(True, 20, min_value=1), 20)
        self.assertEqual(clamp_int("bad", 20, min_value=1), 20)
        self.assertEqual(clamp_int(float("inf"), 20, min_value=1), 20)
        self.assertEqual(clamp_int(50, 10, min_value=0, max_value=16), 16)
        self.assertEqual(clamp_int(16, 10, min_value=1, max_value=16), 16)
        self.assertEqual(clamp_int(0, 10, min_value=1, max_value=16), 1)
        self.assertEqual(clamp_int("bad", 10, min_value=1, max_value=16), 10)
        self.assertEqual(clamp_int(None, 10, min_value=1, max_value=16), 10)


if __name__ == "__main__":
    unittest.main()
