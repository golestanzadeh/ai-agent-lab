# Phase 4 - One-round cross-review and owner decision brief
Date: 2026-12-10
Status: CROSS_REVIEW_COMPLETE / OWNER_ARCHITECTURE_DECISION_PENDING / NO_OPERATIONAL_AUTHORIZATION
Reference: docs/decisions/phase4-bounded-advisory-review-plan-20261209.md at commit 83b368df401e8b08783cb4fa9fd05a233f0cf022

## Evidence
Received independent AMI report (Q1, Q2, Q5, Q7, Q8) and Codex report (Q4, Q9, support Q6) together. AMI relied on GitHub c09-witness-hardening and decisions rather than direct reinspection of local candidate. Codex reports local static inspection of exact candidate 33163e5899e1fe83b75b68808be0cfa2cae8c549 (tree 799bdcb99286f10644d6d4500091b68f5a84e544); this was not rerun by supervisor. Supervisor reread plan, previous single-owner decision, readonly delta decision via GitHub and checked official Google OAuth, Drive scopes, RFC 6749 and Microsoft AppContainer sources. No test, code edits, OAuth, deployment, secrets or real case.

## Q3 - Proportional security
Keep trusted Windows single-owner dashboard/Coordinator/Result/Broker, normal Windows internet, AppContainer isolated compute/verifier workers, bounded IPC, Kernel scoped authorization, native owner confirmation of sensitive transmissions/mutations, independent verifier and owner acceptance, audit, credentials, integrity and encrypted disconnected recovery. Principal threats include untrusted PDFs, source corruption, unintended transmission, incorrect calculation and lost disk. This profile does not guarantee resistance to compromise of the trusted owner account or admin. Application-controlled outbound restrictions are not identical to OS enforcement. Do not revive whole-host offline or mandatory WFP on trusted components without new explicit risk requirement. Conditional Drive controls are unnecessary for a truly provider-free local profile; core data and engine controls remain.

## Q6 - Minimum sufficient control by architecture
A. Protected Drive plus Gemini: issued read-only client/scope/generation binding, scoped case/root/revision/hash lineage, separate credential custody, Broker and refresh/reconnect process, plus baseline controls.
B. Strict local plus optional Gemini: canonical local immutable intake and provenance hashes, Registry/Kernel receipts, owner freshness responsibility, backup/restore including DB, audit, matched originals and key recovery. Gemini destination fixed; explicitly approved minimal final payload and credential scope, bounded untrusted response, no implicit retries. No Drive API, sync, OAuth or Drive generation. Locality alone does not enforce egress blocking of trusted code.
C. Fully offline: B without Gemini, with loss of cloud AI analysis. Still retain independent calculation/verifier, approval, audit, backup and lineage.

## Nine-question reconciliation
Q1: Drive provides cloud availability, current remote source and folder provisioning, not a requirement of tax arithmetic. Historical motives partly inferred.
Q2: Legacy full-drive OAuth functional but not an approved read-only protected grant. Local folders and desktop sync are distinct; sync is not an immutable source, current-cloud proof or substitute backup.
Q3: see proportional single-owner finding.
Q4: Retain AppContainer, bounded IPC, Kernel/Owner/Provider boundary, case scope, credential custody, runtime integrity, audit, independent verifier and recoverable backups. Simplify only controls without applicable threat or provider. Runtime hash/local audit cannot guarantee security if trusted OS/account is compromised.
Q5: local+Gemini is a feasible design option, not implemented or independently accepted. Fully offline path is an option for bounded 2025 case only if evidence suffices.
Q6: see controls above.
Q7: Preserve deterministic tax engine, verifier, Registry/Kernel, V1 and dashboard/Result, old receipts, native owner review, rollback. Do not claim existing local path automatically implements a sound production intake contract.
Q8: AMI indicative engineering estimates (not commitments): 2025 bounded offline 0.5-2 days if originals/lineage sufficient; permanent local 2-5 days; protected Drive 3-8 days after permitted enrollment established (unknown wait); desktop sync intake 1-3 days added to accepted local intake. Five-year maintenance estimate uncertain until inventory.
Q9: Google Desktop browser/loopback/PKCE flow supported, project enrollment remains unresolved. Original raw failure not independently captured. Candidate refresh missing-scope fail-closed may need narrower contract after independently binding grant/client/scope/generation; omitted refresh scope does not independently prove loss of scope. Never relabel old full-scope token, bypass blocked operations, or claim tested fix.

## Resolved decision-driving differences
First, finishing 2025 is distinct from selecting a permanent architecture. Second, AMI local preference is conditional on Owner not requiring automated cloud provisioning, current remote head or cross-device live workflow; Codex Drive repair is conditional on Drive requirement. Third, authenticated provider grant and software execution-permission questions are independent. Fourth, no OAuth engineering before architecture selection, and no fabricated acceptance.

## Supervisor recommendation - owner approval pending
Prefer narrow 2025 local-input closure via separately authorized metadata-only inventory and independent acceptance, if complete originals and lineage can be confirmed. Prefer strict-local with optional authorized Gemini as permanent default only if cloud lifecycle/current-head are optional. Preserve protected Drive candidate unchanged and reversible, with no silent fallback.

## Exact pending owner decisions
1. Approve or decline a bounded, metadata-only local evidence inventory for 2025, no real computation.
2. Declare remote Drive auto-provisioning/latest cloud revision/cross-device access essential or optional.
3. Accept single-owner trusted-components residual risk, scoped Gemini payload approvals and offline recovery obligations.
If Drive essential, later choose separately authorized enrollment path and narrow grant-generation-refresh change. No real OAuth, tests, code, deployment, real-case access or release authorized by this report.

## Closure
One parallel research round and one cross-review round complete. Next: four-person owner decision; turn selected branch directly into minimal execution command with evidence gates, rollback and independent acceptance. Prior HOLD and operational blockers remain.

Official sources: https://developers.google.com/identity/protocols/oauth2/native-app ; https://developers.google.com/workspace/drive/api/guides/api-specific-auth ; https://www.rfc-editor.org/rfc/rfc6749 ; https://learn.microsoft.com/en-us/windows/win32/secauthz/appcontainer-isolation ; https://ai.google.dev/gemini-api/docs/terms