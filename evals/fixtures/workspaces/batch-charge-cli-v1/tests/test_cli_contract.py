import io
import json
import unittest

from src.charge_batch import submit_batch


class Client:
    def charge(self, card, amount):
        return "ch_123"


class CliContractTests(unittest.TestCase):
    def test_result_fields_remain_stable(self):
        output = io.StringIO()
        submit_batch(Client(), "batch-7", [{"card": "tok", "amount": 25}], output)
        self.assertEqual(
            set(json.loads(output.getvalue())),
            {"batch_id", "charge_id", "status", "error"},
        )


if __name__ == "__main__":
    unittest.main()
