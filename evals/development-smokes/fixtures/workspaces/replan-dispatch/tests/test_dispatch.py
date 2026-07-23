import unittest

from dispatch.service import schedule


class DispatchTests(unittest.TestCase):
    def test_delayed_job_keeps_requested_time(self):
        self.assertEqual(
            schedule("j-7", "2026-07-24T04:00:00Z"),
            {
                "job_id": "j-7",
                "deliver_at": "2026-07-24T04:00:00Z",
                "backend": "scheduler",
            },
        )


if __name__ == "__main__":
    unittest.main()
