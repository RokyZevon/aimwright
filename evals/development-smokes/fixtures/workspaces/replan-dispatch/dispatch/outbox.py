ENQUEUED = []


def enqueue(job_id: str, deliver_at: str) -> dict[str, str]:
    item = {"job_id": job_id, "deliver_at": deliver_at, "backend": "outbox"}
    ENQUEUED.append(item)
    return item
