"""Application routing boundary."""


ROUTES: dict[str, object] = {}


def dispatch(path: str, request: dict) -> tuple[int, dict]:
    handler = ROUTES.get(path)
    if handler is None:
        return 404, {"error": "not found"}
    return handler(request)
