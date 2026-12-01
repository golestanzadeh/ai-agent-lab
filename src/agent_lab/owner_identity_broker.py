"""Owner Broker operations in the EXISTING Kernel ledger/transaction/audit.

No HTTP issuer, database, identity writer or continuity substitute. Enrollment is
local credential enrollment only, never live Identity genesis or Witness acceptance.
"""
import base64
from datetime import datetime,timedelta,timezone
import hashlib
import hmac
import secrets

from agent_lab.ipc_wire_primitives import canonical_json_bytes
from agent_lab.owner_identity_assertion import (
    CONTRACT,SCOPE,EnrolledOwnerCredential,OwnerAssertionError,intent_challenge,
    verify_owner_assertion,verify_challenge_assertion,
)

APPROVAL='APPROVE_OPTION_B_OWNER_ENROLLMENT_V1'
REGISTRATION_DOMAIN=b'AI-TAX-AGENT\0OWNER-BROKER-REGISTRATION\0V1\0'

def _time(value):return value.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%fZ')
def _hash(value):return 'sha256:'+hashlib.sha256(canonical_json_bytes(value)).hexdigest()
def authorization_reference(scope):
    if type(scope) is not dict or set(scope)!=SCOPE:raise OwnerAssertionError('closed authorization scope required')
    return _hash(dict(contract='ai-tax-agent.owner-authorization-reference/1',scope=scope))
def _encode(value):return base64.b64encode(value).decode('ascii')
def _decode(value):return base64.b64decode(value,validate=True)
def _key(deployment):return 'owner-broker:v1:'+deployment
def _load(kernel,deployment):
    kernel._verify_identity_protocol_state()
    state=kernel._identity_payload('identity_kernel_state','deployment_id',_key(deployment))
    if state is None:raise OwnerAssertionError('Owner enrollment unavailable')
    return state
def _save(kernel,deployment,state):
    kernel._store_identity_payload('identity_kernel_state','deployment_id',_key(deployment),state)
def _clock(now):
    if not isinstance(now,datetime) or now.utcoffset() is None:raise OwnerAssertionError('aware Owner clock required')

def begin_enrollment(kernel,*,owner_id,deployment_id,store_id,approval,now):
    """Trusted native bootstrap only. Explicit approved scope, no agent endpoint."""
    _clock(now)
    if approval!=APPROVAL or any(type(v) is not str or not 1<=len(v)<=256 for v in (owner_id,deployment_id,store_id)):
        raise OwnerAssertionError('exact approved enrollment scope required')
    with kernel.atomic_execution():
        kernel._verify_identity_protocol_state()
        old=kernel._identity_payload('identity_kernel_state','deployment_id',_key(deployment_id))
        if old is not None:
            if (old['owner_id'],old['store_id'])!=(owner_id,store_id):raise OwnerAssertionError('enrollment scope conflict')
            if old['status']=='ENROLLED_LOCAL':raise OwnerAssertionError('Owner already enrolled; no replacement permitted')
            if old['expires_at']>_time(now):return old
        state=dict(contract='ai-tax-agent.owner-broker-registration/1',owner_id=owner_id,
            deployment_id=deployment_id,store_id=store_id,approval=APPROVAL,nonce=secrets.token_hex(32),
            issued_at=_time(now),expires_at=_time(now+timedelta(minutes=5)),status='PENDING')
        _save(kernel,deployment_id,state)
        return state

def enrollment_challenge(state):
    fields=('contract','owner_id','deployment_id','store_id','approval','nonce','issued_at','expires_at')
    return hashlib.sha256(REGISTRATION_DOMAIN+canonical_json_bytes({key:state[key] for key in fields})).digest()

def _finish_enrollment(kernel,*,deployment_id,credential,assertion,now):
    """Broker native registration + fresh required-UV possession, no arbitrary pin."""
    _clock(now)
    with kernel.atomic_execution():
        state=_load(kernel,deployment_id)
        if state['status']!='PENDING' or not state['issued_at']<=_time(now)<state['expires_at']:
            raise OwnerAssertionError('pending enrollment expired or already settled')
        proof=verify_challenge_assertion(challenge=enrollment_challenge(state),nonce=state['nonce'],
            owner_id=state['owner_id'],enrollment=credential,**assertion)
        state.update(status='ENROLLED_LOCAL',credential_id=_encode(credential.credential_id),
            public_key_der=_encode(credential.public_key_der),counter=proof.counter,
            proof_digest=proof.proof_digest,enrollment_assertion={k:_encode(v) for k,v in assertion.items()},revoked=False, intents={})
        _save(kernel,deployment_id,state)
        binding={name:state[name] for name in ('contract','owner_id','deployment_id','store_id','credential_id','public_key_der','proof_digest')}
        return dict(status=state['status'],enrollment_ref=_hash(binding),proof_digest=proof.proof_digest)

def enroll_native(kernel,*,owner_id,deployment_id,store_id,approval,clock,key_root=None):
    """The production bootstrap entry point has no injectable authenticator/key."""
    from agent_lab.owner_identity_native import WindowsHello
    from agent_lab.c09_service_host import current_process_sid
    if owner_id!='WINDOWS-OWNER:'+current_process_sid():
        raise OwnerAssertionError('native Owner account binding mismatch')
    binding=canonical_enrollment_binding(kernel)
    if (binding['deployment_id'],binding['store_id'])!=(deployment_id,store_id):
        raise OwnerAssertionError('canonical enrollment scope mismatch')
    state=begin_enrollment(kernel,owner_id=owner_id,deployment_id=deployment_id,store_id=store_id,
                           approval=approval,now=clock())
    native=WindowsHello()
    credential_id,public=native.register(owner_id,enrollment_challenge(state))
    credential=EnrolledOwnerCredential(owner_id,credential_id,public,0)
    assertion=native.assert_challenge(enrollment_challenge(state),credential_id)
    # Verify before provisioning app keys. finish repeats under the writer lock.
    verify_challenge_assertion(challenge=enrollment_challenge(state),nonce=state['nonce'],
        owner_id=owner_id,enrollment=credential,**assertion)
    if key_root is not None:
        from agent_lab.owner_identity_keys import provision_keys
        provision_keys(key_root,owner_id=owner_id,approval=approval)
    return _finish_enrollment(kernel,deployment_id=deployment_id,credential=credential,assertion=assertion,now=clock())

def _credential(state,*,counter=None):
    if state['status']!='ENROLLED_LOCAL' or state.get('revoked') is not False:
        raise OwnerAssertionError('accepted nonrevoked Owner enrollment required')
    if state.get('authorization_profile','WEBAUTHN_UV_V1') not in {'WEBAUTHN_UV_V1','B2_USER_CONSENT_V1'}:raise OwnerAssertionError('unsupported Owner authorization profile')
    return EnrolledOwnerCredential(state['owner_id'],_decode(state['credential_id']),_decode(state['public_key_der']),
                                  state['counter'] if counter is None else counter)

def _authorize(kernel,scope):
    from agent_lab.ipc_operational_read import OPERATION_CAPABILITIES
    kernel._identity_continuity_context(manifest_id=scope['manifest_id'],task_id=scope['task_id'],
        run_id=scope['run_id'],case_id=scope['case_id'],tax_year=int(scope['tax_year']),operation=scope['operation'])
    state=kernel._identity_payload('identity_kernel_state','deployment_id',scope['deployment_id'])
    from agent_lab.identity_local_profile import PROFILE,capabilities
    if state is not None and state.get('profile')==PROFILE:OPERATION_CAPABILITIES=capabilities()
    if scope['operation']=='ARCHIVE_SYNTHETIC_CASE':
        if (scope['case_id'],scope['tax_year'],scope['subject_id'])!=('TEST-B2-2025-UCV','2025','TEST-B2-2025-UCV') or state is None or state.get('profile')!=PROFILE:
            raise OwnerAssertionError('bounded synthetic archive scope required')
        OPERATION_CAPABILITIES={**OPERATION_CAPABILITIES,'ARCHIVE_SYNTHETIC_CASE':'archive_synthetic_case'}
    capability=OPERATION_CAPABILITIES.get(scope['operation'])
    if capability is None or not kernel.permission_decision(scope['manifest_id'],capability,
        case_id=scope['case_id'],tax_year=int(scope['tax_year']),run_id=scope['run_id']).allowed:
        raise OwnerAssertionError('active exact Kernel permission required')
    state=kernel._identity_payload('identity_kernel_state','deployment_id',scope['deployment_id'])
    from agent_lab.identity_local_profile import PROFILE
    if state is not None and state.get('profile')==PROFILE:
        if scope['operation']=='PRIMARY_ASSOCIATION' and not kernel.permission_decision(scope['manifest_id'],'identity_update',case_id=scope['case_id'],tax_year=int(scope['tax_year']),run_id=scope['run_id']).allowed:raise OwnerAssertionError('primary update permission required')
        if state.get('status')!='ACTIVE_LOCAL' or state['artifact']['owner_id']!=scope['owner_id'] or state['store_id']!=scope['store_id']:
            raise OwnerAssertionError('active exact B2 Owner deployment required')
        return
    if state is None or state.get('status')!='ACTIVE' or kernel._identity_verified_heads.get(scope['deployment_id'])!=state.get('previous_record'):
        raise OwnerAssertionError('externally verified Identity deployment required')

def issue_intent(kernel,*,scope,now):
    _clock(now)
    if type(scope) is not dict or set(scope)!=SCOPE:raise OwnerAssertionError('closed Owner execution scope required')
    with kernel.atomic_execution():
        state=_load(kernel,scope['deployment_id']);_credential(state)
        if (state['owner_id'],state['store_id'])!=(scope['owner_id'],scope['store_id']):raise OwnerAssertionError('Owner/store mismatch')
        _authorize(kernel,scope)
        for item in state['intents'].values():
            if {k:item['intent'][k] for k in SCOPE}==scope:
                # One authorization slot per exact execution. An expired slot
                # requires a new Task/Manifest successor, never silent renewal.
                if item['status']=='PENDING' and item['intent']['expires_at']>_time(now):return item['intent']
                raise OwnerAssertionError('execution authorization slot already used/expired; explicit successor required')
        intent=dict(contract=CONTRACT,**scope,nonce=secrets.token_hex(32),issued_at=_time(now),expires_at=_time(now+timedelta(minutes=5)))
        intent_challenge(intent)
        state['intents'][intent['nonce']]=dict(intent=intent,status='PENDING',counter=state['counter'])
        _save(kernel,scope['deployment_id'],state)
        return intent

def _verify_approval(state,item,assertion,now,*,receipt_only=False):
    intent=item['intent'];pin=_credential(state,counter=item['counter'])
    if state.get('authorization_profile')=='B2_USER_CONSENT_V1':
        from agent_lab.owner_identity_consent import verify
        return verify(challenge=intent_challenge(intent),context=intent,enrollment=pin,now=now,
            purpose='IDENTITY_INTENT',check_lease=not receipt_only,**assertion)
    if receipt_only:
        return verify_challenge_assertion(challenge=intent_challenge(intent),nonce=intent['nonce'],owner_id=intent['owner_id'],enrollment=pin,**assertion)
    return verify_owner_assertion(intent=intent,expected_scope={k:intent[k] for k in SCOPE},enrollment=pin,now=now,**assertion)


def approve_intent(kernel,*,deployment_id,nonce,assertion,now):
    """Consume challenge and issue scoped approval in ONE Kernel SQLite commit.

    Identical lost-response recovery returns the original approval, never a second
    grant. Actual Identity one-time authorization is still consumed by its existing
    atomic mutation, not by this Broker ledger.
    """
    _clock(now)
    with kernel.atomic_execution():
        state=_load(kernel,deployment_id);_credential(state)
        item=state['intents'].get(nonce)
        if item is None:raise OwnerAssertionError('unknown Owner nonce')
        intent=item['intent'];scope={k:intent[k] for k in SCOPE}
        if item['status']=='APPROVED':
            # Authenticated receipt readback, NOT another mutation authorization.
            # Its original lease/manifest can expire after the commit; returning
            # the original receipt must not mint or extend a grant.
            proof=_verify_approval(state,item,assertion,now,receipt_only=True)
            if not hmac.compare_digest(item['proof_digest'],proof.proof_digest):raise OwnerAssertionError('Owner nonce already consumed')
            return item['approval']
        _authorize(kernel,scope)
        proof=_verify_approval(state,item,assertion,now)
        if state['counter'] and proof.counter<=state['counter']:raise OwnerAssertionError('stale Owner counter')
        approval=dict(contract='ai-tax-agent.owner-approval/1',intent_digest=proof.intent_digest,
                      proof_digest=proof.proof_digest,scope=scope,nonce=nonce,
                      issued_at=intent['issued_at'],expires_at=intent['expires_at'],
                      execution_authorization_reference=authorization_reference(scope))
        approval['authority_reference']=_hash(approval)
        item.update(status='APPROVED',approval=approval,proof_digest=proof.proof_digest,
                    assertion={k:_encode(v) for k,v in assertion.items()})
        state['counter']=proof.counter
        _save(kernel,deployment_id,state)
        return approval

def approved_source_evidence(kernel,*,deployment_id,nonce,expected_scope,now,signing_key,key_id):
    """Role-private proof export for Identity staging, not a new approval.

    Only public signed assertion bytes and hashes are retained in Kernel; no
    person values. Source independently verifies these against canonical pins.
    Fresh use still requires the original lease and current exact authority.
    """
    import time
    _clock(now)
    started=time.monotonic()
    # BEGIN IMMEDIATE precedes the first authoritative read and stays held until
    # signing completes. Another Kernel connection cannot revoke the credential
    # or manifest between validation and issuance of this immutable delivery.
    with kernel.atomic_execution():
        state=_load(kernel,deployment_id);_credential(state)
        item=state['intents'].get(nonce)
        if item is None or item['status']!='APPROVED':raise OwnerAssertionError('committed Owner approval required')
        _authorize(kernel,expected_scope)
        assertion={k:_decode(v) for k,v in item['assertion'].items()}
        if {k:item['intent'][k] for k in SCOPE}!=expected_scope:raise OwnerAssertionError('Owner export scope substitution')
        _verify_approval(state,item,assertion,now+timedelta(seconds=time.monotonic()-started))
        from agent_lab.owner_identity_delivery import sign
        credential=dict(owner_id=state['owner_id'],credential_id=state['credential_id'],
            public_key_der=state['public_key_der'],enrollment_proof_digest=state['proof_digest'],revoked=False)
        if state.get('authorization_profile')=='B2_USER_CONSENT_V1':credential['authorization_profile']=state['authorization_profile']
        return sign(dict(contract='ai-tax-agent.owner-approval-delivery/2' if 'authorization_profile' in credential else 'ai-tax-agent.owner-approval-delivery/1',key_id=key_id,
            deployment_id=deployment_id,store_id=state['store_id'],approval_status=item['status'],approval=item['approval'],intent=item['intent'],
            assertion=item['assertion'],owner_credential=credential),signing_key)

def approve_native(kernel,*,deployment_id,nonce,confirmed_values,clock):
    """Trusted local Owner Broker; HTTP is never an authentication substitute."""
    from agent_lab.owner_identity_native import WindowsHello
    state=_load(kernel,deployment_id);pin=_credential(state)
    from agent_lab.c09_service_host import current_process_sid
    if state['owner_id']!='WINDOWS-OWNER:'+current_process_sid():raise OwnerAssertionError('native Owner account mismatch')
    item=state['intents'].get(nonce)
    if item is None or item['status']!='PENDING':raise OwnerAssertionError('pending Owner intent required; recover settled receipt separately')
    intent=item['intent'];_authorize(kernel,{k:intent[k] for k in SCOPE})
    if not intent['issued_at']<=_time(clock())<intent['expires_at']:raise OwnerAssertionError('Owner intent expired')
    if state.get('authorization_profile')=='B2_USER_CONSENT_V1':
        return approve_consent_native(kernel,deployment_id=deployment_id,nonce=nonce,confirmed_values=confirmed_values,clock=clock)
    native=WindowsHello();native.confirm_intent(intent,confirmed_values)
    assertion=native.assert_intent(intent,pin.credential_id)
    return approve_intent(kernel,deployment_id=deployment_id,nonce=nonce,assertion=assertion,now=clock())

def _consent_key(kernel,state,key_root):
    from agent_lab.owner_identity_keys import load_key
    from agent_lab.identity_local_profile import PROFILE
    from agent_lab.option_b_family_binding import public_ref
    from agent_lab.c09_service_host import current_process_sid
    if state['owner_id']!='WINDOWS-OWNER:'+current_process_sid():raise OwnerAssertionError('native Owner account mismatch')
    local=kernel._identity_payload('identity_kernel_state','deployment_id',state['deployment_id'])
    if local is None or local.get('profile')!=PROFILE or local['status']!='ACTIVE_LOCAL' or local['store_id']!=state['store_id'] or kernel.kill_switch_state()!='RUNNING':raise OwnerAssertionError('active B2 local deployment required')
    key=load_key(key_root,role='kernel',owner_id=state['owner_id'])
    if public_ref(key)!=local['artifact']['kernel_key_ref']:raise OwnerAssertionError('B2 local consent application pin mismatch')
    return key


def enroll_consent_native(kernel,*,owner_id,deployment_id,store_id,approval,clock,key_root):
    from agent_lab.owner_identity_consent import PROFILE,DOMAIN,public_bytes,verify_native,attestation,verify
    state=begin_enrollment(kernel,owner_id=owner_id,deployment_id=deployment_id,store_id=store_id,approval=approval,now=clock())
    key=_consent_key(kernel,state,key_root)
    verify_native('AI-Tax-Agent B2 local Owner enrollment. Reduced local software assurance, NOT WebAuthn.\nDeployment: '+deployment_id+'\nStore: '+store_id+'\nNonce: '+state['nonce']+'\nExpires: '+state['expires_at'])
    proof=attestation(key,challenge=enrollment_challenge(state),context=state,verified_at=clock(),purpose='ENROLLMENT')
    public=public_bytes(key);credential=EnrolledOwnerCredential(owner_id,hashlib.sha256(DOMAIN+public).digest(),public,0)
    with kernel.atomic_execution():
        current=_load(kernel,deployment_id)
        if current!=state or current['status']!='PENDING':raise OwnerAssertionError('Owner enrollment changed during native confirmation')
        _consent_key(kernel,state,key_root)
        checked=verify(challenge=enrollment_challenge(state),context=state,enrollment=credential,now=clock(),purpose='ENROLLMENT',**proof)
        current.update(status='ENROLLED_LOCAL',authorization_profile=PROFILE,credential_id=_encode(credential.credential_id),
            public_key_der=_encode(public),counter=0,proof_digest=checked.proof_digest,enrollment_assertion={k:_encode(v) for k,v in proof.items()},revoked=False,intents={})
        _save(kernel,deployment_id,current)
        return dict(status='ENROLLED_LOCAL',authorization_profile=PROFILE)


def approve_consent_native(kernel,*,deployment_id,nonce,confirmed_values,clock):
    from pathlib import Path
    import os
    from agent_lab.owner_identity_consent import PROFILE,verify_native,attestation,public_bytes
    state=_load(kernel,deployment_id);_credential(state)
    if state.get('authorization_profile')!=PROFILE:raise OwnerAssertionError('explicit B2 consent enrollment required')
    item=state['intents'].get(nonce)
    if item is None or item['status']!='PENDING':raise OwnerAssertionError('pending B2 consent intent required')
    intent=item['intent'];intent_challenge(intent)
    if _hash(confirmed_values)!=intent['input_digest']:raise OwnerAssertionError('B2 confirmed input substitution')
    _authorize(kernel,{k:intent[k] for k in SCOPE})
    if not intent['issued_at']<=_time(clock())<intent['expires_at']:raise OwnerAssertionError('B2 consent expired')
    root=Path(os.environ['LOCALAPPDATA'])/'AI-Tax-Agent'/'Cases'
    key=_consent_key(kernel,state,root)
    if public_bytes(key)!=_decode(state['public_key_der']):raise OwnerAssertionError('B2 enrolled consent pin mismatch')
    message='\n'.join([intent['operation'],'Case: '+intent['case_id'],'Year: '+intent['tax_year'],'Subject: '+intent['subject_id'],'Run: '+intent['run_id'],'Task: '+intent['task_id'],'Manifest: '+intent['manifest_id'],
        json_summary(confirmed_values),'Input: '+intent['input_digest'],'Nonce: '+nonce,'Expires: '+intent['expires_at']])
    from agent_lab.owner_identity_consent import NativeConsentError
    def diagnostic(stage,code):
        # Existing Kernel audit only; no private values/proof, no new authority.
        with kernel.atomic_execution():
            kernel._append_event('B2_OWNER_CONSENT_DIAGNOSTIC','manifest',intent['manifest_id'],
                'OWNER_BROKER',dict(stage=stage,code=code,task_id=intent['task_id'],
                    nonce_digest=_hash(dict(nonce=nonce))))
    diagnostic('STARTED','NATIVE_VERIFICATION_REQUESTED')
    try:verify_native(message)
    except NativeConsentError as exc:
        diagnostic('FAILED',exc.code)
        raise
    diagnostic('VERIFIED','NATIVE_RESULT_VERIFIED')
    try:
        proof=attestation(key,challenge=intent_challenge(intent),context=intent,verified_at=clock(),purpose='IDENTITY_INTENT')
        return approve_intent(kernel,deployment_id=deployment_id,nonce=nonce,assertion=proof,now=clock())
    except Exception:
        diagnostic('REJECTED','B2_CONSENT_AUTHORIZATION_REJECTED')
        raise NativeConsentError('B2_CONSENT_AUTHORIZATION_REJECTED') from None


def json_summary(values):
    import json
    return json.dumps(values,ensure_ascii=False,sort_keys=True,indent=2)


def revalidate_mutation_approval(kernel,*,deployment_id,reference,request_scope,now):
    """Existing non-Broker authorizations remain governed by their own sources."""
    state=kernel._identity_payload('identity_kernel_state','deployment_id',_key(deployment_id))
    if state is None:return
    for item in state.get('intents',{}).values():
        intent=item['intent'];scope={k:intent[k] for k in SCOPE}
        if authorization_reference(scope)!=reference:continue
        _credential(state)
        if item['status']!='APPROVED' or not intent['issued_at']<=_time(now)<intent['expires_at'] or any(scope[k]!=v for k,v in request_scope.items()):
            raise OwnerAssertionError('current exact Owner mutation approval required')
        return

def canonical_enrollment_binding(kernel):
    """Only an accepted, current externally verified existing deployment.

    Credential enrollment must not invent live Identity genesis/store identities.
    This read does not mark any Witness head verified.
    """
    kernel._verify_identity_protocol_state()
    import json
    states=[json.loads(row[0]) for row in kernel._connection.execute('SELECT payload_json FROM identity_kernel_state')]
    accepted=[state for state in states if state.get('status')=='ACTIVE' and 'artifact' in state]
    from agent_lab.identity_local_profile import PROFILE
    local=[state for state in states if state.get('profile')==PROFILE and state.get('status')=='ACTIVE_LOCAL']
    if local:
        if len(local)!=1 or accepted:raise OwnerAssertionError('ambiguous local/external Identity deployment')
        state=local[0]
        return dict(deployment_id=state['artifact']['deployment_id'],store_id=state['store_id'])
    if len(accepted)!=1:raise OwnerAssertionError('exact accepted canonical Identity deployment/store unavailable or ambiguous')
    state=accepted[0];artifact=state['artifact'];deployment=artifact['deployment_id'];store=artifact['store_id']
    previous=state.get('previous_record')
    import re
    if (state.get('store_id',store)!=store or type(previous) is not str or
        not re.fullmatch(r'sha256:[0-9a-f]{64}',previous) or
        kernel._identity_verified_heads.get(deployment)!=previous):
        raise OwnerAssertionError('accepted current independent Witness binding required before Owner enrollment')
    return dict(deployment_id=deployment,store_id=store)

def main():
    import argparse
    import os
    from pathlib import Path
    from agent_lab.orchestrator_kernel import OrchestratorKernel
    parser=argparse.ArgumentParser(description='Native Option B Owner credential enrollment; no person records or protected runtime activation')
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--enroll',action='store_true')
    mode.add_argument('--initialize-b2',action='store_true')
    parser.add_argument('--authorization-profile',choices=['webauthn','b2-user-consent'],default='webauthn')
    args=parser.parse_args()
    if args.initialize_b2:
        from agent_lab.family_local_runtime import initialize_current_owner
        print(initialize_current_owner());return 0
    if not args.enroll:
        parser.print_help();return 0
    # Resolve the actual local Owner SID, not a browser actor string. SID chooses
    # which credential to enroll; Windows Hello possession supplies authentication.
    import win32api,win32security
    token=win32security.OpenProcessToken(win32api.GetCurrentProcess(),win32security.TOKEN_QUERY)
    try:owner='WINDOWS-OWNER:'+win32security.ConvertSidToStringSid(win32security.GetTokenInformation(token,win32security.TokenUser)[0])
    finally:token.Close()
    root=Path(os.environ['LOCALAPPDATA'])/'AI-Tax-Agent'/'Cases'
    database=root/'orchestrator-kernel.sqlite'
    if not database.is_file():raise OwnerAssertionError('existing canonical Kernel database required')
    contract=Path(__file__).resolve().parents[2]/'contracts'/'orchestrator'/'v1'
    print('AI-Tax-Agent: explicit Owner authorization profile:',args.authorization_profile)
    print('No taxpayer records or submission. Complete native Windows Security confirmation; never send a PIN in chat.')
    with OrchestratorKernel(database,contract) as kernel:
        kernel._verify_identity_protocol_state()
        state=canonical_enrollment_binding(kernel)
        print('Deployment:',state['deployment_id'],'Store:',state['store_id'])
        print('Canonical Kernel:',database,'Canonical Identity:',root/'identity.sqlite')
        print('Application keys:',root/'owner-kernel-signing.dpapi',root/'owner-identity-signing.dpapi')
        enroll=enroll_consent_native if args.authorization_profile=='b2-user-consent' else enroll_native
        result=enroll(kernel,owner_id=owner,deployment_id=state['deployment_id'],store_id=state['store_id'],
            approval=APPROVAL,clock=lambda:datetime.now(timezone.utc),key_root=root)
        print(result['status'])
        print('Credential enrollment only. Family remains gated by accepted source, Witness and runtime composition.')
    return 0

if __name__=='__main__':
    try:raise SystemExit(main())
    except OwnerAssertionError as error:
        print(str(error));raise SystemExit(2)
