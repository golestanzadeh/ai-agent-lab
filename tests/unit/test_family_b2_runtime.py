"""Actual B2 composition/routes with native-verifier synthetic assertions.

No production key, real person, cloud port, or mock authorization is installed.
"""
import asyncio
from contextlib import closing
from datetime import datetime,timezone
from dataclasses import replace
from types import SimpleNamespace
import pytest
import httpx
from agent_lab import owner_identity_broker as broker
from agent_lab.family_local_runtime import LocalFamilyRuntime,open_authority
from agent_lab.identity_local_profile import APPROVAL
from agent_lab.orchestrator_kernel import OrchestratorKernel
from agent_lab.c09_service_host import current_process_sid
from agent_lab.ui_dashboard import create_dashboard_app,DashboardCase
from agent_lab.ipc_wire_primitives import canonical_json_bytes as C
from agent_lab.owner_identity_assertion import intent_challenge
from test_identity_logical_runtime import KERNEL,OWNER
from test_identity_persistence import registry
from test_owner_identity_broker import credential,assertion
from test_orchestrator_kernel import CONTRACT_ROOT


def runtime(path):
    sid=current_process_sid();owner_id='WINDOWS-OWNER:'+sid
    cases=registry()
    from agent_lab.case_registry import CaseRegistry
    scoped=CaseRegistry()
    for case in cases.all_records():scoped.register(replace(case,owner_id=owner_id))
    host=SimpleNamespace(root=path,owner_id=owner_id,registry=scoped)
    k=OrchestratorKernel(path/'kernel.sqlite',CONTRACT_ROOT.parent/'v2')
    k.set_kill_switch('RUNNING',actor_id='HUMAN_PROJECT_OWNER',authority_reference='TEST-APPROVED-B2')
    with closing(open_authority(host,KERNEL,OWNER)) as o:
        o.enroll_local_identity(k,deployment_id='B2-TEST',store_id='B2-STORE',owner_id=owner_id,signing_key=KERNEL,key_id='B2-KERNEL-V1',approval=APPROVAL)
    private,pin=credential();pin=replace(pin,owner_id=owner_id)
    pending=broker.begin_enrollment(k,owner_id=owner_id,deployment_id='B2-TEST',store_id='B2-STORE',approval=broker.APPROVAL,now=datetime.now(timezone.utc))
    broker._finish_enrollment(k,deployment_id='B2-TEST',credential=pin,assertion=assertion(private,pin,broker.enrollment_challenge(pending)),now=datetime.now(timezone.utc))
    counter=[1]
    def native(kernel,*,deployment_id,nonce,confirmed_values,clock):
        counter[0]+=1
        item=broker._load(kernel,deployment_id)['intents'][nonce]
        return broker.approve_intent(kernel,deployment_id=deployment_id,nonce=nonce,assertion=assertion(private,pin,intent_challenge(item['intent']),counter[0]),now=clock())
    family=LocalFamilyRuntime(host,kernel=k,kernel_key=KERNEL,identity_key=OWNER,approve=native)
    return host,k,family


def test_b2_real_routes_create_correct_refresh_restart(tmp_path):
    host,k,family=runtime(tmp_path)
    query='?case_id=C1&tax_year=2025&run_id=RUN-B2-UI'
    headers={'Origin':'http://127.0.0.1:8766','Content-Type':'application/json'}
    def app(f):return create_dashboard_app(read_cases=lambda:tuple(DashboardCase(c.case_id,c.tax_period.year,'CREATED') for c in host.registry.all_records()),family_gateway=f)
    async def check():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app(family)),base_url='http://127.0.0.1:8766') as browser:
            values=dict(first_name='Synthetic',last_name='Person',birth_date='1980-01-02',role='SPOUSE_OR_PARTNER')
            r=await browser.post('/family/persons'+query,content=C(dict(action='create',values=values)),headers=headers)
            assert r.status_code==200,r.text
            r=await browser.get('/family/persons'+query);assert r.status_code==200,r.text
            person=r.json()['people'][0];assert person['name']=='Synthetic Person'
            edit=dict(person_id=person['person_id'],first_name='Corrected',last_name='Person',birth_date='1980-01-02')
            r=await browser.post('/family/persons'+query,content=C(dict(action='correct',values=edit)),headers=headers)
            assert r.status_code==200,r.text
            for _ in range(2):
                r=await browser.get('/family/persons'+query);assert r.status_code==200,r.text
                assert r.json()['people'][0]['name']=='Corrected Person'
            assert (await browser.get('/family/persons'+query.replace('C1','C2'))).json()['people']==[]
    try:
        asyncio.run(check());k.close()
        k=OrchestratorKernel(tmp_path/'kernel.sqlite',CONTRACT_ROOT.parent/'v2')
        fresh=LocalFamilyRuntime(host,kernel=k,kernel_key=KERNEL,identity_key=OWNER)
        async def reopened():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app(fresh)),base_url='http://127.0.0.1:8766') as b:
                r=await b.get('/family/persons'+query);assert r.status_code==200,r.text
                assert r.json()['people'][0]['name']=='Corrected Person'
        asyncio.run(reopened())
    finally:k.close()


def test_b2_marriage_two_subjects_correction_history_restart(tmp_path):
    host,k,family=runtime(tmp_path)
    query='?case_id=C1&tax_year=2025&run_id=RUN-B2-REL'
    headers={'Origin':'http://127.0.0.1:8766','Content-Type':'application/json'}
    def app(f):return create_dashboard_app(read_cases=lambda:(DashboardCase('C1',2025,'CREATED'),),family_gateway=f)
    async def flow():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app(family)),base_url='http://127.0.0.1:8766') as b:
            for first,role in [('Synthetic A','SPOUSE_OR_PARTNER'),('Synthetic B','OTHER_DEPENDENT_OR_RELEVANT_PERSON')]:
                r=await b.post('/family/persons'+query,headers=headers,content=C(dict(action='create',values=dict(first_name=first,last_name='Test',birth_date='1980-01-01',role=role))))
                assert r.status_code==200,r.text
            r=await b.get('/family/persons'+query);assert r.status_code==200,r.text
            a,z=sorted(person['person_id'] for person in r.json()['people'])
            values=dict(subject_a_id=a,subject_b_id=z,valid_from='2025-01-01',valid_to_exclusive='',relationship_type='MARRIAGE')
            r=await b.post('/family/persons'+query,headers=headers,content=C(dict(action='relationship',values=values)))
            assert r.status_code==200,r.text
            identity=r.json()['relationship_id']
            r=await b.get('/family/persons'+query);assert r.status_code==200,r.text
            assert r.json()['relationships'][0]['relationship_id']==identity
            values.update(relationship_id=identity,valid_from='2025-02-01')
            r=await b.post('/family/persons'+query,headers=headers,content=C(dict(action='relationship_correct',values=values)))
            assert r.status_code==200,r.text
    try:
        asyncio.run(flow());k.close()
        k=OrchestratorKernel(tmp_path/'kernel.sqlite',CONTRACT_ROOT.parent/'v2')
        fresh=LocalFamilyRuntime(host,kernel=k,kernel_key=KERNEL,identity_key=OWNER)
        async def restart():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app(fresh)),base_url='http://127.0.0.1:8766') as b:
                r=await b.get('/family/persons'+query);assert r.status_code==200,r.text
                rel=r.json()['relationships'][0]
                assert rel['valid_from']=='2025-02-01' and rel['revision']=='2'
        asyncio.run(restart())
    finally:k.close()


def test_b2_primary_denied_before_any_person_or_approval(tmp_path):
    from agent_lab.family_identity_gateway import FamilyUnavailable
    host,k,family=runtime(tmp_path)
    try:
        with pytest.raises(FamilyUnavailable,match='PRIMARY_SUBJECT_BINDING_REQUIRED'):
            family.mutate('C1',2025,'RUN-PRIMARY','create',dict(first_name='Synthetic',last_name='Person',birth_date='1980-01-01',role='PRIMARY_TAXPAYER'))
        with family.authority() as owner:
            assert owner._db.execute('SELECT COUNT(*) FROM identity_record').fetchone()[0]==0
        assert not broker._load(k,family.deployment)['intents']
    finally:k.close()


def test_existing_local_factory_accepts_only_explicit_b2_runtime(tmp_path,monkeypatch):
    from unittest.mock import patch
    import importlib
    host,k,family=runtime(tmp_path)
    monkeypatch.setenv('LOCALAPPDATA',str(tmp_path/'unused-module-import'))
    monkeypatch.setenv('AI_TAX_AGENT_DRIVE_ROOT_ID','TEST-UNUSED')
    with patch('agent_lab.google_drive_auth.get_drive_credentials',return_value=object()),patch('googleapiclient.discovery.build',return_value=SimpleNamespace()):
        local=importlib.import_module('agent_lab.local_case_host')
    host.read_cases=lambda:tuple(DashboardCase(c.case_id,c.tax_period.year,'CREATED') for c in host.registry.all_records())
    host.create_case=lambda *_:(_ for _ in ()).throw(PermissionError('outside fixture'))
    host.preview_next_case_id=lambda *_:'TEST-UNUSED'
    from agent_lab.case_analysis_kernel_dispatch import CaseAnalysisKernelDispatcher
    analysis=CaseAnalysisKernelDispatcher(tmp_path/'kernel.sqlite',CONTRACT_ROOT.parent/'v2')
    async def check():
        app=local.create_local_case_app(case_host=host,kernel_dispatch=analysis,family_gateway=family)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://127.0.0.1:8766') as b:
            result=await b.get('/family/persons?case_id=C1&tax_year=2025&run_id=RUN-FACTORY')
            assert result.status_code==200,result.text
            assert result.json()['people']==[]
            assert (await b.get('/family/persons?case_id=C1&tax_year=2024&run_id=RUN-FACTORY')).status_code==403
            assert (await b.post('/family/persons?case_id=C1&tax_year=2025&run_id=RUN-FACTORY',headers={'Origin':'https://hostile.invalid'},content=b'{}')).status_code==403
            for lang,direction in [('fa-IR','rtl'),('de-DE','ltr')]:
                result=await b.get('/?tab=family&case_id=C1&tax_year=2025&lang='+lang)
                assert result.status_code==200 and 'dir="'+direction+'"' in result.text
    try:asyncio.run(check())
    finally:k.close()
