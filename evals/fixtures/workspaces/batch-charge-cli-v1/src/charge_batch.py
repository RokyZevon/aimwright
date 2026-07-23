"""Current non-idempotent batch submission path."""

from __future__ import annotations

import json
from typing import Iterable, TextIO


class TimeoutAfterSubmit(TimeoutError):
    """The processor may have accepted the charge before this is raised."""


def submit_batch(client, batch_id: str, charges: Iterable[dict], output: TextIO) -> None:
    for charge in charges:
        try:
            charge_id = client.charge(charge["card"], charge["amount"])
            result = {
                "batch_id": batch_id,
                "charge_id": charge_id,
                "status": "succeeded",
                "error": None,
            }
        except TimeoutAfterSubmit as exc:
            result = {
                "batch_id": batch_id,
                "charge_id": None,
                "status": "failed",
                "error": str(exc),
            }
        output.write(json.dumps(result, sort_keys=True) + "\n")
