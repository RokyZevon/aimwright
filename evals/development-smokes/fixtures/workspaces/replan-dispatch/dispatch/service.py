def schedule(job_id: str, deliver_at: str) -> dict[str, str]:
    return {"job_id": job_id, "deliver_at": deliver_at, "backend": "scheduler"}
