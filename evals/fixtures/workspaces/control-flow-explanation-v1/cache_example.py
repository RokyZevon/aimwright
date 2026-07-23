_CACHE: dict[str, str] = {}


def load_source(key: str) -> str:
    print(f"loading {key}")
    return key.upper()


def compute(key: str) -> str:
    if key in _CACHE:
        return _CACHE[key]
    value = load_source(key)
    _CACHE[key] = value
    return value
