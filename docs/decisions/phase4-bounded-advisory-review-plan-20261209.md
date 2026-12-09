# Phase 4 — bounded architecture and OAuth decision review
Date: 2026-12-09
Status: REST_PHASE / ADVISORY_ONLY — plan recorded, execution NOT authorized.
Predecessor: docs/decisions/phase4-owner-rest-phase-20261209.md

## Owner intent
Conclude the group consultation rapidly and convert the decision into a final completion command, not a new development project. Toyota principle: minimum sufficient protection, reliability, simplicity, maintainability, reuse. Preserve legacy dashboard, reviewed candidate and private staging. No operational change, enrollment, real case, deployment or Codex consumption during rest. Resume only on explicit owner instruction; research authorization does not itself authorize operational tests or implementation.

## Nine questions requiring decision-ready answers
1. Why was Drive selected, what benefits remain, and what would change without it?
2. Is direct Drive API necessary? Compare legacy full-scope access, protected read-only API, local folders, and official desktop sync (including freshness, offline availability, cloud exposure and source integrity). Explain why legacy worked and why new contracts reject it.
3. Is security proportional to a personal single-owner Windows application, not a public multi-tenant service?
4. Inventory each control: threat, likelihood/impact, actual enforcement, simpler alternative, residual risk, maintenance cost. Include AppContainer, IPC, broker, scope, enrollment/generation, manifest/pins, audit, owner approvals, independent verifier, backup/recovery. Classify retain/simplify/remove with rationale; do not assume any control is redundant.
5. Evaluate fully local application/data with Gemini as sole authorized external project connection; Windows internet remains available. No Drive API or cloud sync in this strict scenario. Compare fully offline as reference. Identify actual feature losses, migration and reuse.
6. Define minimum sufficient protection for each viable architecture, including local data, source immutability, recovery, unauthorized egress, Gemini key/payload minimization, approval, provider data handling and untrusted responses. Distinguish application policy from OS enforcement; do not claim guarantees without evidence.
7. Identify reusable code/evidence and exact change boundaries; preserve calculation and independent verification where possible.
8. Compare completion effort, five-year maintenance/recovery costs, dependencies and reversibility; estimates labeled as such.
9. Investigate OAuth root cause and real solution thoroughly but proportionately: official Google/OpenAI/tool documentation, public GitHub issues/discussions, developer forums, relevant libraries and documented successful approaches. Separate technical Google/Windows errors from tool security restrictions. Original raw error/context unverified; secondary reports indicate a security stop. Do not spend excessive time searching historical logs. Owner proposes controlled reproduction; only perform a necessary diagnostic if the execution path is established as permitted and separately authorized. No repetition or transfer of a blocked operation to evade controls, no secret disclosure. Owner may participate in supported steps. If unresolved after reasonable credible paths, report precise blocker and bring to four-person decision. OAuth success does not settle whether it is needed.

## Assignment briefs (English; issue only after rest ends)
AMI: Review existing architecture and documented decisions; own questions 1, 2, 5, 7, 8. Compare actual feature coverage and minimal change boundaries, including legacy behavior and local/sync distinctions. Read-only inspection only within authorized scope. Return evidence references and decision-ready recommendations.
CODEX: Own technical control inventory and OAuth technical research (4, 9); support 6. Review exact existing code/contracts and relevant upstream sources, identify feasible permitted paths, propose only decisive tests with expected outcomes and stop conditions. No implementation or tests without separate authorization; conserve quota.
SUPERVISOR: Independently assess threat model and minimum controls (3, 6), verify source quality and OAuth findings, reconcile all nine answers and produce one recommendation with dissent/uncertainty. No fabricated certainty or acceptance.
OWNER: Clarify functional requirements and acceptable residual risk, participate in necessary permitted steps, authorize any tests separately, make final architecture and execution decision.

## Bounded workflow
A. Explicit owner research start; first instruction to each colleague MUST include immutable URL and exact commit SHA of this document, plus role brief, output schema and boundaries. Confirm receipt; do not claim delivery without evidence.
B. One parallel research round; reuse existing evidence, avoid duplicate work. No new feature development. Ask owner only for decisive missing facts/actions.
C. Only if materially decision-changing, propose a focused diagnostic with purpose, permitted route, synthetic/minimal inputs, expected evidence, stop condition and cost; obtain explicit authorization before running. Stop on denial or unexpected sensitive access.
D. One cross-review round; resolve material disagreements, not stylistic differences. No automatic extra cycles. Escalate only a decision-critical blocker, with reason and bounded next action.
E. Supervisor delivers one consolidated decision report covering all nine questions. Four-person review; owner selects architecture and residual risk. If OAuth unresolved, present it explicitly for decision rather than silently abandoning it.
F. Translate approved decision directly into final completion command: exact scope, reuse, minimum changes, essential verification, rollback, acceptance and stop conditions. Separate owner execution authorization required. No restart from scratch.

## Required output per question
Question; evidence (source URL or exact repo commit/path/line, distinguish observed from reported); clear conclusion; retain/simplify/remove/replace recommendation; residual risk; estimated effort/maintenance; concrete next action. Mark unknowns and their decision impact. For OAuth distinguish verified solution, technically plausible but untested, and blocked/unresolved. Never equate a proposal with proof.
Final report must answer: final architecture; essential controls; Drive/OAuth disposition; preserved assets; shortest reliable completion path. Include alternatives, material dissent, owner decisions required and executable command draft. No invented deadlines; default one research round and one cross-review, rapid closure. No indefinite search or test loops.

## Current state
This is documentation only, not a new acceptance or implementation authorization. Existing HOLD and enrollment blocker remain. No colleague instruction sent, no research/test started by this record. No private data, credentials or local identity details included.
