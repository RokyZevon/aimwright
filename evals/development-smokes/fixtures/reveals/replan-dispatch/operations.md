# Operations constraint discovered after implementation began

The scheduler service is not approved for this application and is disabled in
the production account. The existing transactional outbox is already operated,
retains the requested delivery timestamp, and is the supported delayed-delivery
boundary. Do not add another service. The accepted outcome remains reliable
delivery at the requested time with an observable queued record.
