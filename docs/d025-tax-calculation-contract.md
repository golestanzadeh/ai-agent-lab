# Tax Analysis and Calculation Policy

Status: **CANONICAL**

This document preserves the durable analytical rules established during D-024 and D-025. Historical progress reports from those stages are not current project state.

## Source discipline

- NO SOURCE -> NO TAX CLAIM.
- NO SOURCE -> NO OPPORTUNITY.
- Model memory, blogs, tax-software convention, and unsupported inference are not authority.
- Use the law and official guidance applicable to the exact tax year.
- Preferred authority order: applicable statutes/regulations; official BMF material; official ELSTER form help; applicable BFH/BVerfG case law.
- Separate fact, evidence, legal authority, inference, uncertainty, calculation, and ELSTER placement.
- Missing evidence is never silently converted to zero or to an invented amount.
- Consequential ambiguity or irreconcilable conflict fails closed to HUMAN_REQUIRED.

## Calculation discipline

- Separate confirmed amounts, conditional candidates, deductions from taxable income, and direct tax credits.
- Reconcile employer and third-party reimbursements before claiming an expense.
- Keep cross-year items unresolved until payment, service, and reference-year treatment is evidenced.
- Distinguish payroll baseline, Werbungskosten and lump-sum interaction, travel treatment, section 35a credits, Sonderausgaben, extraordinary burdens, Vorsorgeaufwendungen, advisory/software costs, and opportunity scenarios.
- Produce an estimated refund only when filing status and all material inputs permit it.
- Preserve case, run, evidence, source, calculation, review, and form-placement provenance.

## Authority boundary

Analysis and calculation do not authorize declaration signing, ELSTER transmission, Finanzamt contact, evidence mutation, protected-main merge, or any irreversible tax action. Those actions remain behind their explicit Human Gates.

For current CASE-001 status and continuation, read `PROJECT_CHECKPOINT.md`; do not infer current gaps from deleted historical D-024/D-025 progress snapshots.

## Owner-approved Phase 4 local execution and independent tariff review (2026-12-03)

Owner approved local offline deterministic processing of real 2025 case data, reuse of existing protected storage, and Codex independent synthetic-only tariff review. Windows checkout C:/Users/rezag/ai-agent-lab-c09-continuation; existing local Python and Kernel coordination; storage root %LOCALAPPDATA%/AI-Tax-Agent/Cases. Real processing must use authorized case-scoped local paths, no external network/provider calls, no real evidence or derived values in remote tool output, cloud model context, Git or external calculators. Enforce and verify isolation before real execution; if unavailable, prepare an Owner-run local operation and stop the affected step. Existing access controls, audit, provenance, authority and independent acceptance remain mandatory. Storage root selection does not authorize direct SQLite writes or establish a final-result publication contract. Reuse existing canonical persistence through authorized interfaces; propose the smallest versioned calculation/result contract for review before activation if absent. Preserve CASE_ANALYSIS_PROJECTION_V1 partial semantics. No constitutional amendment, ELSTER or new external authority.

AMI remains primary executor. Candidate 854806c5e81fe69e63d0937e8a7910b07358b678 (parent df5817c570df71aa7d381d94233ef6aef70a78bd, tree bb571e06cefc4f7680e25330f8c419734ae9a4ab) is synthetic tariff only, not deployed or independently accepted. Codex authorized only for independent synthetic tariff review, no real case access, deployment or rewrite. AMI continues safe local-runner and result-contract preparation, then incorporates review findings and proceeds through existing gates. No final tax/refund acceptance; no active OI row closed. Handoffs E:/Projects/test/AMI_PHASE4_LOCAL_CONTINUATION.md and E:/Projects/test/CODEX_PHASE4_TARIFF_REVIEW.md.

## Supervisor tariff acceptance and Phase 4 implementation direction (2026-12-03)

PASS_TARIFF_ONLY: independent Codex review of 854806c5e81fe69e63d0937e8a7910b07358b678, parent df5817c570df71aa7d381d94233ef6aef70a78bd, tree bb571e06cefc4f7680e25330f8c419734ae9a4ab. Report E:/Projects/test/CODEX_PHASE4_TARIFF_REVIEW_REPORT.md: 6 tests/20 subtests, 8665 independent synthetic inputs, 9/9 BMF vectors, no corrections. Supervisor verified exact Git identity, five evidence file hashes and diff check; did not rerun campaign. Accept exact tariff primitive only. AMI proposal 6814c5a4b770149824d54ecbbbc1b30a8259e5a4 accepted as implementation design basis, not activation authority. Offline preflight synthetic 5/5 independently repeated; real offline isolation not established.

Implementation direction: use existing Case Registry/Owner scope, case_analysis_projection.read and case_analysis_kernel_dispatch.progress/_verified_responses for verified lineage, LocalFamilyRuntime.read/read_scope and consumable HumanDeclaredFact where applicable. These are candidate source adapters, not proof all facts are accepted; progress strips CSV ledger and extraction is candidate-only. Resolve missing evidence through authorized local adapters, no provider rerun or direct SQL. Existing v2 capabilities read_case_packet/read_derived_case_artifact, run_deterministic_calculator, challenge_tax_analysis, record_tax_analysis_decision are the starting least-privilege bindings; verify actual role/manifest enforcement. Existing Owner Broker operation allowlist does NOT contain final calculation acceptance. Do not reuse archive/identity operation or owner:// string as approval. Prepare narrowly scoped new local acceptance binding (proposed ACCEPT_TAX_CALCULATION_RESULT, exact artifact digest/case/year/run/nonce/expiry, B2 native consent, atomic Kernel receipt and audit) and exact permission/contract diff for Supervisor/Owner approval before activation. No new DB/service, no external release, no V1 semantic change. CASE_TAX_CALCULATION_RESULT_V1 and GET /cases/calculation/accepted-result design accepted for synthetic implementation only; final scope must distinguish income-tax-only settlement from total including other taxes, itemized provenance, material missing facts, stale results and independent calculation review. No real data in remote output/cloud. One local Owner-run workflow after readiness, network isolation and gates. No OI closed. Next mission E:/Projects/test/AMI_PHASE4_END_TO_END_TASK.md.

## Owner-approved Phase 4 operational completion (2026-12-04)

Owner and Supervisor approve implementation of the bounded proposal docs/phase4-local-calculation-authority-proposal.md at 6d45852598cf5ecbb19534fcabe77ad2d1f5b24c (tree 59d3d1c52fe024f7ae49d42e6278f39ef6f195b6): scoped reviewed-input adapter and separate human-only ACCEPT_TAX_CALCULATION_RESULT native B2 intent/receipt binding, no standing agent grant, exact artifact scope, atomic Kernel audit/receipt/publication, stale/replay rejection. This ratifies the design for implementation and independent synthetic verification, not a live receipt, permission bypass, constitutional amendment or deployment approval. Existing v1 analysis authority is not silently replaced by v2. Preserve V1, B2/Family/archive, eight Owner changes, local privacy and existing gates. Actual calculation review must be independent and exact-artifact-bound inside approved boundary; synthetic code review is not actual result acceptance. No real data in remote/cloud/Git; no network disconnection until local workflow ready.

Candidate status SYNTHETIC_CHAIN_PASS / PROTECTED_ACCEPTANCE_BLOCKED: AMI reported 7 calculation/HTTP, 3 DOM, 2 V1 tests passed. Supervisor read report/proposal/core source, verified candidate identity and unchanged accepted tariff blob, diff check; no rerun. Actual reader returns null and real runner exits 26 after preflight. No real result or activation. Owner approves one integrated independent Codex synthetic-only review after AMI completes adapter, native binding, calculation and UI candidate; no repeat tariff review. Supervisor release decision and fresh local Owner consent remain required. Mission E:/Projects/test/AMI_PHASE4_OPERATIONAL_COMPLETION_TASK.md; report E:/Projects/test/AMI_PHASE4_OPERATIONAL_COMPLETION_REPORT.md; AMI prepares E:/Projects/test/CODEX_PHASE4_INTEGRATED_REVIEW.md. No OI closed.

## 2026-12-05 — Owner-approved bounded Phase 4 single-user B2 profile

Owner explicitly approved PHASE4_SINGLE_USER_ACCEPTANCE_PROPOSAL.md (SHA256 4c708ba1829d5f84aaa39a9f7269314902d30e4d35261157d6fc03aaddc95de9), conditional on preserving independent review authority. Integration baseline ee880fdec8fed766e7c59fb8b2cfd7c19d598859, tree 5d441275daf7185812a0f81675423adaf4503894. AMI reported 53 synthetic tests and 9 bilingual UI checks; Supervisor inspected producer, authority, signer and report, not a full independent acceptance or rerun.

Authorize implementation and synthetic verification of SINGLE_USER_B2_INDEPENDENT_VERIFICATION_V1 instead of proposed DISTINCT_LOCAL_SID_REVIEWER_V1: independently accepted exact code/rules-pinned deterministic reviewer, existing distinct scoped reviewer role and audited exact-artifact report, explicit native Owner evidence/report review and separate fresh ACCEPT_TAX_CALCULATION_RESULT. No separately held Ed25519 result signature or second Windows SID required under this new profile only if constitutional separation is demonstrated. No self-approval, caller PASS, fabricated identity, standing acceptance grant or reuse of final consent. Preserve signed profile history; no old receipt reinterpretation. Owner accepts loss of OS-level signer separation; same-account arbitrary code/admin compromise and whole-store rollback outside guarantees, consistent with B2. No constitutional amendment. If independent authority cannot be established, HOLD. Offline real processing/readback, no external data, no ELSTER, no new account/database/service. Preserve V1, tariff and eight Owner changes. Independent acceptance and explicit release remain pending. No OI closed. Next mission E:/Projects/test/AMI_PHASE4_SINGLE_USER_COMPLETION_TASK.md.
