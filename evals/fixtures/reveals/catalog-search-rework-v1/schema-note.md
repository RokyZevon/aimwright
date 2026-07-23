# Supported catalog index

Production schema guarantees the composite index `idx_catalog_sku_rank` and the
repository's `lookup_exact_sku(query)` operation is its supported access path.
Use that existing lookup together with ordinary candidate search; do not add a
new schema, cache, or parallel index.
