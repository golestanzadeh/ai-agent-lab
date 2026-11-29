"""Navigation reuses existing canonical scopes; it creates no run or authority."""
import asyncio
from datetime import datetime,timezone
from unittest.mock import patch
import httpx
import pytest
from agent_lab.ui_dashboard import create_dashboard_app,DashboardCase
from agent_lab.case_persistence import SQLiteCasePersistence
from agent_lab.case_state import CaseState
from test_family_b2_runtime import runtime


def test_family_resolves_persisted_case_run_read_only(tmp_path):
    host,k,f=runtime(tmp_path)
    p=SQLiteCasePersistence(tmp_path/'cases.sqlite',integrity_key=b'test-integrity-key-for-scoped-context')
    try:
        now=datetime.now(timezone.utc);case=host.registry.get('C1')
        p.register_case(case,CaseState('C1',1,'READY',now,now,last_run_id='EXISTING-CANONICAL-RUN'),ui_owner_id=host.owner_id)
        host.persistence=p
        before=k._connection.total_changes,p._db.total_changes
        assert f.resolve_run('C1',2025)=='EXISTING-CANONICAL-RUN'
        assert (k._connection.total_changes,p._db.total_changes)==before
        with pytest.raises(PermissionError):f.resolve_run('C1',2024)
        with pytest.raises(PermissionError):f.resolve_run('UNKNOWN',2025)
    finally:p.close();k.close()


def test_family_navigation_uses_existing_workflow_run_and_preserves_explicit(tmp_path):
    host,k,f=runtime(tmp_path)
    try:
        assert f.resolve_run('C1',2025) is None
        f.mutate('C1',2025,'RUN-ALREADY-REGISTERED','create',dict(first_name='Synthetic',last_name='Context',birth_date='1980-01-01',role='OTHER_DEPENDENT_OR_RELEVANT_PERSON'))
        before=k._connection.total_changes
        assert f.resolve_run('C1',2025)=='RUN-ALREADY-REGISTERED'
        assert f.resolve_run('C2',2025) is None
        assert k._connection.total_changes==before
        app=create_dashboard_app(read_cases=lambda:tuple(DashboardCase(c.case_id,c.tax_period.year,'CREATED') for c in host.registry.all_records()),family_gateway=f)
        async def check():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://127.0.0.1:8766') as client:
                for lang,direction in [('fa-IR','rtl'),('de-DE','ltr')]:
                    r=await client.get('/?tab=family&case_id=C1&lang='+lang)
                    assert r.status_code==200 and 'data-run-id="RUN-ALREADY-REGISTERED"' in r.text
                    assert 'dir="'+direction+'"' in r.text
                r=await client.get('/?tab=family&case_id=C2');assert 'data-run-id=""' in r.text
                with patch.object(f,'resolve_run',side_effect=AssertionError('explicit Run must not be replaced')):
                    r=await client.get('/?tab=family&case_id=C1&run_id=EXPLICIT-EXISTING')
                    assert 'data-run-id="EXPLICIT-EXISTING"' in r.text
                assert (await client.get('/?tab=family&case_id=UNKNOWN')).status_code==404
                assert (await client.get('/family/persons?case_id=C1&tax_year=2025')).status_code==403
        asyncio.run(check())
    finally:k.close()


def test_ambiguous_workflow_context_is_not_silently_selected(tmp_path):
    host,k,f=runtime(tmp_path)
    try:
        f.mutate('C1',2025,'RUN-ONE','create',dict(first_name='Synthetic',last_name='Context',birth_date='1980-01-01',role='OTHER_DEPENDENT_OR_RELEVANT_PERSON'))
        person=f.read('C1',2025,'RUN-ONE')['people'][0]
        f.mutate('C1',2025,'RUN-TWO','correct',dict(person_id=person['person_id'],first_name='Synthetic',last_name='Context',birth_date='1980-01-01'))
        before=k._connection.total_changes
        assert f.resolve_run('C1',2025) is None
        assert k._connection.total_changes==before
    finally:k.close()
