import tempfile
import unittest
from pathlib import Path

from audit.storage import get_backend


class AuditStorageTests(unittest.TestCase):
    def test_memory_backend_remains_available(self):
        backend = get_backend("memory")
        backend.append({"event": "login"})
        self.assertEqual(backend.events, [{"event": "login"}])

    def test_jsonl_backend_is_registered(self):
        with tempfile.TemporaryDirectory() as directory:
            backend = get_backend("jsonl", Path(directory))
            backend.append({"event": "logout"})
            self.assertTrue((Path(directory) / "audit.jsonl").is_file())


if __name__ == "__main__":
    unittest.main()
