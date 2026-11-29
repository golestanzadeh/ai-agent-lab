"""Owner-approved explicit primary association; canonical temporary stores."""
import asyncio
from contextlib import contextmanager
from unittest.mock import patch
import httpx
import pytest
from agent_lab.ui_dashboard import create_dashboard_app,DashboardCase
from agent_lab.ipc_wire_primitives import canonical_json_bytes as C
from agent_lab.family_local_runtime import LocalFamilyRuntime
from agent_lab.orchestrator_kernel import OrchestratorKernel
from agent_lab.identity_atomic_mutation import load
from test_family_b2_runtime import runtime
from test_identity_logical_runtime import KERNEL,OWNER
from test_orchestrator_kernel import CONTRACT_ROOT

QUERY='?case_id=C1&tax_year=2025&run_id=RUN-PRIMARY'
HEADERS={'Origin':'http://127.0.0.1:8766','Content-Type':'application/json'}


def test_explicit_primary_create_reassign_remove_atomic_restart(tmp_path):
    host,k,f=runtime(tmp_path);original_owner=host.registry.get('C1').owner_id
    app=create_dashboard_app(read_cases=lambda:(DashboardCase('C1',2025,'CREATED'),),family_gateway=f)
    async def flow():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://127.0.0.1:8766') as b:
            async def post(action,values):return await b.post('/family/persons'+QUERY,headers=HEADERS,content=C(dict(action=action,values=values)))
            for name in ('Synthetic One','Synthetic Two'):
                r=await post('create',dict(first_name=name,last_name='Test',birth_date='1980-01-01',role='OTHER_DEPENDENT_OR_RELEVANT_PERSON'))
                assert r.status_code==200,r.text
            people=(await b.get('/family/persons'+QUERY)).json()['people'];one,two=people
            values=dict(action='CREATE',person_id=one['person_id'],binding_id=one['binding_id'],replacement_role='')
            with patch.object(f,'approve',wraps=f.approve) as native:
                r=await post('primary_association',values);assert r.status_code==200,r.text
                assert native.call_count==1
                r=await post('primary_association',values);assert r.status_code==409
                assert native.call_count==1  # duplicate rejected before another confirmation
                values.update(action='REASSIGN',person_id=two['person_id'],binding_id=two['binding_id'],replacement_role='OTHER_DEPENDENT_OR_RELEVANT_PERSON')
                authority=f._client._authority_factory;failed=[False]
                @contextmanager
                def faulty():
                    with authority() as owner:
                        def fault(stage):
                            if stage=='B2_IDENTITY:BEFORE_COMMIT' and not failed[0]:
                                for row in owner._db.execute("SELECT key FROM identity_mutation_record WHERE key LIKE 'TX:%'"):
                                    tx=load(owner,row[0])
                                    if tx.get('state')=='LOCAL_COMMITTED':
                                        failed[0]=True;raise RuntimeError('rollback both primary changes')
                        owner._fault=fault;yield owner
                f._client._authority_factory=faulty
                r=await post('primary_association',values);assert r.status_code==409,r.text
                f._client._authority_factory=authority
                with f.authority() as owner:
                    rows=owner._db.execute("SELECT subject_id FROM case_party_role WHERE case_id='C1' AND role='PRIMARY_TAXPAYER'").fetchall()
                    assert [r[0] for r in rows]==[one['person_id']]
                pending=f.pending('C1',2025,'RUN-PRIMARY');assert len(pending)==1
                recovered=f.recover('C1',2025,'RUN-PRIMARY',pending[0]['workflow_id'])
                assert recovered['status']=='COMMITTED_FINAL' and native.call_count==2
                people=(await b.get('/family/persons'+QUERY)).json()['people']
                assert [p['person_id'] for p in people if p['role']=='PRIMARY_TAXPAYER']==[two['person_id']]
                values['action']='REMOVE'
                r=await post('primary_association',values);assert r.status_code==200,r.text
                assert native.call_count==3
                assert not [p for p in (await b.get('/family/persons'+QUERY)).json()['people'] if p['role']=='PRIMARY_TAXPAYER']
    try:
        asyncio.run(flow());k.close()
        k=OrchestratorKernel(tmp_path/'kernel.sqlite',CONTRACT_ROOT.parent/'v2')
        fresh=LocalFamilyRuntime(host,kernel=k,kernel_key=KERNEL,identity_key=OWNER)
        assert host.registry.get('C1').owner_id==original_owner
        assert not [p for p in fresh.read('C1',2025,'RUN-RESTART')['people'] if p['role']=='PRIMARY_TAXPAYER']
        with fresh.authority() as owner:
            assert owner._db.execute('SELECT COUNT(*) FROM case_party_role_history').fetchone()[0]==6
            owner._verify_audit_continuity();owner._verify_data_integrity();owner._verify_logical_integrity()
    finally:k.close()


def test_primary_requires_native_and_exact_case_person_binding(tmp_path):
    from agent_lab.owner_identity_assertion import OwnerAssertionError
    from agent_lab.family_identity_gateway import FamilyUnavailable
    host,k,f=runtime(tmp_path)
    try:
        f.mutate('C1',2025,'RUN-PRIMARY','create',dict(first_name='Synthetic',last_name='Person',birth_date='1980-01-01',role='OTHER_DEPENDENT_OR_RELEVANT_PERSON'))
        person=f.read('C1',2025,'RUN-PRIMARY')['people'][0]
        values=dict(action='CREATE',person_id=person['person_id'],binding_id=person['binding_id'],replacement_role='')
        with patch.object(f,'approve',wraps=f.approve) as native:
            with pytest.raises(PermissionError):f.mutate('C2',2025,'RUN-PRIMARY','primary_association',values)
            with pytest.raises(PermissionError):f.mutate('C1',2024,'RUN-PRIMARY','primary_association',values)
            with pytest.raises(PermissionError):f.mutate('C1',2025,'RUN-PRIMARY','primary_association',{**values,'person_id':'OTHER-PERSON'})
            assert native.call_count==0
        with patch.object(f,'approve',side_effect=OwnerAssertionError('native cancelled')):
            with pytest.raises(OwnerAssertionError):f.mutate('C1',2025,'RUN-PRIMARY','primary_association',values)
        with f.authority() as owner:
            assert owner._db.execute("SELECT COUNT(*) FROM case_party_role WHERE role='PRIMARY_TAXPAYER'").fetchone()[0]==0
            assert owner._logical_row()['epoch']==2  # original person and role only
    finally:k.close()
