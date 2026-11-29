"""Explicit B2 profile inside the existing Identity authority.

No external receipt, provider, database or execution authority is implemented
here. Domain operations and protected materialization remain the existing ones.
Local commitments cannot detect coordinated same-user rollback.
"""
from copy import deepcopy
from dataclasses import asdict
from datetime import date,datetime,timedelta,timezone
from enum import Enum
import json
import re
import time

from agent_lab.ipc_wire_primitives import canonical_sha256 as H

CONTRACT='oi0002.kernel-identity-local/2.0'
PROFILE='B2_LOCAL_ONLY_V1'
APPROVAL='OWNER_APPROVED_B2_20261124'
ABSENT_ABORT='B2_ABSENT_RELATIONSHIP_PREPARE_ABORT/1'
STAGES={'READ_IDENTITY_STATE','PREPARE_MUTATION','COMMIT_MUTATION','GET_TRANSACTION','ABORT_PREPARED','FINALIZE_MUTATION'}
RELATIONSHIPS={'BIND_RELATIONSHIP':'case_party_bind','CORRECT_RELATIONSHIP':'identity_update','PRIMARY_ASSOCIATION':'case_party_bind'}
REL_PAYLOAD={'request_id','subject_id','relationship_ref','evidence_refs','owner_input_digest'}
PRIMARY_PAYLOAD={'request_id','subject_id','association_ref','evidence_refs','owner_input_digest'}


def primary_changes(owner,case_id,year,values):
    """Derive an explicit role correction; never choose or register a person."""
    from agent_lab.identity_persistence import PARTY_ROLES
    fields={'action','person_id','binding_id','replacement_role'}
    if type(values) is not dict or set(values)!=fields or any(type(v) is not str or len(v)>256 for v in values.values()):raise ValueError('closed primary association input')
    if values['action'] not in {'CREATE','REASSIGN','REMOVE'}:raise ValueError('primary association action')
    case=owner._cases.get(case_id)
    if case is None or case.tax_period.year!=year:raise PermissionError('primary case/year mismatch')
    owner._verify_data_integrity()
    rows=[dict(row) for row in owner._db.execute('SELECT * FROM case_party_role WHERE case_id=? AND valid_from<? AND (valid_to_exclusive IS NULL OR valid_to_exclusive>?)',(case_id,str(year+1)+'-01-01',str(year)+'-01-01'))]
    selected=[r for r in rows if r['binding_id']==values['binding_id'] and r['subject_id']==values['person_id'] and r['subject_type']=='PERSON']
    if len(selected)!=1:raise PermissionError('explicit associated person/binding required')
    primary=[r for r in rows if r['role']=='PRIMARY_TAXPAYER']
    if len(primary)>1:raise PermissionError('primary history requires reconciliation')
    mode=values['action'];target=selected[0];changes=[]
    if mode=='CREATE':
        if primary or target['role']=='PRIMARY_TAXPAYER' or values['replacement_role']:raise ValueError('primary already assigned or unexpected replacement role')
    else:
        if len(primary)!=1:raise ValueError('one existing primary required')
        if values['replacement_role'] not in PARTY_ROLES-{'PRIMARY_TAXPAYER'}:raise ValueError('explicit replacement role required')
        if mode=='REMOVE' and primary[0]['binding_id']!=target['binding_id']:raise PermissionError('removal must name exact primary binding')
        if mode=='REASSIGN' and primary[0]['binding_id']==target['binding_id']:raise ValueError('reassignment must choose another person')
        changes.append(dict(before=primary[0],after_role=values['replacement_role']))
    if mode!='REMOVE':changes.append(dict(before=target,after_role='PRIMARY_TAXPAYER'))
    for change in changes:
        if owner._load_identity(change['before']['subject_id'],require_active=True) is None:raise PermissionError('active person required')
    proposed={r['binding_id']:r['role'] for r in rows}
    for c in changes:proposed[c['before']['binding_id']]=c['after_role']
    for role in ('PRIMARY_TAXPAYER','SPOUSE_OR_PARTNER'):
        group=[r for r in rows if proposed[r['binding_id']]==role]
        for i,a in enumerate(group):
            for b in group[i+1:]:
                if (a['valid_to_exclusive'] is None or b['valid_from']<a['valid_to_exclusive']) and (b['valid_to_exclusive'] is None or a['valid_from']<b['valid_to_exclusive']):raise ValueError('conflicting role assignments')
    if sum(role=='PRIMARY_TAXPAYER' for role in proposed.values())>1:raise ValueError('one primary per case/year')
    return dict(action=mode,case_id=case_id,tax_year=str(year),selected_person_id=values['person_id'],changes=changes)


def apply_primary(owner,request,refs):
    from agent_lab.identity_atomic_mutation import protected_json
    from agent_lab.identity_owner_source import CanonicalOwnerDeclarationSource
    if request['contract']!=CONTRACT or not isinstance(owner._mutation_source,CanonicalOwnerDeclarationSource):raise PermissionError('canonical B2 Owner source required for primary association')
    artifact=refs.get(request['payload']['association_ref'])
    if artifact is None or artifact.kind!='PRIMARY_ASSOCIATION_EVIDENCE':raise PermissionError('primary source unavailable')
    body=protected_json(artifact.observed.content)
    declaration=owner._mutation_source._row(request['authorization_references'][0])
    confirmed=declaration['confirmed_values'];values={k:confirmed[k] for k in ('action','person_id','binding_id','replacement_role')}
    expected=primary_changes(owner,request['case_id'],int(request['tax_year']),values)
    if body!=expected or request['payload']['subject_id']!=body['selected_person_id'] or request['payload']['owner_input_digest']!=H(confirmed):raise PermissionError('primary confirmed scope/content mismatch')
    owner._check_access('bind_party',request['case_id'],request['authorization_references'][0])
    for change in body['changes']:
        prior=change['before']
        names=('binding_id','case_id','subject_type','subject_id','role','valid_from','valid_to_exclusive','evidence_ref','authorization_ref')
        original={k:prior[k] for k in names}
        reference=request['payload']['association_ref'];auth=request['authorization_references'][0]
        replacement={**original,'role':change['after_role'],'evidence_ref':reference,'authorization_ref':auth}
        revision=prior['revision']+1
        history=owner._db.execute('SELECT 1 FROM case_party_role_history WHERE binding_id=? AND revision=?',(prior['binding_id'],prior['revision'])).fetchone()
        if history is None:
            old={**original,'revision':prior['revision'],'correction_evidence_ref':reference}
            owner._db.execute('INSERT INTO case_party_role_history VALUES(?,?,?,?,?)',(prior['binding_id'],prior['revision'],json.dumps(old,sort_keys=True,separators=(',',':')),owner._mac(old),reference))
        new={**replacement,'revision':revision,'correction_evidence_ref':reference}
        owner._db.execute('INSERT INTO case_party_role_history VALUES(?,?,?,?,?)',(prior['binding_id'],revision,json.dumps(new,sort_keys=True,separators=(',',':')),owner._mac(new),reference))
        owner._db.execute('UPDATE case_party_role SET role=?,evidence_ref=?,authorization_ref=?,revision=?,digest=? WHERE binding_id=?',(change['after_role'],reference,auth,revision,owner._mac(replacement),prior['binding_id']))
        owner._append_audit('B2_PRIMARY_ASSOCIATION',request['case_id'],prior['subject_id'],dict(binding_id=prior['binding_id'],revision=revision,source_ref=reference,authorization_ref=auth))
    return request['payload']['request_id']


def capabilities():
    from agent_lab.ipc_operational_read import OPERATION_CAPABILITIES
    return {**OPERATION_CAPABILITIES,**RELATIONSHIPS}


def apply_relationship(owner,request,refs):
    from agent_lab.identity_atomic_mutation import protected_json,evidence_check
    from agent_lab.identity_persistence import SubjectRelationship
    from dataclasses import asdict
    p=request['payload'];artifact=refs.get(p['relationship_ref'])
    if artifact is None or artifact.kind!='RELATIONSHIP_EVIDENCE':raise PermissionError('B2 relationship content required')
    b=protected_json(artifact.observed.content)
    fields={'relationship_id','relationship_type','case_id','tax_year','subject_a_id','subject_b_id','valid_from','valid_to_exclusive'}
    if set(b)!=fields or b['relationship_type']!='MARRIAGE' or p['subject_id']!='RELATIONSHIP:'+b['relationship_id'] or (b['case_id'],b['tax_year'])!=(request['case_id'],request['tax_year']):raise PermissionError('B2 exact marriage scope')
    start=date.fromisoformat(b['valid_from']);end=date.fromisoformat(b['valid_to_exclusive']) if b['valid_to_exclusive'] else None
    year=int(b['tax_year'])
    if not date(year,1,1)<=start<date(year+1,1,1) or end is not None and not start<end<=date(year+1,1,1):raise ValueError('B2 case relationship validity')
    for subject in (b['subject_a_id'],b['subject_b_id']):evidence_check(refs,'RELATIONSHIP_EVIDENCE',p['relationship_ref'],b['case_id'],year,subject,start,end or date(year+1,1,1))
    relation=SubjectRelationship(b['relationship_id'],b['case_id'],'MARRIAGE',b['subject_a_id'],b['subject_b_id'],start,end,p['relationship_ref'],request['authorization_references'][0])
    if request['domain_operation']=='BIND_RELATIONSHIP':
        owner.bind_relationship(relation);return relation.relationship_id
    owner._check_access('update_identity',relation.case_id,relation.authorization_ref)
    old=owner._db.execute('SELECT * FROM subject_relationship WHERE relationship_id=? AND case_id=?',(relation.relationship_id,relation.case_id)).fetchone()
    if old is None or (old['subject_a_id'],old['subject_b_id'],old['relationship_type'])!=(relation.subject_a_id,relation.subject_b_id,'MARRIAGE'):raise PermissionError('B2 stable relationship subjects required')
    replacement={**asdict(relation),'valid_from':b['valid_from'],'valid_to_exclusive':b['valid_to_exclusive'] or None,'revision':old['revision']+1}
    owner._validate_relationship_members(replacement,start,end or date(year+1,1,1),relation.authorization_ref)
    for fact in owner._db.execute('SELECT valid_from,valid_to_exclusive FROM relationship_fact_binding WHERE relationship_id=?',(relation.relationship_id,)):
        if date.fromisoformat(fact['valid_from'])<start or end is not None and date.fromisoformat(fact['valid_to_exclusive'])>end:raise PermissionError('B2 correction would invalidate confirmed facts')
    for other in owner._db.execute('SELECT * FROM subject_relationship WHERE case_id=? AND relationship_id!=?',(relation.case_id,relation.relationship_id)):
        if {other['subject_a_id'],other['subject_b_id']}&{relation.subject_a_id,relation.subject_b_id} and (end is None or date.fromisoformat(other['valid_from'])<end) and (other['valid_to_exclusive'] is None or start<date.fromisoformat(other['valid_to_exclusive'])):raise ValueError('B2 conflicting marriage interval')
    digest=owner._mac(replacement)
    owner._db.execute('UPDATE subject_relationship SET valid_from=?,valid_to_exclusive=?,evidence_ref=?,authorization_ref=?,revision=?,digest=? WHERE relationship_id=?',(replacement['valid_from'],replacement['valid_to_exclusive'],relation.evidence_ref,relation.authorization_ref,replacement['revision'],digest,relation.relationship_id))
    owner._append_audit('B2_RELATIONSHIP_CORRECT',relation.case_id,relation.relationship_id,dict(prior_digest=old['digest'],next_digest=digest,revision=replacement['revision']))
    return relation.relationship_id


def enroll(kernel,owner,*,deployment_id,store_id,owner_id,signing_key,key_id,approval):
    """Explicit empty-store bootstrap; retry the identical durable intent only.

    Caller is the approved local deployment action, never an HTTP route. No
    domain person is created and Windows Hello remains required for declarations.
    """
    from agent_lab.identity_logical_continuity import domain_snapshot,case_manifest
    from agent_lab.identity_atomic_mutation import stage_anchor
    from agent_lab.option_b_family_binding import public_ref
    if approval!=APPROVAL or owner._continuity_keys is None or public_ref(signing_key)!=public_ref(owner._continuity_keys.kernel_public_key):raise PermissionError('B2 approved pinned bootstrap required')
    if any(type(x) is not str or not 1<=len(x)<=256 for x in (deployment_id,store_id,owner_id,key_id)):raise ValueError('B2 bootstrap identity')
    if any(c.owner_id!=owner_id for c in owner._cases.all_records()):raise PermissionError('B2 owner case manifest')
    with kernel.atomic_execution():
        kernel._verify_identity_protocol_state()
        state=kernel._identity_payload('identity_kernel_state','deployment_id',deployment_id)
        if state is None:
            if kernel._connection.execute('SELECT 1 FROM identity_kernel_state').fetchone() or owner._logical_row() is not None:raise PermissionError('B2 cannot downgrade or replace deployment')
            if any(owner._db.execute('SELECT 1 FROM '+t).fetchone() for t in ('identity_record','case_party_role','subject_relationship')):raise PermissionError('B2 initial enrollment must be empty')
            artifact=dict(profile=PROFILE,approval=approval,deployment_id=deployment_id,store_id=store_id,owner_id=owner_id,kernel_key_ref=public_ref(signing_key),key_id=key_id,case_manifest_digest=H(case_manifest(owner._cases.all_records())),domain_snapshot_digest=H(domain_snapshot(owner._db)))
            state=dict(profile=PROFILE,status='PENDING_LOCAL',store_id=store_id,artifact=artifact,artifact_digest=H(artifact),logical_epoch='0',logical_head=H(artifact),active_transaction=None,mutations={})
            kernel._store_identity_payload('identity_kernel_state','deployment_id',deployment_id,state)
        if state.get('profile')!=PROFILE or state['store_id']!=store_id or state['artifact']['owner_id']!=owner_id or state['artifact']['kernel_key_ref']!=public_ref(signing_key):raise PermissionError('B2 bootstrap scope conflict')
    owner._verify_audit_continuity();owner._verify_data_integrity();owner._verify_logical_integrity()
    local=owner._logical_row()
    if local is None:
        artifact=state['artifact']
        if artifact['domain_snapshot_digest']!=H(domain_snapshot(owner._db)) or artifact['case_manifest_digest']!=H(case_manifest(owner._cases.all_records())):raise PermissionError('B2 bootstrap snapshot changed')
        old_anchor=owner._anchor_payload(*owner._audit_head());owner._db.execute('BEGIN IMMEDIATE')
        try:
            local=dict(profile=PROFILE,deployment_id=deployment_id,store_id=store_id,epoch=0,head=state['logical_head'],genesis_head=state['logical_head'],artifact=artifact,artifact_digest=state['artifact_digest'],domain_snapshot_digest=artifact['domain_snapshot_digest'],backup_generation='0',enrolled_at=datetime.now(timezone.utc).isoformat())
            owner._db.execute('INSERT INTO identity_logical_state VALUES(1,?,?,?,?,?,?)',(deployment_id,store_id,0,local['head'],json.dumps(local,sort_keys=True,separators=(',',':')),owner._mac(local)))
            owner._append_audit('IDENTITY_LOGICAL_ENROLL',None,'REDACTED',dict(deployment_id=deployment_id,store_id=store_id,artifact_digest=local['artifact_digest'],genesis_head=local['head']))
            stage_anchor(owner,old_anchor)
            if owner._fault:owner._fault('B2_ENROLL:BEFORE_COMMIT')
            owner._db.commit()
            if owner._fault:owner._fault('B2_ENROLL:AFTER_COMMIT')
            owner._sync_anchor()
        except BaseException:
            if owner._db.in_transaction:owner._db.rollback()
            raise
    elif local.get('profile')!=PROFILE or local['artifact_digest']!=state['artifact_digest']:raise PermissionError('B2 existing Identity differs')
    with kernel.atomic_execution():
        state['status']='ACTIVE_LOCAL'
        kernel._store_identity_payload('identity_kernel_state','deployment_id',deployment_id,state)
    return local


def validate(request,public_key,key_id,now):
    from agent_lab.ipc_operational_read import (FIELDS,PROOF,UUID,NUM,OPERATION_CAPABILITIES,
        READ_OPERATIONS,MUTATION_OPERATIONS,PAYLOADS,exact,text,digest,refs,timestamp,unsigned,signing_bytes,P256_ORDER)
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec,utils
    import base64
    exact(request,FIELDS)
    if request['contract']!=CONTRACT or request['scope_kind']!='CASE_YEAR' or request['message_type'] not in STAGES:
        raise PermissionError('B2 closed profile/stage required')
    for k in FIELDS-{'payload','kernel_proof','authorization_references'}:text(request[k],k=='prepared_request_digest')
    if not UUID.fullmatch(request['transaction_id']) or not re.fullmatch(r'\d{4}',request['tax_year']) or not 1900<=int(request['tax_year'])<=9998:
        raise PermissionError('B2 scope/transaction invalid')
    if not NUM.fullmatch(request['expected_epoch']):raise ValueError('B2 epoch')
    digest(request['expected_head']);refs(request['authorization_references'],1)
    if len(request['authorization_references'])!=1:raise ValueError('one exact authorization')
    op=request['domain_operation'];stage=request['message_type'];payload=request['payload']
    OPERATION_CAPABILITIES=capabilities();MUTATION_OPERATIONS=MUTATION_OPERATIONS|set(RELATIONSHIPS)
    if op not in OPERATION_CAPABILITIES or request['capability']!=OPERATION_CAPABILITIES[op]:raise PermissionError('B2 capability')
    if stage=='READ_IDENTITY_STATE':
        if op not in READ_OPERATIONS:raise PermissionError('B2 read operation')
        exact(payload,{'subject_id','as_of_date'});text(payload['subject_id'],True)
        if date.fromisoformat(payload['as_of_date']).isoformat()!=payload['as_of_date'] or date.fromisoformat(payload['as_of_date']).year!=int(request['tax_year']):raise ValueError('B2 read date')
    else:
        if op not in MUTATION_OPERATIONS:raise PermissionError('B2 mutation operation')
        fields=PRIMARY_PAYLOAD if op=='PRIMARY_ASSOCIATION' else REL_PAYLOAD if op in RELATIONSHIPS else PAYLOADS[op]
        if stage in {'GET_TRANSACTION','ABORT_PREPARED'}:exact(payload,{'original_request_digest'});digest(payload['original_request_digest'])
        elif stage=='FINALIZE_MUTATION':exact(payload,{'local_receipt_digest'});digest(payload['local_receipt_digest'])
        else:
            exact(payload,fields|({'owner_input_digest'} if 'owner_input_digest' in payload else set()))
            for k,v in payload.items():
                if k=='evidence_refs':refs(v,1)
                else:text(v,k=='valid_to_exclusive')
            for k in ('identity_record_ref','expected_record_digest','prior_binding_ref','replacement_binding_ref','fact_envelope_ref','owner_input_digest','relationship_ref','association_ref'):
                if k in payload:digest(payload[k])
    proof=request['kernel_proof'];exact(proof,PROOF)
    if proof['authorization_state_version']=='B2_RECOVERY/1' and stage not in {'GET_TRANSACTION','ABORT_PREPARED','FINALIZE_MUTATION'}:raise PermissionError('B2 recovery cannot authorize new work')
    if proof['key_id']!=key_id or proof['algorithm']!='ECDSA-P256-SHA256' or proof['proof_version']!='B2/1':raise PermissionError('B2 proof pin')
    projection=proof['kernel_projection']
    exact(projection,{'profile','store_id','binding_digest','stage_content_digest','prior_epoch','prior_head','kernel_pending_head','projected_epoch','projected_head'})
    if projection['profile']!=PROFILE or projection['prior_epoch']!=request['expected_epoch'] or projection['prior_head']!=request['expected_head']:raise PermissionError('B2 predecessor')
    text(projection['store_id']);digest(projection['binding_digest']);digest(projection['stage_content_digest']);digest(projection['kernel_pending_head'])
    for k in ('projected_epoch','projected_head'):text(projection[k],True)
    if not re.fullmatch(r'[0-9a-f]{64}',proof['nonce']):raise ValueError('B2 nonce')
    start=timestamp(proof['issued_at']);end=timestamp(proof['not_after']);clock=now.astimezone(timezone.utc).replace(tzinfo=None)
    if not start<=clock<end or not 0<(end-start).total_seconds()<=5 or request['expires_at']!=proof['not_after']:raise PermissionError('B2 proof expired')
    if proof['pending_row_digest']!=H(projection) or request['request_digest']!=H(unsigned(request,True)):raise ValueError('B2 commitment')
    raw=base64.urlsafe_b64decode(proof['signature']+'='*((-len(proof['signature']))%4))
    if len(raw)!=64:raise ValueError('B2 signature width')
    r,s=int.from_bytes(raw[:32],'big'),int.from_bytes(raw[32:],'big')
    if not 0<r<P256_ORDER or not 0<s<=P256_ORDER//2:raise ValueError('B2 signature range')
    public_key.verify(utils.encode_dss_signature(r,s),signing_bytes(request),ec.ECDSA(hashes.SHA256()))


def validate_stored(tx):
    """Called by the existing audit-completeness verifier on every reopen."""
    if tx.get('profile')!=PROFILE:raise ValueError('B2 transaction profile')
    request=tx['prepare_request']
    if tx['transaction_id']!=request['transaction_id'] or tx['state'] not in {'PREPARED','LOCAL_COMMITTED','LOCAL_FINAL','ABORTED','LOCAL_READ'}:raise ValueError('B2 transaction state')
    if 'termination' in tx:
        termination=tx['termination']
        if (set(tx)!={'profile','transaction_id','scope','prepare_request','state','termination','response'} or
            set(termination)!={'contract','original_request_digest','abort_request'} or
            termination['contract']!=ABSENT_ABORT or tx['state']!='ABORTED' or
            request['domain_operation']!='BIND_RELATIONSHIP' or request['message_type']!='PREPARE_MUTATION' or
            termination['original_request_digest']!=request['request_digest'] or
            termination['abort_request']['payload']!={'original_request_digest':request['request_digest']}):
            raise ValueError('B2 absent-prepare tombstone corruption')
    if 'receipt' in tx and tx['receipt_digest']!=H(tx['receipt']):raise ValueError('B2 receipt corruption')
    if 'response' in tx:
        reply=tx['response']
        if reply['finality']!='LOCAL_ONLY' or reply['response_digest']!=H({k:v for k,v in reply.items() if k!='response_digest'}):raise ValueError('B2 result corruption')


def validate_reply(reply,request):
    from agent_lab.ipc_operational_read import exact,digest,NUM,validate_result
    exact(reply,{'contract','transaction_id','request_digest','outcome','finality','identity_epoch','identity_head','identity_audit_count','identity_audit_head','result','receipt','response_digest'})
    allowed={'READ_IDENTITY_STATE':{'READ_OK'},'PREPARE_MUTATION':{'PREPARED'},'COMMIT_MUTATION':{'LOCAL_COMMITTED','COMMITTED_FINAL'},'GET_TRANSACTION':{'PREPARED','LOCAL_COMMITTED','COMMITTED_FINAL','ABORTED'},'ABORT_PREPARED':{'ABORTED'},'FINALIZE_MUTATION':{'COMMITTED_FINAL'}}
    if (reply['contract'],reply['transaction_id'],reply['request_digest'],reply['finality'])!=(CONTRACT,request['transaction_id'],request['request_digest'],'LOCAL_ONLY') or reply['outcome'] not in allowed[request['message_type']]:raise ValueError('B2 correlated stage outcome required')
    if not NUM.fullmatch(reply['identity_epoch']) or not NUM.fullmatch(reply['identity_audit_count']):raise ValueError('B2 response bounds')
    for field in ('identity_head','identity_audit_head','response_digest'):digest(reply[field])
    if reply['response_digest']!=H({k:v for k,v in reply.items() if k!='response_digest'}):raise ValueError('B2 response commitment')
    if reply['outcome']=='READ_OK':
        validate_result(reply['result'],request)
        if reply['receipt']!='':raise ValueError('B2 read has no mutation receipt')
    elif reply['result']!='':raise ValueError('B2 mutation cannot release domain data')
    if reply['outcome'] in {'LOCAL_COMMITTED','COMMITTED_FINAL'}:
        r=reply['receipt'];exact(r,{'profile','store_id','transaction_id','prepared_request_digest','epoch','head','audit_count','audit_head','result_digest'})
        if r['profile']!=PROFILE or r['transaction_id']!=request['transaction_id'] or (reply['identity_epoch'],reply['identity_head'])!=(r['epoch'],r['head']):raise ValueError('B2 receipt snapshot')
        for field in ('prepared_request_digest','head','audit_head','result_digest'):digest(r[field])
    elif reply['receipt']!='':raise ValueError('B2 unexpected receipt')


def issue(kernel,*,deployment_id,manifest_id,task_id,run_id,case_id,tax_year,operation,
          payload,authorization_references,transaction_id,message_type,signing_key,key_id,recovery=False,absent_prepare_abort=False):
    """Kernel-owned local issuance; no caller-created grant or unjournaled proof."""
    import secrets
    from agent_lab.identity_logical_continuity import sign_kernel_proof
    OPERATION_CAPABILITIES=capabilities()
    from agent_lab.orchestrator_kernel import PermissionDenied
    with kernel.atomic_execution():
        kernel._verify_identity_protocol_state()
        state=kernel._identity_payload('identity_kernel_state','deployment_id',deployment_id)
        if state is None or state.get('profile')!=PROFILE or state.get('status')!='ACTIVE_LOCAL':raise PermissionDenied('B2 accepted deployment required')
        from agent_lab import owner_identity_broker as owner_broker
        enrolled=owner_broker._load(kernel,deployment_id)
        if (enrolled['owner_id'],enrolled['store_id'])!=(state['artifact']['owner_id'],state['store_id']):raise PermissionDenied('B2 enrolled Owner/store mismatch')
        if message_type in {'READ_IDENTITY_STATE','PREPARE_MUTATION','COMMIT_MUTATION'}:owner_broker._credential(enrolled)
        tx=state.get('mutations',{}).get(transaction_id)
        if absent_prepare_abort and (not recovery or message_type!='ABORT_PREPARED' or operation!='BIND_RELATIONSHIP' or tx is None or 'prepare_response' in tx or 'commit_response' in tx):
            raise PermissionDenied('B2 absent-prepare recovery changed')
        if tx and tx.get('final_response',{}).get('outcome')=='ABORTED' and message_type not in {'GET_TRANSACTION','ABORT_PREPARED'}:
            raise PermissionDenied('B2 terminal aborted transaction')
        control_recovery=recovery and message_type in {'GET_TRANSACTION','ABORT_PREPARED','FINALIZE_MUTATION'}
        if kernel.kill_switch_state()!='RUNNING':raise PermissionDenied('B2 recovery Kill Switch denied')
        from agent_lab.option_b_family_binding import public_ref
        if public_ref(signing_key)!=state['artifact']['kernel_key_ref'] or key_id!=state['artifact']['key_id']:raise PermissionDenied('B2 issuance signer pin')
        capability=OPERATION_CAPABILITIES.get(operation)
        if control_recovery:
            if tx is None:raise PermissionDenied('B2 existing recovery transaction required')
            prior=tx['prepare_request']
            expected=dict(case_id=case_id,tax_year=str(tax_year),run_id=run_id,task_id=task_id,manifest_id=manifest_id,domain_operation=operation,authorization_references=authorization_references)
            if any(prior[k]!=v for k,v in expected.items()):raise PermissionDenied('B2 exact original recovery scope required')
            if prior['contract']!=CONTRACT or prior['deployment_id']!=deployment_id or capability!=prior['capability']:raise PermissionDenied('B2 recovery profile/capability mismatch')
            if message_type in {'GET_TRANSACTION','ABORT_PREPARED'} and payload!={'original_request_digest':prior['request_digest']}:raise PermissionDenied('B2 recovery original digest mismatch')
            if message_type=='FINALIZE_MUTATION':
                committed=tx.get('commit_response')
                if committed is None or payload!={'local_receipt_digest':H(committed['receipt'])}:raise PermissionDenied('B2 durable local commit receipt required')
            if tx.get('recovery_attempts',0)>=8:raise PermissionDenied('B2 bounded recovery budget exhausted; Owner reconciliation required')
            tx['recovery_attempts']=tx.get('recovery_attempts',0)+1
            kernel._append_event('B2_RECOVERY_BUDGET_CONSUMED','IDENTITY_TRANSACTION',transaction_id,'AGENT_FACTORY_KERNEL',dict(attempt=tx['recovery_attempts'],limit=8,stage=message_type,prepare_digest=prior['request_digest']))
            grant={k:prior[k] for k in ('actor_instance_id','role_id')}
        else:
            manifest=kernel._identity_continuity_context(manifest_id=manifest_id,task_id=task_id,run_id=run_id,case_id=case_id,tax_year=tax_year,operation=operation)
            grant=json.loads(manifest['payload_json'])
            if not capability or not kernel.permission_decision(manifest_id,capability,case_id=case_id,tax_year=tax_year,run_id=run_id).allowed:raise PermissionDenied('B2 capability denied')
            if len(authorization_references)!=1 or authorization_references[0] not in grant['inputs']:raise PermissionDenied('B2 authorization input denied')
        if operation=='PRIMARY_ASSOCIATION' and not control_recovery and not kernel.permission_decision(manifest_id,'identity_update',case_id=case_id,tax_year=tax_year,run_id=run_id).allowed:raise PermissionDenied('primary association update permission required')
        if message_type in {'PREPARE_MUTATION','COMMIT_MUTATION'}:
            from agent_lab.owner_identity_broker import revalidate_mutation_approval
            revalidate_mutation_approval(kernel,deployment_id=deployment_id,reference=authorization_references[0],
                request_scope=dict(case_id=case_id,tax_year=str(tax_year),run_id=run_id,task_id=task_id,manifest_id=manifest_id,operation=operation),now=datetime.now(timezone.utc))
        tx=state.get('mutations',{}).get(transaction_id)
        if state.get('active_transaction') not in {None,transaction_id} and not (control_recovery and message_type=='GET_TRANSACTION'):raise PermissionDenied('B2 pending transaction requires recovery')
        if message_type=='PREPARE_MUTATION' and tx is not None:
            if not recovery or 'prepare_response' in tx or tx['prepare_request']['payload']!=payload:raise PermissionDenied('B2 explicit recovery required')
        if message_type not in {'PREPARE_MUTATION','READ_IDENTITY_STATE'} and tx is None:raise PermissionDenied('B2 unknown transaction')
        now=datetime.now(timezone.utc);stamp=lambda v:v.strftime('%Y-%m-%dT%H:%M:%S.%fZ')
        projection=dict(profile=PROFILE,store_id=state['store_id'],binding_digest=state['artifact_digest'],stage_content_digest=H(payload),prior_epoch=state['logical_epoch'],prior_head=state['logical_head'],kernel_pending_head=kernel._connection.execute('SELECT event_hash FROM audit_events ORDER BY event_id DESC LIMIT 1').fetchone()[0],projected_epoch='',projected_head='')
        if message_type=='COMMIT_MUTATION':
            if tx.get('prepare_response') is None:raise PermissionDenied('B2 prepared response unavailable')
            projection.update(projected_epoch=tx['prepare_response']['identity_epoch'],projected_head=tx['prepare_response']['identity_head'])
        request=dict(contract=CONTRACT,message_type=message_type,transaction_id=transaction_id,request_digest='',deployment_id=deployment_id,scope_kind='CASE_YEAR',case_id=case_id,tax_year=str(tax_year),run_id=run_id,task_id=task_id,manifest_id=manifest_id,actor_instance_id=grant['actor_instance_id'],role_id=grant['role_id'],capability=capability,domain_operation=operation,expected_epoch=state['logical_epoch'],expected_head=state['logical_head'],authorization_references=authorization_references,expires_at=stamp(now+timedelta(seconds=5)),payload=payload,prepared_request_digest=tx['prepare_request']['request_digest'] if tx else '',kernel_proof=dict(proof_version='B2/1',key_id=key_id,algorithm='ECDSA-P256-SHA256',pending_row_digest=H(projection),kernel_projection=projection,authorization_state_version='1',nonce=secrets.token_hex(32),issued_at=stamp(now),not_after=stamp(now+timedelta(seconds=5)),signature=''))
        if tx is not None:
            prior=tx['prepare_request']
            for name in ('case_id','tax_year','run_id','task_id','manifest_id','domain_operation','authorization_references'):
                if request[name]!=prior[name]:raise PermissionDenied('B2 transaction scope substitution')
            if message_type=='COMMIT_MUTATION':
                request['expected_epoch']=prior['expected_epoch'];request['expected_head']=prior['expected_head']
                projection.update(prior_epoch=prior['expected_epoch'],prior_head=prior['expected_head'])
                request['kernel_proof']['pending_row_digest']=H(projection)
                if payload!=prior['payload']:raise PermissionDenied('B2 payload substitution')
        if not control_recovery and not kernel.consume_budget(manifest_id,tool_calls=1).allowed:raise PermissionDenied('B2 budget exhausted')
        if control_recovery:request['kernel_proof']['authorization_state_version']='B2_RECOVERY/1'
        signed=sign_kernel_proof(request,signing_key);validate(signed,signing_key.public_key(),key_id,now)
        if message_type=='PREPARE_MUTATION':
            prior=tx.get('prepare_attempts',[])+[tx['prepare_request']['request_digest']] if tx is not None else []
            state.setdefault('mutations',{})[transaction_id]=dict(prepare_request=signed,prepare_attempts=prior)
        if message_type not in {'READ_IDENTITY_STATE','GET_TRANSACTION'}:state['active_transaction']=transaction_id
        kernel._store_identity_payload('identity_kernel_request','nonce',signed['kernel_proof']['nonce'],dict(request=signed,status='DISPATCHED'))
        kernel._store_identity_payload('identity_kernel_state','deployment_id',deployment_id,state)
        return signed


def accept_response(kernel,request,reply):
    with kernel.atomic_execution():
        kernel._verify_identity_protocol_state()
        issued=kernel._identity_payload('identity_kernel_request','nonce',request['kernel_proof']['nonce'])
        if issued is None or issued['request']!=request or issued['status']!='DISPATCHED':raise PermissionError('B2 unissued response')
        validate_reply(reply,request)
        state=kernel._identity_payload('identity_kernel_state','deployment_id',request['deployment_id'])
        if state.get('profile')!=PROFILE:raise PermissionError('B2 profile downgrade')
        tx=state.get('mutations',{}).get(request['transaction_id'])
        if reply['outcome']=='ABORTED' and tx is not None and 'prepare_response' not in tx:
            if ('commit_response' in tx or state.get('active_transaction') not in {None,request['transaction_id']} or
                request['message_type'] not in {'ABORT_PREPARED','GET_TRANSACTION'}):
                raise ValueError('B2 absent-prepare terminal scope conflict')
            tx['terminal_reason']=ABSENT_ABORT
        if request['message_type']=='PREPARE_MUTATION':tx['prepare_response']=reply
        if reply['outcome'] in {'LOCAL_COMMITTED','COMMITTED_FINAL'}:
            receipt=reply['receipt']
            if receipt.get('profile')!=PROFILE or receipt.get('store_id')!=state['store_id'] or receipt.get('transaction_id')!=request['transaction_id'] or receipt.get('prepared_request_digest')!=tx['prepare_request']['request_digest']:raise ValueError('B2 receipt binding')
            if (receipt['epoch'],receipt['head'])!=(tx['prepare_response']['identity_epoch'],tx['prepare_response']['identity_head']):raise ValueError('B2 successor receipt')
            if 'final_response' not in tx:
                prior=tx['prepare_request']
                if (state['logical_epoch'],state['logical_head']) not in {(prior['expected_epoch'],prior['expected_head']),(receipt['epoch'],receipt['head'])}:raise ValueError('B2 coordinator continuity mismatch')
                state.update(logical_epoch=receipt['epoch'],logical_head=receipt['head'])
            tx['commit_response']=reply
        if reply['outcome'] in {'COMMITTED_FINAL','ABORTED'}:
            if state.get('active_transaction') in {None,request['transaction_id']}:state['active_transaction']=None
            if tx is not None:tx['final_response']=reply
        issued.update(status='COMPLETED',response=reply)
        kernel._store_identity_payload('identity_kernel_request','nonce',request['kernel_proof']['nonce'],issued)
        kernel._store_identity_payload('identity_kernel_state','deployment_id',request['deployment_id'],state)
        return reply


def execute(owner,request,*,allowed_case_ids,now=None,original_prepare=None):
    """Existing serialized Identity entry calls this profile, never a UI writer."""
    from agent_lab.identity_atomic_mutation import load,save,scope,stable,preview,stage_anchor,material_identity
    from agent_lab.identity_mutation_source import resolve
    from agent_lab.identity_logical_continuity import successor_preimage,domain_snapshot
    from agent_lab.identity_owner_source import CanonicalOwnerDeclarationSource
    started=time.monotonic();now=now or datetime.now(timezone.utc)
    if owner._continuity_keys is None:raise PermissionError('B2 pinned Kernel required')
    validate(request,owner._continuity_keys.kernel_public_key,owner._continuity_keys.kernel_key_id,now)
    local=owner._logical_row();case=owner._cases.get(request['case_id'])
    if (local is None or local.get('profile')!=PROFILE or local['deployment_id']!=request['deployment_id'] or
        local['store_id']!=request['kernel_proof']['kernel_projection']['store_id'] or
        local['artifact_digest']!=request['kernel_proof']['kernel_projection']['binding_digest'] or
        type(allowed_case_ids) is not frozenset or request['case_id'] not in allowed_case_ids or case is None or str(case.tax_period.year)!=request['tax_year']):
        raise PermissionError('B2 exact enrolled scope required')
    owner._verify_audit_continuity();owner._verify_data_integrity();owner._verify_logical_integrity()
    stage=request['message_type'];tx=load(owner,'TX:'+request['transaction_id']);bundle=refs=None
    if stage in {'PREPARE_MUTATION','COMMIT_MUTATION'} and (tx is None or tx['state']=='PREPARED'):
        bundle,refs=resolve(owner._mutation_source,request,case,now)
    old_anchor=owner._anchor_payload(*owner._audit_head());owner._db.execute('BEGIN IMMEDIATE')
    try:
        current=now+timedelta(seconds=time.monotonic()-started)
        from agent_lab.ipc_operational_read import timestamp
        if current.replace(tzinfo=None)>=timestamp(request['kernel_proof']['not_after']):raise PermissionError('B2 expired before commit')
        if isinstance(owner._mutation_source,CanonicalOwnerDeclarationSource) and refs is not None:owner._mutation_source.revalidate(request,case,current)
        if refs is not None and any(v.accepted.expires_at<=current or v.accepted.revoked_at is not None for v in refs.values()):raise PermissionError('B2 evidence expired/revoked')
        nonce='NONCE:'+request['kernel_proof']['nonce']
        if load(owner,nonce) is not None:raise PermissionError('B2 nonce replay')
        local=owner._logical_row();tx=load(owner,'TX:'+request['transaction_id'])
        if original_prepare is not None and tx is not None and 'termination' not in tx:raise PermissionError('B2 Identity PREPARE exists; absent recovery denied')
        if tx is not None and (tx.get('profile')!=PROFILE or tx['scope']!=scope(request)):raise PermissionError('B2 transaction substitution')
        if stage in {'READ_IDENTITY_STATE','PREPARE_MUTATION','COMMIT_MUTATION'} and (tx is None or tx['state']=='PREPARED'):
            if (str(local['epoch']),local['head'])!=(request['expected_epoch'],request['expected_head']):raise PermissionError('B2 stale predecessor')
        if stage=='READ_IDENTITY_STATE':
            if tx is not None:raise PermissionError('B2 read replay requires new transaction')
            owner._protocol_context=request;owner._protocol_transaction=True
            try:values=owner._read_protocol_domain(request)
            finally:owner._protocol_context=None;owner._protocol_transaction=False
            def encode(v):
                if v is None:return ''
                if isinstance(v,Enum):return v.value
                if isinstance(v,datetime):return v.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%fZ')
                if isinstance(v,date):return v.isoformat()
                if type(v) is int:return str(v)
                if isinstance(v,dict):return {k:encode(x) for k,x in v.items()}
                if isinstance(v,(tuple,list)):return [encode(x) for x in v]
                return v
            result={k:request[k] for k in ('case_id','tax_year','run_id','domain_operation')}|{'items':[encode(asdict(v)) for v in values]}
            tx=dict(profile=PROFILE,transaction_id=request['transaction_id'],scope=scope(request),prepare_request=request,state='LOCAL_READ',result=result)
        elif stage=='PREPARE_MUTATION':
            if tx is not None:raise PermissionError('B2 PREPARE replay requires GET_TRANSACTION')
            auth='AUTH:'+bundle.authorization_event_id
            if load(owner,auth) or load(owner,'AUTHREF:'+request['authorization_references'][0]):raise PermissionError('B2 authorization already used')
            owner._db.execute('SAVEPOINT preview')
            try:object_id,result_digest=preview(owner,request,refs,now)
            finally:owner._db.execute('ROLLBACK TO preview');owner._db.execute('RELEASE preview')
            next_head=successor_preimage(deployment_id=request['deployment_id'],prior_epoch=request['expected_epoch'],prior_head=request['expected_head'],case_id=request['case_id'],tax_year=request['tax_year'],transaction_id=request['transaction_id'],domain_operation=request['domain_operation'],mutation_content_digest=stable(request),domain_result_digest=result_digest)
            tx=dict(profile=PROFILE,transaction_id=request['transaction_id'],scope=scope(request),prepare_request=request,state='PREPARED',stable_digest=stable(request),authorization_event_id=bundle.authorization_event_id,mutation_time=now.isoformat(),object_id=object_id,result_digest=result_digest,next_epoch=next_head['next_epoch'],next_head=H(next_head))
            tx['material_identity']=material_identity(owner,bundle)
            if request['domain_operation']=='CORRECT_RELATIONSHIP':
                row=owner._db.execute('SELECT * FROM subject_relationship WHERE relationship_id=? AND case_id=?',(request['payload']['subject_id'].removeprefix('RELATIONSHIP:'),request['case_id'])).fetchone()
                tx['prior_relationship']=dict(row)
            save(owner,auth,dict(transaction_id=request['transaction_id'],state='RESERVED'))
            save(owner,'AUTHREF:'+request['authorization_references'][0],dict(transaction_id=request['transaction_id'],authorization_event_id=bundle.authorization_event_id))
        elif stage=='ABORT_PREPARED' and tx is None:
            original=original_prepare
            if type(original) is not dict:raise PermissionError('B2 signed original PREPARE required')
            validate(original,owner._continuity_keys.kernel_public_key,owner._continuity_keys.kernel_key_id,
                datetime.fromisoformat(original['kernel_proof']['issued_at'].replace('Z','+00:00')))
            fields=('contract','deployment_id','transaction_id','case_id','tax_year','run_id','task_id','manifest_id','domain_operation','capability','actor_instance_id','role_id','authorization_references')
            if (original['message_type']!='PREPARE_MUTATION' or original['domain_operation']!='BIND_RELATIONSHIP' or
                request['kernel_proof']['authorization_state_version']!='B2_RECOVERY/1' or
                any(original[k]!=request[k] for k in fields) or
                request['payload']!={'original_request_digest':original['request_digest']} or
                request['prepared_request_digest']!=original['request_digest'] or
                (str(local['epoch']),local['head'])!=(original['expected_epoch'],original['expected_head'])):
                raise PermissionError('B2 exact absent-prepare termination required')
            subject=original['payload']['subject_id']
            if not subject.startswith('RELATIONSHIP:'):raise PermissionError('B2 exact relationship object required')
            relation=subject.removeprefix('RELATIONSHIP:')
            if (owner._db.execute('SELECT 1 FROM subject_relationship WHERE relationship_id=?',(relation,)).fetchone() or
                owner._db.execute('SELECT 1 FROM relationship_fact_binding WHERE relationship_id=?',(relation,)).fetchone() or
                load(owner,'AUTHREF:'+original['authorization_references'][0]) is not None):
                raise PermissionError('B2 domain or authorization effect already exists')
            tx=dict(profile=PROFILE,transaction_id=request['transaction_id'],scope=scope(original),prepare_request=deepcopy(original),state='ABORTED',
                termination=dict(contract=ABSENT_ABORT,original_request_digest=original['request_digest'],abort_request=deepcopy(request)))
            save(owner,'AUTHREF:'+original['authorization_references'][0],dict(transaction_id=request['transaction_id'],authorization_event_id=None))
        elif tx is None:raise PermissionError('B2 unknown transaction')
        elif stage=='COMMIT_MUTATION':
            if stable(request)!=tx['stable_digest'] or request['prepared_request_digest']!=tx['prepare_request']['request_digest']:raise PermissionError('B2 prepared substitution')
            if tx['state']=='PREPARED':
                if material_identity(owner,bundle)!=tx['material_identity']:raise PermissionError('B2 prepared evidence substitution')
                if bundle.authorization_event_id!=tx['authorization_event_id'] or load(owner,'AUTH:'+tx['authorization_event_id'])!=dict(transaction_id=request['transaction_id'],state='RESERVED'):raise PermissionError('B2 reservation unavailable')
                object_id,result_digest=preview(owner,request,refs,datetime.fromisoformat(tx['mutation_time']))
                if (object_id,result_digest)!=(tx['object_id'],tx['result_digest']):raise PermissionError('B2 prepared domain conflict')
                p=request['kernel_proof']['kernel_projection']
                if (p['projected_epoch'],p['projected_head'])!=(tx['next_epoch'],tx['next_head']):raise PermissionError('B2 successor substitution')
                local.update(epoch=int(tx['next_epoch']),head=tx['next_head'],domain_snapshot_digest=H(domain_snapshot(owner._db)))
                owner._db.execute('UPDATE identity_logical_state SET epoch=?,head=?,payload_json=?,digest=? WHERE singleton=1',(local['epoch'],local['head'],json.dumps(local,sort_keys=True,separators=(',',':')),owner._mac(local)))
                save(owner,'AUTH:'+tx['authorization_event_id'],dict(transaction_id=request['transaction_id'],state='CONSUMED'));tx['state']='LOCAL_COMMITTED'
                if request['domain_operation']=='CORRECT_RELATIONSHIP':
                    row=owner._db.execute('SELECT * FROM subject_relationship WHERE relationship_id=?',(tx['object_id'],)).fetchone()
                    tx['relationship_transition']=dict(prior_digest=tx['prior_relationship']['digest'],next_digest=row['digest'],revision=row['revision'])
            elif tx['state'] not in {'LOCAL_COMMITTED','LOCAL_FINAL'}:raise PermissionError('B2 aborted commit')
        elif stage=='ABORT_PREPARED':
            if 'termination' in tx:
                if tx['state']!='ABORTED' or original_prepare is not None and original_prepare!=tx['prepare_request']:raise PermissionError('B2 terminal artifact substitution')
            else:
                if tx['state']!='PREPARED':raise PermissionError('B2 only prepared abort')
                tx['state']='ABORTED';save(owner,'AUTH:'+tx['authorization_event_id'],dict(transaction_id=request['transaction_id'],state='RELEASED'))
        elif stage=='FINALIZE_MUTATION':
            if tx['state'] not in {'LOCAL_COMMITTED','LOCAL_FINAL'} or request['payload']['local_receipt_digest']!=tx['receipt_digest']:raise PermissionError('B2 local receipt mismatch')
            tx['state']='LOCAL_FINAL'
        if stage in {'GET_TRANSACTION','ABORT_PREPARED'} and request['payload']['original_request_digest']!=tx['prepare_request']['request_digest']:raise PermissionError('B2 original request mismatch')
        owner._append_audit('B2_IDENTITY_STAGE',request['case_id'],'REDACTED',dict(transaction_id=request['transaction_id'],request_digest=request['request_digest'],state=tx['state']))
        count,head=owner._audit_head()
        if stage=='COMMIT_MUTATION' and 'receipt' not in tx:
            tx['receipt']=dict(profile=PROFILE,store_id=local['store_id'],transaction_id=request['transaction_id'],prepared_request_digest=tx['prepare_request']['request_digest'],epoch=str(local['epoch']),head=local['head'],audit_count=str(count),audit_head='sha256:'+head,result_digest=tx['result_digest'])
            tx['receipt_digest']=H(tx['receipt'])
        outcome={'LOCAL_READ':'READ_OK','PREPARED':'PREPARED','LOCAL_COMMITTED':'LOCAL_COMMITTED','LOCAL_FINAL':'COMMITTED_FINAL','ABORTED':'ABORTED'}[tx['state']]
        reply=dict(contract=CONTRACT,transaction_id=request['transaction_id'],request_digest=request['request_digest'],outcome=outcome,finality='LOCAL_ONLY',identity_epoch=tx.get('next_epoch',str(local['epoch'])) if tx['state']=='PREPARED' else str(local['epoch']),identity_head=tx.get('next_head',local['head']) if tx['state']=='PREPARED' else local['head'],identity_audit_count=str(count),identity_audit_head='sha256:'+head,result=tx.get('result',''),receipt=tx.get('receipt',''))
        reply['response_digest']=H(reply);tx['response']=reply
        if tx['state'] in {'LOCAL_COMMITTED','LOCAL_FINAL'}:
            reply.update(identity_epoch=tx['receipt']['epoch'],identity_head=tx['receipt']['head'])
            reply['response_digest']=H({k:v for k,v in reply.items() if k!='response_digest'})
        validate_reply(reply,request)
        save(owner,'TX:'+request['transaction_id'],tx);save(owner,nonce,dict(transaction_id=request['transaction_id'],request=request,response=reply))
        stage_anchor(owner,old_anchor)
        if owner._fault:owner._fault('B2_IDENTITY:BEFORE_COMMIT')
        owner._db.commit()
        if owner._fault:owner._fault('B2_IDENTITY:AFTER_COMMIT')
        owner._sync_anchor();return reply
    except BaseException:
        if owner._db.in_transaction:owner._db.rollback()
        raise
