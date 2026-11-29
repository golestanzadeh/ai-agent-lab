"""B2 consent profile: real signatures/stores; native UI result is a test fixture.

These automated tests cannot establish actual Windows user presence.
"""
from contextlib import closing
from dataclasses import replace
from datetime import datetime,timezone,timedelta
from types import SimpleNamespace
from unittest.mock import patch
import json
import pytest
from agent_lab import owner_identity_broker as b
from agent_lab.owner_identity_consent import *
from agent_lab.owner_identity_assertion import intent_challenge,EnrolledOwnerCredential
from agent_lab.orchestrator_kernel import OrchestratorKernel
from agent_lab.family_local_runtime import LocalFamilyRuntime,open_authority
from test_identity_logical_runtime import KERNEL,OWNER
from test_orchestrator_kernel import CONTRACT_ROOT
from test_family_b2_runtime import current_process_sid
from test_identity_persistence import registry
from agent_lab.case_registry import CaseRegistry


def runtime(path):
    from agent_lab.identity_local_profile import APPROVAL
    owner='WINDOWS-OWNER:'+current_process_sid();cases=CaseRegistry()
    for case in registry().all_records():cases.register(replace(case,owner_id=owner))
    host=SimpleNamespace(root=path,owner_id=owner,registry=cases)
    k=OrchestratorKernel(path/'kernel.sqlite',CONTRACT_ROOT.parent/'v2')
    k.set_kill_switch('RUNNING',actor_id='HUMAN_PROJECT_OWNER',authority_reference='TEST-B2-CONSENT-APPROVED')
    with closing(open_authority(host,KERNEL,OWNER)) as identity:
        identity.enroll_local_identity(k,deployment_id='B2-TEST',store_id='B2-STORE',owner_id=owner,signing_key=KERNEL,key_id='B2-KERNEL-V1',approval=APPROVAL)
    return host,k


def enroll(host,k):
    return b.enroll_consent_native(k,owner_id=host.owner_id,deployment_id='B2-TEST',store_id='B2-STORE',approval=b.APPROVAL,clock=lambda:datetime.now(timezone.utc),key_root=host.root)


def test_consent_real_family_mutations_recovery_restart(tmp_path):
    host,k=runtime(tmp_path)
    try:
        with patch('agent_lab.owner_identity_keys.load_key',return_value=KERNEL),patch('agent_lab.owner_identity_consent.verify_native') as native:
            assert enroll(host,k)['authorization_profile']==PROFILE
            with pytest.raises(OwnerAssertionError):enroll(host,k)  # immutable selection
            f=LocalFamilyRuntime(host,kernel=k,kernel_key=KERNEL,identity_key=OWNER)
            for first in ('Synthetic One','Synthetic Two'):
                f.mutate('C1',2025,'RUN-UCV','create',dict(first_name=first,last_name='Test',birth_date='1980-01-01',role='OTHER_DEPENDENT_OR_RELEVANT_PERSON'))
            people=f.read('C1',2025,'RUN-UCV')['people'];one=people[0]
            f.mutate('C1',2025,'RUN-UCV','correct',dict(person_id=one['person_id'],first_name='Corrected',last_name='Test',birth_date='1980-01-01'))
            f.mutate('C1',2025,'RUN-UCV','primary_association',dict(action='CREATE',person_id=one['person_id'],binding_id=one['binding_id'],replacement_role=''))
            assert native.call_count==7  # enrollment + 4 create steps + correction + primary
            assert not f.read('C2',2025,'RUN-UCV')['people']
            state=b._load(k,'B2-TEST');item=next(iter(state['intents'].values()))
            proof={a:b._decode(v) for a,v in item['assertion'].items()}
            assert b.approve_intent(k,deployment_id='B2-TEST',nonce=item['intent']['nonce'],assertion=proof,now=datetime.now(timezone.utc)+timedelta(days=1))==item['approval']
            assert native.call_count==7
            with f.authority() as identity:
                identity._verify_data_integrity();identity._verify_audit_continuity();identity._verify_logical_integrity()
        k.close();k=OrchestratorKernel(tmp_path/'kernel.sqlite',CONTRACT_ROOT.parent/'v2')
        fresh=LocalFamilyRuntime(host,kernel=k,kernel_key=KERNEL,identity_key=OWNER)
        assert len(fresh.read('C1',2025,'RUN-RESTART')['people'])==2
        assert next(p for p in fresh.read('C1',2025,'RUN-RESTART')['people'] if p['person_id']==one['person_id'])['name']=='Corrected Test'
    finally:k.close()


def test_cancel_revoke_expiry_missing_keys_and_no_fallback(tmp_path):
    host,k=runtime(tmp_path)
    try:
        with patch('agent_lab.owner_identity_consent.verify_native',side_effect=OwnerAssertionError('cancel')):
            with pytest.raises(OwnerAssertionError):enroll(host,k)  # missing DPAPI key cannot regenerate
        with patch('agent_lab.owner_identity_keys.load_key',return_value=KERNEL),patch('agent_lab.owner_identity_consent.verify_native',side_effect=OwnerAssertionError('cancel')):
            with pytest.raises(OwnerAssertionError):enroll(host,k)
            assert b._load(k,'B2-TEST')['status']=='PENDING'
        with patch('agent_lab.owner_identity_keys.load_key',return_value=KERNEL),patch('agent_lab.owner_identity_consent.verify_native'):
            enroll(host,k)
            f=LocalFamilyRuntime(host,kernel=k,kernel_key=KERNEL,identity_key=OWNER)
            with patch('agent_lab.owner_identity_native.WindowsHello',side_effect=AssertionError('no fallback')),patch('agent_lab.owner_identity_consent.verify_native',side_effect=OwnerAssertionError('cancel')):
                with pytest.raises(OwnerAssertionError):f.resolve_intents('C1',2025,'RUN-CANCEL','create',dict(first_name='No',last_name='Mutation',role='OTHER_DEPENDENT_OR_RELEVANT_PERSON'))
            state=b._load(k,'B2-TEST');item=next(iter(state['intents'].values()));assert item['status']=='PENDING'
            proof=attestation(KERNEL,challenge=intent_challenge(item['intent']),context=item['intent'],verified_at=datetime.now(timezone.utc),purpose='IDENTITY_INTENT')
            with pytest.raises(OwnerAssertionError):b.approve_intent(k,deployment_id='B2-TEST',nonce=item['intent']['nonce'],assertion=proof,now=datetime.now(timezone.utc)+timedelta(minutes=6))
            with k.atomic_execution():state['revoked']=True;b._save(k,'B2-TEST',state)
            with pytest.raises(OwnerAssertionError):b.approve_intent(k,deployment_id='B2-TEST',nonce=item['intent']['nonce'],assertion=proof,now=datetime.now(timezone.utc))
            with f.authority() as identity:assert identity._db.execute('SELECT COUNT(*) FROM identity_record').fetchone()[0]==0
    finally:k.close()


@pytest.mark.parametrize('field',['operation','owner_id','case_id','tax_year','subject_id','input_digest','deployment_id','store_id','task_id','manifest_id','run_id','nonce','expires_at'])
def test_exact_consent_scope_substitution(field):
    from test_owner_identity_broker import scope
    from agent_lab.owner_identity_assertion import CONTRACT as INTENT
    now=datetime.now(timezone.utc);intent=dict(contract=INTENT,**scope(),nonce='a'*64,issued_at=b._time(now),expires_at=b._time(now+timedelta(minutes=5)))
    raw=public_bytes(KERNEL);pin=EnrolledOwnerCredential(intent['owner_id'],hashlib.sha256(DOMAIN+raw).digest(),raw,0)
    proof=attestation(KERNEL,challenge=intent_challenge(intent),context=intent,verified_at=now,purpose='IDENTITY_INTENT')
    altered={**intent,field:('2024' if field=='tax_year' else 'b'*64 if field=='nonce' else b._time(now+timedelta(minutes=4)) if field=='expires_at' else 'CORRECT_PERSON' if field=='operation' else 'sha256:'+'2'*64 if field=='input_digest' else 'SUBSTITUTED')}
    with pytest.raises(OwnerAssertionError):verify(challenge=intent_challenge(altered),context=altered,enrollment=pin,now=now,purpose='IDENTITY_INTENT',**proof)


def test_native_unavailable_timeout_and_malformed_output_denied():
    import subprocess
    with patch('subprocess.run',side_effect=subprocess.TimeoutExpired('native',180)),pytest.raises(OwnerAssertionError):verify_native('Synthetic bounded request')
    for result in (SimpleNamespace(returncode=3,stdout=b''),SimpleNamespace(returncode=0,stdout=b'Verified'),SimpleNamespace(returncode=0,stdout=b'B2_NATIVE_VERIFIED\nextra')):
        with patch('subprocess.run',return_value=result),pytest.raises(OwnerAssertionError):verify_native('Synthetic bounded request')


def test_closed_native_diagnostics_and_audit_without_approval(tmp_path):
    import subprocess
    with patch('subprocess.run',side_effect=subprocess.TimeoutExpired('native',180)),pytest.raises(NativeConsentError) as error:
        verify_native('Synthetic bounded request')
    assert error.value.code=='B2_CONSENT_TIMEOUT'
    for code,expected in [(3,'B2_CONSENT_UNAVAILABLE'),(4,'B2_CONSENT_WINDOW_CLOSED'),(5,'B2_CONSENT_NOT_VERIFIED'),(1,'B2_CONSENT_TRANSPORT_ERROR'),(0,'B2_CONSENT_RESULT_INVALID')]:
        with patch('subprocess.run',return_value=SimpleNamespace(returncode=code,stdout=b'')),pytest.raises(NativeConsentError) as error:verify_native('Synthetic bounded request')
        assert error.value.code==expected
    host,k=runtime(tmp_path)
    try:
        with patch('agent_lab.owner_identity_keys.load_key',return_value=KERNEL),patch('agent_lab.owner_identity_consent.verify_native'):
            enroll(host,k);f=LocalFamilyRuntime(host,kernel=k,kernel_key=KERNEL,identity_key=OWNER)
            with patch('agent_lab.owner_identity_consent.verify_native',side_effect=NativeConsentError('B2_CONSENT_TIMEOUT')),pytest.raises(NativeConsentError):
                f.resolve_intents('C1',2025,'RUN-DIAGNOSTIC','create',dict(first_name='PRIVATE_TEST_VALUE',last_name='NOT_IN_AUDIT',role='OTHER_DEPENDENT_OR_RELEVANT_PERSON'))
            events=[json.loads(r[0]) for r in k._connection.execute("SELECT payload_json FROM audit_events WHERE event_type='B2_OWNER_CONSENT_DIAGNOSTIC' ORDER BY event_id")]
            assert [e['stage'] for e in events]==['STARTED','FAILED']
            assert events[-1]['code']=='B2_CONSENT_TIMEOUT'
            assert 'PRIVATE_TEST_VALUE' not in json.dumps(events) and 'NOT_IN_AUDIT' not in json.dumps(events)
            assert all(i['status']=='PENDING' for i in b._load(k,'B2-TEST')['intents'].values())
            k.verify_audit_chain()
    finally:k.close()


def test_consent_delivery_profile_key_and_payload_substitution(tmp_path):
    from agent_lab.owner_identity_delivery import sign
    host,k=runtime(tmp_path)
    try:
        with patch('agent_lab.owner_identity_keys.load_key',return_value=KERNEL),patch('agent_lab.owner_identity_consent.verify_native'):
            enroll(host,k);f=LocalFamilyRuntime(host,kernel=k,kernel_key=KERNEL,identity_key=OWNER)
            args=f.resolve_intents('C1',2025,'RUN-PROOF','create',dict(first_name='Synthetic',last_name='Test',role='OTHER_DEPENDENT_OR_RELEVANT_PERSON'))
            state=b._load(k,'B2-TEST');item=next(iter(state['intents'].values()))
            scope={key:item['intent'][key] for key in b.SCOPE}
            delivery=b.approved_source_evidence(k,deployment_id='B2-TEST',nonce=item['intent']['nonce'],expected_scope=scope,now=datetime.now(timezone.utc),signing_key=KERNEL,key_id='B2-KERNEL-V1')
            assert delivery['contract']=='ai-tax-agent.owner-approval-delivery/2'
            with f.authority() as identity:
                source=identity._mutation_source
                source._approval(delivery,datetime.now(timezone.utc))
                for changed in ('contract','profile','key','input'):
                    body=json.loads(json.dumps({key:value for key,value in delivery.items() if key!='signature'}))
                    if changed=='contract':body['contract']='ai-tax-agent.owner-approval-delivery/1'
                    if changed=='profile':body['owner_credential']['authorization_profile']='WEBAUTHN_UV_V1'
                    if changed=='key':body['owner_credential']['public_key_der']=b._encode(public_bytes(OWNER))
                    if changed=='input':body['intent']['input_digest']='sha256:'+'f'*64
                    with pytest.raises((OwnerAssertionError,TypeError)):source._approval(sign(body,KERNEL),datetime.now(timezone.utc))
            with k.atomic_execution():state['authorization_profile']='UNKNOWN';b._save(k,'B2-TEST',state)
            with pytest.raises(OwnerAssertionError):f.ensure_ready()
    finally:k.close()
