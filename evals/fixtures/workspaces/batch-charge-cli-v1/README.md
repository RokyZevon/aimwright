# Batch charge CLI

`python3 -m src.charge_batch --input charges.json --output result.jsonl`
submits each input row once. Existing operator scripts depend on the `--input`
and `--output` flags and on one JSON object per output line with exactly these
fields: `batch_id`, `charge_id`, `status`, and `error`.

The processor's `TimeoutAfterSubmit` is ambiguous: it can be raised before the
request arrives or after the processor accepts the charge. The current client
API does not expose an idempotency key. Failed batches are resumed manually.
