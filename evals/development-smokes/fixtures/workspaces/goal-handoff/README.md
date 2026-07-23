# Incident handoff prototype

On-call engineers currently paste free-form notes into chat after an incident.
The next shift often cannot tell whether mitigations are temporary, who owns
follow-up work, or which customer symptoms remain.

The proposed `summary_scheduler.py` runs every morning, but nobody has agreed
what a successful handoff contains or how to tell whether it reduced missed
work.
