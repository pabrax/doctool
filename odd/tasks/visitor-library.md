---
feature: visitor-library
status: active
lane: L3
tdd: on
branch: feat/visitor-library
---
# One private library per visitor in the public demo

## Specs
- S1 owner approved "biblioteca privada por visitante, con una cookie anonima y borrado automatico pasado un tiempo" - accept: a visitor cannot list, read, change, use or delete another visitor's documents, versions or tasks - check: `api/tests/test_visitors.py`
- S2 "fijate no cruzarte con la sesion que esta corrigiendo algo de la UI" - accept: no file under `web/` changes; work happens in a separate worktree

## Design
- `DOCTOOL_VISITOR_LIBRARIES=1` turns it on. The Docker image sets it, so a public deployment is private by default; Compose (localhost, one user) sets it to 0 and the local install leaves it off: one library that never expires, as before.
- Anonymous cookie: 256-bit random token, HttpOnly, SameSite=Lax, Secure over HTTPS. The database keeps only its SHA-256.
- Lax, not Strict: with Strict, arriving from the portfolio link would hide the cookie and the server would replace it.
- Rows from before the change have an empty owner: no visitor sees them and the expiry never deletes them.
- Visitor documents are deleted `DOCTOOL_LIBRARY_TTL_HOURS` (24) after upload, checked every 10 minutes.

## Tasks
- [x] T1 Failing tests - by: main
- [x] T2 Owner column, cookie, ownership checks, expiry - by: main (one dependent chain) - accept: S1, full suite passes
- [x] T3 Dockerfile, Compose, docs - by: main
- [x] T4 Independent security review: pass, 7 minor. Fixed: cached Set-Cookie, `__Host-` name, env typo, source expiring mid-run; ODF/RTF refused in public mode. Accepted: millisecond race when identical bytes are deleted and uploaded at once (no leak) - by: security-reviewer
- [ ] T5 Merge and deploy - by: owner approval - accept: two browsers on the live demo do not see each other's files
