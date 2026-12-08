# Phase 4 source binding — 2026-12-08

AMI reports single immutable source handoff for PDF and CSV, with identity and digest revalidation before processing. Three focused synthetic outcomes reported successful. Supervisor independently read the local report and matching digest and inspected the commit summary; tests were not repeated. Candidate remains inactive.

Current-head Drive reads conditionally approved as bounded project source-read contract; no mandatory historical retention. Require authorized exact file ID, canonical ancestry, non-trashed blob, headRevisionId, size and provider SHA-256 before read; exact local digest/size and unchanged identity, ancestry, revision and checksum on post-read metadata; fail closed on missing/mismatch, no fallback or retention mutation. This binds observed content, not atomic remote snapshot or historical provenance. Historical revision only when explicitly required and already retained. Durable bounded Kernel authorization before inventory/media; registry sync only through existing verified path. No live activation until integrated credential/egress boundary review. AMI source-binding report hash independently matched; three checks reported, not rerun.

No deployment, real case processing or operational acceptance. Existing guard and rollback remain.
