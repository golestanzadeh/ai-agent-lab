"""Owner-approved B2_SYNTHETIC_CASE_ARCHIVE_V1; existing Kernel and case SQLite only."""
from datetime import datetime, timezone
from agent_lab import owner_identity_broker as broker
from agent_lab.owner_identity_assertion import OwnerAssertionError,SCOPE

CASE='TEST-B2-2025-UCV'
YEAR=2025
OP='ARCHIVE_SYNTHETIC_CASE'
PROFILE='B2_SYNTHETIC_CASE_ARCHIVE_V1'

def preview(persistence,owner_id,case_id=CASE,tax_year=YEAR):
    if (case_id,tax_year)!=(CASE,YEAR):raise PermissionError('exact approved synthetic case required')
    with persistence._lock:
        persistence._verify_all();persistence._verify_anchor()
        persistence._authorize(owner_id,case_id,tax_year)
        record=persistence._db.execute('SELECT * FROM case_record WHERE case_id=?',(case_id,)).fetchone()
        state=persistence._db.execute('SELECT * FROM case_state WHERE case_id=?',(case_id,)).fetchone()
        return dict(profile=PROFILE,action='ARCHIVE',owner_id=owner_id,case_id=case_id,tax_year=str(tax_year),
            record_digest=record['digest'],state_digest=state['digest'],state_revision=str(state['revision']),
            record_version=record['updated_at'],reason='Owner-approved completed synthetic acceptance; retain all history')

def verify_authority(kernel,deployment_id,nonce,values,*,now,receipt_only=False):
    if values.get('profile')!=PROFILE or (values.get('case_id'),values.get('tax_year'),values.get('action'))!=(CASE,str(YEAR),'ARCHIVE'):
        raise OwnerAssertionError('bounded archive input required')
    state=broker._load(kernel,deployment_id);broker._credential(state)
    if state.get('authorization_profile')!='B2_USER_CONSENT_V1':raise OwnerAssertionError('explicit B2 UCV profile required')
    item=state['intents'].get(nonce)
    if item is None or item['status']!='APPROVED':raise OwnerAssertionError('approved archive intent required')
    intent=item['intent'];scope={k:intent[k] for k in SCOPE}
    if (scope['operation'],scope['owner_id'],scope['case_id'],scope['tax_year'],scope['subject_id'],scope['input_digest'])!=(OP,values['owner_id'],CASE,str(YEAR),CASE,broker._hash(values)):
        raise OwnerAssertionError('archive approval scope substitution')
    proof=broker._verify_approval(state,item,{k:broker._decode(v) for k,v in item['assertion'].items()},now,receipt_only=receipt_only)
    if proof.proof_digest!=item['proof_digest']:raise OwnerAssertionError('archive proof mismatch')
    if not receipt_only:broker._authorize(kernel,scope)
    return item['approval']

def unresolved(local):
    return local.get('active_transaction') is not None or any(
        local.get('mutations',{}).get(i['transaction_id'],{}).get('final_response',{}).get('outcome') not in {'COMMITTED_FINAL','ABORTED'}
        for entry in local.get('family_workflows',{}).values() for i in entry['workflow']['intents'])

def begin(family):
    family.ensure_ready()
    values=preview(family.host.persistence,family.host.owner_id)
    with family.kernel.atomic_execution():
        local=family.kernel._identity_payload('identity_kernel_state','deployment_id',family.deployment)
        if unresolved(local):
            raise OwnerAssertionError('unresolved Family workflow blocks archive')
    if family.kernel._identity_payload('identity_kernel_state','deployment_id','b2-archive:v1:'+CASE) is not None:
        raise OwnerAssertionError('archive already issued; recover original command')
    execution={}
    def inputs(task,manifest):
        execution.update(operation=OP,owner_id=family.host.owner_id,case_id=CASE,tax_year=str(YEAR),subject_id=CASE,
            input_digest=broker._hash(values),deployment_id=family.deployment,store_id=family.store_id,
            task_id=task,manifest_id=manifest,run_id='RUN-B2-UCV-OPERATIONAL')
        return [broker._hash(values)]
    family.grant(CASE,YEAR,'RUN-B2-UCV-OPERATIONAL',OP,inputs)
    intent=broker.issue_intent(family.kernel,scope=execution,now=datetime.now(timezone.utc))
    key='b2-archive:v1:'+CASE
    with family.kernel.atomic_execution():
        old=family.kernel._identity_payload('identity_kernel_state','deployment_id',key)
        if old is not None:raise OwnerAssertionError('archive already issued; recover original command')
        family.kernel._store_identity_payload('identity_kernel_state','deployment_id',key,dict(values=values,nonce=intent['nonce'],status='AWAITING_OWNER'))
    return intent,values

def execute(family,*,clock=lambda:datetime.now(timezone.utc)):
    """Resume exact durable command; never repeat native approval automatically."""
    key='b2-archive:v1:'+CASE
    # Reserve the bounded call in the Kernel FIRST, in its own durable commit.
    # The Case commit cannot roll this budget back; retries reuse the marker.
    with family.host.persistence._lock, family.kernel.atomic_execution():
        command=family.kernel._identity_payload('identity_kernel_state','deployment_id',key)
        if command is None:raise OwnerAssertionError('original archive command required')
        if command['status']=='AWAITING_OWNER':
            approval=verify_authority(family.kernel,family.deployment,command['nonce'],command['values'],now=clock())
            if not family.kernel.consume_budget(approval['scope']['manifest_id'],tool_calls=1).allowed:
                raise OwnerAssertionError('archive Kernel budget denied')
            command.update(status='PENDING',authority_reference=approval['authority_reference'],budget_reserved=True,
                manifest_id=approval['scope']['manifest_id'])
            family.kernel._store_identity_payload('identity_kernel_state','deployment_id',key,command)
    values=command['values'];nonce=command['nonce']
    with family.host.persistence._lock, family.kernel.atomic_execution():
        command=family.kernel._identity_payload('identity_kernel_state','deployment_id',key)
        approval=verify_authority(family.kernel,family.deployment,nonce,values,now=clock(),receipt_only=True)
        result=family.host.persistence.archive_synthetic_case(kernel=family.kernel,deployment_id=family.deployment,
            nonce=nonce,values=values,request_id=approval['authority_reference'],now=clock())
        if command['status']=='ARCHIVED':return result
        command.update(status='ARCHIVED',result=result)
        family.kernel._store_identity_payload('identity_kernel_state','deployment_id',key,command)
        family.kernel._append_event('B2_SYNTHETIC_CASE_ARCHIVED','CASE',CASE,'OWNER_BROKER',dict(request_id=approval['authority_reference'],result_digest=broker._hash(result)))
        return result

def main():
    from agent_lab.local_case_host import LocalCaseHost
    from agent_lab.family_local_runtime import LocalFamilyRuntime
    host=LocalCaseHost();family=LocalFamilyRuntime(host)
    try:
        key='b2-archive:v1:'+CASE
        command=family.kernel._identity_payload('identity_kernel_state','deployment_id',key)
        if command is None:
            intent,values=begin(family)
            family.approve(family.kernel,deployment_id=family.deployment,nonce=intent['nonce'],confirmed_values=values,clock=lambda:datetime.now(timezone.utc))
        print(execute(family))
    finally:family.kernel.close();host.persistence.close()

if __name__=='__main__':main()
