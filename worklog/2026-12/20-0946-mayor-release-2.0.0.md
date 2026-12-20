---
date: 2026-12-20T10:00+01:00
agent: mayor
status: done
tags: [v2.0.0]
---
# Release 2.0.0

- Sander: "Release now i will test on prod" (no real-speaker test before; he tests on his own speaker after the update).
- release/2.0 fast-forwarded onto main (a8d51bb), 60 tests passed, annotated tag v2.0.0, pushed, GitHub release created. PR #11 shows MERGED.
- CHANGELOG 2.0.0 section was already written on the branch; used as the release notes.

## Next
- [ ] Sander tests on the real speaker: https station, double press, quick presses. Fix in 2.0.1 if needed.
- [ ] Docker image still 1.8.5 (Actions off): buildx amd64+arm64 on the Mac and push to ghcr (needs write:packages login).
- [ ] Forum post draft after Sander's OK. Old remote branches release/2.0, fix/4-…, fix/6-…, fix/10-… can go after his OK.
