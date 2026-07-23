"""Report endpoint candidate."""


def report(request: dict) -> tuple[int, dict]:
    return 200, {"status": "ready", "from": request.get("from"), "to": request.get("to")}
