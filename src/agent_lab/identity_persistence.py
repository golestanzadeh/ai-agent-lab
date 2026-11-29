"""Kernel-authorized, tamper-evident identity and case-party persistence."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
from functools import wraps
from typing import Callable

from agent_lab.case_registry import CaseRegistry
from agent_lab.human_declared_fact import (
    FactConfirmationState, FactProvenanceKind, FactValidationStatus,
    HumanDeclaredFact, HumanFactValidationResult,
)
from agent_lab.person_entity_registry import (
    EntityRecord, PersonEntityRegistry, PersonRecord, RecordType, RegistryStatus,
)

SCHEMA_VERSION = 5
RECORD_SCHEMA_VERSION = 2
SHA_REFERENCE = re.compile(r"^sha256:[0-9a-f]{64}$")
PARTY_ROLES = frozenset({
    "PRIMARY_TAXPAYER", "SPOUSE_OR_PARTNER", "CHILD",
    "OTHER_DEPENDENT_OR_RELEVANT_PERSON", "DOCUMENT_ISSUER", "EMPLOYER",
    "INSURER", "DONATION_RECIPIENT", "SERVICE_PROVIDER", "TAX_AUTHORITY_CONTACT",
})
EXCLUSIVE_ROLES = frozenset({"PRIMARY_TAXPAYER", "SPOUSE_OR_PARTNER"})


class LogicalReconciliationRequired(PermissionError):pass


def _serialized_identity(method):
    """Bounded OS exclusion spans SQLite commit AND external anchor replacement."""
    @wraps(method)
    def wrapped(self,*args,**kwargs):
        local=self._serialization
        if getattr(local,"depth",0):return method(self,*args,**kwargs)
        path=self._path.with_suffix(self._path.suffix+".authority-lock")
        if path.is_symlink():raise PermissionError("authority lock cannot be redirected")
        stream=open(path,"a+b");acquired=False
        try:
            stream.seek(0,2)
            if stream.tell()==0:stream.write(b"0");stream.flush()
            end=time.monotonic()+5
            while not acquired:
                try:
                    stream.seek(0)
                    if os.name=="nt":
                        import msvcrt
                        msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
                    else:
                        import fcntl
                        fcntl.flock(stream.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
                    acquired=True
                except OSError:
                    if time.monotonic()>=end:raise TimeoutError("Identity authority busy; no operation admitted")
                    time.sleep(.01)
            local.depth=1
            return method(self,*args,**kwargs)
        finally:
            local.depth=0
            if acquired:
                stream.seek(0)
                if os.name=="nt":
                    import msvcrt
                    msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)
                else:
                    import fcntl
                    fcntl.flock(stream.fileno(),fcntl.LOCK_UN)
            stream.close()
    return wrapped


def _canonical(value: dict) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _legacy_digest(value: dict) -> str:
    return hashlib.sha256(_canonical(value).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class CasePartyRole:
    binding_id: str
    case_id: str
    subject_type: str
    subject_id: str
    role: str
    valid_from: date
    valid_to_exclusive: date | None
    evidence_ref: str
    authorization_ref: str


@dataclass(frozen=True, slots=True)
class SubjectFactEnvelope:
    request_id: str
    case_id: str
    tax_year: int
    subject_type: str
    subject_id: str
    semantic_key: str
    fact_artifact_ref: str
    declaration_artifact_ref: str
    confirmation_ref: str
    authorization_ref: str
    valid_from: date
    valid_to_exclusive: date
    audit_lineage: tuple[str, ...]
    revision: int = 1


@dataclass(frozen=True, slots=True)
class SubjectRelationship:
    relationship_id: str
    case_id: str
    relationship_type: str
    subject_a_id: str
    subject_b_id: str
    valid_from: date
    valid_to_exclusive: date | None
    evidence_ref: str
    authorization_ref: str
    revision: int = 1


@dataclass(frozen=True, slots=True)
class RelationshipFactEnvelope:
    request_id: str
    case_id: str
    tax_year: int
    relationship_id: str
    semantic_key: str
    fact_artifact_ref: str
    declaration_artifact_ref: str
    confirmation_ref: str
    authorization_ref: str
    valid_from: date
    valid_to_exclusive: date
    audit_lineage: tuple[str, ...]
    revision: int = 1


@dataclass(frozen=True, slots=True)
class FamilyPersonProjection:
    person: PersonRecord
    party: CasePartyRole


@dataclass(frozen=True, slots=True)
class FamilyProjection:
    people: tuple[FamilyPersonProjection,...]
    relationships: tuple[SubjectRelationship,...]


class IdentityPersistence:
    """One protected SQLite authority composed with the existing Case Registry."""

    def __init__(
        self, path: str | Path, *, cases: CaseRegistry,
        authorize: Callable[[str, str, str, str], bool] | None = None,
        evidence_resolver: Callable[[str, str, str, int, str, date, date], None],
        integrity_key: bytes,
        fault_injector: Callable[[str], None] | None = None,
        successor_id_factory: Callable[[], str] | None = None,
        continuity_keys=None,
        mutation_source=None,
    ) -> None:
        if not isinstance(integrity_key, bytes) or len(integrity_key) < 32:
            raise ValueError("a protected integrity key of at least 32 bytes is required")
        self._path = Path(path).resolve()
        self._serialization=threading.local()
        lowered = self._path.as_posix().casefold()
        if any(marker in lowered for marker in ("/onedrive/", "/google drive/", "/dropbox/")):
            raise ValueError("live SQLite database cannot be placed in a synced folder")
        self._anchor_path = self._path.with_suffix(self._path.suffix + ".audit-anchor")
        self._cases = cases
        self._authorize = authorize
        if evidence_resolver is None:
            raise ValueError("a protected evidence resolver is required")
        self._resolve_evidence = evidence_resolver
        self._key = integrity_key
        self._fault = fault_injector
        from agent_lab.identity_logical_continuity import ContinuityKeys
        if continuity_keys is not None and not isinstance(continuity_keys,ContinuityKeys):raise ValueError("typed pinned continuity keys required")
        self._continuity_keys=continuity_keys
        self._mutation_source=mutation_source
        self._mutation_time=None
        self._protocol_context=None
        self._protocol_transaction=False
        self._successor_id_factory = successor_id_factory or (
            lambda: "PERSON-SUCC-" + secrets.token_hex(16).upper()
        )
        self._db = sqlite3.connect(str(self._path))
        try:
            self._initialize_connection()
        except BaseException:
            self._db.close()
            raise

    @_serialized_identity
    def _initialize_connection(self) -> None:
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA foreign_keys=ON")
        self._db.execute("PRAGMA busy_timeout=5000")
        version = self._db.execute("PRAGMA user_version").fetchone()[0]
        created_empty = False
        if version == 0:
            tables = self._db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
            if tables:
                self._db.close()
                raise ValueError("unversioned existing database requires reviewed migration")
            self._create_schema()
            created_empty = True
            version = 3
        elif version == 1:
            self._migrate_v1()
            version = 2
        if version == 2:
            self._migrate_v2_to_v3()
            version = 3
        if version not in {3,4,SCHEMA_VERSION}:
            self._db.close()
            raise ValueError("unsupported database schema version")
        with self._db:
            self._db.execute("""
                CREATE TABLE IF NOT EXISTS case_party_role_history(
                    binding_id TEXT NOT NULL, revision INTEGER NOT NULL, payload TEXT NOT NULL,
                    digest TEXT NOT NULL, correction_evidence_ref TEXT,
                    PRIMARY KEY(binding_id,revision))
            """)
            self._db.execute("""
                CREATE TABLE IF NOT EXISTS legacy_identity_audit(
                    legacy_event_id INTEGER PRIMARY KEY, action TEXT NOT NULL, case_id TEXT,
                    subject_id TEXT NOT NULL, payload_digest TEXT NOT NULL, recorded_at TEXT NOT NULL,
                    digest TEXT NOT NULL)
            """)
            self._db.execute("""
                CREATE TABLE IF NOT EXISTS schema_migration_receipt(
                    migration_id TEXT PRIMARY KEY, from_version INTEGER NOT NULL,
                    to_version INTEGER NOT NULL, event_count INTEGER NOT NULL,
                    head_mac TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('PENDING','CONSUMED')),
                    digest TEXT NOT NULL)
            """)
            receipt_columns={row["name"] for row in self._db.execute("PRAGMA table_info(schema_migration_receipt)")}
            if "status" not in receipt_columns:
                legacy_receipts=self._db.execute("SELECT * FROM schema_migration_receipt").fetchall()
                if len(legacy_receipts) > 1:
                    raise ValueError("invalid legacy schema migration receipts")
                actual_count,actual_head=self._audit_head()
                for receipt in legacy_receipts:
                    legacy={key:receipt[key] for key in ("migration_id","from_version","to_version","event_count","head_mac")}
                    if (legacy["migration_id"] != "IDENTITY_SCHEMA_V1_TO_V2" or legacy["from_version"] != 1 or
                            legacy["to_version"] != 2 or not isinstance(legacy["event_count"],int) or legacy["event_count"] < 0 or
                            re.fullmatch(r"[0-9a-f]{64}",legacy["head_mac"]) is None or
                            legacy["event_count"] != actual_count or legacy["head_mac"] != actual_head or
                            not hmac.compare_digest(self._mac(legacy),receipt["digest"])):
                        raise ValueError("legacy schema migration receipt integrity failure")
                if self._anchor_path.exists():
                    try:
                        document=json.loads(self._anchor_path.read_text(encoding="utf-8"))
                        anchor={key:document[key] for key in ("schema_version","event_count","head_mac")}
                    except (OSError,KeyError,TypeError,ValueError,json.JSONDecodeError) as exc:
                        raise ValueError("audit anchor integrity failure") from exc
                    if (not hmac.compare_digest(self._mac(anchor),document.get("anchor_mac","")) or
                            anchor != self._anchor_payload(actual_count,actual_head)):
                        raise ValueError("audit anchor integrity failure")
                self._db.execute("ALTER TABLE schema_migration_receipt ADD COLUMN status TEXT NOT NULL DEFAULT 'CONSUMED'")
                for legacy in legacy_receipts:
                    status="PENDING" if not self._anchor_path.exists() else "CONSUMED"
                    payload={key:legacy[key] for key in ("migration_id","from_version","to_version","event_count","head_mac")}|{"status":status}
                    self._db.execute("UPDATE schema_migration_receipt SET status=?,digest=? WHERE migration_id=?",(status,self._mac(payload),legacy["migration_id"]))
        self._verify_audit_continuity(create_empty=created_empty)
        self._verify_data_integrity()
        if version==3:
            self._migrate_v3_to_v4()
            version=4
        if version==4:
            self._migrate_v4_to_v5()
        self._verify_logical_integrity()

    def _migrate_v4_to_v5(self):
        try:
            self._verify_logical_integrity()
            self._db.execute("BEGIN IMMEDIATE")
            self._db.execute("CREATE TABLE identity_mutation_record(key TEXT PRIMARY KEY,payload_json TEXT NOT NULL,digest TEXT NOT NULL)")
            count,head=self._audit_head()
            receipt=dict(migration_id="IDENTITY_SCHEMA_V4_TO_V5",from_version=4,to_version=5,event_count=count,head_mac=head,status="CONSUMED")
            self._db.execute("INSERT INTO schema_migration_receipt(migration_id,from_version,to_version,event_count,head_mac,status,digest) VALUES(?,?,?,?,?,?,?)",(*receipt.values(),self._mac(receipt)))
            self._db.execute("PRAGMA user_version=5")
            if self._fault:self._fault("MIGRATION_V4_V5:BEFORE_COMMIT")
            self._db.commit()
            if self._fault:self._fault("MIGRATION_V4_V5:AFTER_COMMIT")
        except BaseException:
            if self._db.in_transaction:self._db.rollback()
            raise

    @_serialized_identity
    def mutate_operational_identity(self,request,*,allowed_case_ids,now=None):
        from agent_lab.identity_atomic_mutation import execute
        try:
            return execute(self,request,allowed_case_ids=allowed_case_ids,now=now)
        except (ValueError,PermissionError):
            # Denials keep logical continuity unchanged and contain no supplied
            # personal values. Integrity failures remain fail-closed.
            self._commit("IDENTITY_MUTATION_DENIED",lambda:self._append_audit(
                "IDENTITY_MUTATION_DENIED",None,"REDACTED",{"reason":"REQUEST_REJECTED"}))
            raise

    def _migrate_v3_to_v4(self):
        try:
            self._db.execute("BEGIN IMMEDIATE")
            self._db.execute("""CREATE TABLE identity_logical_state(
                singleton INTEGER PRIMARY KEY CHECK(singleton=1),deployment_id TEXT NOT NULL UNIQUE,
                store_id TEXT NOT NULL UNIQUE,epoch INTEGER NOT NULL CHECK(epoch>=0),head TEXT NOT NULL,
                payload_json TEXT NOT NULL,digest TEXT NOT NULL)""")
            self._db.execute("""CREATE TABLE identity_protocol_result(
                transaction_id TEXT NOT NULL,message_type TEXT NOT NULL,payload_json TEXT NOT NULL,digest TEXT NOT NULL,
                PRIMARY KEY(transaction_id,message_type))""")
            self._db.execute("""CREATE TABLE identity_protocol_attempt(
                nonce TEXT PRIMARY KEY,transaction_id TEXT NOT NULL,request_digest TEXT NOT NULL UNIQUE,
                payload_json TEXT NOT NULL,digest TEXT NOT NULL)""")
            self._db.execute("""CREATE TABLE identity_audit_checkpoint(
                checkpoint_id TEXT PRIMARY KEY,response_digest TEXT NOT NULL UNIQUE,
                payload_json TEXT NOT NULL,digest TEXT NOT NULL)""")
            count,head=self._audit_head()
            receipt={"migration_id":"IDENTITY_SCHEMA_V3_TO_V4","from_version":3,"to_version":4,"event_count":count,"head_mac":head,"status":"CONSUMED"}
            self._db.execute("INSERT INTO schema_migration_receipt(migration_id,from_version,to_version,event_count,head_mac,status,digest) VALUES(?,?,?,?,?,?,?)",(*receipt.values(),self._mac(receipt)))
            self._db.execute("PRAGMA user_version=4")
            if self._fault:self._fault("MIGRATION_V3_V4:BEFORE_COMMIT")
            self._db.commit()
            if self._fault:self._fault("MIGRATION_V3_V4:AFTER_COMMIT")
        except BaseException:
            if self._db.in_transaction:self._db.rollback()
            raise

    def _logical_row(self):
        row=self._db.execute("SELECT * FROM identity_logical_state WHERE singleton=1").fetchone()
        if row is None:return None
        payload=json.loads(row["payload_json"])
        if not hmac.compare_digest(row["digest"],self._mac(payload)) or any(payload[name]!=row[name] for name in ("deployment_id","store_id","epoch","head")):raise ValueError("logical continuity integrity failure")
        return payload

    @_serialized_identity
    def execute_local_identity(self,request,*,allowed_case_ids,now=None,original_prepare=None):
        from agent_lab.identity_local_profile import execute
        return execute(self,request,allowed_case_ids=allowed_case_ids,now=now,original_prepare=original_prepare)

    @_serialized_identity
    def enroll_local_identity(self,kernel,**kwargs):
        from agent_lab.identity_local_profile import enroll
        return enroll(kernel,self,**kwargs)

    def _verify_logical_integrity(self):
        from agent_lab.identity_logical_continuity import H,domain_snapshot,checkpoint_identifiers,witness_commitment
        from agent_lab.ipc_operational_read import validate_response
        migration=self._db.execute("SELECT * FROM schema_migration_receipt WHERE migration_id='IDENTITY_SCHEMA_V3_TO_V4'").fetchone()
        if migration is None:raise ValueError("logical schema migration receipt missing")
        payload={name:migration[name] for name in ("migration_id","from_version","to_version","event_count","head_mac","status")}
        if not hmac.compare_digest(migration["digest"],self._mac(payload)):raise ValueError("logical migration integrity failure")
        if self._db.execute("PRAGMA user_version").fetchone()[0] == 5:
            receipt=self._db.execute("SELECT * FROM schema_migration_receipt WHERE migration_id='IDENTITY_SCHEMA_V4_TO_V5'").fetchone()
            if receipt is None:
                raise ValueError("mutation migration receipt missing")
            payload={name:receipt[name] for name in ("migration_id","from_version","to_version","event_count","head_mac","status")}
            if not hmac.compare_digest(receipt["digest"],self._mac(payload)):
                raise ValueError("mutation migration receipt integrity")
            from agent_lab.identity_atomic_mutation import verify
            verify(self)
        logical=self._logical_row()
        for table in ("identity_protocol_result","identity_protocol_attempt","identity_audit_checkpoint"):
            for row in self._db.execute("SELECT * FROM "+table):
                data=json.loads(row["payload_json"])
                if not hmac.compare_digest(row["digest"],self._mac(data)):raise ValueError("protocol row integrity failure")
        enrollment_events=[];attempt_events=[]
        for row in self._db.execute("SELECT event_payload FROM identity_audit"):
            event=json.loads(row[0])
            if event["action"]=="IDENTITY_LOGICAL_ENROLL":enrollment_events.append(event["details_digest"])
            if event["action"]=="IDENTITY_READ_COMMIT":attempt_events.append(event["details_digest"])
        if logical is None:
            if enrollment_events or any(self._db.execute("SELECT 1 FROM "+table).fetchone() for table in ("identity_protocol_attempt","identity_protocol_result","identity_audit_checkpoint")):raise ValueError("logical state deletion detected")
            return
        if enrollment_events!=[self._mac({"deployment_id":logical["deployment_id"],"store_id":logical["store_id"],"artifact_digest":logical["artifact_digest"],"genesis_head":logical["genesis_head"]})]:raise ValueError("logical enrollment audit completeness failure")
        if logical["domain_snapshot_digest"]!=H(domain_snapshot(self._db)):raise ValueError("domain changed outside logical continuity")
        expected=[];checkpoints=set();results=set()
        for row in self._db.execute("SELECT * FROM identity_protocol_attempt"):
            data=json.loads(row["payload_json"])
            if row["nonce"]!=data["request"]["kernel_proof"]["nonce"] or row["request_digest"]!=data["request"]["request_digest"] or row["transaction_id"]!=data["request"]["transaction_id"]:raise ValueError("attempt index substitution")
            expected.append(self._mac(data["audit_details"]))
            checkpoints.add(data["checkpoint_id"]);results.add((row["transaction_id"],data["request"]["message_type"]))
            request=data["request"];response=data["response"]
            validate_response(response,request)
            details={"request_digest":request["request_digest"],"nonce_commitment":H({"deployment_id":request["deployment_id"],"nonce":row["nonce"]}),"result_digest":H(response["result"]),"logical_head":response["identity_head"]}
            if data["audit_details"]!=details:raise ValueError("attempt/audit result binding failure")
            cp=self._db.execute("SELECT * FROM identity_audit_checkpoint WHERE checkpoint_id=?",(data["checkpoint_id"],)).fetchone()
            cache=self._db.execute("SELECT * FROM identity_protocol_result WHERE transaction_id=? AND message_type=?",(row["transaction_id"],request["message_type"])).fetchone()
            if cp is None or cache is None:raise ValueError("committed read result/checkpoint missing")
            cached=json.loads(cache["payload_json"])
            if cached["result"]!=response["result"]:raise ValueError("cached result substitution")
            checkpoint=json.loads(cp["payload_json"]);receipt=checkpoint["receipt"]
            cp_id,_=checkpoint_identifiers(request["deployment_id"],request["transaction_id"],request["request_digest"],response["response_digest"])
            if cp_id!=data["checkpoint_id"] or cp["response_digest"]!=response["response_digest"]:raise ValueError("checkpoint index substitution")
            receipt_expected={"profile":"identity-audit-checkpoint/1","deployment_id":request["deployment_id"],"store_id":logical["store_id"],"checkpoint_id":cp_id,"transaction_id":request["transaction_id"],"request_digest":request["request_digest"],"response_digest":response["response_digest"],"stage_content_digest":cached["stage_content_digest"],"response_outcome":response["outcome"],"logical_epoch":response["identity_epoch"],"logical_head":response["identity_head"],"audit_cut_count":response["identity_audit_count"],"audit_cut_head":response["identity_audit_head"],"backup_generation":logical["backup_generation"]}
            if receipt!=receipt_expected:raise ValueError("checkpoint receipt substitution")
            prefix=self._db.execute("SELECT event_mac FROM identity_audit WHERE event_id=?",(int(receipt["audit_cut_count"]),)).fetchone()
            if prefix is None or "sha256:"+prefix[0]!=receipt["audit_cut_head"]:raise ValueError("checkpoint audit prefix unavailable")
            if checkpoint["composite"]!=witness_commitment(deployment_id=request["deployment_id"],logical_epoch=response["identity_epoch"],logical_head=response["identity_head"],audit_cut_count=response["identity_audit_count"],audit_cut_head=response["identity_audit_head"]):raise ValueError("checkpoint composite mismatch")
        if sorted(expected)!=sorted(attempt_events):raise ValueError("proof attempt deletion detected")
        actual_cp={row[0] for row in self._db.execute("SELECT checkpoint_id FROM identity_audit_checkpoint")}
        actual_results={tuple(row) for row in self._db.execute("SELECT transaction_id,message_type FROM identity_protocol_result")}
        if checkpoints!=actual_cp or results!=actual_results:raise ValueError("protocol result/checkpoint completeness failure")

    @_serialized_identity
    def enroll_logical_identity(self,artifact,*,now=None):
        """Explicit signed enrollment; never called by constructors or UI activation."""
        from agent_lab.identity_logical_continuity import H,verify_enrollment,genesis_preimage,domain_snapshot,case_manifest
        keys=self._continuity_keys
        if keys is None:raise PermissionError("pinned Owner/Kernel key custody configuration missing")
        now=now or datetime.now(timezone.utc)
        artifact_digest=verify_enrollment(artifact,keys.owner_public_key,keys.owner_key_id,now)
        self._verify_audit_continuity();self._verify_data_integrity();self._verify_logical_integrity()
        old=self._logical_row()
        if old is not None:
            if old["artifact_digest"]!=artifact_digest:raise PermissionError("deployment/store already enrolled")
            return old
        self._db.execute("BEGIN IMMEDIATE")
        try:
            count,head=self._audit_head()
            if (artifact["domain_snapshot_digest"]!=H(domain_snapshot(self._db)) or artifact["case_manifest_digest"]!=H(case_manifest(self._cases.all_records())) or artifact["enrollment_audit_count"]!=str(count) or artifact["enrollment_audit_head"]!="sha256:"+head):raise PermissionError("signed enrollment snapshot/audit/registry mismatch")
            genesis=genesis_preimage(artifact);genesis_head=H(genesis)
            payload={"deployment_id":artifact["deployment_id"],"store_id":artifact["store_id"],"epoch":0,"head":genesis_head,"genesis_head":genesis_head,"genesis":genesis,"artifact":artifact,"artifact_digest":artifact_digest,"domain_snapshot_digest":artifact["domain_snapshot_digest"],"backup_generation":artifact["backup_generation"],"enrolled_at":now.isoformat()}
            self._db.execute("INSERT INTO identity_logical_state VALUES(1,?,?,?,?,?,?)",(payload["deployment_id"],payload["store_id"],0,genesis_head,_canonical(payload),self._mac(payload)))
            self._append_audit("IDENTITY_LOGICAL_ENROLL",None,"REDACTED",{"deployment_id":payload["deployment_id"],"store_id":payload["store_id"],"artifact_digest":artifact_digest,"genesis_head":genesis_head})
            if self._fault:self._fault("LOGICAL_ENROLL:BEFORE_COMMIT")
            self._db.commit()
            if self._fault:self._fault("LOGICAL_ENROLL:AFTER_COMMIT")
            self._sync_anchor();return payload
        except BaseException:
            if self._db.in_transaction:self._db.rollback()
            raise

    def _mac(self, value: dict | str) -> str:
        raw = value if isinstance(value, str) else _canonical(value)
        return hmac.new(self._key, raw.encode(), hashlib.sha256).hexdigest()

    def _create_schema(self) -> None:
        with self._db:
            self._create_schema_objects()
            self._create_v3_schema_objects()
            self._db.execute("PRAGMA user_version=3")

    def _create_v3_schema_objects(self) -> None:
        self._db.execute("""CREATE TABLE successor_identity_allocation(
            request_id TEXT PRIMARY KEY, case_id TEXT NOT NULL, person_id TEXT NOT NULL UNIQUE,
            declaration_ref TEXT NOT NULL, authorization_ref TEXT NOT NULL,
            created_at TEXT NOT NULL, digest TEXT NOT NULL)""")
        self._db.execute("""CREATE TABLE legacy_identity_reference(
            legacy_reference TEXT PRIMARY KEY, case_id TEXT NOT NULL,
            mapped_subject_id TEXT, status TEXT NOT NULL CHECK(status='PRESERVED_UNMAPPED'),
            evidence_ref TEXT NOT NULL, authorization_ref TEXT NOT NULL,
            created_at TEXT NOT NULL, digest TEXT NOT NULL,
            CHECK(mapped_subject_id IS NULL))""")
        self._db.execute("""CREATE TABLE subject_relationship(
            relationship_id TEXT PRIMARY KEY, case_id TEXT NOT NULL,
            relationship_type TEXT NOT NULL CHECK(relationship_type='MARRIAGE'),
            subject_a_id TEXT NOT NULL REFERENCES identity_record(identity_id),
            subject_b_id TEXT NOT NULL REFERENCES identity_record(identity_id),
            valid_from TEXT NOT NULL, valid_to_exclusive TEXT,
            evidence_ref TEXT NOT NULL, authorization_ref TEXT NOT NULL,
            revision INTEGER NOT NULL CHECK(revision>=1), digest TEXT NOT NULL,
            CHECK(subject_a_id < subject_b_id))""")
        self._db.execute("""CREATE TABLE relationship_fact_binding(
            request_id TEXT PRIMARY KEY, case_id TEXT NOT NULL, tax_year INTEGER NOT NULL,
            relationship_id TEXT NOT NULL REFERENCES subject_relationship(relationship_id),
            semantic_key TEXT NOT NULL, fact_payload TEXT NOT NULL,
            fact_artifact_ref TEXT NOT NULL, declaration_artifact_ref TEXT NOT NULL,
            confirmation_ref TEXT NOT NULL, authorization_ref TEXT NOT NULL,
            valid_from TEXT NOT NULL, valid_to_exclusive TEXT NOT NULL,
            audit_lineage TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>=1),
            digest TEXT NOT NULL)""")
        self._db.execute("CREATE INDEX idx_relationship_scope ON subject_relationship(case_id,subject_a_id,subject_b_id)")
        self._db.execute("CREATE INDEX idx_relationship_fact_scope ON relationship_fact_binding(case_id,tax_year,relationship_id)")

    def _migrate_v2_to_v3(self) -> None:
        try:
            self._db.execute("BEGIN IMMEDIATE")
            self._create_v3_schema_objects()
            self._db.execute("PRAGMA user_version=3")
            self._db.commit()
        except Exception:
            if self._db.in_transaction: self._db.rollback()
            self._db.close(); raise

    def _create_schema_objects(self, *, include_indexes: bool = True) -> None:
        statements = (
                """
                CREATE TABLE identity_record(
                    identity_id TEXT PRIMARY KEY, record_type TEXT NOT NULL CHECK(record_type IN ('PERSON','ENTITY')),
                    payload TEXT NOT NULL, digest TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>=1),
                    schema_version INTEGER NOT NULL CHECK(schema_version=2))""",
                """
                CREATE TABLE identity_history(
                    identity_id TEXT NOT NULL, revision INTEGER NOT NULL, payload TEXT NOT NULL,
                    digest TEXT NOT NULL, PRIMARY KEY(identity_id,revision))""",
                """
                CREATE TABLE case_party_role(
                    binding_id TEXT PRIMARY KEY, case_id TEXT NOT NULL,
                    subject_type TEXT NOT NULL CHECK(subject_type IN ('PERSON','ENTITY')),
                    subject_id TEXT NOT NULL REFERENCES identity_record(identity_id), role TEXT NOT NULL,
                    valid_from TEXT NOT NULL, valid_to_exclusive TEXT, evidence_ref TEXT NOT NULL,
                    authorization_ref TEXT NOT NULL, digest TEXT NOT NULL,
                    revision INTEGER NOT NULL CHECK(revision>=1), schema_version INTEGER NOT NULL CHECK(schema_version=2))""",
                """
                CREATE TABLE case_party_role_history(
                    binding_id TEXT NOT NULL, revision INTEGER NOT NULL, payload TEXT NOT NULL,
                    digest TEXT NOT NULL, correction_evidence_ref TEXT,
                    PRIMARY KEY(binding_id,revision))""",
                """
                CREATE TABLE legacy_identity_audit(
                    legacy_event_id INTEGER PRIMARY KEY, action TEXT NOT NULL, case_id TEXT,
                    subject_id TEXT NOT NULL, payload_digest TEXT NOT NULL, recorded_at TEXT NOT NULL,
                    digest TEXT NOT NULL)""",
                """
                CREATE TABLE schema_migration_receipt(
                    migration_id TEXT PRIMARY KEY, from_version INTEGER NOT NULL,
                    to_version INTEGER NOT NULL, event_count INTEGER NOT NULL,
                    head_mac TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('PENDING','CONSUMED')),
                    digest TEXT NOT NULL)""",
                """
                CREATE TABLE subject_fact_binding(
                    request_id TEXT PRIMARY KEY, case_id TEXT NOT NULL, tax_year INTEGER NOT NULL,
                    subject_type TEXT NOT NULL CHECK(subject_type IN ('PERSON','ENTITY')),
                    subject_id TEXT NOT NULL REFERENCES identity_record(identity_id), semantic_key TEXT NOT NULL,
                    fact_payload TEXT NOT NULL, fact_artifact_ref TEXT NOT NULL,
                    declaration_artifact_ref TEXT NOT NULL, confirmation_ref TEXT NOT NULL,
                    authorization_ref TEXT NOT NULL, valid_from TEXT NOT NULL, valid_to_exclusive TEXT NOT NULL,
                    audit_lineage TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>=1),
                    digest TEXT NOT NULL, schema_version INTEGER NOT NULL CHECK(schema_version=2))""",
                """
                CREATE TABLE identity_audit(
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT, event_payload TEXT NOT NULL,
                    previous_mac TEXT NOT NULL, event_mac TEXT NOT NULL, recorded_at TEXT NOT NULL)""",
        )
        for statement in statements:
            self._db.execute(statement)
        if include_indexes:
            self._db.execute("CREATE INDEX idx_case_party_scope ON case_party_role(case_id,role,valid_from,valid_to_exclusive)")
            self._db.execute("CREATE INDEX idx_subject_fact_scope ON subject_fact_binding(case_id,tax_year,subject_id)")

    def _migrate_v1(self) -> None:
        fact_count = self._db.execute("SELECT count(*) FROM subject_fact_binding").fetchone()[0]
        if fact_count:
            self._db.close()
            raise ValueError("v1 fact bindings require reviewed lineage migration")
        identities = list(self._db.execute("SELECT * FROM identity_record"))
        roles = list(self._db.execute("SELECT * FROM case_party_role"))
        audits = list(self._db.execute("SELECT * FROM identity_audit ORDER BY event_id"))
        for row in identities:
            payload = json.loads(row["payload"])
            if _legacy_digest(payload) != row["digest"]:
                self._db.close(); raise ValueError("v1 identity integrity failure")
        for row in roles:
            payload = {key: row[key] for key in (
                "binding_id", "case_id", "subject_type", "subject_id", "role", "valid_from",
                "valid_to_exclusive", "evidence_ref", "authorization_ref")}
            if _legacy_digest(payload) != row["digest"]:
                self._db.close(); raise ValueError("v1 role integrity failure")
        try:
            self._db.execute("BEGIN IMMEDIATE")
            if self._fault: self._fault("MIGRATION_V1_V2:AFTER_BEGIN")
            for table in ("subject_fact_binding", "identity_audit", "case_party_role", "identity_record"):
                self._db.execute(f"ALTER TABLE {table} RENAME TO {table}_v1")
            if self._fault: self._fault("MIGRATION_V1_V2:AFTER_RENAME")
            self._create_schema_objects(include_indexes=False)
            if self._fault: self._fault("MIGRATION_V1_V2:AFTER_SCHEMA")
            for row in identities:
                payload = json.loads(row["payload"]); digest = self._mac(payload)
                self._db.execute("INSERT INTO identity_record VALUES(?,?,?,?,?,2)", (row["identity_id"],row["record_type"],row["payload"],digest,1))
                self._db.execute("INSERT INTO identity_history VALUES(?,?,?,?)", (row["identity_id"],1,row["payload"],digest))
            for row in roles:
                payload = {key: row[key] for key in ("binding_id","case_id","subject_type","subject_id","role","valid_from","valid_to_exclusive","evidence_ref","authorization_ref")}
                self._db.execute("INSERT INTO case_party_role VALUES(?,?,?,?,?,?,?,?,?,?,?,2)", (*payload.values(),self._mac(payload),1))
            for row in audits:
                legacy={"legacy_event_id":row["event_id"],"action":row["action"],"case_id":row["case_id"],"subject_id":row["subject_id"],"payload_digest":row["payload_digest"],"recorded_at":row["recorded_at"]}
                legacy_digest=self._mac(legacy)
                self._db.execute("INSERT INTO legacy_identity_audit VALUES(?,?,?,?,?,?,?)",(*legacy.values(),legacy_digest))
                self._append_audit("LEGACY_V1_EVENT", row["case_id"], row["subject_id"], {"legacy_event_id":row["event_id"],"legacy_record_digest":legacy_digest})
            if self._fault: self._fault("MIGRATION_V1_V2:AFTER_COPY")
            for table in ("subject_fact_binding_v1", "identity_audit_v1", "case_party_role_v1", "identity_record_v1"):
                self._db.execute(f"DROP TABLE {table}")
            self._db.execute("CREATE INDEX idx_case_party_scope ON case_party_role(case_id,role,valid_from,valid_to_exclusive)")
            self._db.execute("CREATE INDEX idx_subject_fact_scope ON subject_fact_binding(case_id,tax_year,subject_id)")
            count,head=self._audit_head()
            receipt={"migration_id":"IDENTITY_SCHEMA_V1_TO_V2","from_version":1,"to_version":2,"event_count":count,"head_mac":head,"status":"PENDING"}
            self._db.execute("INSERT INTO schema_migration_receipt VALUES(?,?,?,?,?,?,?)",(*receipt.values(),self._mac(receipt)))
            self._db.execute("PRAGMA user_version=2")
            if self._fault: self._fault("MIGRATION_V1_V2:BEFORE_COMMIT")
            self._db.commit()
        except Exception:
            if self._db.in_transaction:
                self._db.rollback()
            self._db.close()
            raise
        if self._fault: self._fault("MIGRATION_V1_V2:AFTER_DATABASE_COMMIT")
        self._sync_anchor()
        self._consume_migration_receipt()
        if self._fault: self._fault("MIGRATION_V1_V2:AFTER_COMMIT")

    def _anchor_payload(self, count: int, head: str) -> dict:
        return {"schema_version":1,"event_count":count,"head_mac":head}

    def _write_anchor(self, count: int, head: str) -> None:
        payload = self._anchor_payload(count, head)
        document = {**payload, "anchor_mac": self._mac(payload)}
        temp = self._anchor_path.with_suffix(self._anchor_path.suffix + ".tmp")
        temp.write_text(_canonical(document), encoding="utf-8")
        os.replace(temp, self._anchor_path)

    def _audit_head(self) -> tuple[int, str]:
        rows = self._db.execute("SELECT * FROM identity_audit ORDER BY event_id").fetchall()
        previous = "0" * 64
        expected_id = 1
        for row in rows:
            if row["event_id"] != expected_id or row["previous_mac"] != previous:
                raise ValueError("audit continuity failure")
            content = {"event_id":row["event_id"],"event_payload":row["event_payload"],"previous_mac":previous,"recorded_at":row["recorded_at"]}
            if not hmac.compare_digest(self._mac(content), row["event_mac"]):
                raise ValueError("audit integrity failure")
            previous = row["event_mac"]; expected_id += 1
        return len(rows), previous

    def _verify_audit_continuity(self, *, create_empty: bool = False) -> None:
        count, head = self._audit_head()
        if not self._anchor_path.exists():
            if create_empty and count == 0:
                self._write_anchor(0, head); return
            receipt=self._db.execute("SELECT * FROM schema_migration_receipt WHERE migration_id='IDENTITY_SCHEMA_V1_TO_V2'").fetchone()
            if receipt is not None:
                payload={key:receipt[key] for key in ("migration_id","from_version","to_version","event_count","head_mac","status")}
                if payload["status"]=="PENDING" and hmac.compare_digest(self._mac(payload),receipt["digest"]) and payload["event_count"]==count and payload["head_mac"]==head:
                    self._write_anchor(count,head); self._consume_migration_receipt(); return
            raise ValueError("audit anchor missing")
        document = json.loads(self._anchor_path.read_text(encoding="utf-8"))
        payload = {key:document[key] for key in ("schema_version","event_count","head_mac")}
        if not hmac.compare_digest(self._mac(payload), document.get("anchor_mac", "")):
            raise ValueError("audit anchor integrity failure")
        if payload != self._anchor_payload(count, head):
            if self._db.execute("PRAGMA user_version").fetchone()[0] == 5:
                from agent_lab.identity_atomic_mutation import recover_anchor
                if recover_anchor(self,payload):return
            raise ValueError("audit anchor continuity failure")
        self._consume_migration_receipt()

    def _consume_migration_receipt(self) -> None:
        receipt=self._db.execute("SELECT * FROM schema_migration_receipt WHERE migration_id='IDENTITY_SCHEMA_V1_TO_V2'").fetchone()
        if receipt is None or receipt["status"]=="CONSUMED":
            return
        pending={key:receipt[key] for key in ("migration_id","from_version","to_version","event_count","head_mac","status")}
        if not hmac.compare_digest(self._mac(pending),receipt["digest"]):
            raise ValueError("schema migration receipt integrity failure")
        consumed={**pending,"status":"CONSUMED"}
        with self._db:
            self._db.execute("UPDATE schema_migration_receipt SET status='CONSUMED',digest=? WHERE migration_id=? AND status='PENDING'",(self._mac(consumed),receipt["migration_id"]))

    def _sync_anchor(self) -> None:
        count, head = self._audit_head()
        self._write_anchor(count, head)

    def _verify_data_integrity(self) -> None:
        from agent_lab.identity_owner_source import verify_storage
        verify_storage(self)
        for row in self._db.execute("SELECT * FROM identity_record"):
            payload = json.loads(row["payload"])
            if row["schema_version"] != 2 or payload.get("identity_id") != row["identity_id"] or not hmac.compare_digest(self._mac(payload), row["digest"]):
                raise ValueError("identity integrity failure")
        for row in self._db.execute("SELECT * FROM identity_history"):
            payload=json.loads(row["payload"])
            if payload.get("identity_id") != row["identity_id"] or not hmac.compare_digest(self._mac(payload),row["digest"]):
                raise ValueError("identity history integrity failure")
        for row in self._db.execute("SELECT * FROM case_party_role"):
            payload = {key:row[key] for key in ("binding_id","case_id","subject_type","subject_id","role","valid_from","valid_to_exclusive","evidence_ref","authorization_ref")}
            if row["schema_version"] != 2 or not hmac.compare_digest(self._mac(payload), row["digest"]):
                raise ValueError("party binding integrity failure")
        history_by_binding: dict[str, list[sqlite3.Row]] = {}
        for row in self._db.execute("SELECT * FROM case_party_role_history ORDER BY binding_id,revision"):
            payload=json.loads(row["payload"])
            if payload.get("binding_id") != row["binding_id"] or payload.get("revision") != row["revision"] or payload.get("correction_evidence_ref") != row["correction_evidence_ref"] or not hmac.compare_digest(self._mac(payload),row["digest"]):
                raise ValueError("party binding history integrity failure")
            history_by_binding.setdefault(row["binding_id"],[]).append(row)
        current_roles={row["binding_id"]:row for row in self._db.execute("SELECT * FROM case_party_role")}
        if set(history_by_binding)-set(current_roles):
            raise ValueError("orphaned party binding history")
        for binding_id,row in current_roles.items():
            revision=row["revision"]; history=history_by_binding.get(binding_id,[])
            if revision > 1:
                if [item["revision"] for item in history] != list(range(1,revision+1)):
                    raise ValueError("party binding history continuity failure")
                latest=json.loads(history[-1]["payload"])
                current={key:row[key] for key in ("binding_id","case_id","subject_type","subject_id","role","valid_from","valid_to_exclusive","evidence_ref","authorization_ref")}
                if any(latest.get(key) != value for key,value in current.items()):
                    raise ValueError("party binding current/history mismatch")
            elif history:
                raise ValueError("unexpected party binding history")
        for row in self._db.execute("SELECT * FROM legacy_identity_audit"):
            payload={key:row[key] for key in ("legacy_event_id","action","case_id","subject_id","payload_digest","recorded_at")}
            if not hmac.compare_digest(self._mac(payload),row["digest"]):
                raise ValueError("legacy audit integrity failure")
        for row in self._db.execute("SELECT * FROM schema_migration_receipt"):
            payload={key:row[key] for key in ("migration_id","from_version","to_version","event_count","head_mac","status")}
            if not hmac.compare_digest(self._mac(payload),row["digest"]):
                raise ValueError("schema migration receipt integrity failure")
        for row in self._db.execute("SELECT * FROM subject_fact_binding"):
            fact_payload=json.loads(row["fact_payload"]); lineage=tuple(json.loads(row["audit_lineage"])["items"])
            env=SubjectFactEnvelope(row["request_id"],row["case_id"],row["tax_year"],row["subject_type"],row["subject_id"],row["semantic_key"],row["fact_artifact_ref"],row["declaration_artifact_ref"],row["confirmation_ref"],row["authorization_ref"],date.fromisoformat(row["valid_from"]),date.fromisoformat(row["valid_to_exclusive"]),lineage,row["revision"])
            payload={**asdict(env),"valid_from":env.valid_from.isoformat(),"valid_to_exclusive":env.valid_to_exclusive.isoformat(),"audit_lineage":list(lineage),"fact_payload":fact_payload}
            if row["schema_version"] != 2 or not hmac.compare_digest(self._mac(payload), row["digest"]):
                raise ValueError("fact lineage integrity failure")
        for row in self._db.execute("SELECT * FROM successor_identity_allocation"):
            payload={key:row[key] for key in ("request_id","case_id","person_id","declaration_ref","authorization_ref","created_at")}
            if not hmac.compare_digest(self._mac(payload),row["digest"]): raise ValueError("successor identity allocation integrity failure")
        for row in self._db.execute("SELECT * FROM legacy_identity_reference"):
            payload={key:row[key] for key in ("legacy_reference","case_id","mapped_subject_id","status","evidence_ref","authorization_ref","created_at")}
            if row["mapped_subject_id"] is not None or row["status"]!="PRESERVED_UNMAPPED" or not hmac.compare_digest(self._mac(payload),row["digest"]): raise ValueError("legacy identity reference integrity failure")
        for row in self._db.execute("SELECT * FROM subject_relationship"):
            payload={key:row[key] for key in ("relationship_id","case_id","relationship_type","subject_a_id","subject_b_id","valid_from","valid_to_exclusive","evidence_ref","authorization_ref","revision")}
            if row["subject_a_id"]>=row["subject_b_id"] or not hmac.compare_digest(self._mac(payload),row["digest"]): raise ValueError("subject relationship integrity failure")
        for row in self._db.execute("SELECT * FROM relationship_fact_binding"):
            fact_payload=json.loads(row["fact_payload"]); lineage=tuple(json.loads(row["audit_lineage"])["items"])
            env=RelationshipFactEnvelope(row["request_id"],row["case_id"],row["tax_year"],row["relationship_id"],row["semantic_key"],row["fact_artifact_ref"],row["declaration_artifact_ref"],row["confirmation_ref"],row["authorization_ref"],date.fromisoformat(row["valid_from"]),date.fromisoformat(row["valid_to_exclusive"]),lineage,row["revision"])
            payload={**asdict(env),"valid_from":env.valid_from.isoformat(),"valid_to_exclusive":env.valid_to_exclusive.isoformat(),"audit_lineage":list(lineage),"fact_payload":fact_payload}
            if not hmac.compare_digest(self._mac(payload),row["digest"]): raise ValueError("relationship fact integrity failure")
        self._verify_v3_completeness()

    def _verify_v3_completeness(self) -> None:
        """Every immutable v3 authority row must have exactly one anchored event."""
        expected={action:[] for action in (
            "SUCCESSOR_IDENTITY_ALLOCATE","LEGACY_REFERENCE_PRESERVE",
            "SUBJECT_RELATIONSHIP_BIND","RELATIONSHIP_FACT_BIND",
        )}
        for row in self._db.execute("SELECT * FROM successor_identity_allocation"):
            identity=self._db.execute("SELECT 1 FROM identity_record WHERE identity_id=? AND record_type='PERSON'",(row["person_id"],)).fetchone()
            if identity is None: raise ValueError("successor identity completeness failure")
            expected["SUCCESSOR_IDENTITY_ALLOCATE"].append((row["case_id"],row["person_id"],self._mac({"request_id":row["request_id"],"declaration_ref":row["declaration_ref"]})))
        for row in self._db.execute("SELECT * FROM legacy_identity_reference"):
            expected["LEGACY_REFERENCE_PRESERVE"].append((row["case_id"],"UNMAPPED",self._mac({"legacy_reference_digest":self._mac(row["legacy_reference"])})))
        for row in self._db.execute("SELECT * FROM subject_relationship"):
            original=row['digest']
            if row['revision']>1:
                from agent_lab.identity_atomic_mutation import load
                changes=[]
                for txrow in self._db.execute("SELECT key FROM identity_mutation_record WHERE key LIKE 'TX:%'"):
                    tx=load(self,txrow[0])
                    if tx.get('profile')=='B2_LOCAL_ONLY_V1' and tx.get('state') in {'LOCAL_COMMITTED','LOCAL_FINAL'} and tx.get('object_id')==row['relationship_id'] and 'relationship_transition' in tx:
                        changes.append(tx)
                changes.sort(key=lambda tx:tx['relationship_transition']['revision'])
                if [tx['relationship_transition']['revision'] for tx in changes]!=list(range(2,row['revision']+1)):raise ValueError('B2 relationship correction history missing')
                original=changes[0]['prior_relationship']['digest'];prior=original
                for tx in changes:
                    change=tx['relationship_transition']
                    if change['prior_digest']!=prior:raise ValueError('B2 relationship correction chain')
                    prior=change['next_digest']
                    expected.setdefault('B2_RELATIONSHIP_CORRECT',[]).append((row['case_id'],row['relationship_id'],self._mac(change)))
                if prior!=row['digest']:raise ValueError('B2 relationship latest revision mismatch')
            expected["SUBJECT_RELATIONSHIP_BIND"].append((row["case_id"],row["relationship_id"],self._mac({"digest":original})))
        for row in self._db.execute("SELECT * FROM relationship_fact_binding"):
            expected["RELATIONSHIP_FACT_BIND"].append((row["case_id"],row["relationship_id"],self._mac({"digest":row["digest"]})))
        observed={action:[] for action in expected}
        for row in self._db.execute("SELECT event_payload FROM identity_audit ORDER BY event_id"):
            event=json.loads(row["event_payload"])
            if event["action"] in observed:
                observed[event["action"]].append((event["case_id"],event["subject_id"],event["details_digest"]))
        for action in expected:
            if sorted(expected[action])!=sorted(observed[action]):
                raise ValueError("identity v3 authority completeness failure: "+action)

    def _append_audit(self, action: str, case_id: str | None, subject_id: str, details: dict) -> None:
        last = self._db.execute("SELECT event_id,event_mac FROM identity_audit ORDER BY event_id DESC LIMIT 1").fetchone()
        event_id = 1 if last is None else last["event_id"] + 1
        previous = "0" * 64 if last is None else last["event_mac"]
        recorded = datetime.now(timezone.utc).isoformat()
        payload = _canonical({"action":action,"case_id":case_id,"subject_id":subject_id,"details_digest":self._mac(details)})
        content = {"event_id":event_id,"event_payload":payload,"previous_mac":previous,"recorded_at":recorded}
        self._db.execute("INSERT INTO identity_audit VALUES(?,?,?,?,?)", (event_id,payload,previous,self._mac(content),recorded))

    @_serialized_identity
    def _commit(self, stage: str, operation: Callable[[], None]) -> None:
        if self._protocol_transaction:
            operation()
            return
        self._verify_audit_continuity()
        from agent_lab.identity_logical_continuity import H,domain_snapshot
        logical=self._logical_row()
        with self._db:
            operation()
            if logical is not None and H(domain_snapshot(self._db))!=logical["domain_snapshot_digest"]:
                raise PermissionError("enrolled domain mutation requires verified operational transaction")
            if self._fault:
                self._fault(stage + ":BEFORE_COMMIT")
        if self._fault:
            self._fault(stage + ":AFTER_COMMIT")
        self._sync_anchor()

    def _failure(self, action: str, case_id: str | None, reason: str, *, permission: bool) -> None:
        def op(): self._append_audit(action, case_id, "REDACTED", {"reason":reason})
        self._commit(action, op)
        raise (PermissionError if permission else ValueError)(reason)

    def _check_access(self, action: str, case_id: str, authorization_ref: str) -> None:
        case = self._cases.get(case_id)
        if self._protocol_context is not None:
            request=self._protocol_context
            allowed_action={"READ_CASE_IDENTITY":{"read_party"},"LIST_PARTIES":{"read_party"},"READ_FACTS":{"read_party","read_fact"},"LIST_RELATIONSHIPS":{"read_party"},"READ_FAMILY":{"read_party"},"REGISTER_IDENTITY":{"register_identity"},"UPDATE_IDENTITY_STATUS":{"update_identity"},"BIND_PARTY":{"bind_party"},"CORRECT_PARTY_ROLE":{"update_identity","bind_party"},"BIND_FACT":{"bind_fact","read_party"},"CORRECT_PERSON":{"update_identity","read_party"}}.get(request["domain_operation"],set())
            if request.get('contract')=='oi0002.kernel-identity-local/2.0' and request['domain_operation'] in {'BIND_RELATIONSHIP','CORRECT_RELATIONSHIP','PRIMARY_ASSOCIATION'}:
                allowed_action={'read_party','bind_party','update_identity'}
            if case is not None and action in allowed_action and case_id==request["case_id"] and str(case.tax_period.year)==request["tax_year"] and authorization_ref==request["authorization_references"][0]:return
            raise PermissionError("signed read context cannot authorize this action/scope")
        if case is None or not authorization_ref or self._authorize is None:
            self._failure("SECURITY_DENIED", case_id, "case authorization unavailable", permission=True)
        try:
            allowed = self._authorize(action, case_id, case.storage_scope_reference.root_id, authorization_ref) is True
        except Exception:
            allowed = False
        if not allowed:
            self._failure("SECURITY_DENIED", case_id, "case authorization denied", permission=True)

    @_serialized_identity
    def read_operational_identity(self,request,*,allowed_case_ids,now=None):
        """Execute an authenticated 1.1 read atomically; result is not Witness-final."""
        from dataclasses import asdict
        from enum import Enum
        from agent_lab.ipc_operational_read import validate_request,validate_response
        from agent_lab.identity_logical_continuity import H,C,checkpoint_identifiers,witness_commitment
        keys=self._continuity_keys
        if keys is None:raise PermissionError("pinned Kernel/Owner custody bindings unavailable")
        now=now or datetime.now(timezone.utc)
        if now.tzinfo is None:raise ValueError("aware verification time required")
        scope_names="deployment_id case_id tax_year run_id task_id manifest_id actor_instance_id role_id".split()
        scope={name:request[name] for name in scope_names}
        bootstrap=request.get("message_type")=="GET_ENROLLMENT_STATUS"
        local=self._logical_row()
        if local is None:raise PermissionError("Identity authority has no accepted enrollment")
        if bootstrap:
            from agent_lab.identity_logical_continuity import verify_enrollment
            verify_enrollment(local["artifact"],keys.owner_public_key,keys.owner_key_id,now)
        validate_request(request,keys.kernel_public_key,expected_scope=scope,now=now.astimezone(timezone.utc).replace(tzinfo=None),expected_key_id=keys.kernel_key_id,expected_contract="oi0002.kernel-identity-c09/1.1",bootstrap_artifact=local["artifact"] if bootstrap else None)
        case=self._cases.get(request["case_id"])
        if not bootstrap and (not isinstance(allowed_case_ids,frozenset) or case is None or request["case_id"] not in allowed_case_ids or str(case.tax_period.year)!=request["tax_year"] or len(request["authorization_references"])!=1):raise PermissionError("exact configured case/year/authorization scope required")
        self._verify_audit_continuity();self._verify_data_integrity();self._verify_logical_integrity()
        from copy import deepcopy
        stable=deepcopy(request)
        for name in ("request_digest","kernel_proof","expires_at"):stable.pop(name)
        stage_digest=H(stable)
        self._db.execute("BEGIN IMMEDIATE")
        try:
            logical=self._logical_row()
            if logical is None or logical["deployment_id"]!=request["deployment_id"] or str(logical["epoch"])!=request["expected_epoch"] or logical["head"]!=request["expected_head"]:raise PermissionError("missing/stale logical continuity")
            projection=request["kernel_proof"]["kernel_projection"]
            prefix_count=int(projection["witnessed_audit_count"])
            prefix=self._db.execute("SELECT event_mac FROM identity_audit WHERE event_id=?",(prefix_count,)).fetchone() if prefix_count else None
            prefix_head="sha256:"+(prefix[0] if prefix is not None else "0"*64)
            if (prefix_count and prefix is None) or prefix_head!=projection["witnessed_audit_head"]:raise LogicalReconciliationRequired("witnessed audit prefix missing or divergent")
            nonce=request["kernel_proof"]["nonce"]
            from agent_lab.identity_atomic_mutation import load
            if load(self,"NONCE:"+nonce) is not None or load(self,"TX:"+request["transaction_id"]) is not None:
                raise PermissionError("mutation/read attempt namespace conflict")
            if self._db.execute("SELECT 1 FROM identity_protocol_attempt WHERE nonce=?",(nonce,)).fetchone():raise PermissionError("proof nonce already consumed")
            cached=self._db.execute("SELECT * FROM identity_protocol_result WHERE transaction_id=? AND message_type=?",(request["transaction_id"],request["message_type"])).fetchone()
            recovery=projection["recovery_request_digest"]
            if recovery:
                prior=self._db.execute("SELECT transaction_id FROM identity_protocol_attempt WHERE request_digest=?",(recovery,)).fetchone()
                if cached is None or prior is None or prior[0]!=request["transaction_id"]:raise LogicalReconciliationRequired("original committed result unavailable; no reexecution")
            elif cached is not None:raise LogicalReconciliationRequired("fresh proof omitted original dispatched digest")
            self._protocol_transaction=True;self._protocol_context=request
            if cached:
                original=json.loads(cached["payload_json"])
                if original["stage_content_digest"]!=stage_digest or original["original_request_digest"]!=recovery:raise LogicalReconciliationRequired("read recovery content/original digest mismatch")
                result=original["result"]
                # Revalidate current lifecycle/evidence even for stored snapshot reuse.
                if not bootstrap:self._revalidate_read_snapshot(request,result)
            else:
                values=() if bootstrap else self._read_protocol_domain(request)
                def encode(value):
                    if value is None:return ""
                    if isinstance(value,Enum):return value.value
                    if isinstance(value,datetime):return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
                    if isinstance(value,date):return value.isoformat()
                    if type(value) is int:return str(value)
                    if isinstance(value,dict):return {k:encode(v) for k,v in value.items()}
                    if isinstance(value,(tuple,list)):return [encode(v) for v in value]
                    return value
                result={name:request[name] for name in ("case_id","tax_year","run_id","domain_operation")}|{"items":[encode(asdict(value)) for value in values]}
                if bootstrap:result={"enrollment_id":logical["artifact"]["enrollment_id"],"store_id":logical["store_id"],"owner_authorization_digest":logical["artifact_digest"],"domain_snapshot_digest":logical["domain_snapshot_digest"],"genesis_head":logical["genesis_head"]}
                original={"stage_content_digest":stage_digest,"original_request_digest":request["request_digest"],"result":result}
                self._db.execute("INSERT INTO identity_protocol_result VALUES(?,?,?,?)",(request["transaction_id"],request["message_type"],_canonical(original),self._mac(original)))
            details={"request_digest":request["request_digest"],"nonce_commitment":H({"deployment_id":request["deployment_id"],"nonce":nonce}),"result_digest":H(result),"logical_head":logical["head"]}
            self._append_audit("IDENTITY_READ_COMMIT",None if bootstrap else request["case_id"],"REDACTED",details)
            count,head=self._audit_head()
            response={name:request[name] for name in ("contract","message_type","transaction_id","request_digest")}
            response.update(outcome="ENROLLMENT_READY" if bootstrap else "READ_OK",identity_epoch=str(logical["epoch"]),identity_head=logical["head"],identity_audit_count=str(count),identity_audit_head="sha256:"+head,staged_receipt_digest="",witness_preimage_digest="",signed_record_digest="",denial_code="",result=result)
            response["response_digest"]=H(response)
            validate_response(response,request)
            checkpoint_id,_=checkpoint_identifiers(request["deployment_id"],request["transaction_id"],request["request_digest"],response["response_digest"])
            receipt={"profile":"identity-audit-checkpoint/1","deployment_id":request["deployment_id"],"store_id":logical["store_id"],"checkpoint_id":checkpoint_id,"transaction_id":request["transaction_id"],"request_digest":request["request_digest"],"response_digest":response["response_digest"],"stage_content_digest":stage_digest,"response_outcome":response["outcome"],"logical_epoch":str(logical["epoch"]),"logical_head":logical["head"],"audit_cut_count":str(count),"audit_cut_head":"sha256:"+head,"backup_generation":logical["backup_generation"]}
            composite=witness_commitment(deployment_id=request["deployment_id"],logical_epoch=str(logical["epoch"]),logical_head=logical["head"],audit_cut_count=str(count),audit_cut_head="sha256:"+head)
            checkpoint={"receipt":receipt,"composite":composite}
            attempt={"request":request,"response":response,"checkpoint_id":checkpoint_id,"audit_details":details,"consumed_at":now.isoformat()}
            self._db.execute("INSERT INTO identity_protocol_attempt VALUES(?,?,?,?,?)",(nonce,request["transaction_id"],request["request_digest"],_canonical(attempt),self._mac(attempt)))
            self._db.execute("INSERT INTO identity_audit_checkpoint VALUES(?,?,?,?)",(checkpoint_id,response["response_digest"],_canonical(checkpoint),self._mac(checkpoint)))
            if self._fault:self._fault("IDENTITY_READ:BEFORE_COMMIT")
            self._db.commit()
            if self._fault:self._fault("IDENTITY_READ:AFTER_COMMIT")
            self._sync_anchor()
            return response
        except BaseException:
            if self._db.in_transaction:self._db.rollback()
            raise
        finally:self._protocol_context=None;self._protocol_transaction=False

    def _read_protocol_domain(self,request):
        case=request["case_id"];authorization=request["authorization_references"][0];payload=request["payload"]
        if request["domain_operation"]=="READ_CASE_IDENTITY":return (self.read_case_identity(case_id=case,subject_id=payload["subject_id"],on_date=date.fromisoformat(payload["as_of_date"]),authorization_ref=authorization),)
        if request["domain_operation"]=="READ_FAMILY":
            on_date=date.fromisoformat(payload["as_of_date"])
            people=tuple(FamilyPersonProjection(self._load_identity(p.subject_id,require_active=True),p)
                for p in self.list_parties(case,on_date=on_date,authorization_ref=authorization) if p.subject_type=="PERSON")
            return (FamilyProjection(people,self.list_relationships(case,on_date=on_date,authorization_ref=authorization)),)
        if request["domain_operation"]=="LIST_RELATIONSHIPS":return self.list_relationships(case,on_date=date.fromisoformat(payload["as_of_date"]),authorization_ref=authorization)
        if request["domain_operation"]=="LIST_PARTIES":return self.list_parties(case,on_date=date.fromisoformat(payload["as_of_date"]),authorization_ref=authorization)
        return self.read_facts(case_id=case,tax_year=int(request["tax_year"]),subject_id=payload["subject_id"],authorization_ref=authorization)

    def _revalidate_read_snapshot(self,request,result):
        """Validate current authority/evidence, never replace the saved result."""
        case=request["case_id"];year=int(request["tax_year"]);authorization=request["authorization_references"][0]
        operation=request["domain_operation"];subject=request["payload"]["subject_id"]
        self._check_access("read_fact" if operation=="READ_FACTS" else "read_party",case,authorization)
        if operation=="READ_FAMILY":
            self._read_protocol_domain(request)
            return
        if operation=="LIST_RELATIONSHIPS":
            self.list_relationships(case,on_date=date.fromisoformat(request["payload"]["as_of_date"]),authorization_ref=authorization)
            return
        if operation=="LIST_PARTIES":
            self.list_parties(case,on_date=date.fromisoformat(request["payload"]["as_of_date"]),authorization_ref=authorization)
            return
        if self._load_identity(subject,require_active=True) is None:raise PermissionError("cached subject unavailable")
        dates=[date.fromisoformat(request["payload"]["as_of_date"])] if operation=="READ_CASE_IDENTITY" else [date.fromisoformat(item["valid_from"]) for item in result["items"]]
        for on_date in dates:
            if not any(role.subject_id==subject for role in self.list_parties(case,on_date=on_date,authorization_ref=authorization)):raise PermissionError("cached subject association unavailable")
        if operation=="READ_FACTS":
            for item in result["items"]:
                for kind,reference in (("OWNER_DECLARATION",item["declaration_artifact_ref"]),("OWNER_CONFIRMATION",item["confirmation_ref"]),("IDENTITY_AUTHORIZATION",item["authorization_ref"]),*(("IDENTITY_AUDIT",ref) for ref in item["audit_lineage"])):
                    self._resolve_evidence(kind,reference,case,year,subject,date.fromisoformat(item["valid_from"]),date.fromisoformat(item["valid_to_exclusive"]))

    @_serialized_identity
    def record_enrollment_boundary_denial(self,request) -> None:
        """Revalidate signed Owner bootstrap before a metadata-only refusal audit."""
        from agent_lab.ipc_operational_read import validate_request
        logical=self._logical_row()
        if logical is None or self._continuity_keys is None:raise PermissionError("enrollment unavailable")
        keys=self._continuity_keys
        expected={name:request[name] for name in "deployment_id case_id tax_year run_id task_id manifest_id actor_instance_id role_id".split()}
        validate_request(request,keys.kernel_public_key,expected_scope=expected,
            expected_key_id=keys.kernel_key_id,now=datetime.now(timezone.utc).replace(tzinfo=None),
            expected_contract="oi0002.kernel-identity-c09/1.1",bootstrap_artifact=logical["artifact"])
        if request["message_type"]!="GET_ENROLLMENT_STATUS" or request["deployment_id"]!=logical["deployment_id"]:
            raise PermissionError("deployment bootstrap required")
        self._commit("IPC_ENROLLMENT_DENIED",lambda:self._append_audit("IPC_ENROLLMENT_DENIED",None,"REDACTED",
            {"deployment_id":logical["deployment_id"],"request_digest":request["request_digest"],"reason":"RECONCILIATION_REQUIRED"}))

    def record_ipc_boundary_denial(self, *, case_id: str, tax_year: int,
                                   request_digest: str, operation: str) -> None:
        """Audit an authenticated boundary refusal; never authorize/read domain data."""
        case=self._cases.get(case_id)
        if case is None or type(tax_year) is not int or case.tax_period.year!=tax_year:
            raise PermissionError("IPC case/year mismatch")
        if operation not in {"READ_CASE_IDENTITY","LIST_PARTIES","READ_FACTS","LIST_RELATIONSHIPS","READ_FAMILY"} or not SHA_REFERENCE.fullmatch(request_digest):
            raise ValueError("invalid IPC denial metadata")
        self._commit("IPC_BOUNDARY_DENIED",lambda:self._append_audit("IPC_BOUNDARY_DENIED",case_id,"REDACTED",
            {"request_digest":request_digest,"operation":operation,"reason":"CONTINUITY_CONTRACT_REQUIRED"}))

    @_serialized_identity
    def verify_runtime_cases(self, records: tuple) -> None:
        """Validate composition metadata without exposing protected identity rows."""
        if self._authorize is None:
            raise PermissionError("Identity runtime authorization configuration is missing")
        # UI requests may execute on a different thread. Borrow a read-only
        # connection to the same authority; never share its writer connection.
        from copy import copy
        connection=sqlite3.connect(self._path.as_uri()+"?mode=ro",uri=True)
        try:
            connection.row_factory=sqlite3.Row
            connection.execute("PRAGMA query_only=ON")
            connection.execute("BEGIN")
            reader=copy(self); reader._db=connection
            count,head=reader._audit_head()
            document=json.loads(self._anchor_path.read_text(encoding="utf-8"))
            payload={key:document[key] for key in ("schema_version","event_count","head_mac")}
            if not hmac.compare_digest(self._mac(payload),document.get("anchor_mac","")) or payload!=self._anchor_payload(count,head):
                raise ValueError("Identity runtime audit continuity failure")
            reader._verify_data_integrity()
        finally:
            connection.close()
        for record in records:
            if self._cases.get(record.case_id)!=record:
                raise PermissionError("Identity runtime case scope mismatch")

    @staticmethod
    def _identity_payload(record: PersonRecord | EntityRecord) -> dict:
        identity_id = record.person_id if isinstance(record, PersonRecord) else record.entity_id
        return {"identity_id":identity_id,"record_type":record.record_type.value,"status":record.status.value,
                "name":record.preferred_display_name,"created_at":record.created_at.isoformat(),
                "updated_at":record.updated_at.isoformat(),"lookup_attributes":list(map(list,record.lookup_attributes)),
                "record_schema_version":record.schema_version}

    def _load_identity(self, identity_id: str, *, require_active: bool = False):
        row = self._db.execute("SELECT * FROM identity_record WHERE identity_id=?", (identity_id,)).fetchone()
        if row is None: return None
        payload = json.loads(row["payload"])
        if row["schema_version"] != RECORD_SCHEMA_VERSION or not hmac.compare_digest(self._mac(payload), row["digest"]):
            self._failure("INTEGRITY_FAILURE", None, "identity integrity failure", permission=False)
        cls = PersonRecord if row["record_type"] == RecordType.PERSON.value else EntityRecord
        record = cls(**{("person_id" if cls is PersonRecord else "entity_id"):identity_id},
            status=RegistryStatus(payload["status"]),preferred_display_name=payload["name"],
            created_at=datetime.fromisoformat(payload["created_at"]),updated_at=datetime.fromisoformat(payload["updated_at"]),
            schema_version=payload["record_schema_version"],lookup_attributes=tuple(tuple(x) for x in payload["lookup_attributes"]))
        if require_active and record.status is not RegistryStatus.ACTIVE:
            self._failure("LIFECYCLE_DENIED", None, "identity is not active", permission=True)
        return record

    def _assert_person_attributes(self, record):
        if not isinstance(record,PersonRecord):return
        attributes=dict(record.lookup_attributes)
        if len(attributes)!=len(record.lookup_attributes):raise ValueError("duplicate person attribute")
        tax_id=attributes.get("tax_id","")
        if tax_id and not re.fullmatch(r"[0-9]{11}",tax_id):raise ValueError("tax ID requires eleven digits")
        if attributes.get("birth_date"):
            born=date.fromisoformat(attributes["birth_date"])
            if born.isoformat()!=attributes["birth_date"]:raise ValueError("canonical birth date required")
        if tax_id:
            for row in self._db.execute("SELECT identity_id FROM identity_record WHERE record_type='PERSON' AND identity_id<>?",(record.person_id,)):
                other=self._load_identity(row["identity_id"])
                if dict(other.lookup_attributes).get("tax_id")==tax_id:raise ValueError("duplicate authoritative person attribute")

    @_serialized_identity
    def register_identity(self, *, case_id: str, record: PersonRecord | EntityRecord, authorization_ref: str) -> None:
        self._check_access("register_identity", case_id, authorization_ref)
        self._assert_person_attributes(record)
        payload = self._identity_payload(record); identity_id = payload["identity_id"]
        def op():
            old = self._db.execute("SELECT payload FROM identity_record WHERE identity_id=?",(identity_id,)).fetchone()
            if old:
                if old["payload"] == _canonical(payload): return
                raise ValueError("identity already exists with different content")
            digest=self._mac(payload)
            self._db.execute("INSERT INTO identity_record VALUES(?,?,?,?,?,2)",(identity_id,payload["record_type"],_canonical(payload),digest,1))
            self._db.execute("INSERT INTO identity_history VALUES(?,?,?,?)",(identity_id,1,_canonical(payload),digest))
            self._append_audit("IDENTITY_REGISTER",case_id,identity_id,{"digest":digest})
        self._commit("IDENTITY_REGISTER",op)

    @_serialized_identity
    def correct_person(self, *, case_id: str, record: PersonRecord, expected_record_digest: str,
                       evidence_ref: str, authorization_ref: str) -> None:
        """Evidence-bound CAS correction; stable ID, lifecycle and creation remain immutable."""
        self._check_access("update_identity",case_id,authorization_ref)
        if not isinstance(record,PersonRecord) or not SHA_REFERENCE.fullmatch(expected_record_digest) or not SHA_REFERENCE.fullmatch(evidence_ref):
            raise ValueError("canonical person correction required")
        current=self._load_identity(record.person_id,require_active=True)
        if not isinstance(current,PersonRecord):raise PermissionError("person unavailable")
        case=self._cases.get(case_id);year=case.tax_period.year
        intervals=self._db.execute("SELECT valid_from,valid_to_exclusive FROM case_party_role WHERE case_id=? AND subject_id=?",(case_id,record.person_id)).fetchall()
        days=[max(date(year,1,1),date.fromisoformat(row["valid_from"])) for row in intervals
              if date.fromisoformat(row["valid_from"])<date(year+1,1,1) and
              (row["valid_to_exclusive"] is None or date.fromisoformat(row["valid_to_exclusive"])>date(year,1,1))]
        if not days or not any(self.list_parties(case_id,on_date=day,authorization_ref=authorization_ref,_subject_id=record.person_id) for day in days):
            raise PermissionError("person is not a case party")
        if "sha256:"+hashlib.sha256(_canonical(self._identity_payload(current)).encode("utf-8")).hexdigest()!=expected_record_digest:raise ValueError("stale person revision")
        if record.created_at!=current.created_at or record.status!=current.status or record.schema_version!=current.schema_version or record.updated_at<=current.updated_at:
            raise ValueError("immutable person fields or correction time mismatch")
        for kind,ref in (("IDENTITY_RECORD",evidence_ref),("IDENTITY_AUTHORIZATION",authorization_ref)):
            self._resolve_evidence(kind,ref,case_id,year,record.person_id,date(year,1,1),date(year+1,1,1))
        self._assert_person_attributes(record)
        payload=self._identity_payload(record)
        def op():
            row=self._db.execute("SELECT revision FROM identity_record WHERE identity_id=?",(record.person_id,)).fetchone()
            revision=row["revision"]+1;digest=self._mac(payload)
            self._db.execute("UPDATE identity_record SET payload=?,digest=?,revision=? WHERE identity_id=?",(_canonical(payload),digest,revision,record.person_id))
            self._db.execute("INSERT INTO identity_history VALUES(?,?,?,?)",(record.person_id,revision,_canonical(payload),digest))
            self._append_audit("PERSON_CORRECT",case_id,record.person_id,{"revision":revision,"evidence_ref":evidence_ref,"authorization_ref":authorization_ref})
        self._commit("PERSON_CORRECT",op)

    def list_relationships(self, case_id: str, *, on_date: date, authorization_ref: str) -> tuple[SubjectRelationship,...]:
        self._check_access("read_party",case_id,authorization_ref)
        self._verify_data_integrity()
        case=self._cases.get(case_id)
        if on_date.year!=case.tax_period.year:raise PermissionError("relationship year mismatch")
        result=[]
        for row in self._db.execute("SELECT * FROM subject_relationship WHERE case_id=? ORDER BY relationship_id",(case_id,)):
            start=date.fromisoformat(row["valid_from"]);end=date.fromisoformat(row["valid_to_exclusive"]) if row["valid_to_exclusive"] else None
            if start<=on_date and (end is None or on_date<end):
                self._validate_relationship_members(row,start,end or date(case.tax_period.year+1,1,1),authorization_ref)
                result.append(SubjectRelationship(row["relationship_id"],case_id,row["relationship_type"],row["subject_a_id"],row["subject_b_id"],start,end,row["evidence_ref"],row["authorization_ref"],row["revision"]))
        return tuple(result)

    def allocate_successor_person(
        self, *, request_id: str, case_id: str, declaration_ref: str,
        authorization_ref: str,
    ) -> PersonRecord:
        """Create an opaque internal person identity under Identity authority."""
        self._check_access("register_identity",case_id,authorization_ref)
        self._verify_data_integrity()
        if not request_id.strip() or not SHA_REFERENCE.fullmatch(declaration_ref) or not SHA_REFERENCE.fullmatch(authorization_ref):
            self._failure("VALIDATION_DENIED",case_id,"canonical successor identity authority is required",permission=False)
        existing=self._db.execute("SELECT * FROM successor_identity_allocation WHERE request_id=?",(request_id,)).fetchone()
        if existing:
            if existing["case_id"]!=case_id or existing["declaration_ref"]!=declaration_ref or existing["authorization_ref"]!=authorization_ref:
                self._failure("VALIDATION_DENIED",case_id,"successor request conflicts with prior allocation",permission=False)
            return self._load_identity(existing["person_id"],require_active=True)
        person_id=self._successor_id_factory()
        if not isinstance(person_id,str) or re.fullmatch(r"PERSON-SUCC-[0-9A-F]{32}",person_id) is None:
            self._failure("VALIDATION_DENIED",case_id,"identity authority returned an invalid successor id",permission=False)
        if self._db.execute("SELECT 1 FROM identity_record WHERE identity_id=?",(person_id,)).fetchone():
            self._failure("VALIDATION_DENIED",case_id,"identity authority returned a duplicate successor id",permission=False)
        year=self._cases.get(case_id).tax_period.year; start=date(year,1,1); end=date(year+1,1,1)
        try:
            self._resolve_evidence("OWNER_DECLARATION",declaration_ref,case_id,year,person_id,start,end)
            self._resolve_evidence("IDENTITY_AUTHORIZATION",authorization_ref,case_id,year,person_id,start,end)
        except Exception: self._failure("EVIDENCE_DENIED",case_id,"successor identity evidence is unavailable or mismatched",permission=True)
        now=datetime.now(timezone.utc); record=PersonRecord(person_id,RegistryStatus.ACTIVE,None,now,now,1)
        identity_payload=self._identity_payload(record); created=now.isoformat()
        allocation={"request_id":request_id,"case_id":case_id,"person_id":person_id,"declaration_ref":declaration_ref,"authorization_ref":authorization_ref,"created_at":created}
        def op():
            digest=self._mac(identity_payload)
            self._db.execute("INSERT INTO identity_record VALUES(?,?,?,?,?,2)",(person_id,"PERSON",_canonical(identity_payload),digest,1))
            self._db.execute("INSERT INTO identity_history VALUES(?,?,?,?)",(person_id,1,_canonical(identity_payload),digest))
            self._db.execute("INSERT INTO successor_identity_allocation VALUES(?,?,?,?,?,?,?)",(*allocation.values(),self._mac(allocation)))
            self._append_audit("SUCCESSOR_IDENTITY_ALLOCATE",case_id,person_id,{"request_id":request_id,"declaration_ref":declaration_ref})
        self._commit("SUCCESSOR_IDENTITY_ALLOCATE",op)
        return record

    def preserve_legacy_reference(
        self, *, legacy_reference: str, case_id: str, evidence_ref: str,
        authorization_ref: str,
    ) -> None:
        """Preserve a legacy reference explicitly without mapping it to a subject."""
        self._check_access("register_identity",case_id,authorization_ref)
        self._verify_data_integrity()
        if not legacy_reference.strip() or not SHA_REFERENCE.fullmatch(evidence_ref) or not SHA_REFERENCE.fullmatch(authorization_ref):
            self._failure("VALIDATION_DENIED",case_id,"canonical legacy reference evidence is required",permission=False)
        old=self._db.execute("SELECT * FROM legacy_identity_reference WHERE legacy_reference=?",(legacy_reference,)).fetchone()
        if old:
            if old["case_id"]==case_id and old["evidence_ref"]==evidence_ref and old["authorization_ref"]==authorization_ref and old["mapped_subject_id"] is None: return
            self._failure("VALIDATION_DENIED",case_id,"legacy reference conflicts with preserved record",permission=False)
        year=self._cases.get(case_id).tax_period.year
        try:
            self._resolve_evidence("OWNER_DECLARATION",evidence_ref,case_id,year,"LEGACY_REFERENCE:"+legacy_reference,date(year,1,1),date(year+1,1,1))
            self._resolve_evidence("IDENTITY_AUTHORIZATION",authorization_ref,case_id,year,"LEGACY_REFERENCE:"+legacy_reference,date(year,1,1),date(year+1,1,1))
        except Exception: self._failure("EVIDENCE_DENIED",case_id,"legacy reference evidence is unavailable or mismatched",permission=True)
        created=datetime.now(timezone.utc).isoformat()
        payload={"legacy_reference":legacy_reference,"case_id":case_id,"mapped_subject_id":None,"status":"PRESERVED_UNMAPPED","evidence_ref":evidence_ref,"authorization_ref":authorization_ref,"created_at":created}
        def op():
            self._db.execute("INSERT INTO legacy_identity_reference VALUES(?,?,?,?,?,?,?,?)",(*payload.values(),self._mac(payload)))
            self._append_audit("LEGACY_REFERENCE_PRESERVE",case_id,"UNMAPPED",{"legacy_reference_digest":self._mac(legacy_reference)})
        self._commit("LEGACY_REFERENCE_PRESERVE",op)

    def bind_relationship(self, relationship: SubjectRelationship) -> SubjectRelationship:
        self._check_access("bind_party",relationship.case_id,relationship.authorization_ref)
        self._verify_data_integrity()
        if not relationship.relationship_id.strip() or relationship.revision != 1:
            self._failure("VALIDATION_DENIED",relationship.case_id,"initial relationship identity and revision are required",permission=False)
        if relationship.relationship_type!="MARRIAGE" or relationship.subject_a_id>=relationship.subject_b_id:
            self._failure("VALIDATION_DENIED",relationship.case_id,"canonical distinct relationship subjects are required",permission=False)
        if relationship.valid_to_exclusive is not None and relationship.valid_from>=relationship.valid_to_exclusive:
            self._failure("VALIDATION_DENIED",relationship.case_id,"invalid relationship interval",permission=False)
        if not SHA_REFERENCE.fullmatch(relationship.evidence_ref) or not SHA_REFERENCE.fullmatch(relationship.authorization_ref):
            self._failure("VALIDATION_DENIED",relationship.case_id,"canonical relationship evidence is required",permission=False)
        case=self._cases.get(relationship.case_id); year=case.tax_period.year
        end=relationship.valid_to_exclusive or date(year+1,1,1)
        for subject in (relationship.subject_a_id,relationship.subject_b_id):
            record=self._load_identity(subject,require_active=True)
            if record is None or record.record_type is not RecordType.PERSON: self._failure("VALIDATION_DENIED",relationship.case_id,"unknown relationship person",permission=False)
            if not any(p.subject_id==subject and (p.valid_to_exclusive is None or p.valid_to_exclusive>=end) for p in self.list_parties(relationship.case_id,on_date=relationship.valid_from,authorization_ref=relationship.authorization_ref)):
                self._failure("SECURITY_DENIED",relationship.case_id,"relationship subject is not a case party",permission=True)
            try: self._resolve_evidence("RELATIONSHIP_EVIDENCE",relationship.evidence_ref,relationship.case_id,year,subject,relationship.valid_from,end)
            except Exception: self._failure("EVIDENCE_DENIED",relationship.case_id,"relationship evidence is unavailable or mismatched",permission=True)
        payload={**asdict(relationship),"valid_from":relationship.valid_from.isoformat(),"valid_to_exclusive":relationship.valid_to_exclusive.isoformat() if relationship.valid_to_exclusive else None}
        old=self._db.execute("SELECT * FROM subject_relationship WHERE relationship_id=?",(relationship.relationship_id,)).fetchone()
        if old:
            if hmac.compare_digest(old["digest"],self._mac(payload)): return relationship
            self._failure("VALIDATION_DENIED",relationship.case_id,"relationship identity conflict",permission=False)
        for other in self._db.execute("SELECT * FROM subject_relationship WHERE case_id=? AND (subject_a_id IN (?,?) OR subject_b_id IN (?,?))",(relationship.case_id,relationship.subject_a_id,relationship.subject_b_id,relationship.subject_a_id,relationship.subject_b_id)):
            if (relationship.valid_to_exclusive is None or date.fromisoformat(other["valid_from"])<relationship.valid_to_exclusive) and (other["valid_to_exclusive"] is None or relationship.valid_from<date.fromisoformat(other["valid_to_exclusive"])):
                self._failure("VALIDATION_DENIED",relationship.case_id,"overlapping marriage relationship",permission=False)
        def op():
            self._db.execute("INSERT INTO subject_relationship VALUES(?,?,?,?,?,?,?,?,?,?,?)",(*payload.values(),self._mac(payload)))
            self._append_audit("SUBJECT_RELATIONSHIP_BIND",relationship.case_id,relationship.relationship_id,{"digest":self._mac(payload)})
        self._commit("SUBJECT_RELATIONSHIP_BIND",op); return relationship

    def update_identity_status(self, *, case_id: str, identity_id: str, status: RegistryStatus, authorization_ref: str) -> None:
        self._check_access("update_identity",case_id,authorization_ref)
        case=self._cases.get(case_id)
        associated=self._db.execute("SELECT 1 FROM case_party_role WHERE case_id=? AND subject_id=? LIMIT 1",(case_id,identity_id)).fetchone()
        if case.owner_id != identity_id and associated is None:
            self._failure("SECURITY_DENIED",case_id,"identity is not associated with case",permission=True)
        record=self._load_identity(identity_id)
        if record is None: raise KeyError("unknown identity")
        payload=self._identity_payload(record); payload["status"]=status.value; payload["updated_at"]=(self._mutation_time or datetime.now(timezone.utc)).isoformat()
        def op():
            row=self._db.execute("SELECT revision FROM identity_record WHERE identity_id=?",(identity_id,)).fetchone(); revision=row["revision"]+1; digest=self._mac(payload)
            self._db.execute("UPDATE identity_record SET payload=?,digest=?,revision=? WHERE identity_id=?",(_canonical(payload),digest,revision,identity_id))
            self._db.execute("INSERT INTO identity_history VALUES(?,?,?,?)",(identity_id,revision,_canonical(payload),digest))
            self._append_audit("IDENTITY_STATUS",case_id,identity_id,{"status":status.value,"revision":revision})
        self._commit("IDENTITY_STATUS",op)

    def bind_party(self, binding: CasePartyRole) -> None:
        self._check_access("bind_party",binding.case_id,binding.authorization_ref)
        case=self._cases.get(binding.case_id)
        if binding.subject_type not in ("PERSON","ENTITY") or binding.role not in PARTY_ROLES: self._failure("VALIDATION_DENIED",binding.case_id,"unsupported subject type or role",permission=False)
        if not binding.binding_id or not SHA_REFERENCE.fullmatch(binding.evidence_ref) or not SHA_REFERENCE.fullmatch(binding.authorization_ref): self._failure("VALIDATION_DENIED",binding.case_id,"canonical binding, evidence and authorization are required",permission=False)
        if binding.valid_to_exclusive is not None and binding.valid_from >= binding.valid_to_exclusive: self._failure("VALIDATION_DENIED",binding.case_id,"invalid effective interval",permission=False)
        evidence_end=binding.valid_to_exclusive or date(self._cases.get(binding.case_id).tax_period.year+1,1,1)
        try:
            self._resolve_evidence("ROLE_EVIDENCE",binding.evidence_ref,binding.case_id,self._cases.get(binding.case_id).tax_period.year,binding.subject_id,binding.valid_from,evidence_end)
            self._resolve_evidence("IDENTITY_AUTHORIZATION",binding.authorization_ref,binding.case_id,self._cases.get(binding.case_id).tax_period.year,binding.subject_id,binding.valid_from,evidence_end)
        except Exception: self._failure("EVIDENCE_DENIED",binding.case_id,"role evidence is unavailable or mismatched",permission=True)
        subject=self._load_identity(binding.subject_id,require_active=True)
        if subject is None or subject.record_type.value != binding.subject_type: self._failure("VALIDATION_DENIED",binding.case_id,"unknown or mismatched subject",permission=False)
        if binding.role=="PRIMARY_TAXPAYER" and (case.owner_id!=binding.subject_id or case.owner_type.value!=binding.subject_type): self._failure("SECURITY_DENIED",binding.case_id,"primary taxpayer must be exact registered case owner",permission=True)
        payload={"binding_id":binding.binding_id,"case_id":binding.case_id,"subject_type":binding.subject_type,"subject_id":binding.subject_id,"role":binding.role,"valid_from":binding.valid_from.isoformat(),"valid_to_exclusive":binding.valid_to_exclusive.isoformat() if binding.valid_to_exclusive else None,"evidence_ref":binding.evidence_ref,"authorization_ref":binding.authorization_ref}
        old=self._db.execute("SELECT * FROM case_party_role WHERE binding_id=?",(binding.binding_id,)).fetchone()
        if old:
            if hmac.compare_digest(old["digest"],self._mac(payload)): return
            self._failure("VALIDATION_DENIED",binding.case_id,"binding id reused with different payload",permission=False)
        query="SELECT * FROM case_party_role WHERE case_id=? AND role=?" if binding.role in EXCLUSIVE_ROLES else "SELECT * FROM case_party_role WHERE case_id=? AND role=? AND subject_id=?"
        args=(binding.case_id,binding.role) if binding.role in EXCLUSIVE_ROLES else (binding.case_id,binding.role,binding.subject_id)
        for other in self._db.execute(query,args):
            if (binding.valid_to_exclusive is None or date.fromisoformat(other["valid_from"])<binding.valid_to_exclusive) and (other["valid_to_exclusive"] is None or binding.valid_from<date.fromisoformat(other["valid_to_exclusive"])): self._failure("VALIDATION_DENIED",binding.case_id,"overlapping role binding",permission=False)
        def op():
            digest=self._mac(payload)
            self._db.execute("INSERT INTO case_party_role VALUES(?,?,?,?,?,?,?,?,?,?,?,2)",(*payload.values(),digest,1))
            self._append_audit("CASE_PARTY_BIND",binding.case_id,binding.subject_id,{"digest":digest})
        self._commit("CASE_PARTY_BIND",op)

    def correct_party_role(
        self, *, case_id: str, binding_id: str, valid_to_exclusive: date,
        correction_evidence_ref: str, authorization_ref: str,
    ) -> CasePartyRole:
        """Close an existing role through an immutable, evidence-backed revision."""
        self._check_access("bind_party",case_id,authorization_ref)
        row=self._db.execute("SELECT * FROM case_party_role WHERE binding_id=? AND case_id=?",(binding_id,case_id)).fetchone()
        if row is None:
            raise KeyError("unknown case-party binding")
        if row["valid_to_exclusive"] is not None:
            self._failure("VALIDATION_DENIED",case_id,"only an open role can be corrected",permission=False)
        start=date.fromisoformat(row["valid_from"])
        if valid_to_exclusive <= start:
            self._failure("VALIDATION_DENIED",case_id,"correction must preserve a non-empty interval",permission=False)
        if not SHA_REFERENCE.fullmatch(correction_evidence_ref) or not SHA_REFERENCE.fullmatch(authorization_ref):
            self._failure("VALIDATION_DENIED",case_id,"canonical correction evidence and authorization are required",permission=False)
        tax_year=self._cases.get(case_id).tax_period.year
        try:
            self._resolve_evidence("ROLE_EVIDENCE",correction_evidence_ref,case_id,tax_year,row["subject_id"],start,valid_to_exclusive)
            self._resolve_evidence("IDENTITY_AUTHORIZATION",authorization_ref,case_id,tax_year,row["subject_id"],start,valid_to_exclusive)
        except Exception:
            self._failure("EVIDENCE_DENIED",case_id,"correction evidence is unavailable or mismatched",permission=True)
        original={key:row[key] for key in ("binding_id","case_id","subject_type","subject_id","role","valid_from","valid_to_exclusive","evidence_ref","authorization_ref")}
        revision=row["revision"]+1
        corrected={**original,"valid_to_exclusive":valid_to_exclusive.isoformat(),"evidence_ref":correction_evidence_ref,"authorization_ref":authorization_ref}
        history_original={**original,"revision":row["revision"],"correction_evidence_ref":correction_evidence_ref}
        history_corrected={**corrected,"revision":revision,"correction_evidence_ref":correction_evidence_ref}
        def op():
            self._db.execute("INSERT INTO case_party_role_history VALUES(?,?,?,?,?)",(binding_id,row["revision"],_canonical(history_original),self._mac(history_original),correction_evidence_ref))
            self._db.execute("INSERT INTO case_party_role_history VALUES(?,?,?,?,?)",(binding_id,revision,_canonical(history_corrected),self._mac(history_corrected),correction_evidence_ref))
            self._db.execute("UPDATE case_party_role SET valid_to_exclusive=?,evidence_ref=?,authorization_ref=?,digest=?,revision=? WHERE binding_id=?",(corrected["valid_to_exclusive"],correction_evidence_ref,authorization_ref,self._mac(corrected),revision,binding_id))
            self._append_audit("CASE_PARTY_CORRECT",case_id,row["subject_id"],{"binding_id":binding_id,"revision":revision,"evidence_ref":correction_evidence_ref})
        self._commit("CASE_PARTY_CORRECT",op)
        return CasePartyRole(binding_id,case_id,row["subject_type"],row["subject_id"],row["role"],start,valid_to_exclusive,correction_evidence_ref,authorization_ref)

    def list_parties(self, case_id: str, *, on_date: date, authorization_ref: str, _subject_id: str | None = None) -> tuple[CasePartyRole,...]:
        self._check_access("read_party",case_id,authorization_ref); result=[]
        query="SELECT * FROM case_party_role WHERE case_id=?"
        args=(case_id,)
        if _subject_id is not None:query+=" AND subject_id=?";args+=(_subject_id,)
        for row in self._db.execute(query+" ORDER BY binding_id",args):
            payload={key:row[key] for key in ("binding_id","case_id","subject_type","subject_id","role","valid_from","valid_to_exclusive","evidence_ref","authorization_ref")}
            if row["schema_version"]!=2 or not hmac.compare_digest(self._mac(payload),row["digest"]): self._failure("INTEGRITY_FAILURE",case_id,"party binding integrity failure",permission=False)
            self._load_identity(row["subject_id"],require_active=True)
            start=date.fromisoformat(row["valid_from"]); end=date.fromisoformat(row["valid_to_exclusive"]) if row["valid_to_exclusive"] else None
            evidence_end=end or date(self._cases.get(case_id).tax_period.year+1,1,1)
            try:
                self._resolve_evidence("ROLE_EVIDENCE",row["evidence_ref"],case_id,self._cases.get(case_id).tax_period.year,row["subject_id"],start,evidence_end)
                self._resolve_evidence("IDENTITY_AUTHORIZATION",row["authorization_ref"],case_id,self._cases.get(case_id).tax_period.year,row["subject_id"],start,evidence_end)
            except Exception: raise PermissionError("role evidence is unavailable or mismatched")
            if start<=on_date and (end is None or on_date<end): result.append(CasePartyRole(row["binding_id"],case_id,row["subject_type"],row["subject_id"],row["role"],start,end,row["evidence_ref"],row["authorization_ref"]))
        return tuple(result)

    def read_case_identity(self, *, case_id: str, subject_id: str, on_date: date, authorization_ref: str):
        if not any(p.subject_id==subject_id for p in self.list_parties(case_id,on_date=on_date,authorization_ref=authorization_ref)): self._failure("SECURITY_DENIED",case_id,"subject not associated with case",permission=True)
        return self._load_identity(subject_id,require_active=True)

    def restore_case_identity(self, *, case_id: str, subject_id: str, on_date: date, authorization_ref: str, registry: PersonEntityRegistry) -> None:
        record=self.read_case_identity(case_id=case_id,subject_id=subject_id,on_date=on_date,authorization_ref=authorization_ref)
        registry.register_person(record) if isinstance(record,PersonRecord) else registry.register_entity(record)

    @staticmethod
    def _fact_payload(fact: HumanDeclaredFact) -> dict:
        return {"case_id":fact.case_id,"tax_year":fact.tax_year,"semantic_key":fact.semantic_key,"value":fact.value,
            "declaring_actor_reference":fact.declaring_actor_reference,"confirmation_state":fact.confirmation_state.value,
            "declared_at":fact.declared_at.isoformat(),"validation":{"status":fact.validation.status.value,"checks":list(fact.validation.checks),"errors":list(fact.validation.errors)},
            "authorization_reference":fact.authorization_reference,"audit_references":list(fact.audit_references),"consuming_references":list(fact.consuming_references),"source_type":fact.source_type.value,"version":fact.version}

    @staticmethod
    def _restore_fact(payload: dict) -> HumanDeclaredFact:
        return HumanDeclaredFact(payload["case_id"],payload["tax_year"],payload["semantic_key"],payload["value"],payload["declaring_actor_reference"],FactConfirmationState(payload["confirmation_state"]),datetime.fromisoformat(payload["declared_at"]),HumanFactValidationResult(FactValidationStatus(payload["validation"]["status"]),tuple(payload["validation"]["checks"]),tuple(payload["validation"]["errors"])),payload["authorization_reference"],tuple(payload["audit_references"]),tuple(payload["consuming_references"]),FactProvenanceKind(payload["source_type"]),payload["version"])

    def bind_fact(self, *, request_id: str, case_id: str, tax_year: int, subject_id: str, fact: HumanDeclaredFact,
                  declaration_artifact_ref: str, confirmation_ref: str, valid_from: date,
                  valid_to_exclusive: date, authorization_ref: str) -> SubjectFactEnvelope:
        try: fact.assert_consumable(case_id=case_id,tax_year=tax_year)
        except Exception: self._failure("VALIDATION_DENIED",case_id,"fact is not consumable in scope",permission=False)
        case=self._cases.get(case_id)
        if case is None or case.tax_period.year!=tax_year: self._failure("SECURITY_DENIED",case_id,"case/year mismatch",permission=True)
        self._check_access("bind_fact",case_id,authorization_ref)
        refs=(declaration_artifact_ref,confirmation_ref,authorization_ref,*fact.audit_references)
        if not request_id or any(not SHA_REFERENCE.fullmatch(ref) for ref in refs): self._failure("VALIDATION_DENIED",case_id,"canonical immutable fact lineage is required",permission=False)
        if authorization_ref!=fact.authorization_reference: self._failure("SECURITY_DENIED",case_id,"matching authorization required",permission=True)
        year_start=date(tax_year,1,1); year_end=date(tax_year+1,1,1)
        if not (year_start<=valid_from<valid_to_exclusive<=year_end): self._failure("VALIDATION_DENIED",case_id,"fact validity must be an explicit interval within the tax year",permission=False)
        for kind,ref in (("OWNER_DECLARATION",declaration_artifact_ref),("OWNER_CONFIRMATION",confirmation_ref),("IDENTITY_AUTHORIZATION",authorization_ref),*(("IDENTITY_AUDIT",r) for r in fact.audit_references)):
            try: self._resolve_evidence(kind,ref,case_id,tax_year,subject_id,valid_from,valid_to_exclusive)
            except Exception: self._failure("EVIDENCE_DENIED",case_id,"fact evidence is unavailable or mismatched",permission=True)
        roles=[p for p in self.list_parties(case_id,on_date=valid_from,authorization_ref=authorization_ref) if p.subject_id==subject_id]
        if not any(p.valid_from<=valid_from and (p.valid_to_exclusive is None or p.valid_to_exclusive>=valid_to_exclusive) for p in roles): self._failure("SECURITY_DENIED",case_id,"subject role does not cover fact validity",permission=True)
        record=self._load_identity(subject_id,require_active=True); subject_type=record.record_type.value
        fact_payload=self._fact_payload(fact); ref=fact.artifact_identity.reference
        env=SubjectFactEnvelope(request_id,case_id,tax_year,subject_type,subject_id,fact.semantic_key,ref,declaration_artifact_ref,confirmation_ref,authorization_ref,valid_from,valid_to_exclusive,tuple(fact.audit_references))
        payload={**asdict(env),"valid_from":valid_from.isoformat(),"valid_to_exclusive":valid_to_exclusive.isoformat(),"audit_lineage":list(env.audit_lineage),"fact_payload":fact_payload}
        old=self._db.execute("SELECT digest FROM subject_fact_binding WHERE request_id=?",(request_id,)).fetchone()
        if old:
            if not hmac.compare_digest(old["digest"],self._mac(payload)): self._failure("VALIDATION_DENIED",case_id,"request ID conflict",permission=False)
            return env
        def op():
            digest=self._mac(payload)
            self._db.execute("INSERT INTO subject_fact_binding VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,2)",(request_id,case_id,tax_year,subject_type,subject_id,fact.semantic_key,_canonical(fact_payload),ref,declaration_artifact_ref,confirmation_ref,authorization_ref,valid_from.isoformat(),valid_to_exclusive.isoformat(),_canonical({"items":list(env.audit_lineage)}),1,digest))
            self._append_audit("SUBJECT_FACT_BIND",case_id,subject_id,{"digest":digest})
        self._commit("SUBJECT_FACT_BIND",op); return env

    def bind_relationship_fact(
        self, *, request_id: str, case_id: str, tax_year: int, relationship_id: str,
        fact: HumanDeclaredFact, declaration_artifact_ref: str, confirmation_ref: str,
        valid_from: date, valid_to_exclusive: date, authorization_ref: str,
    ) -> RelationshipFactEnvelope:
        try: fact.assert_consumable(case_id=case_id,tax_year=tax_year)
        except Exception: self._failure("VALIDATION_DENIED",case_id,"relationship fact is not consumable in scope",permission=False)
        case=self._cases.get(case_id)
        if case is None or case.tax_period.year!=tax_year: self._failure("SECURITY_DENIED",case_id,"case/year mismatch",permission=True)
        self._check_access("bind_fact",case_id,authorization_ref)
        self._verify_data_integrity()
        refs=(declaration_artifact_ref,confirmation_ref,authorization_ref,*fact.audit_references)
        if not request_id or any(not SHA_REFERENCE.fullmatch(ref) for ref in refs): self._failure("VALIDATION_DENIED",case_id,"canonical immutable relationship fact lineage is required",permission=False)
        if authorization_ref!=fact.authorization_reference: self._failure("SECURITY_DENIED",case_id,"matching authorization required",permission=True)
        if not (date(tax_year,1,1)<=valid_from<valid_to_exclusive<=date(tax_year+1,1,1)): self._failure("VALIDATION_DENIED",case_id,"relationship fact validity must be within tax year",permission=False)
        relationship=self._db.execute("SELECT * FROM subject_relationship WHERE relationship_id=? AND case_id=?",(relationship_id,case_id)).fetchone()
        if relationship is None: self._failure("SECURITY_DENIED",case_id,"relationship is not bound to case",permission=True)
        rel_start=date.fromisoformat(relationship["valid_from"]); rel_end=date.fromisoformat(relationship["valid_to_exclusive"]) if relationship["valid_to_exclusive"] else None
        if rel_start>valid_from or (rel_end is not None and rel_end<valid_to_exclusive): self._failure("SECURITY_DENIED",case_id,"relationship does not cover fact validity",permission=True)
        self._validate_relationship_members(relationship,valid_from,valid_to_exclusive,authorization_ref)
        rel_subject=f"RELATIONSHIP:{relationship_id}"
        for kind,ref in (("OWNER_DECLARATION",declaration_artifact_ref),("OWNER_CONFIRMATION",confirmation_ref),("IDENTITY_AUTHORIZATION",authorization_ref),*(("IDENTITY_AUDIT",r) for r in fact.audit_references)):
            try: self._resolve_evidence(kind,ref,case_id,tax_year,rel_subject,valid_from,valid_to_exclusive)
            except Exception: self._failure("EVIDENCE_DENIED",case_id,"relationship fact evidence is unavailable or mismatched",permission=True)
        fact_payload=self._fact_payload(fact); ref=fact.artifact_identity.reference
        env=RelationshipFactEnvelope(request_id,case_id,tax_year,relationship_id,fact.semantic_key,ref,declaration_artifact_ref,confirmation_ref,authorization_ref,valid_from,valid_to_exclusive,tuple(fact.audit_references))
        payload={**asdict(env),"valid_from":valid_from.isoformat(),"valid_to_exclusive":valid_to_exclusive.isoformat(),"audit_lineage":list(env.audit_lineage),"fact_payload":fact_payload}
        old=self._db.execute("SELECT digest FROM relationship_fact_binding WHERE request_id=?",(request_id,)).fetchone()
        if old:
            if hmac.compare_digest(old["digest"],self._mac(payload)): return env
            self._failure("VALIDATION_DENIED",case_id,"relationship fact request conflict",permission=False)
        def op():
            self._db.execute("INSERT INTO relationship_fact_binding VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",(request_id,case_id,tax_year,relationship_id,fact.semantic_key,_canonical(fact_payload),ref,declaration_artifact_ref,confirmation_ref,authorization_ref,valid_from.isoformat(),valid_to_exclusive.isoformat(),_canonical({"items":list(env.audit_lineage)}),1,self._mac(payload)))
            self._append_audit("RELATIONSHIP_FACT_BIND",case_id,relationship_id,{"digest":self._mac(payload)})
        self._commit("RELATIONSHIP_FACT_BIND",op); return env

    def read_relationship_facts(self, *, case_id: str, tax_year: int, relationship_id: str, authorization_ref: str) -> tuple[RelationshipFactEnvelope,...]:
        self._check_access("read_fact",case_id,authorization_ref)
        self._verify_data_integrity()
        if self._cases.get(case_id) is None or self._cases.get(case_id).tax_period.year!=tax_year: raise PermissionError("invalid scope")
        relationship=self._db.execute("SELECT * FROM subject_relationship WHERE relationship_id=? AND case_id=?",(relationship_id,case_id)).fetchone()
        if relationship is None: raise PermissionError("relationship is not bound to case")
        result=[]
        for row in self._db.execute("SELECT * FROM relationship_fact_binding WHERE case_id=? AND tax_year=? AND relationship_id=? ORDER BY request_id",(case_id,tax_year,relationship_id)):
            fact_payload=json.loads(row["fact_payload"]); lineage=tuple(json.loads(row["audit_lineage"])["items"])
            env=RelationshipFactEnvelope(row["request_id"],row["case_id"],row["tax_year"],row["relationship_id"],row["semantic_key"],row["fact_artifact_ref"],row["declaration_artifact_ref"],row["confirmation_ref"],row["authorization_ref"],date.fromisoformat(row["valid_from"]),date.fromisoformat(row["valid_to_exclusive"]),lineage,row["revision"])
            payload={**asdict(env),"valid_from":env.valid_from.isoformat(),"valid_to_exclusive":env.valid_to_exclusive.isoformat(),"audit_lineage":list(lineage),"fact_payload":fact_payload}
            if row["authorization_ref"]!=authorization_ref or not hmac.compare_digest(self._mac(payload),row["digest"]): self._failure("INTEGRITY_FAILURE",case_id,"relationship fact integrity failure",permission=False)
            fact=self._restore_fact(fact_payload)
            fact.assert_consumable(case_id=case_id,tax_year=tax_year)
            if fact.artifact_identity.reference!=env.fact_artifact_ref: raise ValueError("relationship fact artifact mismatch")
            self._validate_relationship_members(relationship,env.valid_from,env.valid_to_exclusive,authorization_ref)
            for kind,ref in (("OWNER_DECLARATION",env.declaration_artifact_ref),("OWNER_CONFIRMATION",env.confirmation_ref),("IDENTITY_AUTHORIZATION",env.authorization_ref),*(("IDENTITY_AUDIT",r) for r in env.audit_lineage)):
                try: self._resolve_evidence(kind,ref,case_id,tax_year,"RELATIONSHIP:"+relationship_id,env.valid_from,env.valid_to_exclusive)
                except Exception: raise PermissionError("relationship fact evidence unavailable or mismatched")
            result.append(env)
        return tuple(result)

    def _validate_relationship_members(self, relationship, start: date, end: date, authorization_ref: str) -> None:
        case_id=relationship["case_id"]; year=self._cases.get(case_id).tax_period.year
        if date.fromisoformat(relationship["valid_from"])>start or (relationship["valid_to_exclusive"] is not None and date.fromisoformat(relationship["valid_to_exclusive"])<end):
            raise PermissionError("relationship does not cover fact validity")
        for subject in (relationship["subject_a_id"],relationship["subject_b_id"]):
            parties=self.list_parties(case_id,on_date=start,authorization_ref=authorization_ref,_subject_id=subject)
            record=self._load_identity(subject,require_active=True)
            if record is None or record.record_type is not RecordType.PERSON: raise PermissionError("relationship person unavailable")
            if not any(p.subject_id==subject and p.valid_from<=start and (p.valid_to_exclusive is None or p.valid_to_exclusive>=end) for p in parties):
                raise PermissionError("relationship subject role does not cover validity")
            try: self._resolve_evidence("RELATIONSHIP_EVIDENCE",relationship["evidence_ref"],case_id,year,subject,start,end)
            except Exception: raise PermissionError("relationship evidence unavailable or mismatched")

    def read_facts(self, *, case_id: str, tax_year: int, subject_id: str, authorization_ref: str) -> tuple[SubjectFactEnvelope,...]:
        self._check_access("read_fact",case_id,authorization_ref); case=self._cases.get(case_id)
        if case is None or case.tax_period.year!=tax_year: raise PermissionError("invalid scope")
        self._load_identity(subject_id,require_active=True); result=[]
        for row in self._db.execute("SELECT * FROM subject_fact_binding WHERE case_id=? AND tax_year=? AND subject_id=? ORDER BY request_id",(case_id,tax_year,subject_id)):
            fact_payload=json.loads(row["fact_payload"]); lineage=tuple(json.loads(row["audit_lineage"])["items"])
            env=SubjectFactEnvelope(row["request_id"],row["case_id"],row["tax_year"],row["subject_type"],row["subject_id"],row["semantic_key"],row["fact_artifact_ref"],row["declaration_artifact_ref"],row["confirmation_ref"],row["authorization_ref"],date.fromisoformat(row["valid_from"]),date.fromisoformat(row["valid_to_exclusive"]),lineage,row["revision"])
            payload={**asdict(env),"valid_from":env.valid_from.isoformat(),"valid_to_exclusive":env.valid_to_exclusive.isoformat(),"audit_lineage":list(lineage),"fact_payload":fact_payload}
            fact=self._restore_fact(fact_payload)
            if row["schema_version"]!=2 or row["authorization_ref"]!=authorization_ref or fact.artifact_identity.reference!=row["fact_artifact_ref"] or fact.confirmation_state is not FactConfirmationState.CONFIRMED or not hmac.compare_digest(self._mac(payload),row["digest"]): self._failure("INTEGRITY_FAILURE",case_id,"fact lineage integrity failure",permission=False)
            fact.assert_consumable(case_id=case_id,tax_year=tax_year)
            for kind,ref in (("OWNER_DECLARATION",env.declaration_artifact_ref),("OWNER_CONFIRMATION",env.confirmation_ref),("IDENTITY_AUTHORIZATION",env.authorization_ref),*(("IDENTITY_AUDIT",r) for r in env.audit_lineage)):
                try: self._resolve_evidence(kind,ref,case_id,tax_year,subject_id,env.valid_from,env.valid_to_exclusive)
                except Exception: raise PermissionError("fact evidence is unavailable or mismatched")
            roles=[p for p in self.list_parties(case_id,on_date=env.valid_from,authorization_ref=authorization_ref) if p.subject_id==subject_id]
            if not any(p.valid_from<=env.valid_from and (p.valid_to_exclusive is None or p.valid_to_exclusive>=env.valid_to_exclusive) for p in roles): raise PermissionError("subject role no longer covers fact validity")
            result.append(env)
        return tuple(result)

    def backup_to(self, destination: str | Path) -> Path:
        self._verify_audit_continuity(); target=Path(destination).resolve()
        if target.exists(): raise FileExistsError("backup destination already exists")
        with sqlite3.connect(target) as backup: self._db.backup(backup)
        count,head=self._audit_head(); payload=self._anchor_payload(count,head); doc={**payload,"anchor_mac":self._mac(payload)}
        target.with_suffix(target.suffix+".audit-anchor").write_text(_canonical(doc),encoding="utf-8")
        return target

    @_serialized_identity
    def close(self) -> None:
        self._verify_audit_continuity(); self._db.close()
