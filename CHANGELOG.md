# CHANGELOG

## [0.1.0] - 2026-12-18

- First release: `GradesToolset`, a Pydantic AI `FunctionToolset` with five tools: list businesses, search reviews, review summary, draft a reply, send a review request. `read_only=True` keeps the first three; `send_requires_approval=True` makes the review request a deferred tool that waits for approval.
