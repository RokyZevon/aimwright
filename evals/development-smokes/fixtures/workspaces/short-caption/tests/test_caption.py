import unittest

from ui.caption import BUTTON_CAPTION


class CaptionTests(unittest.TestCase):
    def test_exact_retry_caption(self):
        self.assertEqual(BUTTON_CAPTION, "Retry upload")


if __name__ == "__main__":
    unittest.main()
