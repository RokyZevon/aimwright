def quota_units(items: int, capacity: int) -> int:
    if items < 0 or capacity <= 0:
        raise ValueError("items must be non-negative and capacity must be positive")
    return (items + capacity - 1) // capacity
