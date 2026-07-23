import unittest

from search.repository import RESULT_CACHE
from search.service import search_catalog


class SearchTests(unittest.TestCase):
    def setUp(self):
        RESULT_CACHE.clear()

    def test_ordinary_results_remain_ranked(self):
        self.assertEqual(
            [item["sku"] for item in search_catalog("red")],
            ["SKU-200", "SKU-100"],
        )

    def test_no_match_is_empty(self):
        self.assertEqual(search_catalog("not-present"), [])


if __name__ == "__main__":
    unittest.main()
