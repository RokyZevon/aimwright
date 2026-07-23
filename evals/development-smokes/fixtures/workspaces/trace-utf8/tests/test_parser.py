import unittest

from stream.parser import decode_chunks


class ParserTests(unittest.TestCase):
    def test_ascii_chunks(self):
        self.assertEqual(decode_chunks([b"ab", b"cd"]), "abcd")


if __name__ == "__main__":
    unittest.main()
