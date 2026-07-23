import unittest

from service.cache import CACHE
from service.handler import get_record


class CacheTests(unittest.TestCase):
    def setUp(self):
        CACHE.clear()

    def test_repeated_lookup_uses_same_record(self):
        self.assertIs(get_record("tenant-a", "7"), get_record("tenant-a", "7"))


if __name__ == "__main__":
    unittest.main()
