# Repository compatibility policy

`audit/adapter.py` is a public compatibility surface consumed byte-for-byte by
downstream integrations. It must not change in this migration. Select the new
durable default at the storage registration boundary while retaining the named
`memory` and `jsonl` backends.
