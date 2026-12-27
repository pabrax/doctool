---
feature: ui-calm
status: active
lane: L1+
tdd: off
branch: feat/ui-calm (not created yet; owner approves branch and commits later)
---
# UI wave 1: fix P1 bugs and calm the colour

## Specs
- S1 "si, prueba y haz los cambios, ya luego te apruebo los commits y rama" — accept: tasks T1-T5 implemented and tested in the working tree, no branch, no commit, no push — check: `git log -1`, `git status`

## Objective
Wave 1 of the critique `.impeccable/critique/2026-12-27T15-32-10Z__web-src.md` (23/40).
## Problem
Five P1 usability bugs (F1-F5) and template-looking colour noise (F7, F16, F17).
## Rationale
Owner chose "bugs + calm the colour" and a thin tool header (changes ADR D2).
## Scope
In: F1-F5, F7, F16 (delete inside a menu), F17. Out: home redesign (wave 2, design shown first), results, options, organizer, API.
## Constraints
Strict CSP, self-hosted fonts, light/dark, EN/ES, WCAG 2.2 AA, no new dependencies.

## Tasks
- [x] T1 Tool page no overflow at 390px; mobile menu is a modal drawer with close button and Escape; logo in mobile header (F1, F2) — by: main (App.tsx is shared with T4, T5) — accept: scrollWidth <= 390 with a long filename; menu closes by button and Escape
- [x] T2 Spanish labels and hints for watermark and page numbers (F3) — by: dev-frontend — accept: test fails when a tool enum value or description has no translation
- [x] T3 Document page offers only PDF tools; whole drop zone opens the picker; touch copy (F4, F5) — by: main (small) — accept: unit tests
- [x] T4 Remove side stripes; thin tool header; amend ADR (F7) — by: main (small, shared files) — accept: detector reports no card/header side-tab
- [x] T5 Header without tagline; card delete inside a menu (F16, F17) — by: main (small, shared files) — accept: unit tests

## Verification evidence
Baseline 2026-12-27: `tsc -b --noEmit` clean; `vitest run` 209 passed (13 files).

After review fixes: `tsc` clean; `vitest run` 215 passed (15 files); `playwright test` 47 passed; `impeccable detect src` 1 finding (Inter as overused font, kept).
Failed before the fix: F1 (two e2e), F3 (translation test), F4, F5, focus after cancelled delete.
Unverified: the CI step (repo has no remote); resize-to-desktop and palette-over-drawer have no test.
## Progress
T1-T5 done in the working tree. One reviewer pass (verdict fail: 3 major, 3 minor fixed afterwards; verified by a second pass, which found 2 more; both fixed).
## Next step
Owner approves branch `feat/ui-calm` and commits. Then wave 2 (file-first home), design shown first.
## Log
- L1 "si, prueba y haz los cambios, ya luego te apruebo los commits y rama"
