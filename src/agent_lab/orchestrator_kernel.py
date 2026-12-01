"""Deterministic, persistent control kernel for the accepted O2 contracts.

The kernel records and validates authority. It does not execute an Agent, grant a
real tool credential, perform external transfer, or replace a Human Gate.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

KERNEL_SCHEMA_VERSION = 1
CONTRACT_SET_ID = "ORCHESTRATOR_CONTRACT_SET_V1"
IDENTITY_CONTRACT_SET_ID = "ORCHESTRATOR_CONTRACT_SET_V2_IDENTITY_ADMINISTRATION_C09_R1"
ACCEPTED_O2_COMMIT = "382a140e42496ad9edd92dc2016cfde51d091575"
ACCEPTED_MILESTONE_AUTHORITY = "ORCH-CONT-20260927-001"
ACCEPTED_CONTRACT_DIGEST = "sha256:63574e753fddae774f7dcb9464814f7c26dc76f8f145883c35db86c332c0b419"
IDENTITY_CONTRACT_DIGEST = "sha256:117df18b2163da5590c3b69eae92c7048a8761e4069ff069856ae0233e68454d"
B2_ARCHIVE_CONTRACT_DIGEST = "sha256:4369b3cfb0210ea8673d153f96dea3653cdf43d8606a4917ee25ec16887ea9d6"
CONTRACT_FILES = (
    "contract-set.json",
    "roles.json",
    "agent-manifest.schema.json",
    "permission-matrix.json",
    "task.schema.json",
    "milestone-authority.schema.json",
    "response.schema.json",
    "lifecycle.json",
    "human-gates.json",
    "execution-policy.json",
)
CONTROL_ROLES = {
    "GOVERNANCE_GUARD_AGENT",
    "SECURITY_PRIVACY_AGENT",
    "INDEPENDENT_ACCEPTANCE_AGENT",
    "AUDIT_CONTINUITY_AGENT",
}


class KernelError(RuntimeError):
    """Base class for fail-closed Kernel errors."""


class ContractError(KernelError):
    """Raised when a contract or payload is missing, malformed, or incompatible."""


class StateTransitionError(KernelError):
    """Raised when a lifecycle transition is not allowed."""


class PermissionDenied(KernelError):
    """Raised when deterministic permission evaluation denies an action."""


class _IdentityReadBudgetDenied(PermissionDenied):
    """Rollback proof reservation, then persist the existing budget stop."""


class IntegrityError(KernelError):
    """Raised when durable state or audit integrity cannot be proven."""


@dataclass(frozen=True)
class KernelDecision:
    allowed: bool
    outcome: str
    reason: str


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _digest(value: Any) -> str:
    return "sha256:" + hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_timestamp(value: Any, field: str) -> datetime:
    if not isinstance(value, str) or not value:
        raise ContractError(f"{field} must be a non-empty date-time string")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ContractError(f"{field} must be a valid ISO-8601 date-time") from exc
    if parsed.tzinfo is None:
        raise ContractError(f"{field} must include a timezone")
    return parsed.astimezone(timezone.utc)


def _require_exact_fields(payload: dict[str, Any], expected: set[str], name: str) -> None:
    actual = set(payload)
    if actual != expected:
        missing = sorted(expected - actual)
        unknown = sorted(actual - expected)
        details = []
        if missing:
            details.append(f"missing={','.join(missing)}")
        if unknown:
            details.append(f"unknown={','.join(unknown)}")
        raise ContractError(f"{name} schema mismatch ({'; '.join(details)})")


def _require_string(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ContractError(f"{field} must be a non-empty string")
    return value


def _require_string_list(value: Any, field: str, *, non_empty: bool = False) -> list[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
        raise ContractError(f"{field} must be a list of non-empty strings")
    if non_empty and not value:
        raise ContractError(f"{field} must not be empty")
    if len(value) != len(set(value)):
        raise ContractError(f"{field} must not contain duplicates")
    return value


class OrchestratorKernel:
    """SQLite-backed deterministic state and policy boundary."""

    TASK_FIELDS = {
        "schema_version", "task_id", "parent_task_id", "objective", "role_id",
        "actor_instance_id", "repository", "ref", "case_context", "inputs",
        "expected_outputs", "allowed_tools", "permissions", "forbidden_actions",
        "budget", "timeout_seconds", "max_retries", "acceptance_criteria",
        "stop_conditions", "escalation_route", "created_at", "expires_at", "status",
    }
    MANIFEST_FIELDS = {
        "schema_version", "manifest_id", "role_id", "actor_instance_id", "task_id",
        "parent_task_id", "scope", "inputs", "expected_outputs", "allowed_tools",
        "requested_access_tiers", "requested_capabilities", "forbidden_actions",
        "budget", "timeout_seconds", "max_retries", "stop_conditions",
        "escalation_route", "issued_at", "expires_at", "status",
    }
    RESPONSE_FIELDS = {
        "schema_version", "response_id", "task_id", "parent_task_id", "role_id",
        "actor_instance_id", "status", "result_summary", "artifact_references",
        "changed_paths_or_state", "tests", "evidence", "authority_used", "costs",
        "unresolved_risks", "recommended_next_action", "human_required", "created_at",
    }
    BUDGET_FIELDS = {"token_limit", "tool_call_limit", "cost_limit_usd"}
    MILESTONE_AUTHORITY_FIELDS = {
        "schema_version", "authority_id", "milestone_id", "owner_approval_reference",
        "repository", "ref", "package_templates", "max_generated_packages",
        "max_replans", "dispatch_adapters", "forbidden_actions", "created_at",
        "expires_at", "status",
    }
    PACKAGE_TEMPLATE_FIELDS = {
        "package_id", "sequence", "depends_on", "objective", "role_id",
        "actor_instance_id", "inputs", "expected_outputs", "allowed_tools",
        "permissions", "forbidden_actions", "budget", "timeout_seconds",
        "max_retries", "acceptance_criteria", "stop_conditions", "escalation_route",
    }
    STOP_DIAGNOSTIC_FIELDS = {
        "diagnostic_id", "category", "summary", "impact", "automated_recovery",
        "required_next_action", "continuation_point", "created_at",
    }

    def __init__(self, database_path: Path | str, contract_root: Path | str) -> None:
        self.database_path = Path(database_path)
        self._identity_verified_heads={}
        self.contract_root = Path(contract_root)
        self.contracts = self._load_contracts()
        self.contract_set_id = self.contracts["contract-set.json"]["contract_set_id"]
        self.roles = {role["role_id"]: role for role in self.contracts["roles.json"]["roles"]}
        self.permission_rows = {
            row["role_id"]: row
            for row in self.contracts["permission-matrix.json"]["role_permissions"]
        }
        self.capabilities = self.contracts["permission-matrix.json"]["capabilities"]
        self.lifecycle = self.contracts["lifecycle.json"]
        self.execution_policy = self.contracts["execution-policy.json"]
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(self.database_path)
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA foreign_keys = ON")
        self._atomic_execution_active = False
        self._initialize_schema()

    def __enter__(self) -> "OrchestratorKernel":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._connection.close()

    @contextmanager
    def atomic_execution(self):
        """Make one bounded in-process execution durable as a single SQLite commit."""
        if self._atomic_execution_active or self._connection.in_transaction:
            raise StateTransitionError("nested or ambiguous atomic execution is forbidden")
        self._connection.execute("BEGIN IMMEDIATE")
        self._atomic_execution_active = True
        try:
            yield
        except BaseException:
            self._connection.rollback()
            raise
        else:
            self._connection.commit()
        finally:
            self._atomic_execution_active = False

    @contextmanager
    def _write_scope(self):
        if self._atomic_execution_active:
            yield
        else:
            with self._connection:
                yield

    def _load_contracts(self) -> dict[str, dict[str, Any]]:
        loaded: dict[str, dict[str, Any]] = {}
        for filename in CONTRACT_FILES:
            path = self.contract_root / filename
            try:
                with path.open(encoding="utf-8") as handle:
                    payload = json.load(handle)
            except (OSError, json.JSONDecodeError) as exc:
                raise ContractError(f"unable to load {filename}: {exc}") from exc
            if not isinstance(payload, dict):
                raise ContractError(f"{filename} root must be an object")
            loaded[filename] = payload
        contract_set = loaded["contract-set.json"]
        contract_set_id = contract_set.get("contract_set_id")
        if contract_set.get("schema_version") != 1 or contract_set_id not in {CONTRACT_SET_ID, IDENTITY_CONTRACT_SET_ID}:
            raise ContractError("unsupported contract set")
        declared = {
            Path(entry["path"]).name: entry.get("schema_version")
            for entry in contract_set.get("contracts", [])
            if isinstance(entry, dict) and isinstance(entry.get("path"), str)
        }
        required = set(CONTRACT_FILES) - {"contract-set.json"}
        if set(declared) != required or any(version != 1 for version in declared.values()):
            raise ContractError("contract set is missing, mixed, or incompatible")
        for filename in required:
            if filename.endswith(".schema.json"):
                version = loaded[filename].get("properties", {}).get("schema_version", {}).get("const")
            else:
                version = loaded[filename].get("schema_version")
            if version != 1:
                raise ContractError(f"unsupported {filename} version")
        expected_digest = {
            CONTRACT_SET_ID: ACCEPTED_CONTRACT_DIGEST,
            IDENTITY_CONTRACT_SET_ID: IDENTITY_CONTRACT_DIGEST,
        }[contract_set_id]
        accepted_digests={expected_digest}
        if contract_set_id==IDENTITY_CONTRACT_SET_ID:accepted_digests.add(B2_ARCHIVE_CONTRACT_DIGEST)
        if _digest(loaded) not in accepted_digests:
            raise ContractError(
                f"contract set does not match accepted O2 base {ACCEPTED_O2_COMMIT} "
                f"and milestone authority {ACCEPTED_MILESTONE_AUTHORITY}"
            )
        return loaded

    def _initialize_schema(self) -> None:
        with self._connection:
            self._connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS kernel_schema (
                    component TEXT PRIMARY KEY,
                    version INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS tasks (
                    task_id TEXT PRIMARY KEY,
                    parent_task_id TEXT,
                    role_id TEXT NOT NULL,
                    actor_instance_id TEXT NOT NULL,
                    repository TEXT NOT NULL,
                    ref TEXT NOT NULL,
                    status TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    retry_count INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS dependencies (
                    task_id TEXT NOT NULL REFERENCES tasks(task_id),
                    depends_on_task_id TEXT NOT NULL REFERENCES tasks(task_id),
                    PRIMARY KEY(task_id, depends_on_task_id)
                );
                CREATE TABLE IF NOT EXISTS task_human_gates (
                    task_id TEXT NOT NULL REFERENCES tasks(task_id),
                    trigger TEXT NOT NULL,
                    status TEXT NOT NULL,
                    authority_reference TEXT,
                    decided_at TEXT,
                    PRIMARY KEY(task_id, trigger)
                );
                CREATE TABLE IF NOT EXISTS manifests (
                    manifest_id TEXT PRIMARY KEY,
                    actor_instance_id TEXT NOT NULL UNIQUE,
                    task_id TEXT NOT NULL REFERENCES tasks(task_id),
                    role_id TEXT NOT NULL,
                    state TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    issued_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS budget_usage (
                    manifest_id TEXT PRIMARY KEY REFERENCES manifests(manifest_id),
                    tokens_used INTEGER NOT NULL DEFAULT 0,
                    tool_calls_used INTEGER NOT NULL DEFAULT 0,
                    cost_usd REAL NOT NULL DEFAULT 0,
                    child_tasks_created INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS retry_attempts (
                    attempt_id TEXT PRIMARY KEY,
                    manifest_id TEXT NOT NULL REFERENCES manifests(manifest_id),
                    ordinal INTEGER NOT NULL,
                    failure_class TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(manifest_id, ordinal)
                );
                CREATE TABLE IF NOT EXISTS responses (
                    response_id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL REFERENCES tasks(task_id),
                    manifest_id TEXT NOT NULL REFERENCES manifests(manifest_id),
                    status TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS acceptance_records (
                    acceptance_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL REFERENCES tasks(task_id),
                    reviewer_manifest_id TEXT NOT NULL REFERENCES manifests(manifest_id),
                    reviewer_instance_id TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    evidence_reference TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS bridge_bindings (
                    task_id TEXT PRIMARY KEY REFERENCES tasks(task_id),
                    bridge_task_id TEXT NOT NULL UNIQUE,
                    base_commit TEXT NOT NULL,
                    allowed_scope_json TEXT NOT NULL,
                    risk_class TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS milestone_authorities (
                    authority_id TEXT PRIMARY KEY,
                    milestone_id TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    replan_count INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS milestone_packages (
                    authority_id TEXT NOT NULL REFERENCES milestone_authorities(authority_id),
                    package_id TEXT NOT NULL,
                    sequence INTEGER NOT NULL,
                    task_id TEXT NOT NULL UNIQUE REFERENCES tasks(task_id),
                    PRIMARY KEY(authority_id, package_id),
                    UNIQUE(authority_id, sequence)
                );
                CREATE TABLE IF NOT EXISTS stop_diagnostics (
                    diagnostic_id TEXT PRIMARY KEY,
                    category TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS dispatch_attempts (
                    attempt_id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL REFERENCES tasks(task_id),
                    ordinal INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    failure_class TEXT,
                    created_at TEXT NOT NULL,
                    UNIQUE(task_id, ordinal)
                );
                CREATE TABLE IF NOT EXISTS kill_switch (
                    singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
                    state TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    authority_reference TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS audit_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_type TEXT NOT NULL,
                    entity_type TEXT NOT NULL,
                    entity_id TEXT NOT NULL,
                    occurred_at TEXT NOT NULL,
                    actor_id TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    previous_hash TEXT,
                    event_hash TEXT NOT NULL UNIQUE
                );
                CREATE TABLE IF NOT EXISTS checkpoints (
                    checkpoint_id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    last_event_id INTEGER NOT NULL,
                    contract_set_id TEXT NOT NULL,
                    snapshot_json TEXT NOT NULL,
                    snapshot_hash TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS identity_continuity (
                    deployment_id TEXT NOT NULL,
                    case_id TEXT NOT NULL,
                    tax_year INTEGER NOT NULL,
                    epoch INTEGER NOT NULL CHECK(epoch >= 0),
                    head TEXT NOT NULL,
                    pending_json TEXT,
                    PRIMARY KEY(deployment_id, case_id, tax_year)
                );
                CREATE TABLE IF NOT EXISTS identity_restore_authorizations (
                    authorization_id TEXT PRIMARY KEY,
                    deployment_id TEXT NOT NULL,
                    case_id TEXT NOT NULL,
                    tax_year INTEGER NOT NULL,
                    backup_digest TEXT NOT NULL,
                    expected_epoch INTEGER NOT NULL,
                    expected_head TEXT NOT NULL,
                    target_generation INTEGER NOT NULL,
                    operator_id TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    consumed_at TEXT
                );
                CREATE TABLE IF NOT EXISTS identity_kernel_state (
                    deployment_id TEXT PRIMARY KEY,payload_json TEXT NOT NULL,digest TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS identity_kernel_request (
                    nonce TEXT PRIMARY KEY,payload_json TEXT NOT NULL,digest TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS identity_kernel_checkpoint (
                    checkpoint_id TEXT PRIMARY KEY,payload_json TEXT NOT NULL,digest TEXT NOT NULL);
                """
            )
            row = self._connection.execute(
                "SELECT version FROM kernel_schema WHERE component='orchestrator'"
            ).fetchone()
            if row is None:
                self._connection.execute(
                    "INSERT INTO kernel_schema(component, version) VALUES('orchestrator', ?)",
                    (KERNEL_SCHEMA_VERSION,),
                )
            elif row["version"] != KERNEL_SCHEMA_VERSION:
                raise ContractError("unsupported orchestrator database schema")
            identity_version=self._connection.execute("SELECT version FROM kernel_schema WHERE component='identity_ipc'").fetchone()
            if identity_version is None:self._connection.execute("INSERT INTO kernel_schema VALUES('identity_ipc',1)")
            elif identity_version[0]!=1:raise ContractError("unsupported Identity IPC Kernel component")
            created = self._connection.execute(
                "INSERT OR IGNORE INTO kill_switch(singleton, state, updated_at, authority_reference) VALUES(1, 'HALTED', ?, 'SYSTEM_SAFE_DEFAULT')",
                (_utc_now().isoformat(),),
            ).rowcount
            if created:
                self._append_event(
                    "KILL_SWITCH_INITIALIZED", "KILL_SWITCH", "GLOBAL", "SYSTEM",
                    {"state": "HALTED", "reason": "fail-closed initial state"},
                )

    def _append_event(
        self,
        event_type: str,
        entity_type: str,
        entity_id: str,
        actor_id: str,
        payload: dict[str, Any],
    ) -> int:
        previous = self._connection.execute(
            "SELECT event_hash FROM audit_events ORDER BY event_id DESC LIMIT 1"
        ).fetchone()
        previous_hash = previous["event_hash"] if previous else None
        occurred_at = _utc_now().isoformat()
        event_body = {
            "event_type": event_type,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "occurred_at": occurred_at,
            "actor_id": actor_id,
            "payload": payload,
            "previous_hash": previous_hash,
        }
        event_hash = _digest(event_body)
        cursor = self._connection.execute(
            """
            INSERT INTO audit_events(
                event_type, entity_type, entity_id, occurred_at, actor_id,
                payload_json, previous_hash, event_hash
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event_type, entity_type, entity_id, occurred_at, actor_id,
                _canonical(payload), previous_hash, event_hash,
            ),
        )
        return int(cursor.lastrowid)

    def verify_audit_chain(self) -> None:
        previous_hash: str | None = None
        rows = self._connection.execute(
            "SELECT * FROM audit_events ORDER BY event_id"
        ).fetchall()
        for row in rows:
            payload = json.loads(row["payload_json"])
            event_body = {
                "event_type": row["event_type"],
                "entity_type": row["entity_type"],
                "entity_id": row["entity_id"],
                "occurred_at": row["occurred_at"],
                "actor_id": row["actor_id"],
                "payload": payload,
                "previous_hash": previous_hash,
            }
            if row["previous_hash"] != previous_hash or row["event_hash"] != _digest(event_body):
                raise IntegrityError(f"audit chain failed at event {row['event_id']}")
            previous_hash = row["event_hash"]

    def _validate_budget(self, budget: Any, timeout_seconds: Any, max_retries: Any) -> None:
        if not isinstance(budget, dict):
            raise ContractError("budget must be an object")
        _require_exact_fields(budget, self.BUDGET_FIELDS, "budget")
        values = {
            "token_limit": budget["token_limit"],
            "tool_call_limit": budget["tool_call_limit"],
            "cost_limit_usd": budget["cost_limit_usd"],
            "timeout_seconds": timeout_seconds,
            "max_retries": max_retries,
        }
        defaults = self.execution_policy["hard_limits"]
        for field, value in values.items():
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
                raise ContractError(f"{field} must be a non-negative number")
            if field != "max_retries" and value == 0:
                raise ContractError(f"{field} must be positive")
            if value > defaults[field]:
                raise ContractError(f"{field} exceeds hard policy limit")

    def _validate_case_context(self, context: Any) -> None:
        if context is None:
            return
        if not isinstance(context, dict):
            raise ContractError("case_context must be null or an object")
        _require_exact_fields(context, {"case_id", "tax_year", "run_id"}, "case_context")
        _require_string(context["case_id"], "case_id")
        _require_string(context["run_id"], "run_id")
        if isinstance(context["tax_year"], bool) or not isinstance(context["tax_year"], int):
            raise ContractError("tax_year must be an integer")

    def _validate_task_payload(self, payload: dict[str, Any]) -> None:
        _require_exact_fields(payload, self.TASK_FIELDS, "task")
        if payload.get("schema_version") != 1 or payload.get("status") != "REGISTERED":
            raise ContractError("task version/status is unsupported")
        for field in ("task_id", "objective", "role_id", "actor_instance_id", "repository", "ref"):
            _require_string(payload[field], field)
        if payload["role_id"] not in self.roles:
            raise ContractError("unknown role_id")
        if payload["parent_task_id"] is not None:
            _require_string(payload["parent_task_id"], "parent_task_id")
        self._validate_case_context(payload["case_context"])
        for field in ("inputs", "allowed_tools", "permissions"):
            _require_string_list(payload[field], field)
        for field in ("expected_outputs", "forbidden_actions", "acceptance_criteria", "stop_conditions", "escalation_route"):
            _require_string_list(payload[field], field, non_empty=True)
        unknown_permissions = set(payload["permissions"]) - set(self.capabilities)
        if unknown_permissions:
            raise ContractError("task requests unknown permissions")
        if not set(payload["permissions"]) <= set(self.roles[payload["role_id"]]["capabilities"]):
            raise ContractError("task permissions exceed role capabilities")
        self._validate_budget(payload["budget"], payload["timeout_seconds"], payload["max_retries"])
        created_at = _parse_timestamp(payload["created_at"], "created_at")
        expires_at = _parse_timestamp(payload["expires_at"], "expires_at")
        if expires_at <= created_at or expires_at <= _utc_now():
            raise ContractError("task expiry must be after creation and in the future")

    def _validate_milestone_authority(self, payload: dict[str, Any]) -> None:
        _require_exact_fields(payload, self.MILESTONE_AUTHORITY_FIELDS, "milestone authority")
        if payload.get("schema_version") != 1 or payload.get("status") != "ACTIVE":
            raise ContractError("milestone authority version/status is unsupported")
        for field in ("authority_id", "milestone_id", "owner_approval_reference", "repository", "ref"):
            _require_string(payload[field], field)
        if payload["dispatch_adapters"] != ["SYNTHETIC_LOCAL_V1"]:
            raise ContractError("milestone authority dispatch adapter is not allowlisted")
        _require_string_list(payload["forbidden_actions"], "authority.forbidden_actions", non_empty=True)
        templates = payload["package_templates"]
        if not isinstance(templates, list) or not templates or len(templates) > 20:
            raise ContractError("package_templates must contain between 1 and 20 packages")
        package_ids: set[str] = set()
        sequences: set[int] = set()
        for template in templates:
            if not isinstance(template, dict):
                raise ContractError("package template must be an object")
            _require_exact_fields(template, self.PACKAGE_TEMPLATE_FIELDS, "package template")
            for field in ("package_id", "objective", "role_id", "actor_instance_id"):
                _require_string(template[field], field)
            if template["package_id"] in package_ids:
                raise ContractError("package template identities must be unique")
            package_ids.add(template["package_id"])
            sequence = template["sequence"]
            if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 1 or sequence in sequences:
                raise ContractError("package template sequence must be a unique positive integer")
            sequences.add(sequence)
            if template["role_id"] not in self.roles:
                raise ContractError("package template role is unknown")
            for field in ("depends_on", "inputs", "allowed_tools", "permissions"):
                _require_string_list(template[field], f"package.{field}")
            for field in ("expected_outputs", "forbidden_actions", "acceptance_criteria", "stop_conditions", "escalation_route"):
                _require_string_list(template[field], f"package.{field}", non_empty=True)
            if any(not value.startswith("synthetic://") for value in template["inputs"]):
                raise PermissionDenied("milestone package inputs must be synthetic")
            if any(not value.startswith("artifact://local/") for value in template["expected_outputs"]):
                raise PermissionDenied("milestone package outputs must be local artifacts")
            if not set(template["allowed_tools"]) <= {"synthetic_local_dispatch", "pytest"}:
                raise PermissionDenied("milestone package tool is not allowlisted")
            if not set(template["permissions"]) <= {"write_bounded_branch", "run_tests", "report_evidence"}:
                raise PermissionDenied("milestone package permission exceeds bounded authority")
            if not set(payload["forbidden_actions"]) <= set(template["forbidden_actions"]):
                raise PermissionDenied("package template weakens milestone forbidden actions")
            self._validate_budget(template["budget"], template["timeout_seconds"], template["max_retries"])
        for template in templates:
            unknown = set(template["depends_on"]) - package_ids
            if unknown or template["package_id"] in template["depends_on"]:
                raise ContractError("package template dependency is invalid")
            dependency_sequences = {
                candidate["package_id"]: candidate["sequence"] for candidate in templates
            }
            if any(dependency_sequences[item] >= template["sequence"] for item in template["depends_on"]):
                raise ContractError("package template dependencies must precede the package")
        maximum = payload["max_generated_packages"]
        replans = payload["max_replans"]
        if isinstance(maximum, bool) or not isinstance(maximum, int) or maximum < 1 or maximum > len(templates):
            raise ContractError("max_generated_packages exceeds authorized templates")
        if isinstance(replans, bool) or not isinstance(replans, int) or replans < 0 or replans > 5:
            raise ContractError("max_replans is outside the bounded range")
        created_at = _parse_timestamp(payload["created_at"], "authority.created_at")
        expires_at = _parse_timestamp(payload["expires_at"], "authority.expires_at")
        if expires_at <= created_at or expires_at <= _utc_now():
            raise ContractError("milestone authority expiry must be future and after creation")

    def register_milestone_authority(self, payload: dict[str, Any]) -> str:
        self._validate_milestone_authority(payload)
        with self._connection:
            try:
                self._connection.execute(
                    "INSERT INTO milestone_authorities(authority_id, milestone_id, payload_json, created_at, expires_at) VALUES(?, ?, ?, ?, ?)",
                    (payload["authority_id"], payload["milestone_id"], _canonical(payload), payload["created_at"], payload["expires_at"]),
                )
            except sqlite3.IntegrityError as exc:
                raise ContractError("milestone authority identity already exists") from exc
            self._append_event(
                "MILESTONE_AUTHORITY_REGISTERED", "MILESTONE_AUTHORITY", payload["authority_id"],
                "MASTER_PROJECT_ORCHESTRATOR",
                {"milestone_id": payload["milestone_id"], "owner_approval_reference": payload["owner_approval_reference"]},
            )
        return payload["authority_id"]

    def _authority_and_template(self, authority_id: str, package_id: str) -> tuple[sqlite3.Row, dict[str, Any], dict[str, Any]]:
        row = self._connection.execute(
            "SELECT * FROM milestone_authorities WHERE authority_id=?", (authority_id,)
        ).fetchone()
        if row is None:
            raise ContractError("milestone authority is not registered")
        authority = json.loads(row["payload_json"])
        if _parse_timestamp(authority["expires_at"], "authority.expires_at") <= _utc_now():
            raise PermissionDenied("milestone authority is expired")
        template = next((item for item in authority["package_templates"] if item["package_id"] == package_id), None)
        if template is None:
            raise PermissionDenied("package is outside milestone authority")
        return row, authority, template

    def register_authorized_package(self, authority_id: str, package_id: str, payload: dict[str, Any]) -> str:
        _, authority, template = self._authority_and_template(authority_id, package_id)
        generated = self._connection.execute(
            "SELECT COUNT(*) AS count FROM milestone_packages WHERE authority_id=?", (authority_id,)
        ).fetchone()["count"]
        if generated >= authority["max_generated_packages"]:
            raise PermissionDenied("milestone generated-package limit reached")
        expected = {
            field: template[field]
            for field in (
                "objective", "role_id", "actor_instance_id", "inputs", "expected_outputs",
                "allowed_tools", "permissions", "forbidden_actions", "budget", "timeout_seconds",
                "max_retries", "acceptance_criteria", "stop_conditions", "escalation_route",
            )
        }
        for field, value in expected.items():
            if payload.get(field) != value:
                raise PermissionDenied(f"generated package exceeds milestone authority at {field}")
        if payload.get("repository") != authority["repository"] or payload.get("ref") != authority["ref"]:
            raise PermissionDenied("generated package repository/ref exceeds milestone authority")
        if payload.get("case_context") is not None or payload.get("parent_task_id") is not None:
            raise PermissionDenied("milestone package must remain non-case and top-level")
        dependency_rows = self._connection.execute(
            "SELECT package_id, task_id FROM milestone_packages WHERE authority_id=?", (authority_id,)
        ).fetchall()
        task_by_package = {row["package_id"]: row["task_id"] for row in dependency_rows}
        if not set(template["depends_on"]) <= set(task_by_package):
            raise ContractError("authorized package prerequisites are not registered")
        dependency_tasks = tuple(task_by_package[item] for item in template["depends_on"])
        task_id = self.register_task(payload, gate_triggers=(), depends_on=dependency_tasks)
        with self._connection:
            try:
                self._connection.execute(
                    "INSERT INTO milestone_packages(authority_id, package_id, sequence, task_id) VALUES(?, ?, ?, ?)",
                    (authority_id, package_id, template["sequence"], task_id),
                )
            except sqlite3.IntegrityError as exc:
                raise ContractError("milestone package identity or sequence already exists") from exc
            self._append_event(
                "AUTHORIZED_PACKAGE_REGISTERED", "TASK", task_id, "MASTER_PROJECT_ORCHESTRATOR",
                {"authority_id": authority_id, "package_id": package_id, "sequence": template["sequence"]},
            )
        return task_id

    def select_ready_package(self, authority_id: str) -> dict[str, Any] | None:
        authority_row = self._connection.execute(
            "SELECT payload_json FROM milestone_authorities WHERE authority_id=?", (authority_id,)
        ).fetchone()
        if authority_row is None:
            raise ContractError("milestone authority is not registered")
        authority = json.loads(authority_row["payload_json"])
        if _parse_timestamp(authority["expires_at"], "authority.expires_at") <= _utc_now():
            raise PermissionDenied("milestone authority is expired")
        rows = self._connection.execute(
            """
            SELECT mp.package_id, mp.sequence, mp.task_id, t.payload_json
            FROM milestone_packages mp JOIN tasks t ON t.task_id=mp.task_id
            WHERE mp.authority_id=? AND t.status='REGISTERED'
              AND NOT EXISTS (
                SELECT 1 FROM dependencies d JOIN tasks prerequisite ON prerequisite.task_id=d.depends_on_task_id
                WHERE d.task_id=t.task_id AND prerequisite.status!='COMPLETED'
              )
              AND NOT EXISTS (
                SELECT 1 FROM task_human_gates g WHERE g.task_id=t.task_id AND g.status!='APPROVED'
              )
            ORDER BY mp.sequence, mp.task_id LIMIT 1
            """, (authority_id,)
        ).fetchone()
        if rows is None:
            return None
        return {"authority_id": authority_id, "package_id": rows["package_id"], "sequence": rows["sequence"], "task_id": rows["task_id"], "task": json.loads(rows["payload_json"])}

    def replan_authorized_package(self, authority_id: str, package_id: str, payload: dict[str, Any]) -> str:
        if self.select_ready_package(authority_id) is not None:
            raise StateTransitionError("queue is not exhausted while an authorized package is ready")
        row, authority, _ = self._authority_and_template(authority_id, package_id)
        if row["replan_count"] >= authority["max_replans"]:
            raise PermissionDenied("milestone replan limit reached")
        task_id = self.register_authorized_package(authority_id, package_id, payload)
        with self._connection:
            self._connection.execute(
                "UPDATE milestone_authorities SET replan_count=replan_count+1 WHERE authority_id=?", (authority_id,)
            )
            self._append_event(
                "QUEUE_EXHAUSTION_REPLAN", "MILESTONE_AUTHORITY", authority_id,
                "MASTER_PROJECT_ORCHESTRATOR", {"package_id": package_id, "task_id": task_id},
            )
        return task_id

    def record_stop_diagnostic(self, payload: dict[str, Any]) -> str:
        _require_exact_fields(payload, self.STOP_DIAGNOSTIC_FIELDS, "STOP diagnostic")
        for field in self.STOP_DIAGNOSTIC_FIELDS:
            _require_string(payload[field], f"STOP diagnostic {field}")
        if payload["category"] == "TOKEN_PAUSED":
            raise ContractError("token pauses use the governed token checkpoint, not a non-token STOP diagnostic")
        _parse_timestamp(payload["created_at"], "STOP diagnostic created_at")
        with self._connection:
            try:
                self._connection.execute(
                    "INSERT INTO stop_diagnostics(diagnostic_id, category, payload_json, created_at) VALUES(?, ?, ?, ?)",
                    (payload["diagnostic_id"], payload["category"], _canonical(payload), payload["created_at"]),
                )
            except sqlite3.IntegrityError as exc:
                raise ContractError("STOP diagnostic identity already exists") from exc
            self._append_event(
                "STOP_DIAGNOSTIC_RECORDED", "STOP_DIAGNOSTIC", payload["diagnostic_id"],
                "MASTER_PROJECT_ORCHESTRATOR", {"category": payload["category"], "continuation_point": payload["continuation_point"]},
            )
        return payload["diagnostic_id"]

    def record_dispatch_attempt(
        self,
        task_id: str,
        attempt_id: str,
        *,
        status: str,
        failure_class: str | None = None,
    ) -> KernelDecision:
        _require_string(task_id, "task_id")
        _require_string(attempt_id, "attempt_id")
        if status not in {"PASS", "FAILED"}:
            raise ContractError("dispatch attempt status must be PASS or FAILED")
        task = self._connection.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
        if task is None or task["status"] != "REGISTERED":
            raise StateTransitionError("dispatch attempt requires a ready REGISTERED task")
        payload = json.loads(task["payload_json"])
        count = self._connection.execute(
            "SELECT COUNT(*) AS count FROM dispatch_attempts WHERE task_id=?", (task_id,)
        ).fetchone()["count"]
        if count > payload["max_retries"]:
            return KernelDecision(False, "BLOCKED", "dispatch retry limit exhausted")
        if status == "FAILED":
            retryable = set(self.execution_policy["retry_policy"]["retryable_failures"])
            if failure_class not in retryable:
                outcome = "HUMAN_REQUIRED" if failure_class in self.execution_policy["retry_policy"]["non_retryable_failures"] else "DENY"
                return KernelDecision(False, outcome, "dispatch failure is not automatically retryable")
            if count >= payload["max_retries"] + 1:
                return KernelDecision(False, "BLOCKED", "dispatch retry limit exhausted")
        elif failure_class is not None:
            raise ContractError("successful dispatch attempt cannot include failure_class")
        with self._connection:
            try:
                self._connection.execute(
                    "INSERT INTO dispatch_attempts(attempt_id, task_id, ordinal, status, failure_class, created_at) VALUES(?, ?, ?, ?, ?, ?)",
                    (attempt_id, task_id, count + 1, status, failure_class, _utc_now().isoformat()),
                )
            except sqlite3.IntegrityError as exc:
                raise ContractError("dispatch attempt identity or ordinal already exists") from exc
            if status == "FAILED":
                self._connection.execute(
                    "UPDATE tasks SET retry_count=retry_count+1 WHERE task_id=?", (task_id,)
                )
            self._append_event(
                "DISPATCH_ATTEMPT_RECORDED", "TASK", task_id, "SYNTHETIC_LOCAL_V1",
                {"attempt_id": attempt_id, "ordinal": count + 1, "status": status, "failure_class": failure_class},
            )
        if status == "FAILED":
            if count < payload["max_retries"]:
                return KernelDecision(True, "RETRYABLE", "recoverable dispatch failure recorded with a unique attempt identity")
            return KernelDecision(False, "BLOCKED", "recoverable failure recorded but dispatch retry limit is exhausted")
        return KernelDecision(True, "PASS", "successful dispatch attempt recorded")

    def register_task(
        self,
        payload: dict[str, Any],
        *,
        gate_triggers: Iterable[str],
        depends_on: Iterable[str] = (),
        actor_id: str = "MASTER_PROJECT_ORCHESTRATOR",
    ) -> str:
        self._validate_task_payload(payload)
        dependencies = tuple(depends_on)
        triggers = tuple(gate_triggers)
        if len(dependencies) != len(set(dependencies)):
            raise ContractError("dependencies must be unique")
        if len(triggers) != len(set(triggers)):
            raise ContractError("Human Gate triggers must be unique")
        allowed_triggers = set(self.contracts["human-gates.json"]["mandatory_gate_triggers"])
        if not set(triggers) <= allowed_triggers:
            raise ContractError("unknown Human Gate trigger")
        if payload["task_id"] in dependencies:
            raise ContractError("task cannot depend on itself")
        with self._write_scope():
            if payload["parent_task_id"] is not None and self._connection.execute(
                "SELECT 1 FROM tasks WHERE task_id=?", (payload["parent_task_id"],)
            ).fetchone() is None:
                raise ContractError("parent task is not registered")
            for dependency in dependencies:
                if self._connection.execute(
                    "SELECT 1 FROM tasks WHERE task_id=?", (dependency,)
                ).fetchone() is None:
                    raise ContractError(f"dependency {dependency} is not registered")
            try:
                self._connection.execute(
                    """
                    INSERT INTO tasks(
                        task_id, parent_task_id, role_id, actor_instance_id,
                        repository, ref, status, payload_json, created_at, expires_at
                    ) VALUES(?, ?, ?, ?, ?, ?, 'REGISTERED', ?, ?, ?)
                    """,
                    (
                        payload["task_id"], payload["parent_task_id"], payload["role_id"],
                        payload["actor_instance_id"], payload["repository"], payload["ref"],
                        _canonical(payload), payload["created_at"], payload["expires_at"],
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise ContractError("task identity already exists") from exc
            for dependency in dependencies:
                self._connection.execute(
                    "INSERT INTO dependencies(task_id, depends_on_task_id) VALUES(?, ?)",
                    (payload["task_id"], dependency),
                )
            for trigger in triggers:
                self._connection.execute(
                    "INSERT INTO task_human_gates(task_id, trigger, status) VALUES(?, ?, 'PENDING')",
                    (payload["task_id"], trigger),
                )
            if triggers:
                self._connection.execute(
                    "UPDATE tasks SET status='HUMAN_REQUIRED' WHERE task_id=?",
                    (payload["task_id"],),
                )
            self._append_event(
                "TASK_REGISTERED", "TASK", payload["task_id"], actor_id,
                {"role_id": payload["role_id"], "dependencies": list(dependencies), "human_gate_triggers": list(triggers)},
            )
        return payload["task_id"]

    def close_unstarted_task(
        self, task_id: str, *, actor_id: str, authority_reference: str,
        reason: str, outcome: str = "EXPIRED",
    ) -> None:
        """Audit a never-activated task's terminal disposition, without a manifest."""
        _require_string(task_id, "task_id")
        _require_string(authority_reference, "authority_reference")
        _require_string(reason, "reason")
        if outcome not in ("EXPIRED", "CANCELLED"):
            raise ContractError("unsupported unstarted task disposition")
        if actor_id != "HUMAN_PROJECT_OWNER":
            raise PermissionDenied("only Owner may close unstarted task")
        with self._write_scope():
            row = self._connection.execute(
                "SELECT status,expires_at FROM tasks WHERE task_id=?", (task_id,)
            ).fetchone()
            if row is None:
                raise ContractError("task is not registered")
            if row["status"] != "REGISTERED":
                raise StateTransitionError("task is not registered and unstarted")
            if self._connection.execute(
                "SELECT 1 FROM manifests WHERE task_id=?", (task_id,)
            ).fetchone():
                raise StateTransitionError("task already has a manifest")
            if self._connection.execute(
                "SELECT 1 FROM responses WHERE task_id=?", (task_id,)
            ).fetchone():
                raise StateTransitionError("task already has a response")
            if outcome == "EXPIRED" and _utc_now() < _parse_timestamp(row["expires_at"], "task.expires_at"):
                raise StateTransitionError("task has not expired")
            self._connection.execute(
                "UPDATE tasks SET status=? WHERE task_id=? AND status='REGISTERED'",
                (outcome, task_id),
            )
            self._append_event(
                "UNSTARTED_TASK_CLOSED", "TASK", task_id, actor_id,
                {"outcome": outcome, "reason": reason,
                 "authority_reference": authority_reference},
            )

    def registered_case_context(self, task_id: str) -> dict[str, Any]:
        """Return the validated immutable case scope for a registered Kernel task."""
        _require_string(task_id, "task_id")
        row = self._connection.execute(
            "SELECT status,payload_json FROM tasks WHERE task_id=?", (task_id,)
        ).fetchone()
        if row is None:
            raise ContractError("task is not registered")
        if row["status"] != "REGISTERED":
            raise StateTransitionError("task is not available for durable run binding")
        context = json.loads(row["payload_json"])["case_context"]
        if context is None:
            raise ContractError("task has no case/run context")
        self._validate_case_context(context)
        return dict(context)

    def record_human_gate_decision(
        self,
        task_id: str,
        trigger: str,
        decision: str,
        *,
        actor_id: str,
        authority_reference: str,
    ) -> None:
        if actor_id != "HUMAN_PROJECT_OWNER":
            raise PermissionDenied("only Human authority may decide a Human Gate")
        if decision not in {"APPROVED", "REJECTED"}:
            raise ContractError("Human Gate decision must be APPROVED or REJECTED")
        _require_string(authority_reference, "authority_reference")
        with self._connection:
            gate = self._connection.execute(
                "SELECT status FROM task_human_gates WHERE task_id=? AND trigger=?",
                (task_id, trigger),
            ).fetchone()
            if gate is None:
                raise ContractError("Human Gate is not registered for task")
            if gate["status"] != "PENDING":
                raise StateTransitionError("Human Gate already has a terminal decision")
            self._connection.execute(
                "UPDATE task_human_gates SET status=?, authority_reference=?, decided_at=? WHERE task_id=? AND trigger=?",
                (decision, authority_reference, _utc_now().isoformat(), task_id, trigger),
            )
            if decision == "REJECTED":
                task_status = "REJECTED"
            else:
                remaining = self._connection.execute(
                    "SELECT COUNT(*) AS count FROM task_human_gates WHERE task_id=? AND status='PENDING'",
                    (task_id,),
                ).fetchone()["count"]
                task_status = "REGISTERED" if remaining == 0 else "HUMAN_REQUIRED"
            self._connection.execute(
                "UPDATE tasks SET status=? WHERE task_id=? AND status='HUMAN_REQUIRED'",
                (task_status, task_id),
            )
            self._append_event(
                "HUMAN_GATE_DECIDED", "TASK", task_id, actor_id,
                {"trigger": trigger, "decision": decision, "authority_reference": authority_reference},
            )

    def add_dependency(self, task_id: str, depends_on_task_id: str) -> None:
        if task_id == depends_on_task_id:
            raise ContractError("task cannot depend on itself")
        with self._connection:
            for value in (task_id, depends_on_task_id):
                if self._connection.execute("SELECT 1 FROM tasks WHERE task_id=?", (value,)).fetchone() is None:
                    raise ContractError(f"task {value} is not registered")
            if self._path_exists(depends_on_task_id, task_id):
                raise ContractError("dependency would create a cycle")
            try:
                self._connection.execute(
                    "INSERT INTO dependencies(task_id, depends_on_task_id) VALUES(?, ?)",
                    (task_id, depends_on_task_id),
                )
            except sqlite3.IntegrityError as exc:
                raise ContractError("dependency already exists") from exc
            self._append_event(
                "DEPENDENCY_ADDED", "TASK", task_id, "MASTER_PROJECT_ORCHESTRATOR",
                {"depends_on_task_id": depends_on_task_id},
            )

    def _path_exists(self, start: str, target: str) -> bool:
        pending = [start]
        visited: set[str] = set()
        while pending:
            current = pending.pop()
            if current == target:
                return True
            if current in visited:
                continue
            visited.add(current)
            rows = self._connection.execute(
                "SELECT depends_on_task_id FROM dependencies WHERE task_id=?", (current,)
            ).fetchall()
            pending.extend(row["depends_on_task_id"] for row in rows)
        return False

    def _validate_manifest_payload(self, payload: dict[str, Any]) -> sqlite3.Row:
        _require_exact_fields(payload, self.MANIFEST_FIELDS, "manifest")
        if payload.get("schema_version") != 1 or payload.get("status") != "PROPOSED":
            raise ContractError("manifest must be version 1 in PROPOSED state")
        for field in ("manifest_id", "role_id", "actor_instance_id", "task_id"):
            _require_string(payload[field], field)
        task = self._connection.execute(
            "SELECT * FROM tasks WHERE task_id=?", (payload["task_id"],)
        ).fetchone()
        if task is None:
            raise ContractError("manifest task is not registered")
        task_payload = json.loads(task["payload_json"])
        if task["status"] != "REGISTERED":
            raise PermissionDenied("task is not registered for execution; Human Gate or terminal state applies")
        for field in ("role_id", "actor_instance_id", "parent_task_id"):
            if payload[field] != task_payload[field]:
                raise ContractError(f"manifest {field} does not match task")
        if not isinstance(payload["scope"], dict):
            raise ContractError("scope must be an object")
        _require_exact_fields(payload["scope"], {"repository", "ref", "allowed_paths", "case_context"}, "scope")
        if payload["scope"]["repository"] != task_payload["repository"] or payload["scope"]["ref"] != task_payload["ref"]:
            raise ContractError("manifest repository/ref does not match task")
        _require_string_list(payload["scope"]["allowed_paths"], "allowed_paths")
        self._validate_case_context(payload["scope"]["case_context"])
        if payload["scope"]["case_context"] != task_payload["case_context"]:
            raise ContractError("manifest case context does not match task")
        bridge = self._connection.execute(
            "SELECT allowed_scope_json FROM bridge_bindings WHERE task_id=?", (payload["task_id"],)
        ).fetchone()
        if bridge is not None and not set(payload["scope"]["allowed_paths"]) <= set(json.loads(bridge["allowed_scope_json"])):
            raise ContractError("manifest paths exceed Agent Bridge allowed scope")
        for field in ("inputs", "allowed_tools", "requested_access_tiers", "requested_capabilities"):
            _require_string_list(payload[field], field)
        for field in ("expected_outputs", "forbidden_actions", "stop_conditions", "escalation_route"):
            _require_string_list(payload[field], field, non_empty=True)
        if not set(payload["inputs"]) <= set(task_payload["inputs"]):
            raise ContractError("manifest inputs exceed task inputs")
        if not set(payload["expected_outputs"]) <= set(task_payload["expected_outputs"]):
            raise ContractError("manifest outputs exceed task outputs")
        if not set(payload["allowed_tools"]) <= set(task_payload["allowed_tools"]):
            raise ContractError("manifest tools exceed task tools")
        if not set(task_payload["forbidden_actions"]) <= set(payload["forbidden_actions"]):
            raise ContractError("manifest weakens task forbidden actions")
        role_id = payload["role_id"]
        role = self.roles.get(role_id)
        if role is None:
            raise ContractError("unknown manifest role")
        if not set(payload["requested_capabilities"]) <= set(role["capabilities"]):
            raise ContractError("manifest capabilities exceed role")
        if not set(payload["requested_capabilities"]) <= set(task_payload["permissions"]):
            raise ContractError("manifest capabilities exceed task")
        permission_row = self.permission_rows[role_id]
        permitted_tiers = set(permission_row.get("default_tiers", [])) | set(permission_row.get("temporary_tiers", []))
        requested_tiers = set(payload["requested_access_tiers"])
        if {"A6", "AX"} & requested_tiers or not requested_tiers <= permitted_tiers:
            raise PermissionDenied("manifest requests a denied access tier")
        if {"A3", "A4"} & requested_tiers and payload["scope"]["case_context"] is None:
            raise PermissionDenied("case tiers require exact case_id, tax_year, and run_id")
        self._validate_budget(payload["budget"], payload["timeout_seconds"], payload["max_retries"])
        for field in self.BUDGET_FIELDS:
            if payload["budget"][field] > task_payload["budget"][field]:
                raise ContractError(f"manifest {field} exceeds task")
        if payload["timeout_seconds"] > task_payload["timeout_seconds"] or payload["max_retries"] > task_payload["max_retries"]:
            raise ContractError("manifest timeout/retries exceed task")
        issued_at = _parse_timestamp(payload["issued_at"], "issued_at")
        expires_at = _parse_timestamp(payload["expires_at"], "expires_at")
        if expires_at <= issued_at or expires_at <= _utc_now():
            raise ContractError("manifest expiry must be after issue and in the future")
        if expires_at > _parse_timestamp(task_payload["expires_at"], "task.expires_at"):
            raise ContractError("manifest expiry exceeds task expiry")
        return task

    def register_manifest(self, payload: dict[str, Any]) -> str:
        self._validate_manifest_payload(payload)
        with self._write_scope():
            try:
                self._connection.execute(
                    """
                    INSERT INTO manifests(
                        manifest_id, actor_instance_id, task_id, role_id, state,
                        payload_json, issued_at, expires_at
                    ) VALUES(?, ?, ?, ?, 'PROPOSED', ?, ?, ?)
                    """,
                    (
                        payload["manifest_id"], payload["actor_instance_id"], payload["task_id"],
                        payload["role_id"], _canonical(payload), payload["issued_at"], payload["expires_at"],
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise ContractError("manifest or actor instance identity already exists") from exc
            self._connection.execute(
                "INSERT INTO budget_usage(manifest_id) VALUES(?)", (payload["manifest_id"],)
            )
            self._append_event(
                "MANIFEST_REGISTERED", "MANIFEST", payload["manifest_id"],
                "AGENT_FACTORY_SUPERVISOR", {"task_id": payload["task_id"], "role_id": payload["role_id"]},
            )
        return payload["manifest_id"]

    def validate_manifest(self, manifest_id: str) -> KernelDecision:
        row = self._manifest_row(manifest_id)
        if row["state"] != "PROPOSED":
            raise StateTransitionError("only PROPOSED manifests can be validated")
        payload = json.loads(row["payload_json"])
        self._validate_manifest_payload(payload)
        self.transition_manifest(
            manifest_id, "VALIDATED", actor_id="AGENT_FACTORY_KERNEL",
            reason="schema, role, task, permission, budget, expiry, and conflict inputs validated",
        )
        return KernelDecision(True, "VALIDATED", "manifest satisfies deterministic O2 controls")

    def _manifest_row(self, manifest_id: str) -> sqlite3.Row:
        row = self._connection.execute(
            "SELECT * FROM manifests WHERE manifest_id=?", (manifest_id,)
        ).fetchone()
        if row is None:
            raise ContractError("manifest is not registered")
        return row

    def transition_manifest(self, manifest_id: str, new_state: str, *, actor_id: str, reason: str) -> None:
        _require_string(reason, "transition reason")
        row = self._manifest_row(manifest_id)
        current = row["state"]
        transitions = self.lifecycle["transitions"]
        if new_state not in self.lifecycle["states"] or new_state not in transitions.get(current, []):
            raise StateTransitionError(f"transition {current}->{new_state} is not allowed")
        with self._write_scope():
            updated = self._connection.execute(
                "UPDATE manifests SET state=? WHERE manifest_id=? AND state=?",
                (new_state, manifest_id, current),
            ).rowcount
            if updated != 1:
                raise StateTransitionError("manifest state changed concurrently")
            self._append_event(
                "MANIFEST_STATE_CHANGED", "MANIFEST", manifest_id, actor_id,
                {"from": current, "to": new_state, "reason": reason},
            )

    def activate_manifest(self, manifest_id: str) -> KernelDecision:
        row = self._manifest_row(manifest_id)
        if row["state"] != "VALIDATED":
            raise StateTransitionError("manifest must be VALIDATED before activation")
        if self.kill_switch_state() != "RUNNING":
            raise PermissionDenied("kill switch is not RUNNING")
        if _parse_timestamp(row["expires_at"], "expires_at") <= _utc_now():
            self.transition_manifest(manifest_id, "EXPIRED", actor_id="AGENT_FACTORY_KERNEL", reason="manifest expired")
            raise PermissionDenied("manifest expired")
        unmet = self._connection.execute(
            """
            SELECT d.depends_on_task_id
            FROM dependencies d JOIN tasks t ON t.task_id=d.depends_on_task_id
            WHERE d.task_id=? AND t.status!='COMPLETED'
            """,
            (row["task_id"],),
        ).fetchall()
        if unmet:
            raise PermissionDenied("task dependencies are not complete")
        self.transition_manifest(
            manifest_id, "ACTIVE", actor_id="AGENT_FACTORY_KERNEL",
            reason="all deterministic activation requirements passed",
        )
        with self._write_scope():
            self._connection.execute(
                "UPDATE tasks SET status='ACTIVE' WHERE task_id=? AND status='REGISTERED'",
                (row["task_id"],),
            )
            self._append_event(
                "TASK_ACTIVATED", "TASK", row["task_id"], "AGENT_FACTORY_KERNEL",
                {"manifest_id": manifest_id},
            )
        return KernelDecision(True, "ACTIVE", "synthetic Kernel state activated; no external capability issued")

    def record_acceptance(
        self,
        task_id: str,
        reviewer_manifest_id: str,
        decision: str,
        *,
        evidence_reference: str,
    ) -> None:
        if decision not in {"PASS", "BLOCKED", "HUMAN_REQUIRED"}:
            raise ContractError("acceptance decision must be PASS, BLOCKED, or HUMAN_REQUIRED")
        _require_string(evidence_reference, "evidence_reference")
        target = self._connection.execute(
            "SELECT * FROM tasks WHERE task_id=?", (task_id,)
        ).fetchone()
        if target is None or target["status"] != "AWAITING_ACCEPTANCE":
            raise StateTransitionError("task is not awaiting independent acceptance")
        reviewer = self._manifest_row(reviewer_manifest_id)
        if reviewer["state"] != "ACTIVE" or reviewer["role_id"] != "INDEPENDENT_ACCEPTANCE_AGENT":
            raise PermissionDenied("an active Independent Acceptance manifest is required")
        reviewer_task = self._connection.execute(
            "SELECT * FROM tasks WHERE task_id=?", (reviewer["task_id"],)
        ).fetchone()
        if reviewer_task["parent_task_id"] != task_id:
            raise ContractError("acceptance task must be a registered child of the reviewed task")
        if reviewer["actor_instance_id"] == target["actor_instance_id"]:
            raise PermissionDenied("implementer cannot review its own task")
        target_status = "COMPLETED" if decision == "PASS" else decision
        with self._connection:
            self._connection.execute(
                "INSERT INTO acceptance_records(task_id, reviewer_manifest_id, reviewer_instance_id, decision, evidence_reference, created_at) VALUES(?, ?, ?, ?, ?, ?)",
                (
                    task_id, reviewer_manifest_id, reviewer["actor_instance_id"], decision,
                    evidence_reference, _utc_now().isoformat(),
                ),
            )
            self._connection.execute(
                "UPDATE tasks SET status=? WHERE task_id=? AND status='AWAITING_ACCEPTANCE'",
                (target_status, task_id),
            )
            self._connection.execute(
                "UPDATE tasks SET status='COMPLETED' WHERE task_id=? AND status='ACTIVE'",
                (reviewer["task_id"],),
            )
            self._connection.execute(
                "UPDATE manifests SET state='COMPLETED' WHERE manifest_id=? AND state='ACTIVE'",
                (reviewer_manifest_id,),
            )
            self._append_event(
                "INDEPENDENT_ACCEPTANCE_RECORDED", "TASK", task_id, reviewer["actor_instance_id"],
                {"decision": decision, "evidence_reference": evidence_reference, "reviewer_manifest_id": reviewer_manifest_id},
            )

    def record_response(self, manifest_id: str, payload: dict[str, Any]) -> str:
        _require_exact_fields(payload, self.RESPONSE_FIELDS, "response")
        if payload.get("schema_version") != 1:
            raise ContractError("unsupported response version")
        for field in ("response_id", "task_id", "role_id", "actor_instance_id", "result_summary", "recommended_next_action"):
            _require_string(payload[field], field)
        allowed_statuses = {"PASS", "BLOCKED", "HUMAN_REQUIRED", "FAILED", "EXPIRED", "CANCELLED"}
        if payload["status"] not in allowed_statuses:
            raise ContractError("unsupported response status")
        if payload["status"] == "HUMAN_REQUIRED" and payload["human_required"] is not True:
            raise ContractError("HUMAN_REQUIRED response must set human_required=true")
        if not isinstance(payload["human_required"], bool):
            raise ContractError("human_required must be boolean")
        for field in ("artifact_references", "changed_paths_or_state", "evidence", "unresolved_risks"):
            _require_string_list(payload[field], field)
        _require_string_list(payload["authority_used"], "authority_used", non_empty=True)
        if not isinstance(payload["tests"], list):
            raise ContractError("tests must be a list")
        for test in payload["tests"]:
            if not isinstance(test, dict):
                raise ContractError("test result must be an object")
            _require_exact_fields(test, {"name", "outcome", "evidence_reference"}, "test result")
            _require_string(test["name"], "test name")
            if test["outcome"] not in {"PASS", "FAIL", "SKIPPED", "NOT_RUN"}:
                raise ContractError("unknown test outcome")
        if payload["status"] == "PASS" and any(test["outcome"] == "FAIL" for test in payload["tests"]):
            raise ContractError("PASS response cannot contain failed test evidence")
        costs = payload["costs"]
        if not isinstance(costs, dict):
            raise ContractError("response costs must be an object")
        _require_exact_fields(costs, {"tokens_used", "tool_calls_used", "cost_usd"}, "response costs")
        if any(isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0 for value in costs.values()):
            raise ContractError("response costs must be non-negative numbers")
        _parse_timestamp(payload["created_at"], "response.created_at")
        manifest = self._manifest_row(manifest_id)
        usage = self._connection.execute(
            "SELECT tokens_used, tool_calls_used, cost_usd FROM budget_usage WHERE manifest_id=?",
            (manifest_id,),
        ).fetchone()
        if (
            costs["tokens_used"] != usage["tokens_used"]
            or costs["tool_calls_used"] != usage["tool_calls_used"]
            or abs(float(costs["cost_usd"]) - float(usage["cost_usd"])) > 1e-9
        ):
            raise ContractError("response costs do not match durable budget usage")
        task = self._connection.execute(
            "SELECT * FROM tasks WHERE task_id=?", (manifest["task_id"],)
        ).fetchone()
        for field, durable_value in (
            ("task_id", manifest["task_id"]),
            ("role_id", manifest["role_id"]),
            ("actor_instance_id", manifest["actor_instance_id"]),
            ("parent_task_id", task["parent_task_id"]),
        ):
            if payload[field] != durable_value:
                raise ContractError(f"response {field} does not match durable lineage")
        allowed_manifest_states = {"ACTIVE", "BLOCKED"}
        if manifest["state"] not in allowed_manifest_states:
            raise StateTransitionError("manifest cannot produce a terminal response from its current state")
        manifest_target = {
            "PASS": "COMPLETED",
            "BLOCKED": "BLOCKED",
            "HUMAN_REQUIRED": "HUMAN_REQUIRED",
            "FAILED": "FAILED",
            "EXPIRED": "EXPIRED",
            "CANCELLED": "CANCELLED",
        }[payload["status"]]
        if manifest_target != manifest["state"] and manifest_target not in self.lifecycle["transitions"].get(manifest["state"], []):
            raise StateTransitionError(f"response cannot transition manifest to {manifest_target}")
        task_target = "AWAITING_ACCEPTANCE" if payload["status"] == "PASS" else payload["status"]
        with self._write_scope():
            try:
                self._connection.execute(
                    "INSERT INTO responses(response_id, task_id, manifest_id, status, payload_json, created_at) VALUES(?, ?, ?, ?, ?, ?)",
                    (payload["response_id"], payload["task_id"], manifest_id, payload["status"], _canonical(payload), payload["created_at"]),
                )
            except sqlite3.IntegrityError as exc:
                raise ContractError("response identity already exists") from exc
            self._connection.execute(
                "UPDATE manifests SET state=? WHERE manifest_id=? AND state=?",
                (manifest_target, manifest_id, manifest["state"]),
            )
            self._connection.execute(
                "UPDATE tasks SET status=? WHERE task_id=?",
                (task_target, payload["task_id"]),
            )
            self._append_event(
                "RESPONSE_RECORDED", "RESPONSE", payload["response_id"], payload["actor_instance_id"],
                {
                    "task_id": payload["task_id"], "manifest_id": manifest_id,
                    "status": payload["status"], "response_digest": _digest(payload),
                },
            )
        return payload["response_id"]

    def permission_decision(
        self,
        manifest_id: str,
        capability: str,
        *,
        case_id: str | None = None,
        tax_year: int | None = None,
        run_id: str | None = None,
    ) -> KernelDecision:
        row = self._manifest_row(manifest_id)
        if row["state"] != "ACTIVE" or self.kill_switch_state() != "RUNNING":
            return KernelDecision(False, "DENY", "manifest is not active or kill switch is not running")
        if _parse_timestamp(row["expires_at"], "expires_at") <= _utc_now():
            try:
                self.transition_manifest(
                    manifest_id,
                    "EXPIRED",
                    actor_id="AGENT_FACTORY_KERNEL",
                    reason="manifest expired before permission decision",
                )
            except StateTransitionError:
                pass
            return KernelDecision(False, "DENY", "manifest has expired")
        guard=getattr(self,'_case_scope_guard',None)
        if guard is not None and case_id is not None and capability!='archive_synthetic_case':
            try:guard(case_id,tax_year)
            except PermissionError:return KernelDecision(False,'DENY','case is outside active operational scope')
        if capability not in self.capabilities:
            return KernelDecision(False, "DENY", "unknown capability")
        capability_contract = self.capabilities[capability]
        if capability_contract.get("maximum_tier") == "A6" or capability_contract.get("no_standing_agent_permission"):
            return KernelDecision(False, "HUMAN_REQUIRED", "A6 cannot be granted as Agent permission")
        payload = json.loads(row["payload_json"])
        if capability not in payload["requested_capabilities"]:
            return KernelDecision(False, "DENY", "capability is not in the validated manifest")
        if capability_contract.get("case_run_required"):
            context = payload["scope"]["case_context"]
            supplied = {"case_id": case_id, "tax_year": tax_year, "run_id": run_id}
            if context is None or context != supplied:
                return KernelDecision(False, "DENY", "case/run scope mismatch")
        return KernelDecision(True, "ALLOW", "capability matches active manifest and scope")

    def _verify_identity_protocol_state(self):
        self.verify_audit_chain()
        expected={}
        for row in self._connection.execute("SELECT entity_id,payload_json FROM audit_events WHERE event_type='IDENTITY_PROTOCOL_RECORDED' ORDER BY event_id"):
            expected[row["entity_id"]]=json.loads(row["payload_json"])["payload_digest"]
        observed={}
        for table,key in (("identity_kernel_state","deployment_id"),("identity_kernel_request","nonce"),("identity_kernel_checkpoint","checkpoint_id")):
            for row in self._connection.execute("SELECT * FROM "+table):
                payload=json.loads(row["payload_json"])
                if _digest(payload)!=row["digest"]:raise IntegrityError("Kernel Identity row integrity failure")
                observed[table+":"+row[key]]=row["digest"]
        if expected!=observed:raise IntegrityError("Kernel Identity protocol deletion/substitution")

    def _identity_payload(self,table,key,value):
        if (table,key) not in {("identity_kernel_state","deployment_id"),("identity_kernel_request","nonce"),("identity_kernel_checkpoint","checkpoint_id")}:raise ContractError("closed Identity ledger required")
        row=self._connection.execute("SELECT payload_json FROM "+table+" WHERE "+key+"=?",(value,)).fetchone()
        return json.loads(row[0]) if row else None

    def _store_identity_payload(self,table,key,value,payload):
        old=self._identity_payload(table,key,value)
        binding=getattr(self,'_family_runtime_binding',None)
        if binding is not None and table=='identity_kernel_request' and 'request' in payload:
            if old is not None:
                payload={**payload,**{k:old[k] for k in ('family_binding_ref','family_binding_expires','family_binding_gate_event','family_binding_review_event') if k in old}}
            elif payload.get('status')=='RESERVED':
                payload={**payload,'family_binding_ref':binding.binding.reference,'family_binding_expires':binding.binding.payload['expires_at'],
                    'family_binding_gate_event':binding._authority_events[0],'family_binding_review_event':binding._authority_events[1]}
        digest=_digest(payload)
        self._connection.execute("INSERT INTO "+table+" VALUES(?,?,?) ON CONFLICT("+key+") DO UPDATE SET payload_json=excluded.payload_json,digest=excluded.digest",(value,_canonical(payload),digest))
        self._append_event("IDENTITY_PROTOCOL_RECORDED","IDENTITY_PROTOCOL",table+":"+value,"AGENT_FACTORY_KERNEL",{"payload_digest":digest})

    def bind_identity_enrollment(self,artifact,owner_public_key,owner_key_id):
        """Exact Owner broker action; ordinary A6 Agent permission stays denied."""
        from agent_lab.identity_logical_continuity import verify_enrollment,H,genesis_preimage
        digest=verify_enrollment(artifact,owner_public_key,owner_key_id,_utc_now())
        self._verify_identity_protocol_state()
        row=self._manifest_row(artifact["bootstrap_manifest_id"]);payload=json.loads(row["payload_json"])
        gate=self._connection.execute("SELECT * FROM task_human_gates WHERE task_id=? AND trigger='IDENTITY_ENROLLMENT'",(artifact["bootstrap_task_id"],)).fetchone()
        if (gate is None or gate["status"]!="APPROVED" or gate["authority_reference"]!=digest or row["state"]!="ACTIVE" or _parse_timestamp(row["expires_at"],"expires_at")<=_utc_now() or self.kill_switch_state()!="RUNNING" or payload["scope"]["case_context"] is not None or payload["inputs"].count(digest)!=1):raise PermissionDenied("exact active Owner enrollment gate/manifest required")
        for column,field in (("task_id","bootstrap_task_id"),("actor_instance_id","bootstrap_actor_instance_id"),("role_id","bootstrap_role_id")):
            if row[column]!=artifact[field]:raise PermissionDenied("Owner enrollment broker scope mismatch")
        task=self._connection.execute("SELECT payload_json FROM tasks WHERE task_id=?",(row["task_id"],)).fetchone()
        if json.loads(task[0])["inputs"].count(digest)!=1:raise PermissionDenied("Owner reference missing from task")
        with self.atomic_execution():
            old=self._identity_payload("identity_kernel_state","deployment_id",artifact["deployment_id"])
            if old:
                if old["artifact_digest"]!=digest:raise PermissionDenied("deployment enrollment conflict")
                return old
            state={"artifact":artifact,"artifact_digest":digest,"store_id":artifact["store_id"],"logical_epoch":"0","logical_head":H(genesis_preimage(artifact)),"status":"GENESIS_PENDING","witness_epoch":0,"witness_sequence":0,"previous_record":"sha256:"+"0"*64,"last_cut":None}
            self._store_identity_payload("identity_kernel_state","deployment_id",artifact["deployment_id"],state)
            return state

    def _assert_identity_witness_idle(self,deployment_id,*,read_transaction_id=None,legacy_reservation=None):
        """All previously dispatched read cuts must be reconciled first."""
        state=self._identity_payload("identity_kernel_state","deployment_id",deployment_id)
        if state is not None and state.get("active_mutation"):
            raise StateTransitionError("deployment mutation reservation busy")
        settled=set()
        for row in self._connection.execute("SELECT payload_json FROM identity_kernel_checkpoint"):
            pending=json.loads(row[0])
            if pending["receipt"]["deployment_id"]!=deployment_id:
                continue
            if (pending["status"] in {"AUDIT_CHECKPOINT_PENDING","WITNESSED"}
                    and pending["request"]["transaction_id"]!=read_transaction_id):
                raise StateTransitionError("earlier Witness writer requires reconciliation")
            if pending["status"]=="RELEASED" and pending["request"]["message_type"] in {"READ_IDENTITY_STATE","GET_ENROLLMENT_STATUS"}:
                request=pending["request"]
                issued=self._identity_payload("identity_kernel_request","nonce",request["kernel_proof"]["nonce"])
                if issued is None:
                    raise IntegrityError("released checkpoint request missing")
                settled.add(issued["first_request_digest"])
        for row in self._connection.execute("SELECT payload_json FROM identity_kernel_request"):
            issued=json.loads(row[0])
            request=issued["request"]
            if (issued["status"]=="DISPATCHED" and request["deployment_id"]==deployment_id
                    and request["message_type"] in {"READ_IDENTITY_STATE","GET_ENROLLMENT_STATUS"}
                    and issued["first_request_digest"] not in settled and request["transaction_id"]!=read_transaction_id):
                raise StateTransitionError("dispatched read requires reconciliation before mutation")
        for row in self._connection.execute("SELECT * FROM identity_continuity WHERE deployment_id=? AND pending_json IS NOT NULL",(deployment_id,)):
            observed=tuple(row[key] for key in ("case_id","tax_year","epoch","head","pending_json"))
            if observed!=legacy_reservation:
                raise StateTransitionError("legacy continuity reservation requires reconciliation")

    def _require_durable_owner_binding(self,deployment_id,*,case_id,tax_year,transaction_id,message_type):
        """A raw/restarted Kernel cannot silently bypass enrolled Option B.

        The existing canonical Owner Broker record is the durable deployment
        profile. Never infer authority solely from an optional client object.
        """
        owner=self._identity_payload("identity_kernel_state","deployment_id",
                                     "owner-broker:v1:"+deployment_id)
        binding=getattr(self,"_family_runtime_binding",None)
        if owner is None:
            if binding is not None:
                raise PermissionDenied("bound Option B deployment has no durable Owner profile")
            return
        if owner.get("contract")!="ai-tax-agent.owner-broker-registration/1":
            raise PermissionDenied("invalid durable Owner profile")
        if owner.get("status")!="ENROLLED_LOCAL":
            raise PermissionDenied("Option B Owner profile not enrolled")
        if binding is None:
            raise PermissionDenied("durable Option B deployment requires bound verifier")
        if binding.binding.payload["deployment_id"]!=deployment_id:
            raise PermissionDenied("Option B deployment verifier mismatch")
        binding.authorize_request(message_type=message_type,transaction_id=transaction_id,
                                  case_id=case_id,tax_year=tax_year)

    def issue_identity_mutation(self,**kwargs):
        try:
            return self._issue_identity_mutation(**kwargs)
        except _IdentityReadBudgetDenied as exc:
            self.consume_budget(kwargs["manifest_id"],tool_calls=1)
            raise PermissionDenied("mutation budget exhausted") from exc

    def _issue_identity_mutation(self,*,deployment_id,manifest_id,task_id,run_id,case_id,tax_year,
                                operation,message_type,payload,authorization_references,signing_key,key_id,transaction_id):
        """Inactive governed mutation port on the existing sole coordinator."""
        import secrets
        from copy import deepcopy
        from datetime import timedelta
        from agent_lab.identity_logical_continuity import H,sign_kernel_proof
        from agent_lab.ipc_operational_read import read_projection,validate_request
        from agent_lab.ipc_operational_read import MUTATION_OPERATIONS,OPERATION_CAPABILITIES
        from agent_lab.f07_commit_witness import slot_projection
        if operation not in MUTATION_OPERATIONS or message_type not in {"PREPARE_MUTATION","COMMIT_MUTATION","GET_TRANSACTION","FINALIZE_MUTATION","ABORT_PREPARED"}:
            raise PermissionDenied("closed mutation operation required")
        self._verify_identity_protocol_state()
        with self.atomic_execution():
            state=self._identity_payload("identity_kernel_state","deployment_id",deployment_id)
            if state is None or state["status"]!="ACTIVE" or self._identity_verified_heads.get(deployment_id)!=state["previous_record"]:
                raise PermissionDenied("fresh externally verified deployment required")
            self._require_durable_owner_binding(deployment_id,case_id=case_id,tax_year=tax_year,
                transaction_id=transaction_id,message_type=message_type)
            manifest=self._identity_continuity_context(manifest_id=manifest_id,task_id=task_id,run_id=run_id,case_id=case_id,tax_year=tax_year,operation=operation)
            capability=OPERATION_CAPABILITIES[operation]
            if not self.permission_decision(manifest_id,capability,case_id=case_id,tax_year=tax_year,run_id=run_id).allowed:
                raise PermissionDenied("mutation capability denied")
            grant=json.loads(manifest["payload_json"])
            if len(authorization_references)!=1 or authorization_references[0] not in grant["inputs"]:
                raise PermissionDenied("exact mutation authorization input required")
            if message_type in {"PREPARE_MUTATION","COMMIT_MUTATION"}:
                from agent_lab.owner_identity_broker import revalidate_mutation_approval
                revalidate_mutation_approval(self,deployment_id=deployment_id,reference=authorization_references[0],
                    request_scope=dict(operation=operation,case_id=case_id,tax_year=str(tax_year),run_id=run_id,
                                       task_id=task_id,manifest_id=manifest_id,subject_id=payload.get("subject_id","")),now=_utc_now())
            transactions=state.setdefault("mutations",{})
            tx=transactions.get(transaction_id)
            if message_type!="PREPARE_MUTATION" and tx is None:
                raise PermissionDenied("original mutation unavailable")
            if state.get("active_mutation") not in {None,transaction_id}:
                raise StateTransitionError("deployment Witness reservation busy")
            if tx is not None:
                original=tx["prepare_request"]
                expected=(deployment_id,manifest_id,task_id,run_id,case_id,str(tax_year),operation,authorization_references)
                actual=tuple(original[key] for key in ("deployment_id","manifest_id","task_id","run_id","case_id","tax_year","domain_operation","authorization_references"))
                if actual!=expected or manifest["actor_instance_id"]!=original["actor_instance_id"] or manifest["role_id"]!=original["role_id"]:
                    raise PermissionDenied("mutation recovery scope substitution")
            if message_type in {"COMMIT_MUTATION","PREPARE_MUTATION"} and tx is not None:
                if payload!=tx["prepare_request"]["payload"]:
                    raise PermissionDenied("prepared content substitution")
            if message_type=="COMMIT_MUTATION" and "prepare_response" not in tx:
                raise StateTransitionError("verified PREPARED response required")
            if message_type in {"GET_TRANSACTION","ABORT_PREPARED"}:
                if payload!={"original_request_digest":tx["prepare_request"]["request_digest"]}:
                    raise PermissionDenied("original PREPARE mismatch")
            if message_type=="FINALIZE_MUTATION":
                pending=self._identity_payload("identity_kernel_checkpoint","checkpoint_id",tx.get("checkpoint_id",""))
                if pending is None or pending["status"]!="WITNESSED" or "custodian_verification" not in pending:
                    raise StateTransitionError("verified durable Witness finality required")
                proof=pending["custodian_verification"]
                expected=dict(staged_receipt_digest=H(pending["receipt"]),witness_object_key=pending["object_key"],witness_generation=pending["generation"],
                    witness_preimage_digest=pending["receipt"]["witness_preimage_digest"],signed_record_digest=proof["response"]["signed_record_digest"],
                    custodian_verification_digest=H(proof["response"]),custodian_nonce=proof["response"]["nonce"])
                if payload!=expected:
                    raise PermissionDenied("finality evidence substitution")
            if not self.consume_budget(manifest_id,tool_calls=1).allowed:
                raise _IdentityReadBudgetDenied("mutation budget exhausted")
            now=_utc_now();expiry=min(now+timedelta(seconds=5),_parse_timestamp(manifest["expires_at"],"expires_at"))
            stamp=lambda value:value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
            predecessor=tx["prepare_request"] if tx is not None else None
            request=dict(contract="oi0002.kernel-identity-c09/1.1",message_type=message_type,transaction_id=transaction_id,request_digest="",
                deployment_id=deployment_id,scope_kind="CASE_YEAR",case_id=case_id,tax_year=str(tax_year),run_id=run_id,task_id=task_id,manifest_id=manifest_id,
                actor_instance_id=manifest["actor_instance_id"],role_id=manifest["role_id"],capability=capability,domain_operation=operation,
                expected_epoch=predecessor["expected_epoch"] if predecessor else state["logical_epoch"],expected_head=predecessor["expected_head"] if predecessor else state["logical_head"],
                authorization_references=authorization_references,expires_at=stamp(expiry),payload=deepcopy(payload),
                prepared_request_digest=predecessor["request_digest"] if message_type=="COMMIT_MUTATION" else "",
                kernel_proof=dict(proof_version="1",key_id=key_id,algorithm="ECDSA-P256-SHA256",pending_row_digest="",kernel_projection={},
                    authorization_state_version=str(self._connection.execute("SELECT COALESCE(MAX(event_id),0)+1 FROM audit_events").fetchone()[0]),
                    nonce=secrets.token_hex(32),issued_at=stamp(now),not_after=stamp(expiry),signature=""))
            cut=state["last_cut"]
            request["kernel_proof"]["kernel_projection"]=dict(witnessed_audit_count=cut["audit_cut_count"],witnessed_audit_head=cut["audit_cut_head"],recovery_request_digest="")
            projection=read_projection(request)
            if message_type=="COMMIT_MUTATION":
                if "commit_request" not in tx:
                    if (state["logical_epoch"],state["logical_head"])!=(request["expected_epoch"],request["expected_head"]):
                        raise StateTransitionError("prepared predecessor stale")
                    self._assert_identity_witness_idle(deployment_id)
                    slot=slot_projection(request,previous_epoch=str(state["witness_epoch"]),previous_sequence=str(state["witness_sequence"]),previous_record=state["previous_record"],backup_generation=state["artifact"]["backup_generation"])
                    event=self._append_event("IDENTITY_MUTATION_PENDING","IDENTITY_TRANSACTION",transaction_id,"AGENT_FACTORY_KERNEL",dict(slot=slot,prepare_digest=predecessor["request_digest"]))
                    pending_head=self._connection.execute("SELECT event_hash FROM audit_events WHERE event_id=?",(event,)).fetchone()[0]
                    tx["reservation"]=dict(mutation_witness_slot=slot,kernel_pending_head=pending_head,
                        projected_epoch=tx["prepare_response"]["identity_epoch"],projected_head=tx["prepare_response"]["identity_head"])
                    state["active_mutation"]=transaction_id
                projection.update(tx["reservation"])
            request["kernel_proof"]["kernel_projection"]=projection
            request["kernel_proof"]["pending_row_digest"]=H(projection)
            nonce=request["kernel_proof"]["nonce"]
            self._store_identity_payload("identity_kernel_request","nonce",nonce,dict(request=request,status="RESERVED"))
            self._store_identity_payload("identity_kernel_state","deployment_id",deployment_id,state)
        # Reread durable reservation under the real Kernel write lock before
        # signing. A crash here produces no dispatch and retains the same slot.
        with self.atomic_execution():
            self._verify_identity_protocol_state()
            stored=self._identity_payload("identity_kernel_request","nonce",nonce)
            if stored["request"]!=request or not self.permission_decision(manifest_id,capability,case_id=case_id,tax_year=tax_year,run_id=run_id).allowed:
                raise PermissionDenied("mutation reservation authority changed")
            signed=sign_kernel_proof(request,signing_key)
            validate_request(signed,signing_key.public_key(),expected_scope={key:signed[key] for key in "deployment_id case_id tax_year run_id task_id manifest_id actor_instance_id role_id".split()},
                now=_utc_now().replace(tzinfo=None),expected_key_id=key_id,expected_contract=signed["contract"],mutation_runtime=True)
            state=self._identity_payload("identity_kernel_state","deployment_id",deployment_id)
            tx=state.setdefault("mutations",{}).setdefault(transaction_id,{})
            if message_type=="PREPARE_MUTATION":tx.setdefault("prepare_request",signed)
            if message_type=="COMMIT_MUTATION":tx.setdefault("commit_request",signed)
            if message_type=="FINALIZE_MUTATION":tx.setdefault("finalize_request",signed)
            self._store_identity_payload("identity_kernel_state","deployment_id",deployment_id,state)
            self._store_identity_payload("identity_kernel_request","nonce",nonce,dict(request=signed,status="DISPATCHED",first_request_digest=signed["request_digest"]))
            return signed

    def record_identity_mutation_response(self,request,response):
        from agent_lab.identity_logical_continuity import H,witness_commitment
        from agent_lab.ipc_operational_read import CONTROL_SCOPE,SNAPSHOT_FIELDS,validate_response
        self._verify_identity_protocol_state()
        with self.atomic_execution():
            issued=self._identity_payload("identity_kernel_request","nonce",request["kernel_proof"]["nonce"])
            if issued is None or issued["status"]!="DISPATCHED" or issued["request"]!=request:
                raise IntegrityError("unreserved mutation response")
            self._identity_continuity_context(manifest_id=request["manifest_id"],task_id=request["task_id"],run_id=request["run_id"],case_id=request["case_id"],tax_year=int(request["tax_year"]),operation=request["domain_operation"])
            if not self.permission_decision(request["manifest_id"],request["capability"],case_id=request["case_id"],tax_year=int(request["tax_year"]),run_id=request["run_id"]).allowed:
                raise PermissionDenied("mutation response release authority unavailable")
            if "response" in issued and issued["response"]!=response:
                raise IntegrityError("one attempt cannot have conflicting responses")
            state=self._identity_payload("identity_kernel_state","deployment_id",request["deployment_id"])
            tx=state["mutations"][request["transaction_id"]]
            context=dict(original_commit=tx["commit_request"],store_id=state["store_id"],backup_generation=state["artifact"]["backup_generation"]) if "commit_request" in tx else None
            checkpoint=dict(scope={key:tx["prepare_request"][key] for key in CONTROL_SCOPE},prepare_digest=tx["prepare_request"]["request_digest"],
                snapshot={key:response[key] for key in SNAPSHOT_FIELDS},finalize_payload=request["payload"] if request["message_type"]=="FINALIZE_MUTATION" else tx.get("finalize_request",{}).get("payload"))
            validate_response(response,request,transaction_checkpoint=checkpoint,mutation_material_context=context)
            message=request["message_type"]
            if message=="PREPARE_MUTATION":
                if response["outcome"]!="PREPARED" or int(response["identity_epoch"])!=int(request["expected_epoch"])+1:
                    raise IntegrityError("invalid prepared successor")
                tx["prepare_response"]=response
            elif response["outcome"]=="IDENTITY_COMMITTED":
                material=response["result"];receipt=material["receipt"]
                cp="MUTATION:"+request["transaction_id"]
                previous=self._identity_payload("identity_kernel_checkpoint","checkpoint_id",cp)
                pending=dict(status="AUDIT_CHECKPOINT_PENDING",receipt=receipt,
                    composite=witness_commitment(deployment_id=request["deployment_id"],logical_epoch=response["identity_epoch"],logical_head=response["identity_head"],audit_cut_count=response["identity_audit_count"],audit_cut_head=response["identity_audit_head"]),
                    request=tx["commit_request"],response=response,unsigned_record_bytes=material["unsigned_record_bytes"],signed_record_bytes="",generation="",object_key=receipt["witness_slot"]["object_key"])
                if previous is not None:
                    if previous["receipt"]!=receipt or previous["unsigned_record_bytes"]!=material["unsigned_record_bytes"]:
                        raise IntegrityError("recovered receipt substitution")
                else:self._store_identity_payload("identity_kernel_checkpoint","checkpoint_id",cp,pending)
                tx["checkpoint_id"]=cp
            elif response["outcome"]=="COMMITTED_FINAL":
                if message not in {"FINALIZE_MUTATION","GET_TRANSACTION"} or "finalize_request" not in tx:
                    raise IntegrityError("final response without verified finalization")
                pending=self._identity_payload("identity_kernel_checkpoint","checkpoint_id",tx["checkpoint_id"])
                receipt=pending["receipt"]
                expected=(receipt["logical_epoch"],receipt["logical_head"],receipt["audit_cut_count"],receipt["audit_cut_head"],H(receipt),receipt["witness_preimage_digest"])
                actual=tuple(response[key] for key in ("identity_epoch","identity_head","identity_audit_count","identity_audit_head","staged_receipt_digest","witness_preimage_digest"))
                if actual!=expected or state.get("active_mutation") not in {None,request["transaction_id"]}:
                    raise IntegrityError("final result receipt substitution")
                tx.update(finalize_payload=tx["finalize_request"]["payload"],final_response=response)
                state["active_mutation"]=None
                pending=self._identity_payload("identity_kernel_checkpoint","checkpoint_id",tx["checkpoint_id"])
                if pending["status"] not in {"WITNESSED","RELEASED"}:raise IntegrityError("final response before Witness")
                pending["status"]="RELEASED"
                self._store_identity_payload("identity_kernel_checkpoint","checkpoint_id",tx["checkpoint_id"],pending)
            elif response["outcome"]=="ABORTED":
                if "commit_request" in tx:raise IntegrityError("cannot release ambiguous COMMIT reservation")
                tx["aborted_response"]=response
            issued["response"]=response
            self._store_identity_payload("identity_kernel_request","nonce",request["kernel_proof"]["nonce"],issued)
            self._store_identity_payload("identity_kernel_state","deployment_id",request["deployment_id"],state)
            return response

    def family_identity_workflow(self, *, deployment_id, workflow=None, workflow_id=None,
                                 owner_id, case_id, tax_year, run_id):
        """Journal immutable UI intent routing in the existing Kernel ledger.

        This is not a grant, domain store or second progress tracker. Progress
        comes exclusively from existing Identity mutation transaction records.
        """
        from copy import deepcopy
        from agent_lab.ipc_operational_read import OPERATION_CAPABILITIES,PAYLOADS,UUID,digest,refs,text
        self._verify_identity_protocol_state()
        with self.atomic_execution():
            state=self._identity_payload("identity_kernel_state","deployment_id",deployment_id)
            if state is None or not (state["status"]=="ACTIVE" or (state.get("profile")=="B2_LOCAL_ONLY_V1" and state["status"]=="ACTIVE_LOCAL")) or self.kill_switch_state()!="RUNNING":
                raise PermissionDenied("Family workflow authority unavailable")
            if state.get('profile')=='B2_LOCAL_ONLY_V1':
                from agent_lab.identity_local_profile import capabilities,REL_PAYLOAD,PRIMARY_PAYLOAD
                OPERATION_CAPABILITIES=capabilities()
                PAYLOADS={**PAYLOADS,'BIND_RELATIONSHIP':REL_PAYLOAD-{'owner_input_digest'},'CORRECT_RELATIONSHIP':REL_PAYLOAD-{'owner_input_digest'},'PRIMARY_ASSOCIATION':PRIMARY_PAYLOAD-{'owner_input_digest'}}
            records=state.get("family_workflows",{})
            if workflow is not None:
                if set(workflow)!={"owner_id","case_id","tax_year","run_id","action","input_digest","intents"}:
                    raise ContractError("closed Family workflow required")
                expected={"create":["REGISTER_IDENTITY","BIND_PARTY"],"correct":["CORRECT_PERSON"],"associate":["BIND_PARTY"]}
                if state.get('profile')=='B2_LOCAL_ONLY_V1':
                    expected.update(relationship=['BIND_RELATIONSHIP'],relationship_correct=['CORRECT_RELATIONSHIP'],primary_association=['PRIMARY_ASSOCIATION'])
                if (workflow["action"] not in expected or type(workflow["intents"]) is not list or
                        [item["operation"] for item in workflow["intents"]]!=expected[workflow["action"]]):
                    raise ContractError("closed Family operations required")
                digest(workflow["input_digest"])
                if len(_canonical(workflow).encode("utf-8"))>131072:raise ContractError("bounded Family routing metadata required")
                if len({item["transaction_id"] for item in workflow["intents"]})!=len(workflow["intents"]):raise ContractError("distinct original transactions required")
                identity=deepcopy(workflow)
                for item in identity["intents"]:item.pop("transaction_id",None)
                matches=[key for key,value in records.items() if value["identity"]==identity]
                if len(matches)>1:raise IntegrityError("ambiguous Family workflow")
                workflow_id=matches[0] if matches else workflow["intents"][0]["transaction_id"]
                if workflow_id in records:
                    if records[workflow_id]["identity"]!=identity:raise IntegrityError("Family workflow ID conflict")
                    workflow=records[workflow_id]["workflow"]
            else:
                if workflow_id not in records:raise PermissionDenied("unknown Family workflow")
                workflow=records[workflow_id]["workflow"]
            if (workflow["owner_id"],workflow["case_id"],workflow["tax_year"],workflow["run_id"])!=(owner_id,case_id,tax_year,run_id):
                raise PermissionDenied("Family workflow scope substitution")
            for item in workflow["intents"]:
                required={"manifest_id","task_id","case_id","tax_year","run_id","authorization_references","operation","transaction_id","payload"}
                if set(item)!=required or (item["case_id"],item["tax_year"],item["run_id"])!=(case_id,tax_year,run_id):
                    raise PermissionDenied("Family intent scope substitution")
                if not isinstance(item["transaction_id"],str) or not UUID.fullmatch(item["transaction_id"]):raise ContractError("canonical Family transaction required")
                payload=item["payload"]
                if type(payload) is not dict or set(payload)!=(PAYLOADS[item["operation"]]|{"owner_input_digest"}):raise ContractError("closed Family intent payload required")
                digest(payload["owner_input_digest"])
                for key,value in payload.items():
                    if key=="evidence_refs":refs(value,1)
                    else:text(value,key=="valid_to_exclusive")
                manifest=self._identity_continuity_context(manifest_id=item["manifest_id"],task_id=item["task_id"],case_id=case_id,tax_year=tax_year,run_id=run_id,operation=item["operation"])
                capability=OPERATION_CAPABILITIES[item["operation"]]
                if not self.permission_decision(item["manifest_id"],capability,case_id=case_id,tax_year=tax_year,run_id=run_id).allowed:
                    raise PermissionDenied("Family workflow permission denied")
                if len(item["authorization_references"])!=1 or item["authorization_references"][0] not in json.loads(manifest["payload_json"])["inputs"]:
                    raise PermissionDenied("Family workflow authorization input required")
            existing=workflow_id in records
            if not existing:
                records[workflow_id]=dict(identity=identity,workflow=deepcopy(workflow))
                state["family_workflows"]=records
                self._store_identity_payload("identity_kernel_state","deployment_id",deployment_id,state)
            return dict(workflow_id=workflow_id,workflow=deepcopy(workflow),existing=existing)

    def pending_family_identity_workflows(self, *, deployment_id, owner_id, case_id, tax_year, run_id,
                                          manifest_id, task_id):
        self._verify_identity_protocol_state()
        self._identity_continuity_context(manifest_id=manifest_id,task_id=task_id,case_id=case_id,tax_year=tax_year,run_id=run_id,operation="READ_FAMILY")
        if not self.permission_decision(manifest_id,"identity_read",case_id=case_id,tax_year=tax_year,run_id=run_id).allowed:
            raise PermissionDenied("Family workflow read denied")
        state=self._identity_payload("identity_kernel_state","deployment_id",deployment_id)
        if state is None:raise PermissionDenied("Family deployment unavailable")
        result=[]
        for key,record in state.get("family_workflows",{}).items():
            work=record["workflow"]
            if (work["owner_id"],work["case_id"],work["tax_year"],work["run_id"])!=(owner_id,case_id,tax_year,run_id):continue
            terminal={'COMMITTED_FINAL','ABORTED'} if state.get('profile')=='B2_LOCAL_ONLY_V1' else {'COMMITTED_FINAL'}
            if any(state.get("mutations",{}).get(item["transaction_id"],{}).get("final_response",{}).get("outcome") not in terminal for item in work["intents"]):
                result.append({"workflow_id":key,"action":work["action"]})
        return result

    def issue_identity_read(self,*,deployment_id,manifest_id,task_id,run_id,case_id,tax_year,
                            operation,payload,authorization_references,signing_key,key_id,transaction_id=None):
        try:
            return self._issue_identity_read(deployment_id=deployment_id,manifest_id=manifest_id,task_id=task_id,run_id=run_id,case_id=case_id,tax_year=tax_year,operation=operation,payload=payload,authorization_references=authorization_references,signing_key=signing_key,key_id=key_id,transaction_id=transaction_id)
        except _IdentityReadBudgetDenied as exc:
            # atomic_execution rolled back the failed reservation, including
            # its nested budget event. Reapply the existing enforcer outside
            # that failed transaction so BLOCKED/audit survive restart.
            self.consume_budget(manifest_id,tool_calls=1)
            raise PermissionDenied("read budget exhausted") from exc

    def _issue_identity_read(self,*,deployment_id,manifest_id,task_id,run_id,case_id,tax_year,
                            operation,payload,authorization_references,signing_key,key_id,transaction_id=None):
        """Reserve in the real Kernel, reread durable authority, then sign once."""
        import secrets,uuid
        from datetime import timedelta
        from agent_lab.identity_logical_continuity import H,sign_kernel_proof
        from agent_lab.ipc_operational_read import read_projection,validate_request
        self._verify_identity_protocol_state()
        with self.atomic_execution():
            state=self._identity_payload("identity_kernel_state","deployment_id",deployment_id)
            if state is None:raise PermissionDenied("enrollment unavailable")
            if operation!='READ_ENROLLMENT_STATUS':
                self._require_durable_owner_binding(deployment_id,case_id=case_id,tax_year=tax_year,
                    transaction_id=transaction_id,message_type='READ_IDENTITY_STATE')
            if state.get("active_mutation"):raise StateTransitionError("mutation Witness reservation requires reconciliation")
            if transaction_id in state.get("mutations",{}):raise PermissionDenied("mutation/read transaction namespace conflict")
            manifest=self._manifest_row(manifest_id);manifest_payload=json.loads(manifest["payload_json"])
            bootstrap=operation=="READ_ENROLLMENT_STATUS"
            if bootstrap:
                owner=state["artifact"]
                if state["status"]!="GENESIS_PENDING" or self.kill_switch_state()!="RUNNING":raise PermissionDenied("bootstrap already consumed or halted")
                for actual,expected in ((manifest_id,owner["bootstrap_manifest_id"]),(task_id,owner["bootstrap_task_id"]),(run_id,owner["bootstrap_run_id"]),(manifest["actor_instance_id"],owner["bootstrap_actor_instance_id"]),(manifest["role_id"],owner["bootstrap_role_id"])):
                    if actual!=expected:raise PermissionDenied("bootstrap binding mismatch")
                gate=self._connection.execute("SELECT status,authority_reference FROM task_human_gates WHERE task_id=? AND trigger='IDENTITY_ENROLLMENT'",(task_id,)).fetchone()
                if gate is None or tuple(gate)!=("APPROVED",state["artifact_digest"]) or manifest["state"]!="ACTIVE" or manifest_payload["scope"]["case_context"] is not None or _parse_timestamp(owner["expires_at"],"expires_at")<=_utc_now():raise PermissionDenied("bootstrap gate expired/revoked")
                if (case_id,tax_year)!=("*","*") or authorization_references!=[state["artifact_digest"]]:raise PermissionDenied("bootstrap authority reference mismatch")
                capability="identity_enrollment_status";message="GET_ENROLLMENT_STATUS";scope_kind="DEPLOYMENT_STORE"
            else:
                if state["status"]!="ACTIVE" or self._identity_verified_heads.get(deployment_id)!=state["previous_record"] or operation not in {"READ_CASE_IDENTITY","LIST_PARTIES","READ_FACTS","LIST_RELATIONSHIPS","READ_FAMILY"}:raise PermissionDenied("fresh externally verified genesis/read state required")
                self._identity_continuity_context(manifest_id=manifest_id,task_id=task_id,case_id=case_id,tax_year=tax_year,run_id=run_id,operation=operation)
                if not self.permission_decision(manifest_id,"identity_read",case_id=case_id,tax_year=tax_year,run_id=run_id).allowed:raise PermissionDenied("Kernel identity_read denied")
                if len(authorization_references)!=1 or authorization_references[0] not in manifest_payload["inputs"]:raise PermissionDenied("authorization not in manifest input")
                capability="identity_read";message="READ_IDENTITY_STATE";scope_kind="CASE_YEAR"
            if _parse_timestamp(manifest["expires_at"],"expires_at")<=_utc_now():raise PermissionDenied("manifest expired")
            self._assert_identity_witness_idle(deployment_id,read_transaction_id=transaction_id)
            if not self.consume_budget(manifest_id,tool_calls=1).allowed:raise _IdentityReadBudgetDenied("read budget exhausted")
            now=_utc_now();expiry=min(now+timedelta(seconds=5),_parse_timestamp(manifest["expires_at"],"expires_at"))
            if bootstrap:expiry=min(expiry,_parse_timestamp(state["artifact"]["expires_at"],"expires_at"))
            stamp=lambda value:value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
            version=self._connection.execute("SELECT COALESCE(MAX(event_id),0)+1 FROM audit_events").fetchone()[0]
            request={"contract":"oi0002.kernel-identity-c09/1.1","message_type":message,"transaction_id":transaction_id or "tx:v1:"+str(uuid.uuid4()),"request_digest":"","deployment_id":deployment_id,"scope_kind":scope_kind,"case_id":case_id,"tax_year":str(tax_year),"run_id":run_id,"task_id":task_id,"manifest_id":manifest_id,"actor_instance_id":manifest["actor_instance_id"],"role_id":manifest["role_id"],"capability":capability,"domain_operation":operation,"expected_epoch":state["logical_epoch"],"expected_head":state["logical_head"],"authorization_references":authorization_references,"expires_at":stamp(expiry),"payload":payload,"prepared_request_digest":"","kernel_proof":{"proof_version":"1","key_id":key_id,"algorithm":"ECDSA-P256-SHA256","pending_row_digest":"","kernel_projection":{},"authorization_state_version":str(version),"nonce":secrets.token_hex(32),"issued_at":stamp(now),"not_after":stamp(expiry),"signature":""}}
            first=None
            for stored in self._connection.execute("SELECT payload_json FROM identity_kernel_request"):
                value=json.loads(stored[0])
                if value["status"]=="DISPATCHED" and value["request"]["transaction_id"]==request["transaction_id"] and value["request"]["message_type"]==message:
                    if first is None or int(value["request"]["kernel_proof"]["authorization_state_version"])<int(first["request"]["kernel_proof"]["authorization_state_version"]):first=value
            if first:
                from copy import deepcopy
                before=deepcopy(first["request"]);after=deepcopy(request)
                for item in (before,after):
                    for name in ("request_digest","kernel_proof","expires_at"):item.pop(name)
                if H(before)!=H(after):raise PermissionDenied("recovery stage content changed")
            cut=state["last_cut"]
            request["kernel_proof"]["kernel_projection"]={"witnessed_audit_count":owner["enrollment_audit_count"] if bootstrap else cut["audit_cut_count"],"witnessed_audit_head":owner["enrollment_audit_head"] if bootstrap else cut["audit_cut_head"],"recovery_request_digest":first["first_request_digest"] if first else ""}
            request["kernel_proof"]["kernel_projection"]=read_projection(request)
            request["kernel_proof"]["pending_row_digest"]=H(request["kernel_proof"]["kernel_projection"])
            nonce=request["kernel_proof"]["nonce"]
            self._store_identity_payload("identity_kernel_request","nonce",nonce,{"request":request,"status":"RESERVED"})
        # Reservation is committed before any proof leaves the Kernel.
        self._verify_identity_protocol_state()
        with self.atomic_execution():
            stored=self._identity_payload("identity_kernel_request","nonce",nonce)
            if stored["request"]!=request or self.kill_switch_state()!="RUNNING" or self._manifest_row(manifest_id)["state"]!="ACTIVE":raise PermissionDenied("reservation authority changed")
            signed=sign_kernel_proof(request,signing_key)
            expected={name:signed[name] for name in "deployment_id case_id tax_year run_id task_id manifest_id actor_instance_id role_id".split()}
            validate_request(signed,signing_key.public_key(),expected_scope=expected,now=_utc_now().replace(tzinfo=None),expected_key_id=key_id,expected_contract="oi0002.kernel-identity-c09/1.1",bootstrap_artifact=state["artifact"] if bootstrap else None)
            self._store_identity_payload("identity_kernel_request","nonce",nonce,{"request":signed,"status":"DISPATCHED","first_request_digest":signed["kernel_proof"]["kernel_projection"]["recovery_request_digest"] or signed["request_digest"]})
            return signed

    def stage_identity_audit_checkpoint(self,request,response):
        """Persist the observed result and receipt before any Witness/Custodian I/O."""
        from copy import deepcopy
        from agent_lab.identity_logical_continuity import H,checkpoint_identifiers,witness_commitment,witness_slot
        from agent_lab.ipc_operational_read import validate_response
        from agent_lab.c09_witness_protocol import WitnessRecord,canonical_bytes
        from agent_lab.c09_custodian_operational import pack
        self._verify_identity_protocol_state();validate_response(response,request)
        if response["outcome"] not in {"READ_OK","ENROLLMENT_READY"}:raise PermissionDenied("no successful Identity result to checkpoint")
        with self.atomic_execution():
            issued=self._identity_payload("identity_kernel_request","nonce",request["kernel_proof"]["nonce"])
            if issued is None or issued["status"]!="DISPATCHED" or issued["request"]!=request:raise IntegrityError("unreserved/substituted Identity result")
            state=self._identity_payload("identity_kernel_state","deployment_id",request["deployment_id"])
            if state is None:raise IntegrityError("deployment missing")
            if state.get("active_mutation"):raise StateTransitionError("mutation Witness reservation busy")
            if response["identity_head"]!=state["logical_head"] or response["identity_epoch"]!=state["logical_epoch"]:raise IntegrityError("unexpected logical read head")
            if response["outcome"]=="ENROLLMENT_READY":
                owner=state["artifact"]
                expected={"enrollment_id":owner["enrollment_id"],"store_id":owner["store_id"],"owner_authorization_digest":state["artifact_digest"],"domain_snapshot_digest":owner["domain_snapshot_digest"],"genesis_head":state["logical_head"]}
                if response["result"]!=expected or state["status"]!="GENESIS_PENDING":raise IntegrityError("genesis enrollment substitution/reuse")
            cp_id,operation_id=checkpoint_identifiers(request["deployment_id"],request["transaction_id"],request["request_digest"],response["response_digest"])
            old=self._identity_payload("identity_kernel_checkpoint","checkpoint_id",cp_id)
            if old:return old
            for row in self._connection.execute("SELECT payload_json FROM identity_kernel_checkpoint"):
                previous=json.loads(row[0])
                if previous["receipt"]["deployment_id"]==request["deployment_id"] and previous["status"]=="AUDIT_CHECKPOINT_PENDING":raise StateTransitionError("earlier audit checkpoint requires reconciliation")
            if state["last_cut"] is not None and int(response["identity_audit_count"])<=int(state["last_cut"]["audit_cut_count"]):raise IntegrityError("audit cut not advancing")
            stable=deepcopy(request)
            for name in ("request_digest","kernel_proof","expires_at"):stable.pop(name)
            receipt={"profile":"identity-audit-checkpoint/1","deployment_id":request["deployment_id"],"store_id":state["store_id"],"checkpoint_id":cp_id,"transaction_id":request["transaction_id"],"request_digest":request["request_digest"],"response_digest":response["response_digest"],"stage_content_digest":H(stable),"response_outcome":response["outcome"],"logical_epoch":response["identity_epoch"],"logical_head":response["identity_head"],"audit_cut_count":response["identity_audit_count"],"audit_cut_head":response["identity_audit_head"],"backup_generation":state["artifact"]["backup_generation"]}
            composite=witness_commitment(deployment_id=request["deployment_id"],logical_epoch=response["identity_epoch"],logical_head=response["identity_head"],audit_cut_count=response["identity_audit_count"],audit_cut_head=response["identity_audit_head"])
            epoch,sequence=witness_slot(state["witness_epoch"],state["witness_sequence"],state["previous_record"])
            event=self._append_event("IDENTITY_AUDIT_CHECKPOINT_PENDING","IDENTITY_CHECKPOINT",cp_id,"AGENT_FACTORY_KERNEL",{"receipt_digest":H(receipt),"witness_epoch":epoch,"witness_sequence":sequence,"previous_record":state["previous_record"]})
            pending_head=self._connection.execute("SELECT event_hash FROM audit_events WHERE event_id=?",(event,)).fetchone()[0]
            record=WitnessRecord("ai-tax-agent.c09-witness/1",request["deployment_id"],epoch,sequence,state["previous_record"],pending_head,H(composite),int(receipt["backup_generation"]),operation_id)
            pending={"status":"AUDIT_CHECKPOINT_PENDING","receipt":receipt,"composite":composite,"request":request,"response":response,"unsigned_record_bytes":pack(canonical_bytes(record.unsigned())),"signed_record_bytes":"","generation":"","object_key":record.object_key}
            self._store_identity_payload("identity_kernel_checkpoint","checkpoint_id",cp_id,pending)
            return pending

    def _current_identity_release_authority(self,pending):
        request=pending["request"];manifest=self._manifest_row(request["manifest_id"])
        if self.kill_switch_state()!="RUNNING" or manifest["state"]!="ACTIVE" or _parse_timestamp(manifest["expires_at"],"expires_at")<=_utc_now():raise PermissionDenied("current release authority unavailable")
        for name in ("task_id","actor_instance_id","role_id"):
            if manifest[name]!=request[name]:raise PermissionDenied("release task/actor/role changed")
        if request["message_type"]=="COMMIT_MUTATION":
            if not self.permission_decision(request["manifest_id"],request["capability"],case_id=request["case_id"],tax_year=int(request["tax_year"]),run_id=request["run_id"]).allowed:
                raise PermissionDenied("mutation finality authority denied")
        elif request["message_type"]=="READ_IDENTITY_STATE":
            if not self.permission_decision(request["manifest_id"],"identity_read",case_id=request["case_id"],tax_year=int(request["tax_year"]),run_id=request["run_id"]).allowed:raise PermissionDenied("read release denied")
        else:
            gate=self._connection.execute("SELECT status,authority_reference FROM task_human_gates WHERE task_id=? AND trigger='IDENTITY_ENROLLMENT'",(request["task_id"],)).fetchone()
            if gate is None or tuple(gate)!=("APPROVED",request["payload"]["owner_authorization_digest"]):raise PermissionDenied("enrollment release gate changed")

    def witness_identity_checkpoint(self,checkpoint_id,*,custodian,provider,signing_key,kernel_key_id):
        """Concrete authenticated ports only; no boolean 'witness_ready' authority."""
        from agent_lab.c09_custodian_operational import CustodianServiceClient,pack,unpack
        from agent_lab.c09_gcs_witness_adapter import GCSWitnessAdapter
        from agent_lab.c09_witness_protocol import WitnessRecord,ZERO,digest
        if not isinstance(custodian,CustodianServiceClient) or not isinstance(provider,GCSWitnessAdapter):raise PermissionDenied("accepted concrete Custodian/GCS interfaces required")
        self._verify_identity_protocol_state()
        pending=self._identity_payload("identity_kernel_checkpoint","checkpoint_id",checkpoint_id)
        if pending is None:raise IntegrityError("checkpoint unavailable")
        self._current_identity_release_authority(pending)
        if pending["status"]=="RELEASED":
            state=self._identity_payload("identity_kernel_state","deployment_id",pending["receipt"]["deployment_id"])
            if self._identity_verified_heads.get(pending["receipt"]["deployment_id"])!=state["previous_record"]:self.verify_identity_witness_state(pending["receipt"]["deployment_id"],custodian=custodian,provider=provider,signing_key=signing_key,kernel_key_id=kernel_key_id)
            return pending["response"]
        deployment=pending["receipt"]["deployment_id"]
        if custodian.deployment_id!=deployment:raise PermissionDenied("Custodian deployment mismatch")
        if pending["status"]=="AUDIT_CHECKPOINT_PENDING":
            if not pending["signed_record_bytes"]:
                raw=custodian.authenticate(pending,signing_key,kernel_key_id)
                pending["signed_record_bytes"]=pack(raw)
                with self.atomic_execution():self._store_identity_payload("identity_kernel_checkpoint","checkpoint_id",checkpoint_id,pending)
            raw=unpack(pending["signed_record_bytes"],4096);record=WitnessRecord.from_public_bytes(raw)
            # Inspect the complete external history before any conditional retry.
            chain=provider.read_complete_chain(deployment)
            previous=ZERO;epoch=1;sequence=1;seen=set();found=None;last=None
            for generation,payload in chain:
                self._current_identity_release_authority(pending)
                observed=custodian.verify(payload,generation,pending["receipt"]["transaction_id"],signing_key,kernel_key_id)
                ordinary=observed.record_type=="COMMIT" and (observed.epoch,observed.sequence)==(epoch,sequence)
                restore=observed.record_type=="RESTORE" and observed.epoch==epoch+1 and observed.sequence==1
                if observed.deployment_id!=deployment or observed.previous_record!=previous or observed.operation_id in seen or not (ordinary or restore):raise IntegrityError("external Witness chain fork/gap")
                if observed.object_key==record.object_key:
                    if payload!=raw:raise IntegrityError("reserved Witness slot substituted")
                    found=generation
                previous=observed.commitment;seen.add(observed.operation_id);epoch=observed.epoch;sequence=observed.sequence+1;last=observed
            if found is None:
                if record.previous_record!=previous or (record.epoch,record.sequence)!=(epoch,sequence):raise IntegrityError("Witness/local predecessor mismatch")
                self._current_identity_release_authority(pending)
                generation=provider.append_authenticated(raw)
            else:
                if last.object_key!=record.object_key:raise IntegrityError("unreconciled Witness history ahead")
                generation=found
            readback=provider.readback_authenticated(raw,generation)
            mutation=pending["receipt"]["profile"]=="identity-mutation-staged-receipt/1"
            if mutation:
                verified,evidence=custodian.verify(readback,generation,pending["receipt"]["transaction_id"],signing_key,kernel_key_id,retain_evidence=True)
                pending["custodian_verification"]=evidence
            else:
                verified=custodian.verify(readback,generation,pending["receipt"]["transaction_id"],signing_key,kernel_key_id)
            if verified.to_bytes()!=raw or verified.object_key!=pending["object_key"]:raise IntegrityError("Witness readback substitution")
            with self.atomic_execution():
                self._current_identity_release_authority(pending)
                pending.update(status="WITNESSED",generation=generation)
                self._store_identity_payload("identity_kernel_checkpoint","checkpoint_id",checkpoint_id,pending)
                state=self._identity_payload("identity_kernel_state","deployment_id",deployment)
                state.update(status="ACTIVE",witness_epoch=record.epoch,witness_sequence=record.sequence,previous_record=record.commitment,last_cut=pending["composite"])
                if mutation:
                    state.update(logical_epoch=pending["receipt"]["logical_epoch"],logical_head=pending["receipt"]["logical_head"])
                self._store_identity_payload("identity_kernel_state","deployment_id",deployment,state)
            self._identity_verified_heads[deployment]=record.commitment
        elif self._identity_verified_heads.get(deployment)!=self._identity_payload("identity_kernel_state","deployment_id",deployment)["previous_record"]:
            self.verify_identity_witness_state(deployment,custodian=custodian,provider=provider,signing_key=signing_key,kernel_key_id=kernel_key_id)
        if pending["receipt"]["profile"]=="identity-mutation-staged-receipt/1":
            return pending
        with self.atomic_execution():
            self._current_identity_release_authority(pending)
            if pending["status"]!="WITNESSED":raise IntegrityError("result cannot precede Witness")
            pending["status"]="RELEASED"
            self._store_identity_payload("identity_kernel_checkpoint","checkpoint_id",checkpoint_id,pending)
            return pending["response"]

    def verify_identity_witness_state(self,deployment_id,*,custodian,provider,signing_key,kernel_key_id):
        """Re-establish freshness from the entire authenticated external chain."""
        from agent_lab.c09_custodian_operational import CustodianServiceClient
        from agent_lab.c09_gcs_witness_adapter import GCSWitnessAdapter
        from agent_lab.identity_logical_continuity import H
        from agent_lab.c09_witness_protocol import ZERO
        if not isinstance(custodian,CustodianServiceClient) or not isinstance(provider,GCSWitnessAdapter) or custodian.deployment_id!=deployment_id:raise PermissionDenied("concrete current deployment interfaces required")
        self._identity_verified_heads.pop(deployment_id,None)
        self._verify_identity_protocol_state();state=self._identity_payload("identity_kernel_state","deployment_id",deployment_id)
        if state is None or state["status"]!="ACTIVE" or state["last_cut"] is None:raise PermissionDenied("witnessed deployment unavailable")
        previous=ZERO;epoch=1;sequence=1;seen=set();last=None
        for generation,raw in provider.read_complete_chain(deployment_id):
            record=custodian.verify(raw,generation,"VERIFY:"+previous[7:].upper(),signing_key,kernel_key_id)
            ordinary=record.record_type=="COMMIT" and (record.epoch,record.sequence)==(epoch,sequence)
            restore=record.record_type=="RESTORE" and record.epoch==epoch+1 and record.sequence==1
            if record.deployment_id!=deployment_id or record.previous_record!=previous or record.operation_id in seen or not (ordinary or restore):raise IntegrityError("Witness startup chain fork/gap")
            seen.add(record.operation_id);previous=record.commitment;epoch=record.epoch;sequence=record.sequence+1;last=record
        if last is None or last.commitment!=state["previous_record"] or last.identity_head!=H(state["last_cut"]) or (last.epoch,last.sequence)!=(state["witness_epoch"],state["witness_sequence"]):raise IntegrityError("Kernel rollback/ahead state versus external Witness")
        self._identity_verified_heads[deployment_id]=last.commitment
        return state["last_cut"]

    def _identity_continuity_context(
        self, *, manifest_id: str, task_id: str, case_id: str, tax_year: int,
        run_id: str, operation: str,
    ) -> sqlite3.Row:
        if not all(isinstance(v, str) and v.strip() for v in (manifest_id, task_id, case_id, run_id, operation)):
            raise PermissionDenied("complete identity continuity context is required")
        try:
            row = self._manifest_row(manifest_id)
        except ContractError as exc:
            raise PermissionDenied("identity continuity context is not authorized") from exc
        payload = json.loads(row["payload_json"])
        context = payload["scope"]["case_context"]
        if (
            row["state"] != "ACTIVE" or self.kill_switch_state() != "RUNNING"
            or _parse_timestamp(row["expires_at"], "expires_at") <= _utc_now()
            or row["task_id"] != task_id
            or context != {"case_id": case_id, "tax_year": tax_year, "run_id": run_id}
        ):
            raise PermissionDenied("identity continuity context is not authorized")
        guard=getattr(self,'_case_scope_guard',None)
        if guard is not None and operation!='ARCHIVE_SYNTHETIC_CASE':guard(case_id,tax_year)
        return row

    def initialize_identity_continuity(
        self, *, deployment_id: str, case_id: str, tax_year: int, manifest_id: str,
        task_id: str, run_id: str, operation: str, head: str,
    ) -> None:
        if not all(isinstance(v, str) and v.strip() for v in (deployment_id, case_id, head)) or not head.startswith("sha256:"):
            raise ContractError("canonical continuity identity is required")
        row = self._identity_continuity_context(
            manifest_id=manifest_id, task_id=task_id, case_id=case_id,
            tax_year=tax_year, run_id=run_id, operation=operation,
        )
        with self._connection:
            changed = self._connection.execute(
                "INSERT OR IGNORE INTO identity_continuity VALUES(?,?,?,?,?,NULL)",
                (deployment_id, case_id, tax_year, 0, head),
            ).rowcount
            if changed != 1:
                raise IntegrityError("identity continuity is already initialized")
            self._append_event(
                "IDENTITY_CONTINUITY_INITIALIZED", "IDENTITY_CONTINUITY", deployment_id,
                row["actor_instance_id"], {"case_id": case_id, "tax_year": tax_year, "head": head},
            )

    def reserve_identity_continuity(
        self, *, deployment_id: str, case_id: str, tax_year: int, manifest_id: str,
        task_id: str, run_id: str, operation: str, expected_epoch: int,
        expected_head: str, next_head: str, reservation_id: str | None = None,
        request_digest: str | None = None,
    ) -> None:
        state=self._identity_payload("identity_kernel_state","deployment_id",deployment_id)
        if state is not None and state.get("active_mutation"):
            raise StateTransitionError("deployment mutation requires reconciliation before restore/reservation")
        row = self._identity_continuity_context(
            manifest_id=manifest_id, task_id=task_id, case_id=case_id,
            tax_year=tax_year, run_id=run_id, operation=operation,
        )
        pending_value = {"manifest_id": manifest_id, "task_id": task_id, "run_id": run_id,
                         "operation": operation, "next_head": next_head,
                         "actor_id": row["actor_instance_id"]}
        if reservation_id is not None or request_digest is not None:
            pending_value.update(reservation_id=reservation_id, request_digest=request_digest)
        pending = _canonical(pending_value)
        with self.atomic_execution():
            state=self._identity_payload("identity_kernel_state","deployment_id",deployment_id)
            if state is not None and state.get("active_mutation"):
                raise StateTransitionError("deployment mutation reservation busy")
            self._assert_identity_witness_idle(deployment_id,legacy_reservation=(case_id,tax_year,expected_epoch,expected_head,pending))
            changed = self._connection.execute(
                "UPDATE identity_continuity SET pending_json=? WHERE deployment_id=? AND case_id=? AND tax_year=? AND epoch=? AND head=? AND pending_json IS NULL",
                (pending, deployment_id, case_id, tax_year, expected_epoch, expected_head),
            ).rowcount
            if changed != 1:
                current = self._connection.execute(
                    "SELECT epoch,head,pending_json FROM identity_continuity WHERE deployment_id=? AND case_id=? AND tax_year=?",
                    (deployment_id, case_id, tax_year),
                ).fetchone()
                if current is None or current["epoch"] != expected_epoch or current["head"] != expected_head or current["pending_json"] != pending:
                    raise IntegrityError("stale continuity state or pending reservation")
                return
            self._append_event("IDENTITY_CONTINUITY_RESERVED", "IDENTITY_CONTINUITY", deployment_id,
                               row["actor_instance_id"], {"case_id": case_id, "tax_year": tax_year,
                               "epoch": expected_epoch + 1, "head": next_head, "operation": operation})

    def finalize_identity_continuity(
        self, *, deployment_id: str, case_id: str, tax_year: int, manifest_id: str,
        task_id: str, run_id: str, operation: str, committed_epoch: int, committed_head: str,
        reservation_id: str | None = None, request_digest: str | None = None,
    ) -> None:
        row = self._identity_continuity_context(
            manifest_id=manifest_id, task_id=task_id, case_id=case_id,
            tax_year=tax_year, run_id=run_id, operation=operation,
        )
        current = self._connection.execute(
            "SELECT epoch,pending_json FROM identity_continuity WHERE deployment_id=? AND case_id=? AND tax_year=?",
            (deployment_id, case_id, tax_year),
        ).fetchone()
        if current is None or current["pending_json"] is None:
            raise IntegrityError("continuity reservation is missing")
        pending = json.loads(current["pending_json"])
        expected_pending = {
            "actor_id": row["actor_instance_id"], "manifest_id": manifest_id,
            "next_head": committed_head, "operation": operation,
            "run_id": run_id, "task_id": task_id,
        }
        if reservation_id is not None or request_digest is not None:
            expected_pending.update(reservation_id=reservation_id, request_digest=request_digest)
        if current["epoch"] + 1 != committed_epoch or pending != expected_pending:
            raise IntegrityError("identity commit does not match Kernel reservation")
        with self._connection:
            self._connection.execute(
                "UPDATE identity_continuity SET epoch=?,head=?,pending_json=NULL WHERE deployment_id=? AND case_id=? AND tax_year=?",
                (committed_epoch, committed_head, deployment_id, case_id, tax_year),
            )
            self._append_event("IDENTITY_CONTINUITY_COMMITTED", "IDENTITY_CONTINUITY", deployment_id,
                               row["actor_instance_id"], {"case_id": case_id, "tax_year": tax_year,
                               "epoch": committed_epoch, "head": committed_head})

    def verify_pending_identity_continuity(
        self, *, deployment_id: str, case_id: str, tax_year: int, manifest_id: str,
        task_id: str, run_id: str, operation: str, expected_epoch: int,
        expected_head: str, next_head: str, reservation_id: str | None = None,
        request_digest: str | None = None,
    ) -> None:
        """Revalidate authority and the exact durable reservation before side effects."""
        actor = self._identity_continuity_context(
            manifest_id=manifest_id, task_id=task_id, case_id=case_id,
            tax_year=tax_year, run_id=run_id, operation=operation,
        )["actor_instance_id"]
        row = self._connection.execute(
            "SELECT epoch,head,pending_json FROM identity_continuity WHERE deployment_id=? AND case_id=? AND tax_year=?",
            (deployment_id, case_id, tax_year),
        ).fetchone()
        expected_value = {
            "actor_id": actor, "manifest_id": manifest_id, "next_head": next_head,
            "operation": operation, "run_id": run_id, "task_id": task_id,
        }
        if reservation_id is not None or request_digest is not None:
            expected_value.update(reservation_id=reservation_id, request_digest=request_digest)
        expected = _canonical(expected_value)
        if row is None or row["epoch"] != expected_epoch or row["head"] != expected_head or row["pending_json"] != expected:
            raise IntegrityError("exact continuity reservation is unavailable")

    def verify_identity_continuity(self, *, deployment_id: str, case_id: str, tax_year: int, epoch: int, head: str) -> None:
        row = self._connection.execute(
            "SELECT epoch,head,pending_json FROM identity_continuity WHERE deployment_id=? AND case_id=? AND tax_year=?",
            (deployment_id, case_id, tax_year),
        ).fetchone()
        if row is None or row["pending_json"] is not None or row["epoch"] != epoch or row["head"] != head:
            raise IntegrityError("rollback, pending write or unknown identity head")

    def reconcile_identity_continuity(
        self, *, deployment_id: str, case_id: str, tax_year: int, manifest_id: str,
        task_id: str, run_id: str, operation: str, identity_epoch: int, identity_head: str,
    ) -> None:
        """Finalize only an exact post-commit pending state; every ambiguity denies."""
        self.finalize_identity_continuity(
            deployment_id=deployment_id, case_id=case_id, tax_year=tax_year,
            manifest_id=manifest_id, task_id=task_id, run_id=run_id, operation=operation,
            committed_epoch=identity_epoch, committed_head=identity_head,
        )

    def register_identity_restore_authorization(
        self, *, authorization_id: str, deployment_id: str, case_id: str, tax_year: int,
        backup_digest: str, expected_epoch: int, expected_head: str, target_generation: int,
        operator_id: str, expires_at: str, owner_authority_reference: str,
        manifest_id: str, task_id: str, run_id: str, operation: str,
    ) -> None:
        row = self._identity_continuity_context(
            manifest_id=manifest_id, task_id=task_id, case_id=case_id,
            tax_year=tax_year, run_id=run_id, operation=operation,
        )
        gate = self._connection.execute(
            "SELECT status,authority_reference FROM task_human_gates WHERE task_id=? AND trigger='IDENTITY_RESTORE'",
            (task_id,),
        ).fetchone()
        if gate is None or gate["status"] != "APPROVED" or gate["authority_reference"] != owner_authority_reference:
            raise PermissionDenied("exact approved Human Gate restore authority required")
        if _parse_timestamp(expires_at,"expires_at") <= _utc_now() or target_generation <= expected_epoch:
            raise ContractError("restore authorization expiry or generation is invalid")
        with self._connection:
            self._connection.execute(
                "INSERT INTO identity_restore_authorizations VALUES(?,?,?,?,?,?,?,?,?,?,NULL)",
                (authorization_id,deployment_id,case_id,tax_year,backup_digest,expected_epoch,
                 expected_head,target_generation,operator_id,expires_at),
            )
            self._append_event("IDENTITY_RESTORE_AUTHORIZED","IDENTITY_RESTORE",authorization_id,
                               row["actor_instance_id"],{"deployment_id":deployment_id,"case_id":case_id,
                               "tax_year":tax_year,"target_generation":target_generation})

    def consume_identity_restore_authorization(
        self, *, authorization_id: str, deployment_id: str, case_id: str, tax_year: int,
        backup_digest: str, expected_epoch: int, expected_head: str, target_generation: int,
        operator_id: str, manifest_id: str, task_id: str, run_id: str, operation: str,
    ) -> None:
        state=self._identity_payload("identity_kernel_state","deployment_id",deployment_id)
        if state is not None and state.get("active_mutation"):
            raise StateTransitionError("deployment mutation requires reconciliation before restore/reservation")
        context = self._identity_continuity_context(
            manifest_id=manifest_id, task_id=task_id, case_id=case_id,
            tax_year=tax_year, run_id=run_id, operation=operation,
        )
        if context["actor_instance_id"] != operator_id:
            raise PermissionDenied("restore operator is not authorized by the active manifest")
        row=self._connection.execute("SELECT * FROM identity_restore_authorizations WHERE authorization_id=?",(authorization_id,)).fetchone()
        expected=(deployment_id,case_id,tax_year,backup_digest,expected_epoch,expected_head,target_generation,operator_id)
        observed=None if row is None else tuple(row[k] for k in ("deployment_id","case_id","tax_year","backup_digest","expected_epoch","expected_head","target_generation","operator_id"))
        if row is None or row["consumed_at"] is not None or _parse_timestamp(row["expires_at"],"expires_at")<=_utc_now() or observed!=expected:
            raise PermissionDenied("restore authorization unavailable, consumed, expired or mismatched")
        with self.atomic_execution():
            state=self._identity_payload("identity_kernel_state","deployment_id",deployment_id)
            if state is not None and state.get("active_mutation"):
                raise StateTransitionError("deployment mutation reservation busy")
            changed=self._connection.execute("UPDATE identity_restore_authorizations SET consumed_at=? WHERE authorization_id=? AND consumed_at IS NULL",(_utc_now().isoformat(),authorization_id)).rowcount
            if changed!=1: raise PermissionDenied("restore authorization already consumed")
            self._append_event("IDENTITY_RESTORE_CONSUMED","IDENTITY_RESTORE",authorization_id,operator_id,{"backup_digest":backup_digest,"target_generation":target_generation})

    def consume_budget(
        self,
        manifest_id: str,
        *,
        tokens: int = 0,
        tool_calls: int = 0,
        cost_usd: float = 0,
        child_tasks: int = 0,
    ) -> KernelDecision:
        values = (tokens, tool_calls, cost_usd, child_tasks)
        if any(isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0 for value in values):
            raise ContractError("budget consumption values must be non-negative numbers")
        row = self._manifest_row(manifest_id)
        if row["state"] != "ACTIVE":
            raise PermissionDenied("budget may be consumed only by an active manifest")
        payload = json.loads(row["payload_json"])
        usage = self._connection.execute(
            "SELECT * FROM budget_usage WHERE manifest_id=?", (manifest_id,)
        ).fetchone()
        new_usage = {
            "tokens_used": usage["tokens_used"] + int(tokens),
            "tool_calls_used": usage["tool_calls_used"] + int(tool_calls),
            "cost_usd": usage["cost_usd"] + float(cost_usd),
            "child_tasks_created": usage["child_tasks_created"] + int(child_tasks),
        }
        limits = payload["budget"]
        exceeded = (
            new_usage["tokens_used"] > limits["token_limit"]
            or new_usage["tool_calls_used"] > limits["tool_call_limit"]
            or new_usage["cost_usd"] > limits["cost_limit_usd"]
            or new_usage["child_tasks_created"] > self.execution_policy["hard_limits"]["max_child_tasks"]
        )
        with self._write_scope():
            if exceeded:
                self._connection.execute(
                    "UPDATE manifests SET state='BLOCKED' WHERE manifest_id=? AND state='ACTIVE'",
                    (manifest_id,),
                )
                self._append_event(
                    "BUDGET_EXHAUSTED", "MANIFEST", manifest_id, "BUDGET_ENFORCER",
                    {"attempted_usage": new_usage},
                )
                return KernelDecision(False, "BLOCKED", "budget limit would be exceeded")
            self._connection.execute(
                """
                UPDATE budget_usage
                SET tokens_used=?, tool_calls_used=?, cost_usd=?, child_tasks_created=?
                WHERE manifest_id=?
                """,
                (*new_usage.values(), manifest_id),
            )
            self._append_event(
                "BUDGET_CONSUMED", "MANIFEST", manifest_id, "BUDGET_ENFORCER", new_usage,
            )
        return KernelDecision(True, "ALLOW", "budget consumption recorded")

    def authorize_retry(self, manifest_id: str, failure_class: str, attempt_id: str) -> KernelDecision:
        _require_string(attempt_id, "attempt_id")
        row = self._manifest_row(manifest_id)
        if row["state"] != "FAILED":
            return KernelDecision(False, "DENY", "retry requires a terminal FAILED attempt")
        policy = self.execution_policy["retry_policy"]
        if failure_class not in policy["retryable_failures"]:
            outcome = "HUMAN_REQUIRED" if failure_class in policy["non_retryable_failures"] else "DENY"
            return KernelDecision(False, outcome, "failure class is not automatically retryable")
        if self.kill_switch_state() != "RUNNING":
            return KernelDecision(False, "BLOCKED", "kill switch is not RUNNING")
        payload = json.loads(row["payload_json"])
        if self._connection.execute(
            "SELECT 1 FROM retry_attempts WHERE attempt_id=?", (attempt_id,)
        ).fetchone() is not None:
            raise ContractError("retry attempt identity already exists")
        count = self._connection.execute(
            "SELECT COUNT(*) AS count FROM retry_attempts WHERE manifest_id=?", (manifest_id,)
        ).fetchone()["count"]
        if count >= payload["max_retries"]:
            return KernelDecision(False, "BLOCKED", "retry limit exhausted")
        with self._connection:
            try:
                self._connection.execute(
                    "INSERT INTO retry_attempts(attempt_id, manifest_id, ordinal, failure_class, created_at) VALUES(?, ?, ?, ?, ?)",
                    (attempt_id, manifest_id, count + 1, failure_class, _utc_now().isoformat()),
                )
            except sqlite3.IntegrityError as exc:
                raise ContractError("retry attempt identity already exists") from exc
            self._connection.execute(
                "UPDATE tasks SET retry_count=retry_count+1 WHERE task_id=?", (row["task_id"],)
            )
            self._append_event(
                "RETRY_AUTHORIZED", "MANIFEST", manifest_id, "RETRY_ENFORCER",
                {"attempt_id": attempt_id, "ordinal": count + 1, "failure_class": failure_class},
            )
        return KernelDecision(True, "ALLOW", "new retry attempt authorized within policy")

    def kill_switch_state(self) -> str:
        row = self._connection.execute(
            "SELECT state FROM kill_switch WHERE singleton=1"
        ).fetchone()
        if row is None or row["state"] not in self.execution_policy["kill_switch"]["states"]:
            raise IntegrityError("kill switch state is missing or unknown")
        return str(row["state"])

    def set_kill_switch(self, new_state: str, *, actor_id: str, authority_reference: str) -> None:
        if new_state not in self.execution_policy["kill_switch"]["states"]:
            raise ContractError("unknown kill switch state")
        _require_string(authority_reference, "authority_reference")
        current = self.kill_switch_state()
        if new_state == "RUNNING" and actor_id != "HUMAN_PROJECT_OWNER":
            raise PermissionDenied("only Human authority may set RUNNING")
        if new_state == "PAUSED" and actor_id not in {"HUMAN_PROJECT_OWNER", "MASTER_PROJECT_ORCHESTRATOR"}:
            raise PermissionDenied("actor may not pause dispatch")
        if new_state == "HALTED" and actor_id not in {"HUMAN_PROJECT_OWNER", "MASTER_PROJECT_ORCHESTRATOR"} | CONTROL_ROLES:
            raise PermissionDenied("actor may not halt")
        with self._write_scope():
            self._connection.execute(
                "UPDATE kill_switch SET state=?, updated_at=?, authority_reference=? WHERE singleton=1",
                (new_state, _utc_now().isoformat(), authority_reference),
            )
            revoked: list[str] = []
            if new_state == "HALTED":
                active = self._connection.execute(
                    "SELECT manifest_id, state FROM manifests WHERE state IN ('ACTIVE', 'BLOCKED')"
                ).fetchall()
                for manifest in active:
                    self._connection.execute(
                        "UPDATE manifests SET state='REVOKED' WHERE manifest_id=?",
                        (manifest["manifest_id"],),
                    )
                    revoked.append(manifest["manifest_id"])
                    self._append_event(
                        "MANIFEST_STATE_CHANGED", "MANIFEST", manifest["manifest_id"], actor_id,
                        {"from": manifest["state"], "to": "REVOKED", "reason": "global kill switch halted"},
                    )
            self._append_event(
                "KILL_SWITCH_CHANGED", "KILL_SWITCH", "GLOBAL", actor_id,
                {"from": current, "to": new_state, "authority_reference": authority_reference, "revoked_manifests": revoked},
            )

    def bind_agent_bridge_request(
        self,
        bridge_payload: dict[str, Any],
        task_payload: dict[str, Any],
        *,
        depends_on: Iterable[str] = (),
    ) -> KernelDecision:
        from scripts.agent_bridge_validate import validate_request

        bridge_result = validate_request(bridge_payload)
        if not bridge_result.valid or bridge_result.outcome != "PASSIVE_VALID":
            return KernelDecision(False, bridge_result.outcome, bridge_result.reason)
        exact_pairs = {
            "task_id": "task_id",
            "repository": "repository",
            "ref": "ref",
            "task": "objective",
        }
        for bridge_field, task_field in exact_pairs.items():
            if bridge_payload[bridge_field] != task_payload.get(task_field):
                raise ContractError(f"Agent Bridge {bridge_field} does not match task contract")
        if bridge_payload["acceptance"] != task_payload.get("acceptance_criteria"):
            raise ContractError("Agent Bridge acceptance does not match task contract")
        if not set(bridge_payload["forbidden_actions"]) <= set(task_payload.get("forbidden_actions", [])):
            raise ContractError("task contract weakens Agent Bridge forbidden actions")
        task_id = self.register_task(
            task_payload, gate_triggers=(), depends_on=depends_on, actor_id="AGENT_BRIDGE_BINDING"
        )
        with self._connection:
            self._connection.execute(
                "INSERT INTO bridge_bindings(task_id, bridge_task_id, base_commit, allowed_scope_json, risk_class) VALUES(?, ?, ?, ?, ?)",
                (
                    task_id, bridge_payload["task_id"], bridge_payload["base_commit"],
                    _canonical(bridge_payload["allowed_scope"]), bridge_payload["risk_class"],
                ),
            )
            self._append_event(
                "AGENT_BRIDGE_BOUND", "TASK", task_id, "AGENT_BRIDGE_BINDING",
                {"base_commit": bridge_payload["base_commit"], "risk_class": bridge_payload["risk_class"]},
            )
        return KernelDecision(True, "REGISTERED", "Agent Bridge request bound to registered Kernel task")

    def create_checkpoint(self, checkpoint_id: str) -> str:
        _require_string(checkpoint_id, "checkpoint_id")
        self.verify_audit_chain()
        last_event = self._connection.execute(
            "SELECT COALESCE(MAX(event_id), 0) AS event_id FROM audit_events"
        ).fetchone()["event_id"]
        snapshot = self._state_snapshot(last_event)
        snapshot_hash = _digest(snapshot)
        with self._connection:
            try:
                self._connection.execute(
                    "INSERT INTO checkpoints(checkpoint_id, created_at, last_event_id, contract_set_id, snapshot_json, snapshot_hash) VALUES(?, ?, ?, ?, ?, ?)",
                    (
                        checkpoint_id, _utc_now().isoformat(), last_event, self.contract_set_id,
                        _canonical(snapshot), snapshot_hash,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise ContractError("checkpoint identity already exists") from exc
            self._append_event(
                "CHECKPOINT_CREATED", "CHECKPOINT", checkpoint_id, "CHECKPOINT_CONTROLLER",
                {"last_event_id": last_event, "snapshot_hash": snapshot_hash},
            )
        return snapshot_hash

    def _state_snapshot(self, last_event_id: int) -> dict[str, Any]:
        def rows(query: str) -> list[dict[str, Any]]:
            return [dict(row) for row in self._connection.execute(query).fetchall()]

        return {
            "contract_set_id": self.contract_set_id,
            "last_event_id": last_event_id,
            "kill_switch": rows("SELECT state, updated_at, authority_reference FROM kill_switch ORDER BY singleton"),
            "tasks": rows("SELECT task_id, parent_task_id, role_id, actor_instance_id, status, payload_json, retry_count FROM tasks ORDER BY task_id"),
            "dependencies": rows("SELECT task_id, depends_on_task_id FROM dependencies ORDER BY task_id, depends_on_task_id"),
            "task_human_gates": rows("SELECT * FROM task_human_gates ORDER BY task_id, trigger"),
            "manifests": rows("SELECT manifest_id, actor_instance_id, task_id, role_id, state, payload_json FROM manifests ORDER BY manifest_id"),
            "budget_usage": rows("SELECT * FROM budget_usage ORDER BY manifest_id"),
            "retry_attempts": rows("SELECT * FROM retry_attempts ORDER BY attempt_id"),
            "responses": rows("SELECT * FROM responses ORDER BY response_id"),
            "acceptance_records": rows("SELECT * FROM acceptance_records ORDER BY acceptance_id"),
            "bridge_bindings": rows("SELECT * FROM bridge_bindings ORDER BY task_id"),
            "milestone_authorities": rows("SELECT * FROM milestone_authorities ORDER BY authority_id"),
            "milestone_packages": rows("SELECT * FROM milestone_packages ORDER BY authority_id, sequence"),
            "stop_diagnostics": rows("SELECT * FROM stop_diagnostics ORDER BY diagnostic_id"),
            "dispatch_attempts": rows("SELECT * FROM dispatch_attempts ORDER BY task_id, ordinal"),
            "identity_kernel_state": rows("SELECT * FROM identity_kernel_state ORDER BY deployment_id"),
            "identity_kernel_request": rows("SELECT * FROM identity_kernel_request ORDER BY nonce"),
            "identity_kernel_checkpoint": rows("SELECT * FROM identity_kernel_checkpoint ORDER BY checkpoint_id"),
        }

    def recover_latest_checkpoint(self) -> dict[str, Any]:
        self.verify_audit_chain()
        row = self._connection.execute(
            "SELECT * FROM checkpoints ORDER BY created_at DESC, checkpoint_id DESC LIMIT 1"
        ).fetchone()
        if row is None:
            raise IntegrityError("no checkpoint is available")
        if row["contract_set_id"] != self.contract_set_id:
            raise IntegrityError("checkpoint contract set mismatch")
        snapshot = json.loads(row["snapshot_json"])
        if row["snapshot_hash"] != _digest(snapshot):
            raise IntegrityError("checkpoint snapshot integrity failed")
        return {
            "checkpoint_id": row["checkpoint_id"],
            "created_at": row["created_at"],
            "snapshot_hash": row["snapshot_hash"],
            "snapshot": snapshot,
        }

    def next_authorized_project_action(
        self,
        graph_path: Path | str,
        *,
        branch: str,
        repository_safe: bool,
        capacity: Any,
        now: Any = None,
    ) -> Any:
        """Derive, but never dispatch, the next project-graph action.

        The query is intentionally hosted by the existing Kernel so audit and
        checkpoint integrity are verified first.  The graph is a planning
        projection and cannot add a permission, task, authority, or scheduler.
        """
        from .project_execution_graph import load_graph, next_authorized_action

        self.verify_audit_chain()
        recovered = self.recover_latest_checkpoint()
        return next_authorized_action(
            load_graph(graph_path),
            branch=branch,
            repository_safe=repository_safe,
            recovery_checkpoint=recovered["checkpoint_id"],
            capacity=capacity,
            now=now,
        )

    def record_governed_notification_audit(
        self, *, contract: dict[str, Any], event_identity: str, event_class: str,
        state: str, content_hash: str, actor_id: str, original_blocker: str,
        approval_store: Any, content_approval_id: str, destination_approval_id: str,
        artifact_version: str, case_id: str, run_id: str, purpose: str,
        destination_identity: str, now: datetime,
    ) -> str:
        """Record privacy-minimized notification state in the existing audit chain.

        This method does not deliver a message.  It supplies durable
        deduplication and failure evidence without creating another store.
        """
        from .project_execution_graph import notification_decision

        allowed_states = {"AUTHORIZED_SYNTHETIC", "DELIVERED", "DELIVERY_FAILED"}
        if state not in allowed_states:
            raise ContractError("unknown notification audit state")
        for name, value in (("event_identity", event_identity), ("event_class", event_class), ("content_hash", content_hash), ("actor_id", actor_id), ("original_blocker", original_blocker)):
            if not isinstance(value, str) or not value.strip():
                raise ContractError(f"{name} must be non-empty")
        prior = []
        for row in self._connection.execute("SELECT payload_json FROM audit_events WHERE event_type='NOTIFICATION_STATE'").fetchall():
            payload = json.loads(row["payload_json"])
            if payload.get("event_identity") == event_identity:
                prior.append(payload)
        if any(item.get("state") == "DELIVERED" for item in prior):
            return "DEDUPLICATED"
        standing = contract.get("authorization", {}).get("standing_authority") is True
        if standing:
            if destination_identity != contract.get("destination_reference"):
                raise PermissionDenied("notification destination binding mismatch")
            failed_count = sum(item.get("state") == "DELIVERY_FAILED" for item in prior)
            maximum_attempts = 1 if event_class == contract.get("activation_test", {}).get("event") else 2
            if failed_count >= maximum_attempts:
                return "RETRY_BUDGET_EXHAUSTED"
            decision = notification_decision(
                contract, event=event_class, event_identity=event_identity,
                stage_one=False, stage_two=False,
                delivered_identities=tuple(item["event_identity"] for item in prior if item.get("state") == "DELIVERED"),
            )
            if decision != "AUTHORIZED_ONCE":
                raise PermissionDenied(f"notification not authorized: {decision}")
            with self._connection:
                self._append_event(
                    "NOTIFICATION_STATE", "OWNER_EXCEPTION_NOTIFICATION", event_identity,
                    actor_id,
                    {"event_identity": event_identity, "event_class": event_class, "state": state,
                     "content_hash": content_hash, "original_blocker": original_blocker},
                )
            return state
        content = approval_store.get_submission_approval(content_approval_id)
        destination = approval_store.get_submission_approval(destination_approval_id)
        from .elster_dry_run import ApprovalStatus as SubmissionApprovalStatus
        if content.status is not SubmissionApprovalStatus.APPROVED or destination.status is not SubmissionApprovalStatus.APPROVED:
            raise PermissionDenied("notification approval is not APPROVED")
        if content.issued_at > now or content.expires_at <= now or destination.issued_at > now or destination.expires_at <= now:
            raise PermissionDenied("notification approval is expired or not yet valid")
        exact = (
            destination.content_release_approval_id == content.approval_id
            and content.artifact_reference == content_hash == destination.artifact_reference
            and content.artifact_version == artifact_version == destination.artifact_version
            and (content.case_id, content.run_id) == (case_id, run_id) == (destination.case_id, destination.run_id)
            and content.purpose == purpose == destination.purpose
            and destination.destination_identity == destination_identity
            and destination.destination_identity == contract["destination_reference"]
            and destination.channel == contract["channel"]
        )
        if not exact:
            raise PermissionDenied("notification approval binding mismatch")
        failed_count = sum(item.get("state") == "DELIVERY_FAILED" for item in prior)
        if failed_count and not destination.single_retry_permitted:
            return "FAILED_ATTEMPT_RECORDED_NO_RETRY_AUTHORITY"
        if failed_count >= 2:
            return "RETRY_BUDGET_EXHAUSTED"
        delivered = tuple(item["event_identity"] for item in prior if item.get("state") == "DELIVERED")
        decision = notification_decision(
            contract, event=event_class, event_identity=event_identity,
            stage_one=True, stage_two=True,
            delivered_identities=delivered,
        )
        if decision != "AUTHORIZED_ONCE":
            raise PermissionDenied(f"notification not authorized: {decision}")
        approval_store.consume_submission_pair(
            content_approval_id, destination_approval_id,
            f"SYNTH-NOTIFICATION-{event_identity}",
        )
        with self._connection:
            self._append_event(
                "NOTIFICATION_STATE", "OWNER_EXCEPTION_NOTIFICATION", event_identity,
                actor_id,
                {"event_identity": event_identity, "event_class": event_class, "state": state,
                 "content_hash": content_hash, "original_blocker": original_blocker},
            )
        return state

    def reserve_notification_attempt(self, *, event_identity: str, event: str, content_sha256: str) -> str:
        maximum_attempts = 1 if event == "NOTIFICATION_CHANNEL_ACTIVATION_TEST" else 2
        self._connection.execute("BEGIN IMMEDIATE")
        try:
            prior=[]
            for row in self._connection.execute("SELECT payload_json FROM audit_events WHERE event_type='NOTIFICATION_ATTEMPT'").fetchall():
                payload=json.loads(row["payload_json"])
                if payload.get("event_identity")==event_identity: prior.append(payload)
            reservations_payload = [p for p in prior if p.get("state") == "RESERVED"]
            if any(
                p.get("event") != event
                or p.get("content_sha256") != content_sha256
                or p.get("maximum_attempts") != maximum_attempts
                for p in reservations_payload
            ):
                raise ContractError("notification retry identity binding mismatch")
            if any(p.get("state") in {"SENT_AND_CONFIRMED","SENT_DELIVERY_UNCONFIRMED"} for p in prior):
                self._connection.commit()
                return "DEDUPLICATED"
            reservations=len(reservations_payload)
            completions=sum(p.get("state") in {"FAILED","SENT_AND_CONFIRMED","SENT_DELIVERY_UNCONFIRMED"} for p in prior)
            if reservations > completions:
                self._connection.commit()
                return "DEDUPLICATED"
            if reservations >= maximum_attempts:
                self._connection.commit()
                return "RETRY_BUDGET_EXHAUSTED"
            self._append_event("NOTIFICATION_ATTEMPT","OWNER_EXCEPTION_NOTIFICATION",event_identity,"OWNER_EXCEPTION_SENDER",{"event_identity":event_identity,"event":event,"content_sha256":content_sha256,"maximum_attempts":maximum_attempts,"state":"RESERVED","attempt":reservations+1})
            self._connection.commit()
            return "RESERVED"
        except Exception:
            self._connection.rollback()
            raise

    def complete_notification_attempt(self, *, event_identity: str, result: str, provider_receipt_id: str | None) -> None:
        if result not in {"SENT_AND_CONFIRMED","SENT_DELIVERY_UNCONFIRMED","FAILED"}:
            raise ContractError("notification completion result invalid")
        self._connection.execute("BEGIN IMMEDIATE")
        try:
            prior=[]
            for row in self._connection.execute("SELECT payload_json FROM audit_events WHERE event_type='NOTIFICATION_ATTEMPT'").fetchall():
                payload=json.loads(row["payload_json"])
                if payload.get("event_identity")==event_identity: prior.append(payload)
            reservations=[p for p in prior if p.get("state")=="RESERVED"]
            completions=[p for p in prior if p.get("state") in {"FAILED","SENT_AND_CONFIRMED","SENT_DELIVERY_UNCONFIRMED"}]
            if len(reservations) != len(completions) + 1:
                raise ContractError("notification completion requires exactly one open reservation")
            binding=reservations[-1]
            self._append_event("NOTIFICATION_ATTEMPT","OWNER_EXCEPTION_NOTIFICATION",event_identity,"OWNER_EXCEPTION_SENDER",{"event_identity":event_identity,"event":binding["event"],"content_sha256":binding["content_sha256"],"maximum_attempts":binding["maximum_attempts"],"attempt":binding["attempt"],"state":result,"provider_receipt_id":provider_receipt_id})
            self._connection.commit()
        except Exception:
            self._connection.rollback()
            raise

    def record_continuation_capsule(
        self, *, action_id: str, capacity_state: str, cost_class: str,
        reset_timestamp: str, checkpoint_id: str,
    ) -> None:
        """Persist the exact pause capsule in the existing audit chain."""
        if capacity_state not in {"TOKEN_PAUSED", "CAPACITY_DEFERRED"}:
            raise ContractError("continuation capsule requires a capacity stop")
        if cost_class not in {"CHEAP", "BOUNDED", "EXPENSIVE"}:
            raise ContractError("continuation capsule requires a closed cost class")
        for name, value in (("action_id", action_id), ("reset_timestamp", reset_timestamp), ("checkpoint_id", checkpoint_id)):
            if not isinstance(value, str) or not value.strip():
                raise ContractError(f"{name} must be non-empty")
        _parse_timestamp(reset_timestamp, "reset_timestamp")
        with self._connection:
            self._append_event(
                "CONTINUATION_CAPSULE", "PROJECT_ACTION", action_id,
                "PLAN_LIMIT_CONTROLLER",
                {"action_id": action_id, "capacity_state": capacity_state,
                 "cost_class": cost_class, "reset_timestamp": reset_timestamp,
                 "checkpoint_id": checkpoint_id},
            )

    def record_scheduler_arm_failure(self, *, action_id: str, checkpoint_id: str, technical_cause: str) -> None:
        for name, value in (("action_id", action_id), ("checkpoint_id", checkpoint_id), ("technical_cause", technical_cause)):
            if not isinstance(value, str) or not value.strip():
                raise ContractError(f"{name} must be non-empty")
        with self._connection:
            self._append_event(
                "SCHEDULER_ARM_FAILURE", "PROJECT_ACTION", action_id,
                "PLAN_LIMIT_CONTROLLER",
                {"action_id": action_id, "checkpoint_id": checkpoint_id,
                 "technical_cause": technical_cause},
            )

    def record_unknown_capacity_pause(self, *, action_id: str, checkpoint_id: str) -> None:
        for name, value in (("action_id", action_id), ("checkpoint_id", checkpoint_id)):
            if not isinstance(value, str) or not value.strip():
                raise ContractError(f"{name} must be non-empty")
        with self._connection:
            self._append_event(
                "UNKNOWN_CAPACITY_PAUSE", "PROJECT_ACTION", action_id,
                "PLAN_LIMIT_CONTROLLER",
                {"action_id": action_id, "checkpoint_id": checkpoint_id,
                 "retry_policy": "BOUNDED_FRESH_OBSERVATION_ONLY"},
            )

    @staticmethod
    def inspect_read_only(database_path: Path | str) -> dict[str, Any]:
        path = Path(database_path).resolve()
        connection = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        try:
            schema = connection.execute(
                "SELECT version FROM kernel_schema WHERE component='orchestrator'"
            ).fetchone()
            if schema is None or schema["version"] != KERNEL_SCHEMA_VERSION:
                raise IntegrityError("unsupported or missing orchestrator schema")
            kill = connection.execute("SELECT state FROM kill_switch WHERE singleton=1").fetchone()
            counts = {
                table: connection.execute(f"SELECT COUNT(*) AS count FROM {table}").fetchone()["count"]
                for table in ("tasks", "dependencies", "task_human_gates", "manifests", "responses", "acceptance_records", "retry_attempts", "milestone_authorities", "milestone_packages", "stop_diagnostics", "dispatch_attempts", "audit_events", "checkpoints")
            }
            checkpoint = connection.execute(
                "SELECT checkpoint_id, snapshot_hash FROM checkpoints ORDER BY created_at DESC, checkpoint_id DESC LIMIT 1"
            ).fetchone()
            previous_hash: str | None = None
            for row in connection.execute("SELECT * FROM audit_events ORDER BY event_id").fetchall():
                payload = json.loads(row["payload_json"])
                event_body = {
                    "event_type": row["event_type"],
                    "entity_type": row["entity_type"],
                    "entity_id": row["entity_id"],
                    "occurred_at": row["occurred_at"],
                    "actor_id": row["actor_id"],
                    "payload": payload,
                    "previous_hash": previous_hash,
                }
                if row["previous_hash"] != previous_hash or row["event_hash"] != _digest(event_body):
                    raise IntegrityError(f"audit chain failed at event {row['event_id']}")
                previous_hash = row["event_hash"]
            return {
                "schema_version": schema["version"],
                "kill_switch": kill["state"] if kill else "UNKNOWN",
                "counts": counts,
                "latest_checkpoint": dict(checkpoint) if checkpoint else None,
                "audit_integrity": "PASS",
            }
        finally:
            connection.close()

    @staticmethod
    def inspect_case_run_read_only(
        database_path: Path | str, *, case_id: str, tax_year: int, run_id: str
    ) -> dict[str, Any]:
        """Return an integrity-checked, scoped task projection without opening write access.

        This is an observation API only.  It never creates a task, evaluates a
        permission, changes lifecycle state, or dispatches work.
        """
        for field, value in (("case_id", case_id), ("run_id", run_id)):
            if (
                not isinstance(value, str)
                or not value
                or len(value) > 128
                or any(not character.isascii() or not (character.isalnum() or character in "-_") for character in value)
            ):
                raise ContractError(f"{field} must be a bounded ASCII identifier")
        if not case_id.startswith("TEST-"):
            raise PermissionDenied("read-only UI projection is restricted to TEST cases")
        if isinstance(tax_year, bool) or not isinstance(tax_year, int) or not 2000 <= tax_year <= 2100:
            raise ContractError("tax_year is outside the synthetic projection range")

        path = Path(database_path).resolve()
        connection = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        try:
            # One read transaction prevents an integrity-check/query TOCTOU.
            connection.execute("BEGIN")
            schema = connection.execute(
                "SELECT version FROM kernel_schema WHERE component='orchestrator'"
            ).fetchone()
            if schema is None or schema["version"] != KERNEL_SCHEMA_VERSION:
                raise IntegrityError("unsupported or missing orchestrator schema")
            previous_hash: str | None = None
            for event in connection.execute("SELECT * FROM audit_events ORDER BY event_id").fetchall():
                payload = json.loads(event["payload_json"])
                event_body = {
                    "event_type": event["event_type"], "entity_type": event["entity_type"],
                    "entity_id": event["entity_id"], "occurred_at": event["occurred_at"],
                    "actor_id": event["actor_id"], "payload": payload,
                    "previous_hash": previous_hash,
                }
                if event["previous_hash"] != previous_hash or event["event_hash"] != _digest(event_body):
                    raise IntegrityError(f"audit chain failed at event {event['event_id']}")
                previous_hash = event["event_hash"]
            kill = connection.execute("SELECT state FROM kill_switch WHERE singleton=1").fetchone()
            tasks: list[dict[str, str]] = []
            run_scopes: set[tuple[str, int]] = set()
            for row in connection.execute(
                "SELECT task_id, role_id, status, payload_json FROM tasks ORDER BY task_id"
            ).fetchall():
                try:
                    payload = json.loads(row["payload_json"])
                except (TypeError, json.JSONDecodeError) as exc:
                    raise IntegrityError("Kernel task payload is not valid JSON") from exc
                if not isinstance(payload, dict) or set(payload) != OrchestratorKernel.TASK_FIELDS:
                    raise IntegrityError("Kernel task payload schema is not canonical")
                context = payload.get("case_context")
                if context is None:
                    continue
                if not isinstance(context, dict) or set(context) != {"case_id", "tax_year", "run_id"}:
                    raise IntegrityError("Kernel case context schema is not canonical")
                if context.get("run_id") == run_id:
                    scope_case = context.get("case_id")
                    scope_year = context.get("tax_year")
                    if not isinstance(scope_case, str) or isinstance(scope_year, bool) or not isinstance(scope_year, int):
                        raise IntegrityError("Kernel case context types are invalid")
                    run_scopes.add((scope_case, scope_year))
                if context != {"case_id": case_id, "tax_year": tax_year, "run_id": run_id}:
                    continue
                if row["task_id"] != payload["task_id"] or row["role_id"] != payload["role_id"]:
                    raise IntegrityError("Kernel task identity differs from its canonical payload")
                registered = connection.execute(
                    "SELECT COUNT(*) AS count FROM audit_events WHERE event_type='TASK_REGISTERED' AND entity_type='TASK' AND entity_id=?",
                    (row["task_id"],),
                ).fetchone()["count"]
                if registered != 1:
                    raise IntegrityError("Kernel task registration audit is missing or ambiguous")
                response_rows = connection.execute(
                    "SELECT response_id, status, payload_json FROM responses WHERE task_id=? ORDER BY response_id",
                    (row["task_id"],),
                ).fetchall()
                if len(response_rows) > 1:
                    raise IntegrityError("Kernel task response is ambiguous")
                result_summary = None
                response_status = None
                if response_rows:
                    response_row = response_rows[0]
                    try:
                        response = json.loads(response_row["payload_json"])
                    except (TypeError, json.JSONDecodeError) as exc:
                        raise IntegrityError("Kernel response payload is not valid JSON") from exc
                    if (
                        not isinstance(response, dict)
                        or set(response) != OrchestratorKernel.RESPONSE_FIELDS
                        or response.get("task_id") != row["task_id"]
                        or response.get("response_id") != response_row["response_id"]
                        or response.get("status") != response_row["status"]
                    ):
                        raise IntegrityError("Kernel response lineage is not canonical")
                    response_audits = connection.execute(
                        "SELECT payload_json FROM audit_events WHERE event_type='RESPONSE_RECORDED' AND entity_type='RESPONSE' AND entity_id=?",
                        (response_row["response_id"],),
                    ).fetchall()
                    if len(response_audits) != 1:
                        raise IntegrityError("Kernel response audit is missing or ambiguous")
                    response_audit = json.loads(response_audits[0]["payload_json"])
                    if response_audit.get("response_digest") != _digest(response):
                        raise IntegrityError("Kernel response content is not bound to its audit")
                    result_summary = response["result_summary"]
                    response_status = response["status"]
                tasks.append({
                    "task_id": row["task_id"],
                    "role_id": row["role_id"],
                    "status": row["status"],
                    "response_status": response_status,
                    "result_summary": result_summary,
                })
            if run_scopes - {(case_id, tax_year)}:
                raise PermissionDenied("run identity is bound to a different case or tax year")
            if not tasks:
                raise PermissionDenied("no Kernel tasks exist for the exact requested scope")
            return {
                "schema_version": schema["version"],
                "audit_integrity": "PASS",
                "kill_switch": kill["state"] if kill else "UNKNOWN",
                "case_id": case_id,
                "tax_year": tax_year,
                "run_id": run_id,
                "tasks": tasks,
            }
        finally:
            connection.close()
