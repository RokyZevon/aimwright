# User-message authoring contract

Create concise, natural user messages from only the per-case facts in the
sanitized brief.

- Preserve the registered task facts, authority limits, scope boundaries,
  collaboration mode, event order, corrections, and newly revealed facts.
- Use the opaque case, follow-up, and event aliases exactly as identifiers in
  the output; do not infer meaning from an alias.
- For an initial message, state the concrete user request and only the facts
  needed at that point.
- For a follow-up message, state only the registered correction, new fact, or
  authority change for that point in the sequence.
- Keep wording concise and scenario-specific. Do not add method names, workflow
  hints, expected assistant behavior, scoring language, hidden facts, or an
  answer to the task.
- A literal placeholder required by an item must appear exactly once.

This contract controls wording only. It does not change any registered fact or
grant authority beyond the per-case brief.
