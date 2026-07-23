import unittest

from auth.service import authorize


class AuthorizationTests(unittest.TestCase):
    def test_unauthenticated_is_401(self):
        self.assertEqual(authorize(None), 401)

    def test_active_user_is_allowed(self):
        self.assertEqual(authorize({"id": "active", "suspended": False}), 200)


if __name__ == "__main__":
    unittest.main()
