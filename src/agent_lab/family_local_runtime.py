"""B2 composition of existing Owner Broker, Kernel and Identity authorities.

No external service, substitute evidence, persistence provider or scheduler.
Only an explicit deployment action creates the empty canonical Identity store.
"""
from contextlib import contextmanager,closing
from datetime import datetime,date,timedelta,timezone
from pathlib import Path
from uuid import uuid4
import hashlib
import json

from agent_lab import owner_identity_broker as broker
from agent_lab.identity_local_profile import PROFILE,APPROVAL,H
from agent_lab.family_identity_gateway import FamilyIdentityGateway,FamilyScope,FamilyMutationIntent,FamilyUnavailable


def open_authority(host,kernel_key,identity_key):
    from agent_lab.identity_persistence import IdentityPersistence
    from agent_lab.identity_logical_continuity import ContinuityKeys
    from agent_lab.identity_owner_source import CanonicalOwnerDeclarationSource
    from cryptography.hazmat.primitives import serialization
    raw=identity_key.private_bytes(serialization.Encoding.DER,serialization.PrivateFormat.PKCS8,serialization.NoEncryption())
    integrity=hashlib.sha256(b'AI-TAX-AGENT\0B2-IDENTITY-INTEGRITY\0'+raw).digest()
    owner=IdentityPersistence(host.root/'identity.sqlite',cases=host.registry,
        integrity_key=integrity,evidence_resolver=lambda *args:(_ for _ in ()).throw(PermissionError('B2 evidence unavailable')),
        continuity_keys=ContinuityKeys('B2-LOCAL-OWNER',identity_key.public_key(),'B2-KERNEL-V1',kernel_key.public_key()))
    return owner


def initialize(host,*,approval):
    """Trusted explicit local deployment action; never called on normal launch."""
    from agent_lab.owner_identity_keys import provision_keys,load_key
    from agent_lab.orchestrator_kernel import OrchestratorKernel
    from agent_lab.c09_service_host import current_process_sid
    if approval!=APPROVAL or host.owner_id!='WINDOWS-OWNER:'+current_process_sid():raise PermissionError('explicit same-Owner B2 initialization required')
    path=host.root/'identity.sqlite'
    existing=path.exists()
    if existing and not all((host.root/('owner-'+role+'-signing.dpapi')).is_file() for role in ('kernel','identity')):raise PermissionError('existing Identity keys missing; refusing replacement')
    provision_keys(host.root,owner_id=host.owner_id,approval=broker.APPROVAL)
    key=load_key(host.root,role='kernel',owner_id=host.owner_id);identity=load_key(host.root,role='identity',owner_id=host.owner_id)
    with OrchestratorKernel(host.root/'orchestrator-kernel.sqlite',Path(__file__).resolve().parents[2]/'contracts/orchestrator/v2') as kernel:
        with closing(open_authority(host,key,identity)) as owner:
            states=[json.loads(row[0]) for row in kernel._connection.execute('SELECT payload_json FROM identity_kernel_state')]
            states=[s for s in states if s.get('profile')==PROFILE]
            if len(states)>1 or existing and not states:raise PermissionError('B2 explicit initialization reconciliation required')
            local=owner.enroll_local_identity(kernel,deployment_id=states[0]['artifact']['deployment_id'] if states else 'B2-'+uuid4().hex,store_id=states[0]['store_id'] if states else 'IDENTITY-'+uuid4().hex,
                owner_id=host.owner_id,signing_key=key,key_id='B2-KERNEL-V1',approval=approval)
    return dict(profile=PROFILE,deployment_id=local['deployment_id'],store_id=local['store_id'],status='OWNER_ENROLLMENT_REQUIRED')


def initialize_current_owner():
    """Reuse canonical case persistence without constructing Drive/UI providers."""
    import os,win32crypt
    from types import SimpleNamespace
    from agent_lab.c09_service_host import current_process_sid
    from agent_lab.case_persistence import SQLiteCasePersistence
    root=Path(os.environ['LOCALAPPDATA'])/'AI-Tax-Agent'/'Cases'
    if not (root/'cases.sqlite').is_file() or not (root/'case-integrity.dpapi').is_file():raise PermissionError('existing canonical case store required')
    owner_id='WINDOWS-OWNER:'+current_process_sid()
    key=win32crypt.CryptUnprotectData((root/'case-integrity.dpapi').read_bytes(),None,None,None,0)[1]
    persistence=SQLiteCasePersistence(root/'cases.sqlite',integrity_key=key)
    try:
        persistence._verify_all();persistence._verify_anchor()
        ids=frozenset(row['case_id'] for row in persistence._db.execute('SELECT case_id FROM ui_case_authorization WHERE owner_id=?',(owner_id,)))
        if not ids:raise PermissionError('an authorized canonical case is required')
        registry=persistence.load_runtime(owner_id=owner_id,allowed_case_ids=ids).registry
        return initialize(SimpleNamespace(root=root,owner_id=owner_id,registry=registry),approval=APPROVAL)
    finally:persistence.close()


class LocalFamilyRuntime(FamilyIdentityGateway):
    """Actual local dashboard composition; no write without native Owner proof."""
    def __init__(self,host,*,kernel=None,kernel_key=None,identity_key=None,approve=None):
        from agent_lab.owner_identity_keys import load_key
        from agent_lab.orchestrator_kernel import OrchestratorKernel
        from agent_lab.c09_service_host import current_process_sid
        from agent_lab.c09_operational_service_runtime import LocalKernelIdentityServiceClient
        if host.owner_id!='WINDOWS-OWNER:'+current_process_sid():raise FamilyUnavailable('B2_OWNER_ACCOUNT_MISMATCH')
        self.host=host
        self.kernel_key=kernel_key or load_key(host.root,role='kernel',owner_id=host.owner_id)
        self.identity_key=identity_key or load_key(host.root,role='identity',owner_id=host.owner_id)
        self.kernel=kernel or OrchestratorKernel(host.root/'orchestrator-kernel.sqlite',Path(__file__).resolve().parents[2]/'contracts/orchestrator/v2')
        binding=broker.canonical_enrollment_binding(self.kernel);self.deployment=binding['deployment_id'];self.store_id=binding['store_id']
        state=self.kernel._identity_payload('identity_kernel_state','deployment_id',self.deployment)
        if state.get('profile')!=PROFILE:raise FamilyUnavailable('B2_PROFILE_REQUIRED')
        self.approve=approve or broker.approve_native
        self.ensure_ready()
        if getattr(host,'persistence',None) is not None:
            self.kernel._case_scope_guard=lambda case,year: host.persistence.get_state(owner_id=host.owner_id,case_id=case,tax_year=year)
        client=LocalKernelIdentityServiceClient(self.kernel,deployment_id=self.deployment,authority_factory=self.authority,
            signing_key=self.kernel_key,key_id='B2-KERNEL-V1')
        super().__init__(cases=host.registry,owner_id=host.owner_id,client=client,read_scope=self.read_scope,resolve_intents=self.resolve_intents)

    @contextmanager
    def authority(self):
        from agent_lab.identity_owner_source import CanonicalOwnerDeclarationSource
        owner=open_authority(self.host,self.kernel_key,self.identity_key)
        source=CanonicalOwnerDeclarationSource(owner,deployment_id=self.deployment,store_id=self.store_id)
        owner._mutation_source=source
        def evidence(*args):
            found=source.existing_role_evidence(*args)
            if found is None:found=source.existing_relationship_evidence(*args)
            if found is None:raise PermissionError('B2 current signed evidence required')
        owner._resolve_evidence=evidence
        try:yield owner
        finally:owner.close()

    def ensure_ready(self,*,recovery=False):
        from agent_lab.c09_service_host import current_process_sid
        if self.host.owner_id!='WINDOWS-OWNER:'+current_process_sid():raise FamilyUnavailable('B2_OWNER_ACCOUNT_MISMATCH')
        self.kernel._verify_identity_protocol_state()
        state=self.kernel._identity_payload('identity_kernel_state','deployment_id',self.deployment)
        if state is None or state.get('profile')!=PROFILE or state['status']!='ACTIVE_LOCAL':raise FamilyUnavailable('B2_DEPLOYMENT_UNAVAILABLE')
        if self.kernel.kill_switch_state()!='RUNNING':raise FamilyUnavailable('B2_KERNEL_HALTED')
        # Native enrollment is required even when only viewing the Family tab.
        broker._credential(broker._load(self.kernel,self.deployment))

    def grant(self,case,year,run,operation,inputs):
        """Narrow role-private task issuance; mutation still needs native proof."""
        from agent_lab.identity_local_profile import capabilities
        OPERATION_CAPABILITIES={**capabilities(),'ARCHIVE_SYNTHETIC_CASE':'archive_synthetic_case'}
        self.ensure_ready()
        if getattr(self.host,'persistence',None) is not None:
            self.host.persistence.get_state(owner_id=self.host.owner_id,case_id=case,tax_year=year)
        record=self.host.registry.get(case)
        if record is None or record.owner_id!=self.host.owner_id or record.tax_period.year!=year or not run:raise FamilyUnavailable('B2_CASE_SCOPE_DENIED')
        now=datetime.now(timezone.utc);expiry=now+timedelta(minutes=10)
        ident=uuid4().hex;task_id='TASK-B2-'+ident;manifest_id='MAN-B2-'+ident
        if callable(inputs):inputs=inputs(task_id,manifest_id)
        work=dict(schema_version=1,task_id=task_id,parent_task_id=None,objective='Owner-scoped B2 '+operation,role_id='IDENTITY_ADMINISTRATION_AGENT',actor_instance_id='B2-OWNER-BROKER-'+ident,repository='golestanzadeh/ai-agent-lab',ref='c09-witness-hardening',case_context=dict(case_id=case,tax_year=year,run_id=run),inputs=inputs,expected_outputs=['B2_LOCAL_ONLY'],allowed_tools=['identity_local'],permissions=[OPERATION_CAPABILITIES[operation]],forbidden_actions=['external_transfer','submission','merge'],budget=dict(token_limit=1,tool_call_limit=8,cost_limit_usd=0.01),timeout_seconds=600,max_retries=0,acceptance_criteria=['exact scoped local receipt'],stop_conditions=['authorization denied','kill switch'],escalation_route=['HUMAN_PROJECT_OWNER'],created_at=now.isoformat(),expires_at=expiry.isoformat(),status='REGISTERED')
        if operation=='PRIMARY_ASSOCIATION':work['permissions'].append('identity_update')
        manifest=dict(schema_version=1,manifest_id=manifest_id,role_id=work['role_id'],actor_instance_id=work['actor_instance_id'],task_id=task_id,parent_task_id=None,scope=dict(repository=work['repository'],ref=work['ref'],allowed_paths=['src/agent_lab/'],case_context=work['case_context']),inputs=inputs,expected_outputs=work['expected_outputs'],allowed_tools=work['allowed_tools'],requested_access_tiers=['A3'] if operation=='READ_FAMILY' else ['A4'],requested_capabilities=work['permissions'],forbidden_actions=work['forbidden_actions'],budget=work['budget'],timeout_seconds=600,max_retries=0,stop_conditions=work['stop_conditions'],escalation_route=work['escalation_route'],issued_at=now.isoformat(),expires_at=expiry.isoformat(),status='PROPOSED')
        self.kernel.register_task(work,gate_triggers=[]);self.kernel.register_manifest(manifest)
        if not self.kernel.validate_manifest(manifest_id).allowed:raise FamilyUnavailable('B2_MANIFEST_DENIED')
        self.kernel.activate_manifest(manifest_id)
        return task_id,manifest_id

    def read_scope(self,case,year,run):
        ref=H(dict(profile=PROFILE,owner=self.host.owner_id,case=case,year=str(year),run=run))
        task,manifest=self.grant(case,year,run,'READ_FAMILY',[ref])
        return FamilyScope(self.host.owner_id,case,year,run,task,manifest,ref,str(year)+'-12-31')

    def resolve_run(self,case,year):
        """Navigation only: reuse persisted exact-case context, never issue a run.

        The returned identifier is not permission or an Owner approval. Every
        subsequent operation still traverses the ordinary Kernel/Identity path.
        """
        self.ensure_ready()
        if getattr(self.host,'persistence',None) is not None:
            self.host.persistence.get_state(owner_id=self.host.owner_id,case_id=case,tax_year=year)
        record=self.host.registry.get(case)
        if record is None or record.owner_id!=self.host.owner_id or record.tax_period.year!=year:
            raise FamilyUnavailable('B2_CASE_SCOPE_DENIED')
        if getattr(self.host,'persistence',None) is not None:
            state=self.host.persistence.get_state(owner_id=self.host.owner_id,case_id=case,tax_year=year).state
            if state.last_run_id:return state.last_run_id
        if record.last_run_id:return record.last_run_id
        state=self.kernel._identity_payload('identity_kernel_state','deployment_id',self.deployment)
        runs={entry['workflow']['run_id'] for entry in state.get('family_workflows',{}).values()
            if (entry['workflow']['owner_id'],entry['workflow']['case_id'],entry['workflow']['tax_year'])==(self.host.owner_id,case,year)}
        return next(iter(runs)) if len(runs)==1 else None

    def resolve_intents(self,case,year,run,action,values):
        from agent_lab.ipc_wire_primitives import canonical_json_bytes as C
        now=datetime.now(timezone.utc)
        if action not in {'create','correct','associate'}:raise FamilyUnavailable('B2_SUPPORTED_OPERATION_REQUIRED')
        with self.authority() as owner:
            person=values.get('person_id') or owner._successor_id_factory()
            if action=='correct' and not owner._db.execute('SELECT 1 FROM case_party_role WHERE case_id=? AND subject_id=?',(case,person)).fetchone():raise FamilyUnavailable('B2_PERSON_NOT_ASSOCIATED')
            if action=='create' and values.get('role') in {'PRIMARY_TAXPAYER','SPOUSE_OR_PARTNER'} and owner._db.execute('SELECT 1 FROM case_party_role WHERE case_id=? AND role=? AND (valid_to_exclusive IS NULL OR valid_to_exclusive>?) AND valid_from<?',(case,values['role'],str(year)+'-01-01',str(year+1)+'-01-01')).fetchone():raise FamilyUnavailable('B2_ROLE_ALREADY_ASSIGNED')
            old=owner._load_identity(person)
        if values.get('role')=='PRIMARY_TAXPAYER' and person!=self.host.registry.get(case).owner_id:
            raise FamilyUnavailable('B2_PRIMARY_SUBJECT_BINDING_REQUIRED')
        operations={'create':['REGISTER_IDENTITY','BIND_PARTY'],'correct':['CORRECT_PERSON'],'associate':['BIND_PARTY']}[action]
        result=[]
        for op in operations:
            stamp=now.isoformat()
            if op=='BIND_PARTY':
                kind='ROLE_EVIDENCE';raw=C(dict(subject_id=person,case_id=case,tax_year=str(year),role=values['role']))
            else:
                attrs={k:v for k,v in values.items() if k in {'first_name','last_name','birth_date','tax_id'}}
                kind='IDENTITY_RECORD';record=dict(identity_id=person,record_type='PERSON',status='ACTIVE',name=attrs['first_name']+' '+attrs['last_name'],created_at=old.created_at.isoformat() if old is not None else stamp,updated_at=stamp,lookup_attributes=[[k,v] for k,v in sorted(attrs.items())],record_schema_version=2)
                raw=json.dumps(record,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
            content_ref='sha256:'+hashlib.sha256(raw).hexdigest();execution={}
            def inputs(task_id,manifest_id):
                execution.update(operation=op,owner_id=self.host.owner_id,case_id=case,tax_year=str(year),subject_id=person,input_digest=H(values),deployment_id=self.deployment,store_id=self.store_id,task_id=task_id,manifest_id=manifest_id,run_id=run)
                return [broker.authorization_reference(execution),content_ref]
            task,manifest=self.grant(case,year,run,op,inputs)
            ref=broker.authorization_reference(execution)
            intent=broker.issue_intent(self.kernel,scope=execution,now=datetime.now(timezone.utc))
            self.approve(self.kernel,deployment_id=self.deployment,nonce=intent['nonce'],confirmed_values=values,clock=lambda:datetime.now(timezone.utc))
            delivery=broker.approved_source_evidence(self.kernel,deployment_id=self.deployment,nonce=intent['nonce'],expected_scope=execution,now=datetime.now(timezone.utc),signing_key=self.kernel_key,key_id='B2-KERNEL-V1')
            with self.authority() as owner:
                owner._mutation_source.stage(delivery=delivery,confirmed_values=values,artifacts=((kind,raw),),now=datetime.now(timezone.utc))
            payload=dict(request_id='B2-'+uuid4().hex,subject_id=person,evidence_refs=[content_ref])
            if op=='BIND_PARTY':payload.update(party_role=values['role'],valid_from=str(year)+'-01-01',valid_to_exclusive='')
            else:
                payload['identity_record_ref']=content_ref
                if op=='CORRECT_PERSON':
                    if old is None:raise FamilyUnavailable('B2_CORRECTION_PERSON_UNKNOWN')
                    with self.authority() as owner:
                        row=owner._db.execute('SELECT payload FROM identity_record WHERE identity_id=?',(person,)).fetchone()
                        payload['expected_record_digest']='sha256:'+hashlib.sha256(row[0].encode()).hexdigest()
            scope=FamilyScope(self.host.owner_id,case,year,run,task,manifest,ref,str(year)+'-01-01')
            result.append(FamilyMutationIntent(scope,op,payload,'tx:v1:'+str(uuid4()),H(values)))
        return tuple(result)

    def read(self,*args,**kwargs):
        result=super().read(*args,**kwargs)
        result.update(relationship_writes_available=True,primary_taxpayer_binding_required=True,primary_association_available=True)
        state=self.kernel._identity_payload('identity_kernel_state','deployment_id',self.deployment)
        result['terminal_workflows']=[dict(workflow_id=key,action=value['workflow']['action'],status='TERMINAL_ABORTED')
            for key,value in state.get('family_workflows',{}).items()
            if (value['workflow']['owner_id'],value['workflow']['case_id'],value['workflow']['tax_year'],value['workflow']['run_id'])==
                (self.host.owner_id,result['case_id'],result['tax_year'],result['run_id']) and
                any(state.get('mutations',{}).get(i['transaction_id'],{}).get('final_response',{}).get('outcome')=='ABORTED' for i in value['workflow']['intents'])]
        return result

    def terminate_failed_relationship(self,case,year,run,workflow_id):
        self.ensure_ready(recovery=True)
        record=self.host.registry.get(case)
        if record is None or record.owner_id!=self.host.owner_id or record.tax_period.year!=year:raise FamilyUnavailable('B2_CASE_SCOPE_DENIED')
        return self._client.terminate_unprepared_relationship(owner_id=self.host.owner_id,case_id=case,tax_year=year,run_id=run,workflow_id=workflow_id)

    def mutate(self,case_id,tax_year,run_id,action,values):
        if action=='primary_association':return self.primary_association(case_id,tax_year,run_id,values)
        if action not in {'relationship','relationship_correct'}:return super().mutate(case_id,tax_year,run_id,action,values)
        from agent_lab.ipc_wire_primitives import canonical_json_bytes as C
        from agent_lab.identity_atomic_mutation import protected_json
        required={'subject_a_id','subject_b_id','valid_from','valid_to_exclusive','relationship_type'}
        if action=='relationship_correct':required.add('relationship_id')
        from agent_lab.family_identity_gateway import FamilyRelationshipInputError
        from agent_lab.person_entity_registry import PersonRecord
        if type(values) is not dict or set(values)!=required or any(type(v) is not str or len(v)>256 for v in values.values()) or values['relationship_type']!='MARRIAGE':raise FamilyRelationshipInputError('FAMILY_RELATIONSHIP_INPUT_INVALID')
        values=dict(values)
        subjects=sorted([values['subject_a_id'],values['subject_b_id']])
        if not subjects[0] or subjects[0]==subjects[1]:raise FamilyRelationshipInputError('FAMILY_RELATIONSHIP_PERSON_REQUIRED')
        values['subject_a_id'],values['subject_b_id']=subjects
        try:
            start=date.fromisoformat(values['valid_from']);end=date.fromisoformat(values['valid_to_exclusive']) if values['valid_to_exclusive'] else date(tax_year+1,1,1)
            if start.isoformat()!=values['valid_from'] or not date(tax_year,1,1)<=start<end<=date(tax_year+1,1,1) or values['valid_to_exclusive'] and end.isoformat()!=values['valid_to_exclusive']:raise ValueError()
        except ValueError:raise FamilyRelationshipInputError('FAMILY_RELATIONSHIP_CASE_YEAR_REQUIRED') from None
        self.ensure_ready();case=self.host.registry.get(case_id)
        if case is None or case.owner_id!=self.host.owner_id or case.tax_period.year!=tax_year:raise FamilyUnavailable('B2_CASE_SCOPE_DENIED')
        with self.authority() as owner:
            for subject in subjects:
                if not isinstance(owner._load_identity(subject,require_active=True),PersonRecord):raise FamilyRelationshipInputError('FAMILY_RELATIONSHIP_PERSON_REQUIRED')
                bindings=owner._db.execute('SELECT valid_from,valid_to_exclusive FROM case_party_role WHERE case_id=? AND subject_id=?',(case_id,subject)).fetchall()
                if not any(date.fromisoformat(b['valid_from'])<=start and (b['valid_to_exclusive'] is None or end<=date.fromisoformat(b['valid_to_exclusive'])) for b in bindings):raise FamilyRelationshipInputError('FAMILY_RELATIONSHIP_MEMBERSHIP_REQUIRED')
            if action=='relationship_correct':
                old=owner._db.execute('SELECT * FROM subject_relationship WHERE case_id=? AND relationship_id=?',(case_id,values['relationship_id'])).fetchone()
                if old is None or [old['subject_a_id'],old['subject_b_id']]!=subjects:raise FamilyRelationshipInputError('FAMILY_RELATIONSHIP_PERSON_REQUIRED')
        self._scope(self.read_scope(case_id,tax_year,run_id),case_id,tax_year,run_id)
        relationship_id=values.get('relationship_id') or 'REL-'+uuid4().hex
        op='CORRECT_RELATIONSHIP' if action=='relationship_correct' else 'BIND_RELATIONSHIP'
        execution={}
        raw=C(dict(relationship_id=relationship_id,case_id=case_id,tax_year=str(tax_year),**{k:v for k,v in values.items() if k!='relationship_id'}))
        reference='sha256:'+hashlib.sha256(raw).hexdigest()
        def inputs(task,manifest):
            execution.update(operation=op,owner_id=self.host.owner_id,case_id=case_id,tax_year=str(tax_year),subject_id='RELATIONSHIP:'+relationship_id,input_digest=H(values),deployment_id=self.deployment,store_id=self.store_id,task_id=task,manifest_id=manifest,run_id=run_id)
            return [broker.authorization_reference(execution),reference]
        task,manifest=self.grant(case_id,tax_year,run_id,op,inputs);auth=broker.authorization_reference(execution)
        intent=broker.issue_intent(self.kernel,scope=execution,now=datetime.now(timezone.utc))
        self.approve(self.kernel,deployment_id=self.deployment,nonce=intent['nonce'],confirmed_values=values,clock=lambda:datetime.now(timezone.utc))
        delivery=broker.approved_source_evidence(self.kernel,deployment_id=self.deployment,nonce=intent['nonce'],expected_scope=execution,now=datetime.now(timezone.utc),signing_key=self.kernel_key,key_id='B2-KERNEL-V1')
        with self.authority() as owner:owner._mutation_source.stage(delivery=delivery,confirmed_values=values,artifacts=(('RELATIONSHIP_EVIDENCE',raw),),now=datetime.now(timezone.utc))
        args=dict(manifest_id=manifest,task_id=task,run_id=run_id,case_id=case_id,tax_year=tax_year,operation=op,authorization_references=[auth],transaction_id='tx:v1:'+str(uuid4()),payload=dict(request_id='B2-'+uuid4().hex,subject_id='RELATIONSHIP:'+relationship_id,relationship_ref=reference,evidence_refs=[reference],owner_input_digest=H(values)))
        record=self._client.family_workflow(owner_id=self.host.owner_id,case_id=case_id,tax_year=tax_year,run_id=run_id,
            workflow=dict(owner_id=self.host.owner_id,case_id=case_id,tax_year=tax_year,run_id=run_id,action=action,input_digest=H(values),intents=[args]))
        result=self._complete(record,recovery=False)
        return {**result,'relationship_id':relationship_id,'finality':'LOCAL_ONLY'}

    def primary_association(self,case,year,run,values):
        from agent_lab.identity_local_profile import primary_changes
        self._scope(self.read_scope(case,year,run),case,year,run)
        with self.authority() as owner:body=primary_changes(owner,case,year,values)
        raw=json.dumps(body,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()
        summary=[dict(person_id=c['before']['subject_id'],binding_id=c['before']['binding_id'],from_role=c['before']['role'],to_role=c['after_role']) for c in body['changes']]
        confirmed={**values,'changes':json.dumps(summary,sort_keys=True,separators=(',',':'),ensure_ascii=False)}
        reference='sha256:'+hashlib.sha256(raw).hexdigest();execution={}
        def inputs(task,manifest):
            execution.update(operation='PRIMARY_ASSOCIATION',owner_id=self.host.owner_id,case_id=case,tax_year=str(year),subject_id=values['person_id'],input_digest=H(confirmed),deployment_id=self.deployment,store_id=self.store_id,task_id=task,manifest_id=manifest,run_id=run)
            return [broker.authorization_reference(execution),reference]
        task,manifest=self.grant(case,year,run,'PRIMARY_ASSOCIATION',inputs);auth=broker.authorization_reference(execution)
        intent=broker.issue_intent(self.kernel,scope=execution,now=datetime.now(timezone.utc))
        self.approve(self.kernel,deployment_id=self.deployment,nonce=intent['nonce'],confirmed_values=confirmed,clock=lambda:datetime.now(timezone.utc))
        delivery=broker.approved_source_evidence(self.kernel,deployment_id=self.deployment,nonce=intent['nonce'],expected_scope=execution,now=datetime.now(timezone.utc),signing_key=self.kernel_key,key_id='B2-KERNEL-V1')
        with self.authority() as owner:owner._mutation_source.stage(delivery=delivery,confirmed_values=confirmed,artifacts=(('PRIMARY_ASSOCIATION_EVIDENCE',raw),),now=datetime.now(timezone.utc))
        args=dict(manifest_id=manifest,task_id=task,run_id=run,case_id=case,tax_year=year,operation='PRIMARY_ASSOCIATION',authorization_references=[auth],transaction_id='tx:v1:'+str(uuid4()),payload=dict(request_id='B2-'+uuid4().hex,subject_id=values['person_id'],association_ref=reference,evidence_refs=[reference],owner_input_digest=H(confirmed)))
        record=self._client.family_workflow(owner_id=self.host.owner_id,case_id=case,tax_year=year,run_id=run,
            workflow=dict(owner_id=self.host.owner_id,case_id=case,tax_year=year,run_id=run,action='primary_association',input_digest=H(values),intents=[args]))
        return {**self._complete(record,recovery=False),'finality':'LOCAL_ONLY'}
