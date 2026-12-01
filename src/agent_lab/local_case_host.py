"""Windows local owner-scoped case creation using canonical workflow and SQLite.

Windows login SID identifies the application owner, not a verified tax person.
No external providers, ELSTER or document extraction are activated.
"""
from __future__ import annotations

import os
from pathlib import Path
import secrets
from threading import RLock
from uuid import uuid4

from agent_lab.case_creation_workflow import (
    CaseCreationRequest, CaseCreationWorkflow, InMemoryAuditSink, utc_now,
)
from agent_lab.case_identity_association import CaseIdentityAssociationService
from agent_lab.case_registry import (
    AssessmentMode, CaseRegistry, CaseType, OwnerType, StorageScopeReference, TaxPeriod,
)
from agent_lab.case_persistence import SQLiteCasePersistence
from agent_lab.person_entity_registry import PersonEntityRegistry, PersonRecord, RegistryStatus
from agent_lab.ui_dashboard import DashboardCase, create_dashboard_app
from agent_lab.google_drive_provisioning import GoogleDriveStorageScopeCreator
from agent_lab.google_drive_auth import get_drive_credentials
from googleapiclient.discovery import build
from agent_lab.storage_provisioning import DurableStorageProvisioningAdapter


def windows_owner_sid() -> str:
    import win32api
    import win32security
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32security.TOKEN_QUERY)
    sid = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
    return win32security.ConvertSidToStringSid(sid)


def local_root() -> Path:
    root = Path(os.environ.get("LOCALAPPDATA", "")) / "AI-Tax-Agent" / "Cases"
    if not os.environ.get("LOCALAPPDATA"):
        raise RuntimeError("Windows LOCALAPPDATA is required")
    root.mkdir(parents=True, exist_ok=True)
    return root


def protected_integrity_key(root: Path) -> bytes:
    import win32crypt
    path = root / "case-integrity.dpapi"
    if path.exists():
        return win32crypt.CryptUnprotectData(path.read_bytes(), None, None, None, 0)[1]
    if (root / "cases.sqlite").exists():
        raise RuntimeError("integrity key missing for existing database; refusing replacement")
    key = secrets.token_bytes(32)
    encrypted = win32crypt.CryptProtectData(key, "AI-Tax-Agent case integrity", None, None, None, 0)
    with path.open("xb") as handle:
        handle.write(encrypted)
    return key


class LocalCaseScope:
    def __init__(self, root: Path):
        self.root = root

    def create_case_scope(self, period: TaxPeriod, case_id: str) -> StorageScopeReference:
        path = self.root / str(period.year) / case_id
        if path.exists():
            raise ValueError("case directory already exists; reconciliation required")
        path.mkdir(parents=True, exist_ok=False)
        for name in ("Documents", "Evidence", "Tax_Categories", "Calculations", "Reports", "Audit"):
            (path / name).mkdir()
        return StorageScopeReference("local-filesystem", str(path.resolve()))


class LocalCaseHost:
    def __init__(self):
        self._lock = RLock()
        self.root = local_root()
        self.owner_id = "WINDOWS-OWNER:" + windows_owner_sid()
        self.persistence = SQLiteCasePersistence(
            self.root / "cases.sqlite", integrity_key=protected_integrity_key(self.root))
        self._reload()

    def _reload(self):
        # The canonical durable SQLite authority is the source of truth on restart.
        # An empty allowlist cannot be passed to load_runtime, so discover only
        # IDs bound to this owner in the verified local database.
        db = self.persistence
        with db._lock:
            db._verify_all()
            rows = db._db.execute(
                "SELECT case_id FROM ui_case_authorization WHERE owner_id=? ORDER BY case_id",
                (self.owner_id,),
            ).fetchall()
        ids = frozenset(row["case_id"] for row in rows)
        self.registry = (db.load_runtime(owner_id=self.owner_id, allowed_case_ids=ids).registry
                         if ids else CaseRegistry())
        self.identities = PersonEntityRegistry()
        now = utc_now()
        self.identities.register_person(PersonRecord(
            self.owner_id, RegistryStatus.ACTIVE, None, now, now, 1))
        self.associations = CaseIdentityAssociationService(self.identities, self.registry)
        for record in self.registry.all_records():
            self.associations.associate(self.owner_id, record.case_id)
        self.workflow = CaseCreationWorkflow(
            self.identities, self.registry, self.associations,
            DurableStorageProvisioningAdapter(
                self.persistence,
                GoogleDriveStorageScopeCreator(
                    drive_service=build("drive", "v3", credentials=get_drive_credentials(), cache_discovery=False),
                    system_root_id=os.environ["AI_TAX_AGENT_DRIVE_ROOT_ID"],
                    journal_path=self.root / "drive-api-provisioning.json",
                    audit=InMemoryAuditSink(),
                ),
            ), InMemoryAuditSink(),
            durable_registrar=self.persistence,
            allow_multiple_cases_per_period=True)

    def read_cases(self):
        # Navigation reads the canonical database, not the network-held document
        # lock or an OAuth/provisioning reconstruction. No alternate registry.
        with self.persistence._lock:
            self.persistence._verify_all()
            self.persistence._verify_anchor()
            ids = frozenset(row['case_id'] for row in self.persistence._db.execute(
                'SELECT case_id FROM ui_case_authorization WHERE owner_id=?', (self.owner_id,)))
            if not ids:
                return ()
            runtime = self.persistence.load_runtime(owner_id=self.owner_id, allowed_case_ids=ids)
            return tuple(DashboardCase(r.case_id, r.tax_period.year, r.lifecycle_status.value)
                         for r in runtime.registry.all_records() if r.lifecycle_status.value!='ARCHIVED')

    def preview_empty_case_deletion(self, case_id: str, tax_year: int):
        from agent_lab.empty_case_preflight import inspect_empty_case
        with self._lock:
            self._reload()
            return inspect_empty_case(
                self.persistence,
                build("drive", "v3", credentials=get_drive_credentials(), cache_discovery=False),
                owner_id=self.owner_id, case_id=case_id, tax_year=tax_year,
            )

    def delete_empty_case(self, case_id: str, tax_year: int):
        from agent_lab.empty_case_preflight import inspect_empty_case
        with self._lock:
            self._reload()
            drive = build('drive', 'v3', credentials=get_drive_credentials(), cache_discovery=False)
            inspect_empty_case(self.persistence, drive, owner_id=self.owner_id,
                               case_id=case_id, tax_year=tax_year)
            with self.persistence._lock:
                row = self.persistence._db.execute(
                    'SELECT storage_root_id FROM case_record WHERE case_id=? AND owner_id=? AND tax_year=?',
                    (case_id, self.owner_id, tax_year)).fetchone()
                if row is None:
                    raise ValueError('case disappeared')
                root_id = row['storage_root_id']
            # Existing journal is the authority for the exact case folder.
            journal = GoogleDriveStorageScopeCreator(
                drive_service=drive, system_root_id=os.environ['AI_TAX_AGENT_DRIVE_ROOT_ID'],
                journal_path=self.root / 'drive-api-provisioning.json',
                audit=InMemoryAuditSink())
            state = __import__('json').loads(journal.path.read_text(encoding='utf-8'))
            prefix = f'Tax_Years/{tax_year}/Cases/{case_id}'
            if (state.get('pending') is not None or state.get('cases', {}).get(case_id) != tax_year
                    or state.get('folders', {}).get(prefix) != root_id):
                raise ValueError('Drive journal mismatch')
            # A second live check immediately before the destructive provider request.
            inspect_empty_case(self.persistence, drive, owner_id=self.owner_id,
                               case_id=case_id, tax_year=tax_year)
            # Move to Google Drive trash rather than irreversible permanent deletion.
            drive.files().update(fileId=root_id, body={'trashed': True}, fields='id,trashed').execute()
            metadata = drive.files().get(fileId=root_id, fields='id,trashed').execute()
            if metadata.get('id') != root_id or metadata.get('trashed') is not True:
                raise RuntimeError('Drive trash readback failed; SQLite unchanged')
            # Preserve case metadata if the provider deletion could not be verified.
            self.persistence.delete_verified_empty_case(
                owner_id=self.owner_id, case_id=case_id, tax_year=tax_year,
                storage_root_id=root_id)
            journal.forget_deleted_empty_case(tax_year=tax_year, case_id=case_id,
                                              case_root_id=root_id)
            self._reload()
            with self.persistence._lock:
                remaining = self.persistence._db.execute(
                    'SELECT 1 FROM case_record WHERE case_id=?', (case_id,)).fetchone()
            if remaining is not None:
                raise RuntimeError('SQLite deletion readback failed')
            return {'database_deleted': True, 'drive_trashed': True, 'case_id': case_id}

    def list_case_documents(self, case_id: str, tax_year: int):
        """Backward-compatible pending inventory, separate from the full registry."""
        registry=self.list_case_document_registry(case_id,tax_year)
        return {'case_id':case_id,'tax_year':tax_year,
                'documents_folder_id':registry['documents_folder_id'],
                'registry_complete':registry['registry_complete'],
                'files':sorted([{'id':r['drive_file_id'],'name':r['name'],
                                 'mime_type':r['mime_type'],'size':r['size']}
                                for r in registry['documents']
                                if r['registry_state']=='PENDING' and r['source_status']=='ACTIVE'],
                               key=lambda r:(r['name'].casefold(),r['id']))}

    def list_analysis_documents(self, case_id: str, tax_year: int):
        registry=self.list_case_document_registry(case_id,tax_year)
        return {'case_id':case_id,'tax_year':tax_year,'registry_complete':registry['registry_complete'],
                'files':[{'id':r['drive_file_id'],'name':r['name'],'mime_type':r['mime_type'],'size':r['size']}
                         for r in registry['active_documents']]}

    def list_case_document_registry(self, case_id: str, tax_year: int):
        """Observe all three case-owned locations without moving/creating anything."""
        from agent_lab.case_document_registry import FOLDERS,read_registry
        with self._lock:
            self._reload()
            with self.persistence._lock:
                self.persistence._verify_all()
                self.persistence._verify_anchor()
                self.persistence._authorize(self.owner_id, case_id, tax_year)
                row = self.persistence._db.execute(
                    'SELECT storage_provider,storage_root_id FROM case_record WHERE case_id=?',
                    (case_id,)).fetchone()
                if row is None or row['storage_provider'] != 'google_drive':
                    raise ValueError('invalid case storage scope')
                root_id = row['storage_root_id']
            drive = build('drive', 'v3', credentials=get_drive_credentials(), cache_discovery=False)
            root = drive.files().get(fileId=root_id, fields='id,name,mimeType,trashed').execute()
            if (root.get('id') != root_id or root.get('name') != case_id
                    or root.get('mimeType') != 'application/vnd.google-apps.folder'
                    or root.get('trashed') is not False):
                raise ValueError('case root mismatch')
            def children(folder_id):
                items, token, seen = [], None, set()
                while True:
                    response = drive.files().list(
                        q=f"'{folder_id}' in parents and trashed = false",
                        fields='nextPageToken,files(id,name,mimeType,parents,trashed,size)',
                        pageSize=1000, pageToken=token).execute()
                    items.extend(response.get('files', []))
                    token = response.get('nextPageToken')
                    if not token:
                        return items
                    if token in seen:raise ValueError('Repeated Drive inventory page')
                    seen.add(token)
            folders = children(root_id)
            located={};observed=[];visited={root_id};file_ids=set()
            for name,state in FOLDERS.items():
                matches=[x for x in folders if x.get('name')==name]
                if len(matches)>1 or (not matches and name!='Deleted_Documents'):
                    raise ValueError('Case document folder missing or ambiguous')
                if not matches:continue  # Optional holding folder is never provisioned here.
                folder=matches[0]
                if (folder.get('mimeType')!='application/vnd.google-apps.folder' or
                    folder.get('parents')!=[root_id] or folder.get('trashed') is not False):
                    raise ValueError('Document folder scope mismatch')
                located[name]=folder['id'];stack=[folder['id']]
                while stack:
                    parent=stack.pop()
                    if parent in visited:raise ValueError('Duplicate or cyclic document folder')
                    visited.add(parent)
                    for item in children(parent):
                        if item.get('parents')!=[parent] or item.get('trashed') is not False:
                            raise ValueError('Document parent mismatch')
                        if item.get('mimeType')=='application/vnd.google-apps.folder':
                            if name=='Documents':raise ValueError('Nested pending folder requires reconciliation')
                            stack.append(item['id']);continue
                        if item['id'] in file_ids:raise ValueError('Ambiguous document location')
                        file_ids.add(item['id'])
                        size=item.get('size')
                        if size is not None and (type(size) not in {str,int} or not str(size).isascii() or not str(size).isdigit()):
                            raise ValueError('Malformed document size')
                        observed.append({'id':item['id'],'name':item['name'],'mime_type':item['mimeType'],
                                         'size':int(size) if size is not None else None,
                                         'parent_id':parent,'registry_state':state,'case_id':case_id,'tax_year':tax_year})
            self._sync_document_index(case_id,tax_year,{'case_id':case_id,'tax_year':tax_year,'registry_files':observed})
            rows=read_registry(self.persistence,owner_id=self.owner_id,case_id=case_id,tax_year=tax_year)
            return {'case_id':case_id,'tax_year':tax_year,'documents_folder_id':located['Documents'],
                    'documents':rows,
                    'active_documents':tuple(r for r in rows if r['source_status']=='ACTIVE' and r['registry_state'] in {'PENDING','ACTIVE_ANALYZED'}),
                    'inactive_documents':tuple(r for r in rows if r['source_status']=='ACTIVE' and r['registry_state']=='DELETED_ANALYZED'),
                    'registry_complete':all(r['source_status']=='ACTIVE' and r['registry_state']!='UNRESOLVED' for r in rows)}

    def upload_case_document(self, case_id: str, tax_year: int, filename: str, content: bytes):
        from io import BytesIO
        from hashlib import sha256
        from googleapiclient.http import MediaIoBaseUpload
        from agent_lab.empty_case_preflight import EmptyCaseBlocked

        if not content or len(content) > 20 * 1024 * 1024:
            raise ValueError('File must be between 1 byte and 20 MiB')
        if (not filename or filename in {'.', '..'} or '/' in filename
                or chr(92) in filename or any(ord(c) < 32 for c in filename)
                or len(filename) > 180):
            raise ValueError('Invalid filename')
        import mimetypes
        mime = mimetypes.guess_type(filename)[0] or 'application/octet-stream'
        if filename.lower().endswith('.csv'):
            if b'\x00' in content:
                raise ValueError('Invalid CSV: binary NUL byte')
            mime = 'text/csv'
        if mime not in {'application/pdf', 'image/jpeg', 'image/png',
                        'image/tiff', 'image/webp', 'text/csv'}:
            raise ValueError('Unsupported document type')
        with self._lock:
            # Resolve case and exact Documents folder through existing authenticated
            # case-scoped read path. No Drive-wide search or manual folder IDs.
            snapshot = self.list_case_documents(case_id, tax_year)
            for entry in snapshot['files']:
                if entry['name'] == filename:
                    raise ValueError('Filename already exists in this case')
            folder_id = snapshot['documents_folder_id']
            drive = build('drive', 'v3', credentials=get_drive_credentials(), cache_discovery=False)
            media = MediaIoBaseUpload(BytesIO(content), mimetype=mime, resumable=False)
            created = drive.files().create(
                body={'name': filename, 'parents': [folder_id]},
                media_body=media, fields='id,name,parents,mimeType,trashed').execute()
            if (created.get('name') != filename or created.get('parents') != [folder_id]
                    or created.get('trashed') is not False or not created.get('id')):
                raise RuntimeError('Upload response did not confirm scoped ownership')
            # Readback and ensure the uploaded object appears in the selected case.
            readback = self.list_case_documents(case_id, tax_year)
            if not any(f['id'] == created['id'] and f['name'] == filename
                       for f in readback['files']):
                raise RuntimeError('Uploaded document not found on readback')
            return {'case_id': case_id, 'tax_year': tax_year,
                    'document_id': created['id'], 'name': filename,
                    'size': len(content), 'sha256': sha256(content).hexdigest()}

    def _sync_document_index(self, case_id, tax_year, snapshot):
        from agent_lab.case_document_registry import reconcile
        reconcile(self.persistence,owner_id=self.owner_id,case_id=case_id,tax_year=tax_year,snapshot=snapshot)

    def get_analysis_document(self, case_id, tax_year, document_id):
        return self.get_case_document(case_id,tax_year,document_id,_analysis=True)

    def get_case_document(self, case_id, tax_year, document_id, *, _analysis=False):
        from io import BytesIO
        from googleapiclient.http import MediaIoBaseDownload
        with self._lock:
            snapshot = (self.list_analysis_documents if _analysis else self.list_case_documents)(case_id,tax_year)
            entry = next((x for x in snapshot['files'] if x['id']==document_id),None)
            if entry is None:
                raise ValueError('Document does not belong to this case')
            drive = build('drive','v3',credentials=get_drive_credentials(),cache_discovery=False)
            buffer = BytesIO()
            request = drive.files().get_media(fileId=document_id)
            downloader = MediaIoBaseDownload(buffer,request)
            done = False
            while not done:
                _,done=downloader.next_chunk()
                if buffer.tell()>25*1024*1024:
                    raise ValueError('Document exceeds preview limit')
            return entry,buffer.getvalue()

    def trash_case_document(self,case_id,tax_year,document_id):
        from agent_lab.case_document_registry import read_registry,assert_pending,record_pending_trash
        with self._lock:
            snapshot=self.list_case_documents(case_id,tax_year)
            entry=next((x for x in snapshot['files'] if x['id']==document_id),None)
            if entry is None:
                raise ValueError('Document does not belong to this case')
            row=next(r for r in read_registry(self.persistence,owner_id=self.owner_id,case_id=case_id,tax_year=tax_year) if r['drive_file_id']==document_id)
            assert_pending(row)
            drive=build('drive','v3',credentials=get_drive_credentials(),cache_discovery=False)
            updated=drive.files().update(fileId=document_id,body={'trashed':True},
                                         fields='id,trashed').execute()
            if updated.get('id')!=document_id or updated.get('trashed') is not True:
                raise RuntimeError('Drive trash readback mismatch')
            verified=drive.files().get(fileId=document_id,fields='id,trashed').execute()
            if verified.get('id')!=document_id or verified.get('trashed') is not True:
                raise RuntimeError('Drive trash independent readback mismatch')
            record_pending_trash(self.persistence,owner_id=self.owner_id,case_id=case_id,tax_year=tax_year,file_id=document_id)
            self.list_case_documents(case_id,tax_year)
            return {'deleted':True,'document_id':document_id}

    def preview_next_case_id(self, year: int):
        from agent_lab.case_backup_registry import number_is_reserved
        with self._lock:
            self._reload()
            self.workflow._case_number_reserved = lambda candidate: number_is_reserved(
                self.persistence, owner_id=self.owner_id, case_id=candidate)
            return self.workflow._generate_case_id(year)

    def create_case(self, year: int, assessment: str):
        with self._lock:
            self._reload()
            # Only resume a failed intent for the next unregistered case ID.
            # Completed earlier cases must not block a second case in the year.
            from agent_lab.case_backup_registry import number_is_reserved
            self.workflow._case_number_reserved = lambda candidate: number_is_reserved(self.persistence, owner_id=self.owner_id, case_id=candidate)
            next_case_id = self.workflow._generate_case_id(year)
            if number_is_reserved(
                self.persistence, owner_id=self.owner_id, case_id=next_case_id
            ):
                raise ValueError("Case number reserved by verified backup")
            with self.persistence._lock:
                pending = self.persistence._db.execute(
                    "SELECT request_id,status FROM storage_provisioning "
                    "WHERE owner_id=? AND tax_year=? AND case_id=?",
                    (self.owner_id, year, next_case_id),
                ).fetchone()
            if pending and pending["status"] != "RETRYABLE_FAILURE":
                raise ValueError("existing storage intent requires reconciliation")
            request_id = pending["request_id"] if pending else "LOCAL-" + uuid4().hex
            result = self.workflow.create(CaseCreationRequest(
                request_id=request_id,
                owner_type=OwnerType.PERSON,
                owner_reference=self.owner_id,
                tax_period=TaxPeriod("CALENDAR_YEAR", year),
                case_type=CaseType.INDIVIDUAL,
                assessment_mode=AssessmentMode(assessment),
                requested_by=self.owner_id,
                requested_at=utc_now(),
            ))
            self._reload()
            return result.case_id


def create_local_case_app(*, kernel_dispatch=None, family_gateway=None,family_binding=None,case_host=None):
    host = case_host if case_host is not None else LocalCaseHost()
    from agent_lab.option_b_family_binding import BoundFamilyIdentityGateway
    from agent_lab.family_local_runtime import LocalFamilyRuntime
    if family_gateway is not None and not isinstance(family_gateway,(BoundFamilyIdentityGateway,LocalFamilyRuntime)):family_gateway=None
    if family_gateway is None:
        from agent_lab.option_b_family_binding import compose_family_gateway
        family_gateway=compose_family_gateway(host,family_binding)
    b2_blocker=None
    if family_gateway is None and family_binding is None and (host.root/'identity.sqlite').is_file():
        try:family_gateway=LocalFamilyRuntime(host)
        except Exception:b2_blocker='B2_OWNER_ENROLLMENT_OR_RECOVERY_REQUIRED'
    if kernel_dispatch is None:
        from agent_lab.case_analysis_kernel_dispatch import CaseAnalysisKernelDispatcher
        from agent_lab.case_analysis_gemini_worker import GeminiCaseDocumentWorker
        kernel_dispatch = CaseAnalysisKernelDispatcher(
            host.root / 'orchestrator-kernel.sqlite',
            Path(__file__).resolve().parents[2] / 'contracts' / 'orchestrator' / 'v1',
            worker=GeminiCaseDocumentWorker(host, max_documents=int(os.environ.get('AI_TAX_AGENT_ANALYSIS_MAX_DOCUMENTS', '20'))))
    app = create_dashboard_app(read_cases=host.read_cases, create_real_case=host.create_case, preview_next_case_id=host.preview_next_case_id, family_gateway=family_gateway)
    if family_gateway is None:
        from agent_lab.option_b_family_binding import local_family_prerequisite
        app.state.family_blocker = local_family_prerequisite(host.root)
        if b2_blocker:app.state.family_blocker=b2_blocker
    from fastapi import Form, HTTPException, Request
    from fastapi.responses import JSONResponse

    from agent_lab.case_analysis_executor import (AnalysisRequest, CaseAnalysisExecutor,
                                                  AnalysisExecutionBlocked)
    from agent_lab.orchestrator_kernel import KernelError

    def verify_analysis_case(case_id, tax_year, owner_id):
        if owner_id != host.owner_id:
            return False
        with host.persistence._lock:
            host.persistence._verify_all()
            host.persistence._verify_anchor()
            host.persistence._authorize(owner_id, case_id, tax_year)
        return True

    analysis_executor = (CaseAnalysisExecutor(verify_case=verify_analysis_case,
                                             kernel_dispatch=kernel_dispatch)
                         if kernel_dispatch is not None else None)

    @app.post('/cases/analysis/execute')
    async def execute_case_analysis(request: __import__('fastapi').Request, case_id: str = Form(...),
                                    tax_year: int = Form(...), successor_task_id: str | None = Form(None),
                                    scope: str = Form('CASE'), document_id: str | None = Form(None),
                                    execution_intent: str = Form('NORMAL'), request_id: str | None = Form(None),
                                    expected_sha256: str | None = Form(None)):
        if (request.headers.get('origin') != 'http://127.0.0.1:8766'
                or request.headers.get('host') != '127.0.0.1:8766'):
            raise HTTPException(status_code=403, detail='Origin rejected')
        if analysis_executor is None:
            raise HTTPException(status_code=503, detail='Authorized Kernel dispatcher unavailable')
        try:
            from starlette.concurrency import run_in_threadpool
            receipt = await run_in_threadpool(analysis_executor.execute, AnalysisRequest(case_id, tax_year, host.owner_id, successor_task_id,
                scope,document_id,execution_intent,request_id,expected_sha256))
        except (AnalysisExecutionBlocked, PermissionError, ValueError, KernelError) as exc:
            raise HTTPException(status_code=409, detail='Kernel execution rejected') from exc
        return JSONResponse(receipt, headers={'Cache-Control': 'no-store'})

    @app.get('/cases/analysis/verified-results')
    async def verified_case_results(request: __import__('fastapi').Request,case_id: str,tax_year: int):
        if request.headers.get('host')!='127.0.0.1:8766' or request.headers.get('origin') not in (None,'http://127.0.0.1:8766'):
            raise HTTPException(status_code=403,detail='Origin rejected')
        try:
            if not verify_analysis_case(case_id,tax_year,host.owner_id):raise PermissionError()
            from agent_lab.case_analysis_projection import read
            from starlette.concurrency import run_in_threadpool
            value=await run_in_threadpool(read,kernel_dispatch,AnalysisRequest(case_id,tax_year,host.owner_id))
            return JSONResponse({'case_id':case_id,'tax_year':tax_year,'result':value},headers={'Cache-Control':'no-store'})
        except Exception as exc:
            raise HTTPException(status_code=409,detail='Verified case result unavailable') from exc

    @app.post('/cases/analysis/retry/prepare')
    async def prepare_document_retry(request: __import__('fastapi').Request, case_id: str = Form(...),
                                     tax_year: int = Form(...), failed_task_id: str = Form(...)):
        if request.headers.get('origin')!='http://127.0.0.1:8766' or request.headers.get('host')!='127.0.0.1:8766':
            raise HTTPException(status_code=403,detail='Origin rejected')
        try:
            if not verify_analysis_case(case_id,tax_year,host.owner_id):raise PermissionError()
            from starlette.concurrency import run_in_threadpool
            plan=await run_in_threadpool(kernel_dispatch.prepare_retry,AnalysisRequest(case_id,tax_year,host.owner_id),failed_task_id)
            return JSONResponse(plan,headers={'Cache-Control':'no-store'})
        except (PermissionError,ValueError,KernelError) as exc:
            raise HTTPException(status_code=409,detail='Verified recovery plan unavailable') from exc

    @app.post('/cases/analysis/retry/approve')
    async def approve_document_retry(request: __import__('fastapi').Request, case_id: str = Form(...),
                                     tax_year: int = Form(...), successor_task_id: str = Form(...), acknowledgement: str = Form(...)):
        if request.headers.get('origin')!='http://127.0.0.1:8766' or request.headers.get('host')!='127.0.0.1:8766':
            raise HTTPException(status_code=403,detail='Origin rejected')
        # The existing contract forbids an HTTP caller from minting Owner Human
        # Gate authority. Host/Origin authenticate neither a person nor a token.
        # Keep this closed until an accepted Owner authentication boundary exists.
        raise HTTPException(status_code=409, detail='OWNER_AUTHENTICATION_REQUIRED')

    @app.get('/cases/analysis/progress')
    async def case_analysis_progress(request: __import__('fastapi').Request, case_id: str, tax_year: int):
        from starlette.concurrency import run_in_threadpool
        if (request.headers.get('host') != '127.0.0.1:8766'
                or request.headers.get('origin') not in (None, 'http://127.0.0.1:8766')):
            raise HTTPException(status_code=403, detail='Origin rejected')
        try:
            if not verify_analysis_case(case_id, tax_year, host.owner_id):
                raise PermissionError('Case unavailable')
            result = await run_in_threadpool(kernel_dispatch.progress,
                AnalysisRequest(case_id, tax_year, host.owner_id))
            return JSONResponse(result, headers={'Cache-Control': 'no-store'})
        except Exception as exc:
            raise HTTPException(status_code=409, detail='Verified execution progress unavailable') from exc

    @app.get('/cases/analysis/readiness')
    async def analysis_readiness(case_id: str, tax_year: int):
        # Read-only preflight. UI-02 does not authorize or launch an analysis run.
        try:
            from starlette.concurrency import run_in_threadpool
            inventory = await run_in_threadpool(getattr(host,'list_analysis_documents',host.list_case_documents), case_id, tax_year)
            files = inventory['files']
            from collections import Counter
            from pathlib import PurePosixPath
            type_counts = Counter()
            for f in files:
                suffix = PurePosixPath(f['name']).suffix.lower().lstrip('.')
                mime = f['mime_type'].lower()
                label = {
                    'jpeg': 'JPEG', 'jpg': 'JPEG', 'png': 'PNG',
                    'tif': 'TIFF', 'tiff': 'TIFF', 'webp': 'WebP',
                    'pdf': 'PDF', 'csv': 'CSV',
                }.get(suffix)
                if label is None:
                    label = {'application/pdf': 'PDF', 'text/csv': 'CSV',
                             'image/jpeg': 'JPEG', 'image/png': 'PNG',
                             'image/tiff': 'TIFF', 'image/webp': 'WebP'}.get(mime, 'OTHER')
                type_counts[label] += 1
            return JSONResponse({'case_id': case_id, 'tax_year': tax_year,
                'analysis_command_version':1,
                'inventory_verified': True, 'documents_count': len(files),
                'document_types': dict(sorted(type_counts.items())),
                'document_targets':[{'id':f['id'],'name':f['name'],'mime_type':f['mime_type']} for f in files],
                'kernel_ready': analysis_executor is not None,
                'gemini_ready': bool(os.environ.get('GEMINI_API_KEY')),
                'analysis_launch_available': bool(analysis_executor is not None
                    and files and any(f['mime_type'] in ('application/pdf','text/csv') for f in files)),
                'reason': ('READY' if analysis_executor is not None
                    and files and any(f['mime_type'] in ('application/pdf','text/csv') for f in files)
                    else 'UNSUPPORTED_DOCUMENT_TYPE_OR_KERNEL_UNAVAILABLE')},
                headers={'Cache-Control': 'no-store'})
        except Exception:
            return JSONResponse({'case_id': case_id, 'tax_year': tax_year,
                'inventory_verified': False, 'analysis_launch_available': False,
                'reason': 'PREFLIGHT_FAILED'}, status_code=503,
                headers={'Cache-Control': 'no-store'})

    @app.post("/cases/delete/preview")
    async def preview_empty_case(request: __import__("fastapi").Request, case_id: str = Form(...), tax_year: int = Form(...)):
        if request.headers.get("origin") != "http://127.0.0.1:8766" or request.headers.get("host") != "127.0.0.1:8766":
            raise HTTPException(status_code=403, detail="Origin rejected")
        try:
            result = host.preview_empty_case_deletion(case_id, tax_year)
        except Exception:
            return JSONResponse({"ready": False, "database_ready": False,
                                 "drive_ready": False, "reason": "Verification failed or case not empty"},
                                status_code=409, headers={"Cache-Control": "no-store"})
        return JSONResponse({"ready": True, "database_ready": result.sqlite_ready,
                             "drive_ready": result.drive_ready, "case_id": result.case_id,
                             "tax_year": result.tax_year,
                             "deletion_enabled": True}, headers={"Cache-Control": "no-store"})

    @app.post('/cases/delete/confirm')
    async def confirm_empty_case(request: __import__('fastapi').Request,
                                 case_id: str = Form(...), tax_year: int = Form(...),
                                 confirmation: str = Form(...)):
        if (request.headers.get('origin') != 'http://127.0.0.1:8766'
                or request.headers.get('host') != '127.0.0.1:8766'):
            raise HTTPException(status_code=403, detail='Origin rejected')
        if confirmation != case_id:
            raise HTTPException(status_code=400, detail='Confirmation mismatch')
        try:
            result = host.delete_empty_case(case_id, tax_year)
        except Exception:
            return JSONResponse({'deleted': False, 'reason': 'Deletion failed or requires reconciliation',
                                 'verify_both_sources': True}, status_code=409,
                                headers={'Cache-Control': 'no-store'})
        return JSONResponse({'deleted': True, **result}, headers={'Cache-Control': 'no-store'})

    @app.get('/cases/documents/inventory')
    async def case_documents_inventory(case_id: str, tax_year: int):
        try:
            result = host.list_case_documents(case_id, tax_year)
        except Exception:
            return JSONResponse({'ready': False, 'reason': 'Case document scope unavailable'},
                                status_code=409, headers={'Cache-Control': 'no-store'})
        return JSONResponse({'ready': True, **result}, headers={'Cache-Control': 'no-store'})

    @app.post('/cases/documents/upload')
    async def case_document_upload(request: __import__("fastapi").Request, case_id: str = Form(...),
                                   tax_year: int = Form(...), document: __import__('fastapi').UploadFile = __import__('fastapi').File(...)):
        if (request.headers.get('origin') != 'http://127.0.0.1:8766'
                or request.headers.get('host') != '127.0.0.1:8766'):
            raise HTTPException(status_code=403, detail='Origin rejected')
        if document.size is not None and document.size > 20 * 1024 * 1024:
            raise HTTPException(status_code=413, detail='Document too large')
        content = await document.read(20 * 1024 * 1024 + 1)
        if len(content) > 20 * 1024 * 1024:
            raise HTTPException(status_code=413, detail='Document too large')
        try:
            result = host.upload_case_document(case_id, tax_year, document.filename or '', content)
        except ValueError as exc:
            return JSONResponse({'uploaded': False, 'reason': str(exc)}, status_code=400,
                                headers={'Cache-Control': 'no-store'})
        except Exception:
            return JSONResponse({'uploaded': False, 'reason': 'Upload failed or requires verification'},
                                status_code=409, headers={'Cache-Control': 'no-store'})
        return JSONResponse({'uploaded': True, **result}, headers={'Cache-Control': 'no-store'})

    @app.get('/cases/documents/view')
    async def view_case_document(case_id: str,tax_year: int,document_id: str):
        from fastapi.responses import Response
        try:
            entry,content=host.get_case_document(case_id,tax_year,document_id)
        except Exception:
            raise HTTPException(status_code=404,detail='Document unavailable')
        mime=entry['mime_type']
        if mime not in {'application/pdf','image/jpeg','image/png','image/webp','image/tiff'}:
            raise HTTPException(status_code=415,detail='Preview not supported')
        return Response(content,media_type=mime,headers={
            'Content-Disposition':'inline',
            'Cache-Control':'no-store',
            'X-Content-Type-Options':'nosniff',
            'Content-Security-Policy':"default-src 'none'; sandbox",
        })

    @app.post('/cases/documents/delete')
    async def delete_case_document(request: __import__('fastapi').Request,
                                   case_id: str = Form(...),tax_year: int = Form(...),
                                   document_id: str = Form(...)):
        if (request.headers.get('origin') != 'http://127.0.0.1:8766'
                or request.headers.get('host') != '127.0.0.1:8766'):
            raise HTTPException(status_code=403,detail='Origin rejected')
        try:
            result=host.trash_case_document(case_id,tax_year,document_id)
        except Exception:
            return JSONResponse({'deleted':False,'reason':'Document scope or deletion verification failed'},
                                status_code=409,headers={'Cache-Control':'no-store'})
        return JSONResponse(result,headers={'Cache-Control':'no-store'})

    from agent_lab.case_backup_dashboard import attach_case_backup_routes
    attach_case_backup_routes(app, host)
    from agent_lab.gemini_preview_route import router as gemini_preview_router
    app.include_router(gemini_preview_router)
    app.state.local_case_host = host
    app.state.product_case_source = "canonical-sqlite"
    return app


app = create_local_case_app()
