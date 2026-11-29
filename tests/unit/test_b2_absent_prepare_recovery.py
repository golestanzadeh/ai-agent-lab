"""Actual temporary B2 authorities, explicit PREPARE failure; no live data."""
from copy import deepcopy
from contextlib import contextmanager
from datetime import datetime,timedelta,timezone
from unittest.mock import patch
from uuid import uuid4
import asyncio
import httpx
import pytest
from agent_lab.family_identity_gateway import FamilyMutationPending,FamilyRelationshipInputError
from agent_lab.identity_atomic_mutation import load
from agent_lab.identity_local_profile import issue,ABSENT_ABORT
from agent_lab.family_local_runtime import LocalFamilyRuntime
from agent_lab.orchestrator_kernel import OrchestratorKernel,PermissionDenied
from test_family_b2_runtime import runtime
from test_identity_logical_runtime import KERNEL,OWNER
from test_orchestrator_kernel import CONTRACT_ROOT


def setup(path):
    host,k,f=runtime(path)
    for name in ('One','Two'):
        f.mutate('C1',2025,'RUN-RECOVERY','create',dict(first_name='Synthetic',last_name=name,birth_date='1980-01-01',role='OTHER_DEPENDENT_OR_RELEVANT_PERSON'))
    people=f.read('C1',2025,'RUN-RECOVERY')['people'];subjects=sorted(p['person_id'] for p in people)
    values=dict(subject_a_id=subjects[0],subject_b_id=subjects[1],relationship_type='MARRIAGE',valid_from='2025-01-01',valid_to_exclusive='')
    return host,k,f,values


def fail_prepare(f,values):
    # Reproduces the exact production stage: signed/authorized PREPARE reaches
    # Identity preview, which rejects and rolls back before storing a TX.
    with patch('agent_lab.identity_atomic_mutation.preview',side_effect=ValueError('B2 case relationship validity')),pytest.raises(FamilyMutationPending) as error:
        f.mutate('C1',2025,'RUN-RECOVERY','relationship',values)
    txid=error.value.workflow_id
    with f.authority() as a:assert load(a,'TX:'+txid) is None
    return txid


@pytest.mark.parametrize('crash',['B2_IDENTITY:BEFORE_COMMIT','B2_IDENTITY:AFTER_COMMIT'])
def test_absent_prepare_abort_crash_restart_idempotence_and_no_reuse(tmp_path,crash):
    host,k,f,values=setup(tmp_path)
    try:
        txid=fail_prepare(f,values)
        state=k._identity_payload('identity_kernel_state','deployment_id','B2-TEST');prior=deepcopy(state['mutations'][txid]['prepare_request'])
        with f.authority() as a:before=deepcopy(a._logical_row());auth_before=a._db.execute("SELECT COUNT(*) FROM identity_mutation_record WHERE key LIKE 'AUTH:%'").fetchone()[0]
        factory=f._client._authority_factory
        @contextmanager
        def faulty():
            with factory() as a:
                def fault(stage):
                    if stage==crash:raise RuntimeError('abort crash boundary')
                a._fault=fault;yield a
        f._client._authority_factory=faulty
        with pytest.raises(RuntimeError):f.terminate_failed_relationship('C1',2025,'RUN-RECOVERY',txid)
        f._client._authority_factory=factory
        k.close();k=OrchestratorKernel(tmp_path/'kernel.sqlite',CONTRACT_ROOT.parent/'v2')
        fresh=LocalFamilyRuntime(host,kernel=k,kernel_key=KERNEL,identity_key=OWNER)
        class Later(datetime):
            @classmethod
            def now(cls,tz=None):return datetime.now(timezone.utc)+timedelta(hours=1)
        with patch('agent_lab.identity_local_profile.datetime',Later):
            reply=fresh.terminate_failed_relationship('C1',2025,'RUN-RECOVERY',txid)
        assert reply['outcome']=='ABORTED' and reply['receipt']=='' and reply['result']==''
        assert fresh.terminate_failed_relationship('C1',2025,'RUN-RECOVERY',txid)==reply
        assert k._identity_payload('identity_kernel_state','deployment_id','B2-TEST')['active_transaction'] is None
        assert fresh.pending('C1',2025,'RUN-RECOVERY')==[]
        data=fresh.read('C1',2025,'RUN-RECOVERY');assert len(data['people'])==2 and not data['relationships']
        assert data['terminal_workflows']==[dict(workflow_id=txid,action='relationship',status='TERMINAL_ABORTED')]
        with fresh.authority() as a:
            tomb=load(a,'TX:'+txid);assert tomb['state']=='ABORTED' and tomb['termination']['contract']==ABSENT_ABORT
            assert tomb['prepare_request']==prior and a._logical_row()==before
            assert a._db.execute("SELECT COUNT(*) FROM identity_mutation_record WHERE key LIKE 'AUTH:%'").fetchone()[0]==auth_before
            a._verify_audit_continuity();a._verify_data_integrity();a._verify_logical_integrity()
        args={key:prior[key] for key in ('manifest_id','task_id','run_id','case_id','authorization_references','transaction_id')}
        with pytest.raises((PermissionError,PermissionDenied)):issue(k,**args,tax_year=2025,deployment_id='B2-TEST',operation='BIND_RELATIONSHIP',payload=prior['payload'],message_type='PREPARE_MUTATION',signing_key=KERNEL,key_id='B2-KERNEL-V1',recovery=True)
        args['transaction_id']='tx:v1:'+str(uuid4())
        with pytest.raises((PermissionError,PermissionDenied)):fresh._client._local(**args,tax_year=2025,message_type='PREPARE_MUTATION',operation='BIND_RELATIONSHIP',payload=prior['payload'])
    finally:k.close()


def test_abort_rejects_scope_artifact_substitution_and_other_active(tmp_path):
    host,k,f,values=setup(tmp_path)
    try:
        txid=fail_prepare(f,values);state=k._identity_payload('identity_kernel_state','deployment_id','B2-TEST');prior=state['mutations'][txid]['prepare_request']
        with pytest.raises(Exception):f.terminate_failed_relationship('C2',2025,'RUN-RECOVERY',txid)
        other='tx:v1:'+str(uuid4());state['active_transaction']=other
        with k.atomic_execution():k._store_identity_payload('identity_kernel_state','deployment_id','B2-TEST',state)
        with pytest.raises(Exception):f.terminate_failed_relationship('C1',2025,'RUN-RECOVERY',txid)
        state['active_transaction']=txid
        with k.atomic_execution():k._store_identity_payload('identity_kernel_state','deployment_id','B2-TEST',state)
        request=issue(k,deployment_id='B2-TEST',**{key:prior[key] for key in ('manifest_id','task_id','run_id','case_id','authorization_references','transaction_id')},tax_year=2025,operation='BIND_RELATIONSHIP',payload={'original_request_digest':prior['request_digest']},message_type='ABORT_PREPARED',signing_key=KERNEL,key_id='B2-KERNEL-V1',recovery=True)
        with f.authority() as a:
            for field in ('case_id','tax_year','run_id','task_id','manifest_id','request_digest'):
                substituted=deepcopy(prior);substituted[field]='SUBSTITUTED'
                with pytest.raises(Exception):a.execute_local_identity(request,allowed_case_ids=frozenset({'C1'}),original_prepare=substituted)
                assert load(a,'TX:'+txid) is None
            with pytest.raises(PermissionError):a.execute_local_identity(request,allowed_case_ids=frozenset({'C1'}))
    finally:k.close()


def test_relationship_preflight_rejects_names_dates_membership_before_grant(tmp_path):
    host,k,f,values=setup(tmp_path)
    try:
        for changed in [dict(subject_a_id='Synthetic One'),dict(valid_from='2010-06-01'),dict(valid_from='2010-01-06'),dict(subject_b_id=values['subject_a_id']),dict(valid_to_exclusive='2026-02-01')]:
            with patch.object(f,'grant',side_effect=AssertionError('must validate before issuing any grant')),pytest.raises(FamilyRelationshipInputError):
                f.mutate('C1',2025,'RUN-RECOVERY','relationship',{**values,**changed})
        with patch.object(f,'grant',side_effect=AssertionError('must reject cross-case membership before grant')),pytest.raises(FamilyRelationshipInputError):
            f.mutate('C2',2025,'RUN-RECOVERY','relationship',values)
        original=values['subject_a_id'];reversed_values={**values,'subject_a_id':values['subject_b_id'],'subject_b_id':original}
        result=f.mutate('C1',2025,'RUN-RECOVERY','relationship',reversed_values);assert result['status']=='COMMITTED_FINAL'
        relation=f.read('C1',2025,'RUN-RECOVERY')['relationships'][0]
        assert relation['subject_a_id']==values['subject_a_id'] and relation['subject_b_id']==values['subject_b_id']
    finally:k.close()


def test_prepared_identity_is_not_an_absent_prepare_abort(tmp_path):
    host,k,f,values=setup(tmp_path)
    try:
        send=f._client._local
        def before_commit(**kwargs):
            if kwargs['message_type']=='COMMIT_MUTATION':raise RuntimeError('stop after actual PREPARE')
            return send(**kwargs)
        with patch.object(f._client,'_local',side_effect=before_commit),pytest.raises(FamilyMutationPending) as error:
            f.mutate('C1',2025,'RUN-RECOVERY','relationship',values)
        txid=error.value.workflow_id
        with pytest.raises(Exception):f.terminate_failed_relationship('C1',2025,'RUN-RECOVERY',txid)
        with f.authority() as a:
            tx=load(a,'TX:'+txid);assert tx['state']=='PREPARED' and 'termination' not in tx
            assert load(a,'AUTH:'+tx['authorization_event_id'])['state']=='RESERVED'
    finally:k.close()


def test_relationship_http_validation_and_bilingual_selectors(tmp_path):
    from agent_lab.ui_dashboard import create_dashboard_app,DashboardCase
    from agent_lab.ipc_wire_primitives import canonical_json_bytes
    host,k,f,values=setup(tmp_path)
    try:
        app=create_dashboard_app(read_cases=lambda:(DashboardCase('C1',2025,'CREATED'),),family_gateway=f)
        async def check():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://127.0.0.1:8766') as b:
                with patch.object(f,'grant',side_effect=AssertionError('invalid input must not issue grants')):
                    r=await b.post('/family/persons?case_id=C1&tax_year=2025&run_id=RUN-RECOVERY',headers={'Origin':'http://127.0.0.1:8766','Content-Type':'application/json'},content=canonical_json_bytes(dict(action='relationship',values={**values,'valid_from':'2010-06-01'})))
                    assert r.status_code==422 and r.json()['detail']=='FAMILY_RELATIONSHIP_CASE_YEAR_REQUIRED'
                for lang in ('fa-IR','de-DE'):
                    r=await b.get('/?tab=family&case_id=C1&run_id=RUN-RECOVERY&lang='+lang)
                    assert '<select name="subject_a_id"' in r.text and '<select name="subject_b_id"' in r.text
                    assert ('تاریخ تاریخی ازدواج' if lang=='fa-IR' else 'historische Heiratsdatum') in r.text
        asyncio.run(check())
    finally:k.close()
