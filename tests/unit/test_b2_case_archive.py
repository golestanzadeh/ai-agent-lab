"""Focused archive delta only. Native UI is a fixture; all stores/signatures real."""
from datetime import datetime,timezone,timedelta
from unittest.mock import patch
from types import SimpleNamespace
import json,sqlite3,asyncio
import pytest,httpx
from agent_lab import owner_identity_broker as broker
from agent_lab.b2_case_archive import begin,execute,preview,CASE,YEAR
from agent_lab.case_persistence import SQLiteCasePersistence,CaseRevisionConflict,CasePersistenceError
from agent_lab.family_local_runtime import LocalFamilyRuntime
from agent_lab.orchestrator_kernel import OrchestratorKernel, PermissionDenied
from agent_lab.ui_dashboard import create_dashboard_app,DashboardCase
from test_owner_identity_consent import runtime,enroll
from test_identity_logical_runtime import KERNEL,OWNER
from test_case_persistence import _case,KEY
from test_orchestrator_kernel import CONTRACT_ROOT

@pytest.fixture
def setup(tmp_path):
    host,k=runtime(tmp_path)
    store=SQLiteCasePersistence(tmp_path/'cases.sqlite',integrity_key=KEY)
    for case in [CASE,'CASE-2025-0001','CASE-2024-0001']:
        store.register_case(*_case(case,host.owner_id,2024 if '2024' in case else YEAR),ui_owner_id=host.owner_id)
    host.persistence=store;host.registry=store.load_runtime(owner_id=host.owner_id,allowed_case_ids=frozenset([CASE,'CASE-2025-0001','CASE-2024-0001'])).registry
    with patch('agent_lab.owner_identity_keys.load_key',return_value=KERNEL),patch('agent_lab.owner_identity_consent.verify_native') as native:
        enroll(host,k);f=LocalFamilyRuntime(host,kernel=k,kernel_key=KERNEL,identity_key=OWNER)
        yield host,k,f,native
    k.close();store.close()

def budget(f):
    marker=f.kernel._identity_payload('identity_kernel_state','deployment_id','b2-archive:v1:'+CASE)
    return f.kernel._connection.execute('SELECT tool_calls_used FROM budget_usage WHERE manifest_id=?',(marker['manifest_id'],)).fetchone()[0]


def approve(f,intent,values):
    return f.approve(f.kernel,deployment_id=f.deployment,nonce=intent['nonce'],confirmed_values=values,clock=lambda:datetime.now(timezone.utc))

def test_archive_atomic_persistent_navigation_and_preservation(setup,tmp_path):
    host,k,f,native=setup;p=host.persistence
    real=[tuple(r) for r in p._db.execute("SELECT * FROM case_record WHERE case_id<>? ORDER BY case_id",(CASE,))]
    identity=(tmp_path/'identity.sqlite').read_bytes()
    intent,values=begin(f);approve(f,intent,values);result=execute(f)
    assert result['status']=='ARCHIVED' and native.call_count==2 and budget(f)==1
    assert p._db.execute('SELECT lifecycle_status FROM case_record WHERE case_id=?',(CASE,)).fetchone()[0]=='ARCHIVED'
    assert json.loads(p._db.execute('SELECT payload FROM case_state WHERE case_id=?',(CASE,)).fetchone()[0])['lifecycle_status']=='ARCHIVED'
    assert real==[tuple(r) for r in p._db.execute("SELECT * FROM case_record WHERE case_id<>? ORDER BY case_id",(CASE,))]
    assert identity==(tmp_path/'identity.sqlite').read_bytes()
    assert p._db.execute('SELECT count(*) FROM ui_case_authorization').fetchone()[0]==3
    for action in [lambda:f.read(CASE,YEAR,'RUN-B2-UCV-OPERATIONAL'),lambda:p.mutate_state(owner_id=host.owner_id,case_id=CASE,tax_year=YEAR,request_id='REOPEN',expected_revision=2,lifecycle_status='ACTIVE'),lambda:f.resolve_run(CASE,YEAR)]:
        with pytest.raises(PermissionError):action()
    events=p._db.execute('SELECT count(*) FROM case_audit').fetchone()[0]
    assert execute(f)==result and budget(f)==1 and p._db.execute('SELECT count(*) FROM case_audit').fetchone()[0]==events
    p.close();host.persistence=SQLiteCasePersistence(tmp_path/'cases.sqlite',integrity_key=KEY)
    assert execute(f)==result
    # Dashboard consumes canonical active-case projection, with no synthetic fallback.
    cases=host.persistence.load_runtime(owner_id=host.owner_id,allowed_case_ids=frozenset([CASE,'CASE-2025-0001','CASE-2024-0001'])).registry
    app=create_dashboard_app(read_cases=lambda:tuple(DashboardCase(c.case_id,c.tax_period.year,c.lifecycle_status.value) for c in cases.all_records() if c.lifecycle_status.value!='ARCHIVED'),family_gateway=f)
    async def check():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://127.0.0.1:8766') as client:
            r=await client.get('/?tab=cases&lang=fa-IR');assert r.status_code==200
            assert CASE not in r.text and 'CASE-2025-0001' in r.text
            r=await client.get('/family/persons',params=dict(case_id=CASE,tax_year=YEAR,run_id='RUN-B2-UCV-OPERATIONAL'));assert r.status_code in {403,409,503}
    asyncio.run(check());host.persistence.close()

@pytest.mark.parametrize('boundary',['AFTER_RECORD','BEFORE_COMMIT','AFTER_COMMIT'])
def test_archive_crash_atomicity_and_exact_recovery(setup,tmp_path,boundary):
    host,k,f,_=setup;p=host.persistence
    intent,values=begin(f);approve(f,intent,values)
    def fault(stage):
        if stage==boundary:raise RuntimeError('injected '+stage)
    p._archive_fault=fault
    with pytest.raises(RuntimeError):execute(f)
    assert budget(f)==1
    if boundary!='AFTER_COMMIT':
        assert preview(p,host.owner_id)==values
    p.close();host.persistence=SQLiteCasePersistence(tmp_path/'cases.sqlite',integrity_key=KEY)
    k.close();k=OrchestratorKernel(tmp_path/'kernel.sqlite',CONTRACT_ROOT.parent/'v2')
    f.kernel=k
    result=execute(f);assert result['status']=='ARCHIVED' and budget(f)==1
    host.persistence._verify_all();host.persistence._verify_anchor()
    assert host.persistence._db.execute("SELECT count(*) FROM case_audit WHERE action='CASE_SYNTHETIC_ARCHIVED'").fetchone()[0]==1
    assert execute(f)==result and budget(f)==1
    k.close();host.persistence.close()

def test_archive_denies_scope_authority_expiry_revocation_and_revision(setup):
    host,k,f,native=setup;p=host.persistence
    for args in [(host.owner_id,'CASE-2025-0001',2025),(host.owner_id,CASE,2024),('OTHER',CASE,2025)]:
        with pytest.raises(PermissionError):preview(p,*args)
    intent,values=begin(f)
    with pytest.raises(PermissionError):execute(f)
    with pytest.raises(PermissionError):approve(f,intent,{**values,'reason':'SUBSTITUTED'})
    approve(f,intent,values)
    with pytest.raises(PermissionError):execute(f,clock=lambda:datetime.now(timezone.utc)+timedelta(days=1))
    state=broker._load(k,f.deployment);state['revoked']=True
    with k.atomic_execution():broker._save(k,f.deployment,state)
    with pytest.raises(PermissionError):execute(f)
    state['revoked']=False
    with k.atomic_execution():broker._save(k,f.deployment,state)
    p.mutate_state(owner_id=host.owner_id,case_id=CASE,tax_year=YEAR,request_id='CONCURRENT',expected_revision=1,documents_ref='CHANGED')
    with pytest.raises(CaseRevisionConflict):execute(f)
    assert p.get_state(owner_id=host.owner_id,case_id=CASE,tax_year=YEAR).state.lifecycle_status!='ARCHIVED'
    assert native.call_count==2

def test_archive_kill_switch_cancel_and_unresolved_work_fail_closed(setup):
    host,k,f,native=setup
    intent,values=begin(f)
    from agent_lab.owner_identity_consent import NativeConsentError
    with patch('agent_lab.owner_identity_consent.verify_native',side_effect=NativeConsentError('B2_CONSENT_NOT_VERIFIED')):
        with pytest.raises(PermissionError):approve(f,intent,values)
    with pytest.raises(PermissionError):execute(f)
    approve(f,intent,values)
    state=k._identity_payload('identity_kernel_state','deployment_id',f.deployment)
    state['active_transaction']='OTHER-TX'
    with k.atomic_execution():k._store_identity_payload('identity_kernel_state','deployment_id',f.deployment,state)
    with pytest.raises(PermissionError):execute(f)
    state['active_transaction']=None
    with k.atomic_execution():k._store_identity_payload('identity_kernel_state','deployment_id',f.deployment,state)
    k.set_kill_switch('HALTED',actor_id='HUMAN_PROJECT_OWNER',authority_reference='TEST-HALT')
    with pytest.raises(PermissionDenied):execute(f)
    assert preview(host.persistence,host.owner_id)==values



def test_archive_anchor_repair_rejects_tampered_old_anchor(setup,tmp_path):
    host,k,f,_=setup;p=host.persistence
    intent,values=begin(f);approve(f,intent,values)
    p._archive_fault=lambda stage: (_ for _ in ()).throw(RuntimeError('crash')) if stage=='AFTER_COMMIT' else None
    with pytest.raises(RuntimeError):execute(f)
    anchor=json.loads(p._anchor_path.read_text());anchor['head_digest']='0'*64
    p._anchor_path.write_text(json.dumps(anchor));p.close()
    with pytest.raises(CasePersistenceError):SQLiteCasePersistence(tmp_path/'cases.sqlite',integrity_key=KEY)
