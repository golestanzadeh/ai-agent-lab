# Phase 4 launcher integration — 2026-12-08

AMI reports native protected engine call-through integrated, with one focused synthetic integration check successful. Specialist checks reported separately. Supervisor did not repeat tests.

Independent report hash and both trees matched. Source review confirms verifier limits 16 MiB per source, 64 MiB aggregate, 256 sources and 1 MiB per bounded JSON value; current 64 KiB engine frame is incompatible with that contract. Approve engine-only versioned bounded framing extension preserving semantic limits, separate from C09 wire limits. Prefer raw binary source segments with length/digest binding, or bounded existing encoding with explicit calculated overhead; no unbounded buffering or fallback. Provider role reference: existing operational completion directive and scoped OAuth decision; no accepted live provider custody implementation yet. Separate role-private credential delivery, no credentials/network in engines, fixed provider operation transport, OS boundary and hard deadline; no generic network grant to engines. No live activation. Review also requires pinned runtime bundle rather than merely comparing copied source to mutable original.

Guard and active rollback remain unchanged. No operational acceptance.
