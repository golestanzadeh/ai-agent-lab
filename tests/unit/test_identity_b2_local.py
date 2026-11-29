"""B2 real Kernel/Identity SQLite, isolated evidence and keys only."""
from datetime import datetime,timezone
from uuid import uuid4
import pytest
from agent_lab.orchestrator_kernel import OrchestratorKernel,PermissionDenied
from agent_lab.identity_local_profile import APPROVAL,PROFILE,issue,accept_response,H
from test_identity_logical_runtime import store_at,KERNEL
from test_identity_persistence import A1
from test_f07_atomic_mutation import Sources
from test_orchestrator_kernel import task,manifest,CONTRACT_ROOT


def setup(path):
    kernel=OrchestratorKernel(path/'kernel.sqlite',CONTRACT_ROOT.parent/'v2')
    owner=store_at(path/'identity.sqlite');owner._mutation_source=Sources()
    owner.enroll_local_identity(kernel,deployment_id='B2-TEST',store_id='B2-STORE',owner_id='P1',signing_key=KERNEL,key_id='TEST-KERNEL-KEY-1',approval=APPROVAL)
    from agent_lab import owner_identity_broker as broker
    from test_owner_identity_broker import credential,assertion
    from dataclasses import replace
    private,pin=credential();pin=replace(pin,owner_id='P1')
    pending=broker.begin_enrollment(kernel,owner_id='P1',deployment_id='B2-TEST',store_id='B2-STORE',approval=broker.APPROVAL,now=datetime.now(timezone.utc))
    broker._finish_enrollment(kernel,deployment_id='B2-TEST',credential=pin,assertion=assertion(private,pin,broker.enrollment_challenge(pending)),now=datetime.now(timezone.utc))
    work=task(task_id='TASK-B2',role_id='IDENTITY_ADMINISTRATION_AGENT',permissions=['identity_create','identity_read'],case_context=dict(case_id='C1',tax_year=2025,run_id='RUN-B2'))
    work['inputs']=[A1,'sha256:'+'8'*64]
    kernel.register_task(work,gate_triggers=[]);grant=manifest(work,manifest_id='MAN-B2',tiers=['A4'])
    kernel.register_manifest(grant);kernel.validate_manifest('MAN-B2')
    kernel.set_kill_switch('RUNNING',actor_id='HUMAN_PROJECT_OWNER',authority_reference='TEST-OWNER-RUN')
    kernel.activate_manifest('MAN-B2')
    args=dict(deployment_id='B2-TEST',manifest_id='MAN-B2',task_id='TASK-B2',run_id='RUN-B2',case_id='C1',tax_year=2025,operation='REGISTER_IDENTITY',authorization_references=[A1],transaction_id='tx:v1:'+str(uuid4()),signing_key=KERNEL,key_id='TEST-KERNEL-KEY-1')
    payload=dict(request_id='B2-REGISTER',subject_id='P2',identity_record_ref='sha256:'+'8'*64,evidence_refs=['sha256:'+'8'*64])
    return kernel,owner,args,payload


def send(k,o,args,stage,payload):
    request=issue(k,**args,message_type=stage,payload=payload)
    reply=o.execute_local_identity(request,allowed_case_ids=frozenset({'C1'}))
    return request,accept_response(k,request,reply)


def test_b2_atomic_commit_finalize_restart(tmp_path):
    k,o,args,p=setup(tmp_path)
    try:
        req,prepared=send(k,o,args,'PREPARE_MUTATION',p)
        assert prepared['outcome']=='PREPARED' and o._load_identity('P2') is None
        _,committed=send(k,o,args,'COMMIT_MUTATION',p)
        assert committed['outcome']=='LOCAL_COMMITTED' and committed['finality']=='LOCAL_ONLY'
        assert not any('witness' in key for key in committed)
        _,final=send(k,o,args,'FINALIZE_MUTATION',dict(local_receipt_digest=H(committed['receipt'])))
        assert final['outcome']=='COMMITTED_FINAL'
        o.close();o=store_at(tmp_path/'identity.sqlite')
        assert o._load_identity('P2') is not None
        assert o._logical_row()['epoch']==1
        _,recovered=send(k,o,args,'GET_TRANSACTION',dict(original_request_digest=req['request_digest']))
        assert recovered['outcome']=='COMMITTED_FINAL'
    finally:o.close();k.close()


def test_b2_atomic_rollback_and_replay(tmp_path):
    k,o,args,p=setup(tmp_path)
    try:
        req,_=send(k,o,args,'PREPARE_MUTATION',p)
        with pytest.raises(PermissionError):o.execute_local_identity(req,allowed_case_ids=frozenset({'C1'}))
        request=issue(k,**args,message_type='COMMIT_MUTATION',payload=p)
        o._fault=lambda stage: (_ for _ in ()).throw(RuntimeError('injected')) if stage=='B2_IDENTITY:BEFORE_COMMIT' else None
        with pytest.raises(RuntimeError):o.execute_local_identity(request,allowed_case_ids=frozenset({'C1'}))
        assert o._load_identity('P2') is None and o._logical_row()['epoch']==0
        o._fault=None
        reply=o.execute_local_identity(request,allowed_case_ids=frozenset({'C1'}));accept_response(k,request,reply)
        assert o._logical_row()['epoch']==1
    finally:o.close();k.close()


def test_b2_cross_case_and_kill_switch_denied(tmp_path):
    k,o,args,p=setup(tmp_path)
    try:
        with pytest.raises(PermissionDenied):issue(k,**{**args,'case_id':'C2'},message_type='PREPARE_MUTATION',payload=p)
        k.set_kill_switch('HALTED',actor_id='HUMAN_PROJECT_OWNER',authority_reference='TEST-OWNER-STOP')
        with pytest.raises(PermissionDenied):issue(k,**args,message_type='PREPARE_MUTATION',payload=p)
    finally:o.close();k.close()


def test_b2_expiry_tampering_and_revoked_owner(tmp_path):
    from datetime import timedelta
    from copy import deepcopy
    from agent_lab import owner_identity_broker as broker
    k,o,args,p=setup(tmp_path)
    try:
        request=issue(k,**args,message_type='PREPARE_MUTATION',payload=p)
        bad=deepcopy(request);bad['case_id']='C2'
        with pytest.raises(Exception):o.execute_local_identity(bad,allowed_case_ids=frozenset({'C1','C2'}))
        with pytest.raises(PermissionError):o.execute_local_identity(request,allowed_case_ids=frozenset({'C1'}),now=datetime.now(timezone.utc)+timedelta(seconds=6))
        assert o._logical_row()['epoch']==0
        with k.atomic_execution():
            state=broker._load(k,'B2-TEST');state['revoked']=True;broker._save(k,'B2-TEST',state)
        with pytest.raises(PermissionError):issue(k,**args,message_type='COMMIT_MUTATION',payload=p)
    finally:o.close();k.close()


def test_b2_concurrent_same_commit_advances_once(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    k,o,args,p=setup(tmp_path)
    try:
        send(k,o,args,'PREPARE_MUTATION',p)
        first=issue(k,**args,message_type='COMMIT_MUTATION',payload=p)
        second=issue(k,**args,message_type='COMMIT_MUTATION',payload=p)
        o.close()
        def commit(request):
            store=store_at(tmp_path/'identity.sqlite');store._mutation_source=Sources()
            try:return store.execute_local_identity(request,allowed_case_ids=frozenset({'C1'}))
            finally:store.close()
        with ThreadPoolExecutor(max_workers=2) as workers:
            results=list(workers.map(commit,[first,second]))
        assert results[0]['receipt']==results[1]['receipt']
        o=store_at(tmp_path/'identity.sqlite')
        assert o._logical_row()['epoch']==1
        assert o._db.execute("SELECT COUNT(*) FROM identity_record WHERE identity_id='P2'").fetchone()[0]==1
    finally:o.close();k.close()


def test_b2_lost_commit_response_recovered_after_restart(tmp_path):
    k,o,args,p=setup(tmp_path)
    try:
        prepare,_=send(k,o,args,'PREPARE_MUTATION',p)
        request=issue(k,**args,message_type='COMMIT_MUTATION',payload=p)
        o._fault=lambda stage:(_ for _ in ()).throw(RuntimeError('lost')) if stage=='B2_IDENTITY:AFTER_COMMIT' else None
        with pytest.raises(RuntimeError):o.execute_local_identity(request,allowed_case_ids=frozenset({'C1'}))
        o.close();k.close()
        o=store_at(tmp_path/'identity.sqlite');k=OrchestratorKernel(tmp_path/'kernel.sqlite',CONTRACT_ROOT.parent/'v2')
        _,reply=send(k,o,args,'GET_TRANSACTION',dict(original_request_digest=prepare['request_digest']))
        assert reply['outcome']=='LOCAL_COMMITTED' and reply['identity_epoch']=='1'
        _,reply=send(k,o,args,'FINALIZE_MUTATION',dict(local_receipt_digest=H(reply['receipt'])))
        assert reply['outcome']=='COMMITTED_FINAL'
    finally:o.close();k.close()


def test_b2_budget_and_response_substitution_denied(tmp_path):
    from copy import deepcopy
    k,o,args,p=setup(tmp_path)
    try:
        req=issue(k,**args,message_type='PREPARE_MUTATION',payload=p)
        reply=o.execute_local_identity(req,allowed_case_ids=frozenset({'C1'}))
        bad=deepcopy(reply);bad['witness_generation']='1';bad['response_digest']=H({n:v for n,v in bad.items() if n!='response_digest'})
        with pytest.raises(ValueError):accept_response(k,req,bad)
        assert accept_response(k,req,reply)['outcome']=='PREPARED'
        k.consume_budget('MAN-B2',tool_calls=9)
        with pytest.raises(PermissionDenied):issue(k,**args,message_type='COMMIT_MUTATION',payload=p)
        assert o._load_identity('P2') is None
    finally:o.close();k.close()


def test_b2_audit_deletion_detected(tmp_path):
    import sqlite3
    k,o,args,p=setup(tmp_path)
    send(k,o,args,'PREPARE_MUTATION',p)
    o.close();k.close()
    with sqlite3.connect(tmp_path/'identity.sqlite') as db:
        db.execute('DELETE FROM identity_mutation_record')
    with pytest.raises(ValueError):store_at(tmp_path/'identity.sqlite')


def test_b2_committed_recovery_after_expiry_and_owner_revocation(tmp_path):
    from unittest.mock import patch
    from datetime import timedelta
    from agent_lab import owner_identity_broker as broker
    k,o,args,p=setup(tmp_path)
    try:
        prepare,_=send(k,o,args,'PREPARE_MUTATION',p)
        commit=issue(k,**args,message_type='COMMIT_MUTATION',payload=p)
        o.execute_local_identity(commit,allowed_case_ids=frozenset({'C1'}))
        with k.atomic_execution():
            owner=broker._load(k,'B2-TEST');owner['revoked']=True;broker._save(k,'B2-TEST',owner)
        o.close();k.close();o=store_at(tmp_path/'identity.sqlite');k=OrchestratorKernel(tmp_path/'kernel.sqlite',CONTRACT_ROOT.parent/'v2')
        later=datetime.now(timezone.utc)+timedelta(days=30)
        with patch('agent_lab.orchestrator_kernel._utc_now',return_value=later):
            for substitute in ({'case_id':'C2'},{'tax_year':2024},{'run_id':'OTHER'},{'operation':'BIND_PARTY'},{'transaction_id':'tx:v1:'+str(uuid4())},{'authorization_references':['sha256:'+'9'*64]}):
                with pytest.raises(PermissionDenied):issue(k,**{**args,**substitute},message_type='GET_TRANSACTION',payload=dict(original_request_digest=prepare['request_digest']),recovery=True)
            with pytest.raises(PermissionDenied):issue(k,**args,message_type='GET_TRANSACTION',payload=dict(original_request_digest='sha256:'+'9'*64),recovery=True)
            req=issue(k,**args,message_type='GET_TRANSACTION',payload=dict(original_request_digest=prepare['request_digest']),recovery=True)
            reply=accept_response(k,req,o.execute_local_identity(req,allowed_case_ids=frozenset({'C1'})))
            assert reply['outcome']=='LOCAL_COMMITTED'
            req=issue(k,**args,message_type='FINALIZE_MUTATION',payload=dict(local_receipt_digest=H(reply['receipt'])),recovery=True)
            assert accept_response(k,req,o.execute_local_identity(req,allowed_case_ids=frozenset({'C1'})))['outcome']=='COMMITTED_FINAL'
            with pytest.raises(PermissionError):issue(k,**args,message_type='COMMIT_MUTATION',payload=p,recovery=True)
        assert o._logical_row()['epoch']==1
    finally:o.close();k.close()


def test_b2_expired_prepared_can_abort_but_not_commit(tmp_path):
    from unittest.mock import patch
    from datetime import timedelta
    k,o,args,p=setup(tmp_path)
    try:
        prepare,_=send(k,o,args,'PREPARE_MUTATION',p)
        with patch('agent_lab.orchestrator_kernel._utc_now',return_value=datetime.now(timezone.utc)+timedelta(days=30)):
            with pytest.raises(PermissionDenied):issue(k,**args,message_type='COMMIT_MUTATION',payload=p,recovery=True)
            req=issue(k,**args,message_type='ABORT_PREPARED',payload=dict(original_request_digest=prepare['request_digest']),recovery=True)
            reply=accept_response(k,req,o.execute_local_identity(req,allowed_case_ids=frozenset({'C1'})))
            assert reply['outcome']=='ABORTED' and o._load_identity('P2') is None
            with pytest.raises(PermissionDenied):issue(k,**{**args,'operation':'READ_FAMILY','transaction_id':'tx:v1:'+str(uuid4())},message_type='READ_IDENTITY_STATE',payload=dict(subject_id='',as_of_date='2025-12-31'),recovery=True)
    finally:o.close();k.close()
