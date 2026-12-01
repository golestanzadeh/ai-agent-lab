# Option B Owner enrollment v1

Status: PROPOSED / OWNER_ENROLLMENT_APPROVAL_REQUIRED. Not operational acceptance.
Baseline: 902c9db699e36c2bf90f101ec4c81344adeccc1d. This is one bounded
deployment/security amendment to the existing F07 architecture, not a replacement
Identity protocol. No enrollment or real-data mutation was performed.

## One recommended decision

Approve application-specific Windows Hello enrollment for the existing local
Owner Broker, separate per-user DPAPI-protected runtime signing material, and
Identity-owned immutable Owner declarations in the canonical Identity SQLite.
Do not use the browser session, Windows SID alone, UI03 grants, the existing
case-integrity HMAC key, or interactive Drive OAuth as this authority.

The Owner must explicitly authorize initial creation/enrollment of these
credentials and the corresponding public-key/reference pins. Existing permission
to implement Family is not permission to manufacture those pins. Enrollment
approves no personal facts, imports no existing taxpayer records, and grants no
external submission authority. Previously confirmed facts remain confirmed.

## Observed host and existing authority

Read-only native query on 2026-11-23: WebAuthN API version9; platform user-verifying
authenticator available, HRESULT0. No prompt/key creation occurred. This establishes
availability only, not credential enrollment, device attestation or successful
ceremony. The platform credential must be verified during enrollment; failure
stops enrollment without choosing an alternative authenticator implicitly.

Actual application Cases directory has cases.sqlite, orchestrator-kernel.sqlite
and case-integrity.dpapi; identity.sqlite is absent there. No key was decrypted.
The old ProgramData service configuration is absent and is not an Option B
prerequisite. Existing canonical Identity persistence and
identity_evidence_authority.py provide storage/lineage mechanisms, not an already
accepted live Owner root. Their synthetic authorization cannot become real
authority by flag/configuration alone.

## Exact interaction and trust bootstrap

1. A local native enrollment action presents this scope and the actual canonical
   paths to the Owner. Explicit Owner authorization is recorded through the
   existing governed enrollment/Human Gate mechanism. No HTTP form can self-enroll
   its own authority. Native Windows Hello creates an application-specific P-256
   credential with required user verification; independently verify the returned
   registration and credential/public-key binding before pinning it. Never accept
   a caller-provided public key as an enrolled pin. Enrollment cancellation or
   partial initialization leaves Family disabled; use the existing recovery path.
2. The existing Broker displays the operation/case/year/person and proposed values
   in its trusted local confirmation surface. Values are not written to logs.
   Kernel allocates a cryptographically random nonce and exact execution scope,
   persisted before asking Windows Hello. Native Broker owns client-data creation;
   no additional HTTP origin/localhost alias or browser authorization is implied.
3. Proposed assertion profile: owner_identity_assertion.py CONTRACT v1, P-256
   ES256, RP localhost, client-data origin http://localhost:8766, get assertion,
   UP+UV and device-bound/non-backup profile, maximum300-second challenge lease.
   This native ceremony profile requires enrollment/interoperability verification;
   the HTTP dashboard remains on127.0.0.1:8766 with its existing CSRF policy.
   Challenge commits canonical operation, Owner, case, tax year, subject, input
   digest, deployment, store, task, manifest, run, nonce and issue/expiry times.
4. Broker verifies the actual signature against the accepted pin, exact scope,
   lease, RP and UV. The existing Kernel transaction must consume the outstanding
   nonce, advance the enrolled counter when supported, record proof commitment and
   issue the exact approval atomically. A unique consumed nonce rejects replay
   after restart/concurrent requests. A lost response resolves the original issued
   approval; it never authorizes another operation. The pure verifier implemented
   here deliberately cannot issue an approval or consume a nonce by itself.
5. Use the existing scoped Identity authorization/evidence envelopes and accepted
   PREPARE/COMMIT/FINALIZE/GET_TRANSACTION/ABORT path. Domain write, authorization
   consumption, logical head, audit and receipt remain one Identity transaction.
   Browser input is a proposal until the authenticated Broker approves that digest.

## Protected source and custody amendment

Only authenticated Owner-entered declarations may use an Identity-owned source
root in the existing canonical Identity database. Store actual immutable canonical
declaration bytes and revisions with existing declaration/confirmation lineage;
digest-only metadata is insufficient. Reference registration must verify the
Broker proof, exact scope, immutable revision, content digest, expiry and revocation.
Only this source kind may be independent of the case's Drive storage root.
Existing identity_mutation_source.resolve currently requires every artifact's
provider/root to equal case storage: a narrow versioned source-kind exception,
independently reviewed, is required before activation. Document evidence continues
to require the original exact case/provider/root/object/revision binding. Requests
cannot select or replace trust roots. No shared relationship/parent-child authority
is implied by this single-subject amendment.

Use distinct DPAPI-per-user protected application keys for existing Kernel and
Identity roles. Store public pins/enrollment references in their existing canonical
stores; keep private material outside Git in the existing protected application
configuration location. Do not reuse case-integrity.dpapi or create keys now.
This explicitly gives up OS-enforced separation between those same-user roles;
same-user malware can access app keys/stores. Windows Hello proves a user-verified
credential assertion, not immunity from a compromised same-user application.

No interactive Google Drive OAuth token is enrolled as an Identity credential.
The existing GCS Witness architecture and independent finality/custody requirements
remain unchanged. Previously tested bucket/ephemeral test key are not an accepted
operational deployment. Verify current accepted Witness binding during enrollment
readiness; absent independent signing/finality evidence fails closed. Do not
create IAM identities, change retention or substitute local audit for Witness.

## Frozen controls and acceptance

Option B was already Owner approved; C02/C03/C06/C08/C09/C11/C13 must reflect the
documented same-user custody reduction, not claim four-principal guarantees.
Retain Default Deny, Permission Matrix, Kernel sole coordination, exact isolation,
logical/audit heads, single-use mutation authorization, Kill Switch, independent
Witness/rollback checks and two approvals for external submission. HG deployment
history is preserved, not implicitly approved or reinstated as the target.

Before enabling Family: independent exact-SHA contract/implementation review;
actual native registration/assertion/cancellation/denial; atomic nonce issuance
and consumption with replay/concurrency/lost-response/restart tests; immutable
source substitution/revocation tests; accepted custody and Witness startup evidence;
actual isolated dashboard create/correct/read/refresh/restart. No real personal
record is a verification fixture. Missing dependency leaves503 with precise cause.

## Single Owner approval requested

`APPROVE_OPTION_B_OWNER_ENROLLMENT_V1`: authorize the above versioned same-user
Owner-declaration source/custody amendment and subsequent controlled enrollment
of one application-specific Windows Hello Owner credential, distinct DPAPI runtime
keys and canonical Identity source/public pins, subject to independent acceptance
and existing Witness/Human Gates. No real personal-data enrollment, cloud/ACL/service
change or external submission is included.

This is the single concrete Owner decision needed to continue that enrollment
implementation. It does not mean a live runtime is already composed or accepted.
Remaining work after approval is technical integration and independent verification
above; a newly discovered privileged/cloud decision must not be silently authorized.

## Evidence for this bounded change

31 focused assertion tests passed,0failed,0skipped: exact scope substitutions,
wrong key/signature/credential, expiry, missing UV/UP, RP/origin substitution,
duplicate JSON, counter rollback, backup/extension flags and malformed lengths.
They use ephemeral in-memory synthetic keys, not operational credentials. Earlier
test invocation failed31 cases due to a constant typo; corrected and rerun.
Repeated proof verification intentionally returns the same result: it demonstrates
why the Kernel nonce transaction is still required. No live Family operation,
refresh/restart acceptance or credential enrollment is claimed.

Source references: owner_identity_assertion.py; identity_mutation_source.py;
identity_evidence_authority.py; identity_protected_revision.py;
family_identity_gateway.py; orchestrator_kernel.py; local_case_host.py;
case_analysis_kernel_dispatch.py; runtime_activation.py; canonical checkpoint
Option B decision; docs/f07-runtime-activation-preparation-20261026.md.
Native API reference: https://learn.microsoft.com/en-us/windows/win32/api/webauthn/nf-webauthn-webauthnisuserverifyingplatformauthenticatoravailable

## Independent review correction

Candidate b4997f3f13982ff892c08a36d32968b62a47b8f2: INDEPENDENT_FAIL,
ECDSA high-S twin accepted with a different proof_digest. Corrected by strict DER
and P-256 scalar bounds plus canonical low-S encoding before proof commitment.
Both valid native S representations now yield one verified proof identity; no
native high-S output is rejected merely for its S representation. Added twin
canonical-equivalence and four invalid scalar-boundary tests. Final focused
command includes assertion and documentation tests:54passed,0failed,0skipped,
exit0. Exact successor independent review pending; no live authentication or
operational acceptance implied.

## Exact successor independent acceptance

Separate read-only reviewer /root/c09_architecture_independent_review returned
INDEPENDENT_PASS / INACTIVE at858b8b3a17cb26e88affd2fdca28ecfe1dee5cce.
Initial b4997f3 finding severityMEDIUM, with no signed-scope bypass. Exact-archive
commands: assertion pytest36passed,exit0,0.61s; documentation pytest18passed,
exit0,0.99s; independent ECDSA twin probe accepted both forms with equal proof
digest,exit0; git diff --check b4997f3..858b8b3 exit0. No residual bounded defect.
This accepts only the verifier/proposal, not enrollment or the operational runtime.
Kernel nonce issuer/atomic consumer, native enrollment interoperability, reviewed
source-kind implementation, accepted custody/Witness binding and actual composition
remain technical/operational acceptance work after the specified Owner decision.

## Approved implementation increment — 2026-11-23

Owner approval APPROVE_OPTION_B_OWNER_ENROLLMENT_V1 is now recorded in the canonical
checkpoint; the proposal's earlier approval-required status is historical. Native
Windows Hello registration/assertion ABI v1 and closed P-256 registration parsing
are implemented in owner_identity_native.py. A second required-UV assertion verifies
possession of the extracted registration key. No hardware attestation is claimed.
The actual ceremony has NOT been run. Native cancellation/denial propagates without
creating a public pin. The bootstrap entry point accepts no HTTP identity/key input.

owner_identity_broker.py uses only existing Kernel identity_kernel_state, atomic
execution and audit verification. Nonces/approvals are committed together, exact
manifest/task/case/year/run permissions and externally verified deployment are
rechecked, same-proof recovery returns the original approval and changed-proof
replay fails. This is not live Identity genesis or a Witness acceptance artifact.
owner_identity_keys.py provisions separate Kernel/Identity DPAPI keys only through
explicit enrollment; load never regenerates missing keys. Production keys have
not been generated. Isolated real DPAPI tests verified role separation/readback
and denied wrong Owner/role or missing keys.

54 focused tests passed (18 Broker/native/custody plus36 existing proof tests),
0failed,0skipped,exit0; includes actual canonical Kernel/isolated native IPC fixture,
concurrent approvals, rollback, replay, restart, lost response, audit deletion,
registration substitutions and DPAPI. Initial canonical-state digest and DPAPI
argument-order failures were corrected and rerun. These are technical tests, not
actual Windows Hello or live Family acceptance. Accepted27/269 suites not repeated.

After independent exact-SHA review, the Owner's native action is to open PowerShell
in this repository and run:

```powershell
$env:PYTHONPATH = (Join-Path (Get-Location) 'src')
& 'C:\Users\rezag\ai-agent-lab\.venv\Scripts\python.exe' -m agent_lab.owner_identity_broker --enroll
```

Confirm only the AI-Tax-Agent Windows Hello dialogs. Do not send PIN/password/key
material to chat. The flow requests two verifications, creates application keys,
and records ENROLLED_LOCAL only after successful proof verification. Cancellation
leaves pending enrollment and Family disabled. No real person data is entered.
Do not run before the new exact-SHA security review. Live source/reference binding,
Option B runtime composition and accepted independent Witness/Custodian evidence
remain required; this increment does not complete them or claim Family persistence.

## Independent findings, source integration and genuine activation prerequisite

Candidate51f43cfdac1232ed3e5724c3e0c86ec0be179c24 was INDEPENDENT_FAIL:
HIGH fabricated deployment/store UUID fallback; HIGH approval recovery failed after
lease expiry. Removed the fallback: native entry requires exactly one canonical
ACTIVE deployment/store and its current independently verified Witness record.
No accepted binding means no prompt/pin/key. Display exact scope and canonical
paths before a permitted ceremony. Committed same-proof readback now verifies
its immutable signature/commitment without a new issuance lease/manifest decision;
it returns only the old receipt. Receipts retain original issue/expiry and deterministic
execution authorization reference. No lifetime extension or new nonce is implied.

The Owner approval already given is valid; no repeated approval is requested.
The earlier CLI directions are now conditional: a fresh standalone CLI cannot
invent an external-verification adapter or mark a head verified. Do NOT run it as
an operational bypass. The existing governed runtime must first supply the accepted
canonical deployment and independently verified Custodian/Witness binding. There
is no automatic new genesis or synthetic trust promotion in this increment.

Read-only actual application storage inspection2026-11-23: identity.sqlite absent;
canonical Kernel identity_kernel_state has0rows/0ACTIVE enrollment artifacts;
new Kernel/Identity DPAPI files absent. Therefore the real application cannot yet
satisfy that existing protected enrollment/finality requirement. Windows Hello
has not been invoked and no production key generated. Existing Kernel/Identity
operational architecture source-boundary/genesis/Witness clauses and this approved
amendment require failure closed. This is an actual operational prerequisite,
not C09 globally blocking ordinary development or a reinstated four-principal target.

Implemented identity_owner_source.py optional versioned source inside canonical
Identity SQLite: actual immutable content, scoped Owner proof and accepted canonical
enrollment key; content substitution denial; case/year/subject/run/operation and
expiry checks; audit/MAC deletion detection; idempotent identical staging; revocation
revalidation inside the existing Identity writer transaction. Document sources keep
their original case/provider/root restriction. Only the concrete pinned Owner source
kind may use its canonical Identity root. No browser request selects a source root.
Staging is evidence/audit only and cannot mutate persons or logical identity head.
The existing PREPARE/COMMIT path remains the only domain writer, consuming its
one-time authorization with domain/head/audit/receipt. New source table is a
versioned optional same-database extension, not another database. Live enrollment
or a request-controlled source configuration is NOT installed by these changes.

A trusted native review dialog now displays exact operation/case/year/subject and
confirmed input before required Windows Hello verification; the dialog alone never
grants authority. The actual Family app remains unbound until its source, accepted
canonical enrollment/Witness and client composition exist. No real dashboard
refresh/restart acceptance may be inferred from isolated synthetic SQLite tests.

## Source review corrections: authenticated delivery, distinct assertion key

Candidate7365841b916302d5a4f82af222f4a9fae1dffc61 was INDEPENDENT_FAIL:
CRITICAL raw-assertion staging bypassed the committed Kernel approval; HIGH
conflation of the new Windows Hello credential with the continuity/restore key;
MEDIUM repeat authorization conflicted with immutable scope reference.

Corrections: source staging no longer accepts raw intent/assertion. It requires
closed ai-tax-agent.owner-approval-delivery/1, signed by Identity's EXISTING pinned
Kernel key under a distinct domain. The Kernel exporter verifies the authoritative
ledger's APPROVED nonce, current exact scope, lease and nonrevoked Owner credential
before signing. Delivery binds the actual approval/reference, exact intent/proof,
original expiry, deployment/store and distinct Windows Hello credential pin. Identity
verifies the Kernel signature and Owner proof independently, then stores that
signed pin/proof/approval digest with the immutable source bytes in canonical SQLite.
No Kernel DB is opened by Identity. A Windows Hello key is NOT required to equal
or replace the continuity/restore key. The earlier equality requirement was a defect,
not an accepted security rule. The distinct pin is authorized by the existing Kernel
boundary; a raw caller-provided key, hash or class is still insufficient authority.

Execution authorization slots are now permanently one-per-exact-scope: repeated
pending issue returns the same nonce; an expired or consumed slot requires an
explicit new Task/Manifest successor, never a new approval silently overwriting the
same immutable reference. This restriction preserves bounded execution and history.
Committed receipt readback remains separate and does not authorize fresh use.
Kernel mutation issuance also rechecks recognized Owner approval scope, expiry and
credential revocation before fresh PREPARE/COMMIT; recovery/finality paths retain
their existing semantics. Public signed proof bytes are durable for source delivery
and lost-response recovery; person values are not stored in the Kernel ledger.
No source revocation/rotation administrative authority is fabricated or activated.

Actual application composition remains unavailable because the canonical deployment/
Identity database/Witness enrollment prerequisites are absent. No actual native
ceremony has occurred; do not execute the old standalone command without an accepted
current governed binding. Owner approval is already granted and needs no repetition.
Final exact-SHA independent re-review follows these corrections. No operational
acceptance, real-person write, service, ACL, credential or cloud change occurred.

## Final controlled handoff — 2026-11-23

Final mission status: BLOCKED_WITH_EXACT_UNRESOLVED_DEPENDENCY.
Stop: OWNER_CONTROLLED_STOP / QUOTA_15_PERCENT. No operational acceptance.
Exact final implementation/review candidate: bf75475d3ba073f0a431fb6fc3f7e6a8b8c79e35.
Separate read-only reviewer /root/c09_architecture_independent_review returned
INDEPENDENT_FAIL. Exact archive87tests passed,0failed,0skipped,exit0,15.06s;
diff-check exit0. Worker same87test selection passed,exit0,13.49s. Earlier atomic
regression selection105passed before the final Kernel hook; it is not claimed as
an exact-final compatibility run. Accepted Family27/269 suites were not repeated.

Remaining F05 HIGH: approved_source_evidence checks current approval/revocation
and signs outside Kernel.atomic_execution. Concurrent revocation can linearize
between the check and signing; Identity could stage stale-authorized bytes before
Kernel's later mutation check rejects them. Repair must load/check/sign in the
existing atomic Kernel boundary and prove ordering with a barrier concurrency test.
Remaining F06 MEDIUM: exact-SHA integration tests must exercise the new Kernel
Owner approval hook at both PREPARE/COMMIT (valid, revoked, expired, substituted),
existing non-Owner authorization and GET/FINALIZE recovery. Current direct Identity
source tests do not supply that evidence. No fix or new test started after the
Limit Guard stop; these are real unresolved findings, not accepted residual risks.

Actual localhost8766 read-only readback: root200; /family/persons503 with
FAMILY_AUTHORIZED_RUNTIME_UNAVAILABLE. No Windows Hello ceremony, production key,
protected enrollment, source activation, real taxpayer mutation or application
restart occurred. Live refresh/restart Family persistence is NOT verified. Isolated
canonical SQLite source/PREPARE/COMMIT/reopen behavior is verified only as synthetic
technical evidence. Source factory and Option B transport/application composition
remain unwired. Do not run the earlier enrollment command at this revision.

Owner approval remains valid; do not request it again. After a fresh admitted
execution, repair F05, supply F06 evidence and obtain independent acceptance on the
new exact SHA before continuing remaining factory/Option B runtime integration.
Operational enrollment additionally requires the existing accepted canonical
Identity deployment/store and independent Custodian/Witness binding. Actual
canonical metadata currently has no such enrollment; no UUID/credential/config flag
may stand in for it. No four-principal target reinstatement or new cloud decision
is made. The native Owner verification action becomes executable only once that
governed binding and technical security acceptance exist, not now.

Capacity source codex_app_server: initial2026-11-23T14:30:38.786256Z58%/48%; final
observed2026-11-23T15:02:58.133527Z15%five-hour/41%weekly, resets18:33:47Z and
2026-11-25T09:13:38Z. Observation15:00:08.371783Z24%/43% returned
CAUTION_CHECKPOINT_ONLY even for CHEAP; development stopped then, existing review
finished, only controlled documentation/publication followed. Platform quota was
not bypassed; observed differences are not exclusive per-task billing. Preserve
all original dirty UI/Drive files. Final recovery documentation commit and remote
readback follow; no active OPEN_ITEMS row closes and no Human Gate is granted.

## F05/F06 bounded security remediation — 2026-11-23

Owner authorized only atomic approval export and exact mutation-hook verification.
Baseline7cade479733a54c9e322c7467024e4839b074b3c recovered and fetched remote aligned;
all pre-existing dirty UI/Drive files preserved. Initial authenticated app-server
observation19:25:44.519003Z100%five-hour/41%weekly, BOUNDED15/5 admitted; reserve15.

F05 production correction is limited to approved_source_evidence: load/check current
Owner approval/credential/scope and sign delivery inside existing Kernel.atomic_execution
(BEGIN IMMEDIATE). Original receipt/reference, immutable scope slot, proof, audit and
lost-response semantics unchanged. Monotonic time spent waiting for the lock counts
against the original approval lease; queued export cannot issue expired evidence.
No new authority, table, protocol, credential or operational binding introduced.

New focused test_f07_owner_authorization_integration.py reuses existing isolated
canonical Kernel/Identity SQLite, actual native Named Pipe client/dispatcher and
existing synthetic Custodian/Witness test fixture. No authorization mock is used:
only fixture dependency injection, signing/transport observation, controlled clock
for pre-dispatch expiry denial, and deterministic concurrency barriers. Native
Owner enrollment and operational acceptance are not simulated or claimed.
F05 barriers prove credential and manifest revocation cannot enter its write
transaction until export signing finishes; subsequent export denies without signing.
Queued-lock lease expiry also denies. F06 actual PREPARE/COMMIT accept valid Owner
authority and reject revoked/expired/substituted subject scope before transport.
Existing non-Owner authorization still commits. Actual committed GET/FINALIZE,
Witness settlement and restart readback remain available after Owner revocation
and real lease expiry, without issuing another grant or domain mutation.

Worker focused three-file command44passed,0failed,0skipped,exit0,34.65s. Final new-test
and documentation verification recorded below after execution. Initial test harness
errors (Identity context-manager assumption and inconsistent simulated IPC clock)
were corrected; actual lease expiry is now used in the recovery test. Independent
exact-SHA review pending, so F05/F06 are not yet closed. Existing27Family/269wire
campaigns not repeated. No real data, native ceremony, key/pin/genesis creation,
source/Family activation, service/ACL/IAM change or external submission occurred.

## F05/F06 final independent acceptance — 2026-11-23

Result: F05_F06_INDEPENDENT_PASS / INACTIVE. Accepted implementation and exact
review SHA: db50184da85caa5c2e02468a686580681c4d4673. Separate read-only reviewer
/root/c09_architecture_independent_review used an isolated exact git archive,
made no project edits and performed no live operations. Independent command:
PYTHONPATH=src python -m pytest tests/unit/test_f07_owner_authorization_integration.py -q
=>11passed,0failed,0skipped,exit0,20.78s; git diff --check7cade479..db50184 exit0.
No residual bounded defect. F05 HIGH and F06 MEDIUM are CLOSED by this exact verdict;
older independent failures remain historical, superseded only for these findings.

Worker related selection (new integration11+Broker19+Owner source14)44passed,
exit0,34.65s; final integration11+documentation18 selection29passed,exit0,19.82s.
These selections overlap and must not be added as unique tests. No broad27/269
campaign repeated. Existing approval receipt/reference, audit history and recovery
were retained. No production code outside the export function changed.

Next smallest technical package, identified only and NOT executed here:
accepted Option B binding loader plus existing Family factory composition. Load
and validate canonical deployment/store, accepted key/custody/source references,
current independent Custodian/GCS Witness binding and Owner/case/year allowlist;
use the existing Kernel/Identity client, Owner Broker, CanonicalOwnerDeclarationSource
and FamilyIdentityGateway. Complete minimal versioned Option B dependency injection
without reinstating mandatory service accounts, introducing a new transport authority
or creating a second runtime/store. Missing or unaccepted binding must leave503,
without generating keys/genesis/pins or treating environment/HTTP as approval.
Focused acceptance: valid isolated binding reaches the existing actual Client/
Dispatcher and Family read/mutation path; wrong/missing/revoked references deny;
case/year isolation and committed restart recovery hold. Actual native enrollment,
canonical protected enrollment, independent Witness/Custodian operational evidence
and Owner UI/real-data activation remain their existing Human Gates. This task
neither performs them nor repeats the already valid Owner approval.

Capacity source codex_app_server: initial19:25:44.519003Z100%/41%; final observation
2026-11-23T19:35:03.821446Z87%five-hour/39%weekly; resets2026-11-24T00:25:38Z and
2026-11-25T09:13:38Z.15reserve preserved; no interruption. Observed differences
are not exclusive task billing. Governed final documentation commit/publication
follows; exact implementation SHA above stays unchanged. No OI row/Human Gate closes.

## Option B Family binding/factory candidate — 2026-11-23

Baseline8d5f98a87bd40e88f2193f83dbf29f1a4786e81f; F05/F06 acceptance db50184
preserved, campaign not repeated. Initial authenticated19:38:20.335764Z86%five-hour/
39%weekly, bounded admission granted;19:57:52.236712Z63%/35% review admission granted.
Mandatory15reserve remains. All unrelated dirty UI/Drive changes preserved; only
owned factory/readiness hunks are staged in those two already-dirty files.

Versioned metadata schema ai-tax-agent.option-b-family-binding/1 is loaded from
existing app root/family-runtime-binding.json by OptionBFamilyFactory. This file
is configuration only, never an identity/approval store. Closed fields bind exact
deployment/store, Owner/SID, case/year allowlist, source code/scope, public key refs,
custody/recovery refs, Identity executable path/hash, concrete Witness bucket/key
and validity interval. No file/key/configuration is created by the loader.

Readiness verifies canonical Kernel/Identity storage root and enrollment, existing
Owner Broker nonrevoked pin, actual Windows token, protected DPAPI key/public-ref
matches, exact source code/scope, existing permission_expansion Owner Human Gate
and separate independent acceptance of the exact binding digest in the Kernel.
Gate/review rows must match their immutable audit lineage and separate reviewer
role/parent/actor. A config hash, credential, browser request or boolean cannot
substitute for these checks. Existing concrete Custodian/GCS ports reverify the
current external chain at factory composition; no arbitrary trusted-head callback.

The actual create_local_case_app accepts a role-private binding loader and borrowed
case host, creates the existing FamilyIdentityGateway, and rechecks binding on
Family requests. Missing/unaccepted configuration returns503 with existing
FAMILY_AUTHORIZED_RUNTIME_UNAVAILABLE; an already-bound runtime becoming invalid
returns503 FAMILY_OPERATIONAL_BINDING_UNAVAILABLE. Existing CSRF and individual
mutation recovery semantics remain intact. No fallback storage or mocked production
worker. Default module composition still has no operational ports and stays disabled.

Existing Named Pipe, ServiceHost and KernelIdentityServiceClient support only an
explicit accepted Option B Identity profile in addition to their unchanged legacy
profile: actual Owner SID/token and pinned executable are checked, first-instance/
remote rejection/framing/correlation remain, and Kernel remains sole coordinator.
Existing Custodian independence is not replaced by local DPAPI or new accounts.
No services/accounts/operational ACLs were installed or modified. Configuration
acceptance is an existing governed permission_expansion decision, not a new gate.

Factory integration exposed a real correction/readback gap: persistent party
validation needs the original role evidence AND its historical authorization
receipt. The canonical source now reads only exact case/year/subject rows, verifies
original signed Owner/Kernel provenance at its issuance time and current declaration
revocation, and exposes those immutable proofs solely for existing party validation.
Fresh mutation materialization still requires its NEW current approved lease/scope;
old authorization is never re-consumed as the new operation's authority. Prior
facts are not silently invalidated when their original execution lease expires.
Current read grants remain distinct. No role/history/person value is rewritten.

Focused isolated tests use actual local app factory, canonical Identity SQLite,
real existing client/dispatcher/native pipe and existing synthetic Witness fixture.
Owner governance/enrollment fixtures and DPAPI keys are temporary/non-production;
no real Hello ceremony or synthetic authority promotion. Unused legacy module-import
Drive construction is isolated to prevent any OAuth/API access; Family authorization
is not mocked. Create/read/correct, refresh, service/Kernel/app restart, Persian RTL/
German LTR HTML, case/year denial and missing/revoked/expired/unaccepted key/source/
Owner/image/Custodian/Witness/version dependencies verified. Final exact-SHA review
pending; no FACTORY_INDEPENDENT_PASS or FAMILY_OPERATIONAL_PASS yet.

## Factory independent findings and bounded correction

Exact d2d57abddd7c829923921f038ed7335c977884d9: INDEPENDENT_FAIL, despite
12exact-archive tests passing. F01 CRITICAL: entry-only binding validation allowed
direct client work after expiry/revocation and blocked committed recovery. F02
HIGH: Python executable plus one source file did not bind the reviewed build.
F03 HIGH: raw gateway injection bypassed the production binding loader.

Corrected: existing Kernel read/mutation issuance revalidates the bound profile
inside its existing atomic boundary before new READ/PREPARE/COMMIT. Existing
nonce ledger journals immutable binding reference/expiry and exact Human Gate/
independent-review audit-event identities; status updates preserve those original
values and never label old unbound requests. No wire framing/DTO or authority is
replaced. Exact GET/FINALIZE/ABORT settlement is permitted only for the original
bound transaction. Current read/private cached-read release and new workflow
creation remain disabled after binding expiry/revocation. UI pending/write-recovery
stays reachable for exact existing work. Historical accepted evidence can settle
an already committed change after binding acceptance withdrawal/Owner revocation
and restart, without renewed approval or a fresh domain mutation. Protected keys,
actual token, source/build identity, exact case and existing protocol controls still
apply; this is not recovery without authority or a new write grant.

source_build_ref now hashes a canonical versioned manifest of all identity/Owner/
C09/IPC/F07 authority modules, Kernel/family/local HTTP/case/runtime modules, existing
orchestrator contracts and pinned requirements.txt. Each file substitution changes
the digest. It binds repository deployment bytes, not just python.exe and not Git
head as anti-rollback authority. It is not OS or installed-library attestation and
never replaces independent Custodian/Witness controls. custody_ref/audit_recovery_ref
are governed references bound by the existing Owner/reviewer decision, NOT resolved
credential/backup-content proofs. Concrete runtime checks are DPAPI key decryption/
public matches plus authenticated Custodian/GCS current-chain verification.

Production raw gateway injection is disabled; only the typed bound gateway with
matching client/cases/Owner, current binding graph and fresh Witness verification
can compose. Legacy synthetic create_dashboard_app remains unchanged. No additional
service/store/transport authority or live activation. The earlier factory-candidate
claims are superseded by these corrections; exact successor review remains required.


## Option B factory exact review and controlled stop — 2026-11-23

INDEPENDENT_FAIL / INACTIVE at implementation SHA 3ac30b5524ef359b5af8f696f0258bf1d0403eaa. Separate read-only reviewer /root/c09_architecture_independent_review used the exact git archive: pytest tests/unit/test_option_b_family_factory.py -q => 19 passed, 0 failed, 0 skipped, exit 0, 64.68s; git diff --check exit 0. Passing fixtures do not establish acceptance. Earlier d2d57ab rejection remains historical. F05/F06 accepted db50184 is unchanged; no campaign repetition.

R1 HIGH remains: Kernel issuance guard depends on optional in-memory _family_runtime_binding installed by client construction. A restarted/raw Kernel before that construction can issue without the binding verifier. Required correction: governed durable Option B deployment/profile reference; issuance must fail closed when that profile requires a matching verifier and none is installed. Test raw restarted Kernel before client construction; preserve explicit legacy behavior.

R2 MEDIUM/HIGH remains: build manifest omits imported case_creation_workflow.py and relevant frontend HTML/JS assets. Previous wording claiming a full authority/runtime build is withdrawn. Required correction: explicit closed reviewed dependency/asset inventory (or existing packaged-artifact binding) and omission tests asserting required membership. Existing per-selected-file mutation test cannot detect missing files. custody_ref/audit_recovery_ref are governance references, not runtime-resolved credential/backup proof.

Actual running application read-only observation at 2026-11-23T20:06:17Z: root HTTP 200; /family/persons HTTP 503 FAMILY_AUTHORIZED_RUNTIME_UNAVAILABLE. Listener was NOT restarted and does not demonstrate this candidate. Canonical identity.sqlite, family-runtime-binding.json and the new Kernel/Identity DPAPI key files were absent. Isolated ASGI application/native Identity pipe/SQLite fixtures exercised create/read/correct/refresh/restart, not live operational browser acceptance. No Family activation, Windows Hello ceremony, operational credentials/genesis/pins, taxpayer writes, OS/cloud changes or provider transmission. FACTORY_INDEPENDENT_PASS and FAMILY_OPERATIONAL_PASS are NOT granted.

Capacity: initial authenticated codex_app_server 2026-11-23T19:38:20.335764Z 86% five-hour/39% weekly. At 20:27:10.021217Z 20%/29%, development and new tests stopped under CAUTION_CHECKPOINT_ONLY; already-running independent review finalized. Final authenticated 2026-11-23T20:29:59.763850Z 12%/27%, resets five-hour 2026-11-24T00:25:38Z and weekly 2026-11-25T09:13:38Z. Reserve was crossed while finalizing the running review/checkpoint; do NOT claim 15% was preserved. No further development. OWNER_CONTROLLED_STOP / QUOTA_15_PERCENT; only recoverable documentation/publication remains.

Next after explicit Owner resume and fresh admitted capacity: fix R1 durable-profile fail-closed issuance, then R2 closed build inventory, focused negative verification and new separate exact-SHA review. Do not enroll or activate Family before acceptance and existing operational Human Gates. Existing Owner enrollment approval remains valid; no repeated approval of unchanged facts. OPEN_ITEMS and PROJECT_CHECKPOINT assessed together: no active item closes, no operational gate granted. All unrelated dirty UI/Drive work remains excluded and preserved. Candidate commits are published only as INACTIVE / NOT ACCEPTED recovery evidence, never deployment approval.


## B2 local security profile v1 — Owner decision 2026-11-24; implementation 2026-11-29

Contract: `oi0002.kernel-identity-local/2.0`; profile `B2_LOCAL_ONLY_V1`.
Status: OWNER_APPROVED / IMPLEMENTATION_CANDIDATE / INDEPENDENT_REVIEW_PENDING.
This additive profile is restricted to single-user local Identity/Family/case work. It is never a fallback from c09/1.1, and an enrolled external deployment cannot be reinitialized as B2. GCS/KMS/federation and external Custodian provisioning are suspended for B2. Historical external implementations, records and guarantees remain unchanged and unaccepted where previously unaccepted. Same-user compromise/consistent whole-store rollback is explicitly outside B2 detection guarantees; neither DPAPI nor local audit is an external freshness authority.

Execution boundary: existing deterministic Kernel alone creates case/year/run/task/manifest/capability-bound, budgeted five-second P-256 requests in its existing audited nonce ledger. The request contract is distinct and signed; the projection is exactly profile,store_id,binding_digest,stage_content_digest,prior_epoch,prior_head,kernel_pending_head,projected_epoch,projected_head. Identity validates the pinned Kernel proof, enrollment/store/profile, exact scope, nonce and current protected source. No Witness-shaped placeholders, fabricated generation, Custodian reply or local external-verification marker is used. The in-process LocalKernelIdentityServiceClient borrows the existing Kernel and opens the canonical Identity authority; no listener/service/dispatcher/database is introduced. Source evidence remains the canonical Identity-owned Owner declaration source.

Local lifecycle: PREPARE validates/dry-runs the SAME existing domain APIs and reserves the exact one-time authorization. COMMIT atomically applies domain mutation, consumes authorization, advances the logical head, records audit and a durable LOCAL_ONLY receipt in Identity SQLite. GET reconstructs state from that transaction, ABORT releases only PREPARED authorization, FINALIZE acknowledges the exact local receipt digest; it does not assert external finality. Reads audit without advancing logical epoch. All responses are closed/versioned/correlated; mutation responses expose no domain values. The existing audit anchor pending-receipt protocol handles after-commit/anchor crashes. Kernel journals the request before Identity invocation and accepts only the original correlated result. Lost PREPARE/COMMIT responses require explicit same-transaction recovery; no new authorization or duplicate domain effect. Whole-local rollback remains the accepted residual risk.

Bootstrap: the explicit --initialize-b2 action loads the existing Owner-authorized CaseRegistry via canonical SQLiteCasePersistence, existing Windows account and existing per-user DPAPI. It creates only missing distinct application signing keys and an empty canonical Identity store, with a durable Kernel PENDING_LOCAL intent and Identity enrollment then ACTIVE_LOCAL acknowledgement. Existing external/nonempty stores are never overwritten or silently adopted. Existing partial stores without a matching durable intent require reconciliation. Identity integrity key is domain-separated from the Identity DPAPI signing secret; case-integrity key is not reused. Existing Owner enrollment --enroll then requires Windows Hello registration plus possession. No person, family fact or tax record is initialized by bootstrap. All canonical roots and data stay local.

Owner authority: browser/localhost/Origin is CSRF protection only. Trusted startup requires the actual Owner SID plus accepted B2 enrollment and nonrevoked native credential; every person/role/relationship write calls the existing local native Owner Broker with exact operation, owner,case,year,subject,input digest and task/manifest/run. Protected immutable source content and signed approval delivery are staged in the SAME Identity database. A read grant is Owner/case scoped; document extraction cannot replace confirmed values. Submission and external provider permissions are not granted by B2.

Family scope: existing permanent Person IDs, record corrections, case roles and shared marriage relationship logic are reused. B2-only BIND_RELATIONSHIP/CORRECT_RELATIONSHIP map to existing case_party_bind/identity_update capabilities. One signed relationship declaration covers the exact two stable subjects, relationship ID, case/year and effective interval; both current parties and evidence must verify. Correction preserves relationship ID/subjects/type, rejects overlaps/fact invalidation, CASes the prepared row and preserves prior revision/transition in existing Identity mutation records plus audit. There is no second relationship store. The ordinary c09 validators do not accept these new operations. Parent-child is still unsupported. Family reads show the explicit December31 tax-year snapshot (not an inferred marriage date); history remains durable even when a relationship is outside that date.

Important unresolved Human Gate: existing PRIMARY_TAXPAYER rule requires exact registered case owner identity. Local case owner is WINDOWS-OWNER:<SID>, not an authoritative tax Person. An attempted broad exception was rejected by automatic approval review and was NOT applied. B2 currently rejects this role before person registration/Owner approval, and the UI disables it. Other existing roles and supported marriage operations can be independently exercised. No name-based mapping or unapproved relaxation is permitted; any explicit taxpayer association amendment needs its specific Owner decision. B2 architecture risk acceptance itself is final and is not reopened.

Operational acceptance remains pending actual native Owner enrollment, deployment and real dashboard/restart verification with isolated synthetic records, plus independent exact-build verdict. A fixture signature is never installed as production authority. No claim of B2_ACCEPTED/FAMILY_OPERATIONAL_PASS follows from unit/ASGI tests. Existing real2025 cases, unrelated Owner UI/Drive changes, two external-submission approvals and all nonwaived Human Gates must remain intact.


## B2 F01 recovery correction and new Primary association approval — 2026-11-29

Independent exact10824b6b783aa78c22ecc86e7f62acda8b498de2 review returned INDEPENDENT_FAIL, F01 HIGH: GET/ABORT/FINALIZE required the original ACTIVE/unexpired manifest and stranded committed work after expiry. Reviewer reproduced a lost-COMMIT-response plus30-day-expiry failure; other scoped B2 boundaries were not rejected. No live action by reviewer. Historical verdict retained.

Correction candidate: explicit recovery=True control path restricted to an existing durable B2 transaction, exact original request scope/auth/operation/digest, current deployment/profile/signer pin, current Kill Switch and verified Kernel audit/ledger. Only GET_TRANSACTION/ABORT_PREPARED/FINALIZE_MUTATION can use it. It has a separate bounded8-attempt per-transaction budget in the SAME existing Kernel ledger, signed B2_RECOVERY/1 proof and no renewed domain authorization. PREPARE/COMMIT/new reads still require current manifest/Owner credential. Expired PREPARED work can be aborted, never newly committed. Old committed receipts cannot roll Kernel head back or clear another active transaction. Existing client passes recovery explicitly; no inactive/expired manifest is reactivated or edited. Identity uses its original durable receipt and source lineage. Per-transaction budget exhaustion halts for Owner reconciliation instead of unbounded retries.

New focused verification: pytest test_identity_b2_local.py::test_b2_committed_recovery_after_expiry_and_owner_revocation and ::test_b2_expired_prepared_can_abort_but_not_commit =>2passed,0failed,0skipped,exit0,3.33s. Includes30-day original-manifest expiry after lost COMMIT/restart, Owner revocation, exact GET/FINALIZE, PREPARED abort, substituted case/year/run/op/TX/auth/digest rejection and fresh mutation/read denial. No unchanged historical campaign repeated. Exact successor targeted independent verdict pending.

Owner explicit reply APPROVED Option1 now authorizes a NARROW versioned B2 Primary Taxpayer association: exact case ID/tax year/person ID/role; native Windows Hello for creation/reassignment/removal; Windows account remains access-control owner; one active Primary association per case/year; atomicity/audit/authorization/recovery preserved; no broad Windows-owner/person exception or automatic real-person selection. This decision resolves the missing Owner authority but implementation is PENDING. The earlier rejected broad exception was never applied and remains prohibited. Do NOT request this approval again.

Fresh authenticated codex_app_server2026-11-29T12:34:56.826655Z27%five-hour/86%weekly: existing BOUNDED15/5 admission for newly approved primary-association code returned CAPACITY_DEFERRED / PROJECTED_HARD_THRESHOLD_CROSSING (27-15=12 violates15reserve). No primary-association implementation started. Stop new development; finish only already-running F01 correction review and recovery publication while preserving reserve. Reset five-hour2026-11-29T16:47:07Z, weekly2026-12-04T21:13:50Z. No live Identity/DPAPI/native enrollment/server restart or real taxpayer writes this session. Actual read-only live baseline atNov29: cases/KernelDB present, Identity/keyfiles absent, Identity state0rows, root200/Family503.

Exact continuation after fresh admission: implement the NOW-approved explicit Primary association through existing CasePartyRole/Identity authority, not a general Windows-owner exception, with atomic create/reassign/remove and targeted native/scope/one-active/history tests. Preserve Windows owner ACL semantics; no name inference. Obtain exact-build independent acceptance covering the amendment, then controlled empty B2 canonical deployment and native Owner enrollment, actual dashboard/synthetic-record operational campaign and restart. Existing B2 risk decision is final, cloud/Witness provisioning remains suspended. Until live evidence, no B2_ACCEPTED/FAMILY_OPERATIONAL_PASS/DASHBOARD_READY_FOR_2025. Checkpoint/open items assessed together; no active OI or operational gate falsely closed. All unrelated Owner changes preserved.


## B2 exact implementation review and controlled capacity handoff — 2026-11-29

INDEPENDENT_PASS / INACTIVE at exact implementation/review SHA6b80f46dbe8ec03818fb7ca04d27338600415de8. Separate read-only reviewer /root/c09_architecture_independent_review closed the sole HIGH F01 from10824b6; targeted10824b6..6b80f46 diff-check exit0, no new scoped defect, no additional campaign under checkpoint-only capacity. Reviewer reused2focused expiry/revocation/restart recovery tests passed3.33s. Prior12new B2 tests passed22.07s on10824b6; necessary changed shared-source/atomic regression52distinct old tests plus2new negatives passed54/33.29s. Do not describe all14new tests as rerun on successor; exact-SHA independent review assessed the correction delta and retained unchanged evidence. No operational acceptance follows from scoped code PASS.

Owner Primary association authority is NOW APPROVED (explicit reply2026-11-29): create/reassign/remove via exact case/year/person/role and Windows Hello, one active association percase/year, account Windows remains ACL owner, atomicity/audit/evidence/recovery preserved. No general Windows-owner/person exception or automatic real person selection. Implementation remains deferred; original PRIMARY rule stays active and the UI option stays disabled until the narrowly approved association exists. The earlier auto-review rejection is preserved historically but must not be treated as a continuing request to reapprove the now-approved amendment.

Capacity: authenticated codex_app_server2026-11-29T12:34:56.826655Z27%five-hour/86%weekly rejected new BOUNDED15/5 association work as PROJECTED_HARD_THRESHOLD_CROSSING. Subsequent12:36:09.537939Z24%/85% is CAUTION_CHECKPOINT_ONLY under existing policy; no new development or tests after this boundary. Already-running correction review completed safely. Stop result CAPACITY_DEFERRED / INDEPENDENT_PASS_INACTIVE, not B2_ACCEPTED/FAMILY_OPERATIONAL_PASS/DASHBOARD_READY_FOR_2025. Five-hour reset2026-11-29T16:47:07Z; weekly2026-12-04T21:13:49Z. Only recovery recording/Git preservation/publication continues. No real Identity/DPAPI creation, native enrollment, server restart, cloud operation or taxpayer mutation occurred. Live read-only baseline remains root200/Family503, canonical Identity/keyfiles absent/Kernel Identity state0rows. All Owner dirty UI/Drive data preserved.

Exact next executable task after fresh admitted capacity: implement the approved Primary association using existing CasePartyRole authority and canonical Identity transaction, with precise native-confirmed create/reassign/remove, one-active case/year, preserved prior association/history and Windows-owner access. Do not reintroduce the rejected broad exception. Then review only its changed scope, perform controlled empty canonical B2 initialization (--initialize-b2), actual Owner Windows Hello enrollment (--enroll) when its prerequisites hold, bind the existing startup and complete live isolated dashboard/restart verification. No GCS/KMS/federation/Custodian prerequisite for B2 and no repeat of accepted12+2tests unless changed paths justify it. Preserve all real2025 data and both external-submission approvals. PROJECT_CHECKPOINT and OPEN_ITEMS synchronized; no OI or operational Human Gate falsely closed. Owner B2 and Primary decisions remain valid, no routine approval needed to resume the authorized engineering mission.


## Approved B2 Primary Taxpayer association v1 — 2026-11-29

Authority: Owner explicit APPROVED Option1 reply, preserved in canonical checkpoint. Operation PRIMARY_ASSOCIATION exists ONLY in oi0002.kernel-identity-local/2.0. It is not a Windows-owner/person exception: existing bind_party PRIMARY_TAXPAYER equality check remains unchanged, and direct person creation never auto-selects a taxpayer. New UI requires selection of an EXISTING exact case-party binding and person, and an explicit CREATE/REASSIGN/REMOVE action. Account Windows remains CaseRegistry/access-control owner.

Canonical state is the EXISTING case_party_role table and its existing history, not another taxpayer registry. CREATE corrects the selected existing related-person role to PRIMARY_TAXPAYER only when no primary exists. REASSIGN atomically corrects the existing primary to an explicitly chosen nonprimary role and the explicitly selected person to PRIMARY. REMOVE explicitly changes the selected current primary to the Owner-chosen nonprimary role; it never deletes a person, evidence or history. No replacement person or role is guessed. One current primary per exact case/year and existing exclusive-role interval rules are enforced against the whole proposed case-local role set. Ambiguous historical primary bindings fail closed for reconciliation.

The existing native Owner Broker confirms exact case/year/selected person/binding/action and an authoritative before→after role summary. Its input digest commits that summary. Both case_party_bind and identity_update permissions are required; browser Origin is not approval. The immutable PRIMARY_ASSOCIATION_EVIDENCE lives in the SAME canonical Owner declaration source and is revalidated against exact prior rows before and inside the Identity transaction. The domain operation compares the source to its current rows, preserves existing binding/person IDs and case owner, updates both sides plus contiguous history, consumes one authorization, advances continuity, records audit and commits one local receipt atomically. Failed reassignment rolls back both role changes and authorization effects. Exact original recovery uses the already accepted B2 path; it does not repeat native approval or create a different transaction.

Historical aggregate primary evidence can validate a current case-party row only for a subject explicitly included in the signed before→after changes, exact case/year, matching current evidence/auth reference, role and binding. It is checked at original confirmation time with current revocation enforced. It never grants a fresh mutation. Other c09 profiles do not recognize this operation. External submission approvals, all nonwaived gates, facts and supported relationship semantics are unchanged. No actual person or production primary association is created by implementation/tests.


## B2 explicit local consent amendment — Owner approved 2026-11-29

The Owner approves `B2_USER_CONSENT_V1` as an explicitly selected alternative ONLY within `B2_LOCAL_ONLY_V1`. Existing missing-profile/v1 enrollment remains WebAuthn UV; WebAuthn code and proof semantics remain unchanged. `--enroll --authorization-profile b2-user-consent` explicitly selects the new profile for a pending/unregistered Owner. An enrolled credential cannot be replaced or switched by this command. No fallback in either direction. The existing failed WebAuthn enrollment does not itself authorize selection; this explicit Owner decision does.

UserConsentVerifier is a native Windows user-verification result, not a cryptographic assertion over application bytes, a WebAuthn proof, independently held key or hardware attestation. The trusted local Broker reviews exact values and context, requests fresh native verification, then signs a domain-separated `ai-tax-agent.b2-local-consent/1` software attestation with the existing DPAPI-protected Kernel application key. That key is already pinned by the canonical B2 deployment; no new key/trust authority/database/service is introduced. DPAPI does not protect against arbitrary code running as the same Windows Owner. The Owner explicitly accepts these reduced cryptographic guarantees under B2. The signature proves local Broker/key attribution and byte integrity, not independently provable human presence.

The closed proof binds profile, ENROLLMENT or IDENTITY_INTENT purpose, canonical challenge digest, nonce, Windows Owner, deployment/store, original issue/expiry and verification timestamp. The intent challenge commits operation, exact case/year/subject/task/manifest/run/input digest; confirmed values include role and before/after changes where applicable. The native review surface displays action, scoped context, exact confirmed values/digest, nonce and expiry. Expiry is <=300 seconds; fresh proof requires issue <= verified <= current time < expiry. Cancellation, timeout, unavailable UI, wrong Windows owner, missing/unloadable keys, changed pin, revoked enrollment, expired/used nonce, substitution, unknown profile and unsupported operation deny. No application key generation or Windows credential/PIN/TPM changes occur in this amendment.

Replay protection remains the durable Kernel nonce/approval record and Identity one-time authorization consumption, not an invented authenticator counter. Identical settled proof can recover only the original approval without extending its lease or authorizing another mutation. Historical evidence readback verifies the immutable signature/scope and original verification within lease; it does not become fresh authority. Mutation authorization, Kill Switch, budgets, permission checks, atomic Identity/continuity/audit/receipt and recovery remain unchanged.

Kernel delivery `/1` remains WebAuthn-only. Additive `/2` carries an explicitly tagged B2 consent credential plus separate `local_consent` proof, signed by the existing pinned Kernel. Identity source independently verifies the signature, closed tag, canonical scope, original confirmation time, immutable input content and current B2 logical enrollment/pin. It rejects `/2` outside B2 or with a noncanonical key. No synthetic WebAuthn authenticator flags, counters, client data or hardware claim are generated.

Desktop implementation uses the existing inbox Windows PowerShell/.NET WinRT and HWND-owned `IUserConsentVerifierInterop.RequestVerificationForWindowAsync`; only Available/Verified succeeds, with bounded timeout and no native output persisted. See Microsoft: https://learn.microsoft.com/en-us/windows/win32/api/userconsentverifierinterop/nf-userconsentverifierinterop-iuserconsentverifierinterop-requestverificationforwindowasync . No external call. Sensitive review text is passed over stdin, not command-line arguments/logs.

External submission, ELSTER and constitutional two-approval controls are not extended or weakened. No real persons are auto-selected/enrolled. Implementation/native activation/actual Family campaign require their own truthful evidence; code tests alone do not establish FAMILY_OPERATIONAL_PASS.


## Targeted B2 absent relationship PREPARE termination — 2026-11-29

Owner's Targeted B2 Marriage Transaction Recovery authorizes the minimum terminal-failure reconciliation for an original BIND_RELATIONSHIP PREPARE durably dispatched by Kernel but rejected before any Identity TX/domain/authorization reservation. This is a narrow B2-local recovery amendment, not an expansion of business mutation authority. Existing wire ABORT_PREPARED→ABORTED and B2_RECOVERY/1 are preserved. The closed internal tombstone profile is B2_ABSENT_RELATIONSHIP_PREPARE_ABORT/1. No new operation, external authority, store or transport is introduced.

The trusted existing LocalKernelIdentityServiceClient retrieves the full original signed PREPARE from the existing integrity-checked Kernel ledger and supplies it as an internal artifact to the existing serialized Identity entry point. Caller/UI reconstruction is not an authority. A fresh Kernel recovery proof must bind exact original request digest, deployment/store, transaction, case/year/run/task/manifest, actor/role/capability and authorization reference. Identity independently verifies the retained PREPARE signature/digest at its historical signing time; this is archival proof validation for termination, NOT replay/renewal of its expired business grant. The new ABORT proof must be currently valid and B2_RECOVERY/1, with ordinary Kill Switch, pinned signing key, exact active pointer and bounded recovery budget.

Only absent BIND_RELATIONSHIP PREPARE qualifies: Kernel has no prepare_response/commit_response; Identity has no TX, auth-reference effect, relationship object or relationship facts, and its logical epoch/head still equal the signed original predecessor. Revalidation is performed at issuance under Kernel serialization and inside Identity serialization. A prepared/committed Identity transaction, substitution, different active pointer or changed predecessor fails closed.

One Identity SQLite transaction writes the immutable ABORTED TX tombstone retaining original PREPARE and signed ABORT, a permanent exact AUTHREF marker with no invented authorization_event_id, the control nonce/response, audit and existing crash-safe anchor. It creates no AUTH RESERVED/CONSUMED/RELEASED, business result, commit receipt, relationship or logical successor. The marker and tombstone reject late PREPARE and same-reference reuse on another transaction. Repeated exact termination/restart/lost response is idempotent; original evidence and old failed prepare attempts remain intact. Kernel accepts actual Identity ABORTED, records terminal reason and clears only the matching pointer. The durable Family workflow remains present and visible as TERMINAL_ABORTED, not success; pending excludes terminal outcomes and recovery never resumes business mutation from an aborted transaction. Multi-step partial workflows are not silently treated as completed by this narrow single-relationship repair.

Relationship input preflight now runs before grants, native approval or workflow creation: two distinct active canonical Person IDs belonging to this case for the complete case-year interval, canonical ordering, current-year ISO dates and stable subjects for correction. UI uses actual case-person selections and distinguishes case-year validity from historical marriage date; source evidence is never inferred from names. Existing Identity validation remains authoritative inside mutation. No corrected marriage is submitted by this recovery package; after scoped independent acceptance and safe termination, stop with actual dashboard ready for Owner's fresh native-confirmed experiment.


## B2_SYNTHETIC_CASE_ARCHIVE_V1 � Owner-approved 2026-12-01

Additive bounded amendment, exclusively TEST-B2-2025-UCV / 2025. Existing B2 acceptance is preserved. ARCHIVE_SYNTHETIC_CASE is an Owner Broker intent, NOT an Identity IPC mutation or external Witness operation. The existing pinned Kernel v2 contract additionally accepts exact archive-amended matrix/role digest sha256:4369b3cfb0210ea8673d153f96dea3653cdf43d8606a4917ee25ec16887ea9d6; historical accepted pins remain valid. New archive_synthetic_case A4 capability is default-deny outside the validated exact task/manifest/case/year/run and current local deployment.

One fresh B2_USER_CONSENT_V1 confirmation binds Owner, exact case/year, subject=case, operation, input digest, current CaseRecord digest/updated-at version and CaseState digest/revision, reason, task, manifest, Run, nonce and five-minute expiry. Existing Owner Broker enrollment, proof signatures, revocation and Kill Switch checks apply. No HTTP authorization substitute or new authority exists. The native operation is issued only from the existing trusted local execution context; no archive HTTP endpoint is added.

Kernel coordinates a durable exact archive command in its existing protocol ledger. All Identity work must already be final or terminally aborted. First, a durable Kernel PENDING marker reserves exactly one bounded tool call, bound to the exact approved command and authority reference. This reservation survives any later Case/Kernel crash and retries never charge twice. Under a subsequent existing Kernel atomic execution and the canonical provider lock, the provider verifies this exact reservation, current scoped approval and CAS inputs and commits BOTH CaseRecord and CaseState ARCHIVED, one exact approval-reference idempotency receipt and existing case audit event in ONE case-owned SQLite transaction. Identity data/logical head/audit are not advanced or rewritten. Case authorization, storage, runs, persons, roles, marriage, receipts and evidence remain historical, not deleted or globally retired.

Kernel/case SQLite are not represented as one transaction: a lost response after the case commit is recovered solely from the MAC-verified exact existing receipt, with historical proof verification and current enrollment, never another native approval or mutation. Kernel then finalizes its existing command. Before case commit, failure rolls back both case rows; cancelled/expired/revoked/substituted/stale inputs deny. After case commit but before external case-anchor replacement, startup may finish ONLY the exact MAC-verified one-event CASE_SYNTHETIC_ARCHIVED tail, unchanged prior anchored prefix/counts, matching archive receipt and BOTH archived rows; any other mismatch remains fail-closed. No logical-head reset or backup restore is used.

Normal case navigation excludes ARCHIVED. Canonical case authorization denies normal reads/mutations of archived cases; existing Kernel case-scope guard rechecks canonical state at permission/Identity execution boundaries, including stale in-memory views. Exact archival receipt recovery remains available without exposing an active case. No reopen operation is granted. Explicit direct verified-store historical inspection remains the maintenance/evidence path. No new normal business mutations, real-case changes, external submission permission, Identity enrollment or global-person status changes are authorized by this amendment.
