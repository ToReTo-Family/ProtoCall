"""Web integration tests: no GPU, Ollama or external services required."""
import io
import os
import time

os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest
from docx import Document
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from sqlalchemy import text
import uuid

import webapp.db as database
from webapp.api import app
from webapp.models import Audit, Base, Job, LibrarySpeaker, Meeting, Message, Revision, Sample, User
from webapp.settings import settings


@pytest.fixture(autouse=True)
def web_database(tmp_path, monkeypatch):
    postgres_url = os.environ.get("WEB_TEST_DATABASE_URL")
    schema = "test_" + uuid.uuid4().hex
    if postgres_url:
        root_engine = create_engine(postgres_url)
        with root_engine.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        engine = create_engine(postgres_url, connect_args={"options": f"-csearch_path={schema}"})
    else:
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(database, "SessionLocal", sessions)
    monkeypatch.setattr(settings(), "data_root", tmp_path)
    monkeypatch.setattr(settings(), "cookie_secure", False)
    yield sessions
    engine.dispose()
    if postgres_url:
        with root_engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        root_engine.dispose()


def account(email="alice@example.com"):
    client = TestClient(app)
    response = client.post("/api/auth/register", json={"email": email, "name": "Alice", "password": "password123"})
    assert response.status_code == 200, response.text
    client.headers["X-CSRF-Token"] = response.json()["csrf"]
    return client, response.json()["user"]


def meeting(client):
    response = client.post("/api/meetings", data={"title": "Совещание", "meeting_date": "2026-10-15", "meeting_number": "1"}, files={"file": ("meeting.wav", b"audio fixture")})
    assert response.status_code == 200, response.text
    return response.json()


def seed_draft(sessions, row):
    with sessions.begin() as db:
        stored = db.get(Meeting, row["id"])
        stored.status, stored.current_version, stored.transcript_version = "ready", 1, 1
        stored.transcript = {"meeting_id": row["id"], "audio_file": row["audio_id"], "total_duration": 4,
                             "segments": [{"start_time": 0, "end_time": 4, "speaker_name": "Alice", "text": "Согласовали план", "speaker_label": "SPEAKER_00"}]}
        db.add(Revision(meeting_id=stored.id, author_id=stored.owner_id, version=1, transcript_version=1, text="## Решения\nСогласован план", source="pipeline"))
        for job in db.scalars(select(Job).where(Job.meeting_id == stored.id)):
            job.status = "succeeded"


def test_registration_is_open_but_never_admin():
    client, user = account()
    assert user["role"] == "user"
    assert "password_hash" not in user
    assert client.get("/api/auth/me").status_code == 200
    assert client.get("/api/admin/users").status_code == 403
    assert client.post("/api/auth/register", json={"email":"other@example.com", "name":"Other", "password":"password123", "role":"admin"}).status_code == 422


@pytest.mark.parametrize("password", ["12345678", "парольпароль", "abc12"])
def test_password_policy(password):
    response = TestClient(app).post("/api/auth/register", json={"email":"user@example.com", "name":"User", "password":password})
    assert response.status_code == 422


def test_csrf_and_origin_are_enforced():
    client, _ = account()
    assert client.post("/api/libraries", json={"name":"A"}, headers={"X-CSRF-Token":"bad"}).status_code == 403
    assert client.post("/api/libraries", json={"name":"A"}, headers={"Origin":"https://evil.example"}).status_code == 403
    assert client.post("/api/libraries", json={"name":"A"}).status_code == 200


def test_logout_invalidates_session():
    client, _ = account()
    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/auth/me").status_code == 401


def test_admin_changes_password_revokes_sessions_and_audits_without_secrets(web_database):
    manager, admin_user = account('admin@example.com')
    client, target = account()
    with web_database.begin() as db:
        db.get(User, admin_user['id']).role = 'admin'
    password = 'newPassword123'
    response = manager.post('/api/admin/users/' + target['id'] + '/password', json={'password': password})
    assert response.status_code == 200
    assert client.get('/api/auth/me').status_code == 401
    assert client.post('/api/auth/login', json={'email': target['email'], 'password': 'password123'}).status_code == 401
    assert client.post('/api/auth/login', json={'email': target['email'], 'password': password}).status_code == 200
    with web_database() as db:
        entry = db.scalar(select(Audit).where(Audit.action == 'admin.password_changed'))
        assert entry.user_id == admin_user['id']
        assert entry.object_id == target['id']
        assert password not in str(entry.details)
        assert 'password' not in response.json()


def test_normal_user_cannot_change_another_password_and_email_recovery_is_absent():
    client, user = account()
    assert client.post('/api/admin/users/' + user['id'] + '/password', json={'password': 'newPassword123'}).status_code == 403
    assert client.post('/api/auth/forgot', json={'email': user['email']}).status_code == 404
    assert client.post('/api/auth/reset', json={'token': 'old', 'password': 'newPassword123'}).status_code == 404


def test_admin_password_policy(web_database):
    manager, user = account()
    with web_database.begin() as db:
        db.get(User, user['id']).role = 'admin'
    assert manager.post('/api/admin/users/' + user['id'] + '/password', json={'password': '12345678'}).status_code == 422
    assert manager.get('/api/auth/me').status_code == 200


def test_user_cannot_read_other_meetings_files_or_retry_jobs():
    alice, _ = account()
    bob, _ = account("bob@example.com")
    row = meeting(alice)
    assert bob.get("/api/meetings/"+row["id"]).status_code == 404
    assert bob.get("/api/files/"+row["audio_id"]).status_code == 404
    assert bob.get("/api/meetings").json() == []
    job=alice.get("/api/meetings/"+row["id"]).json()["jobs"][0]
    assert bob.post("/api/jobs/"+job["id"]+"/cancel").status_code == 404


def test_presets_cannot_mix_libraries_and_read_grant_cannot_edit():
    alice,_=account()
    bob,_=account("bob@example.com")
    a=alice.post("/api/libraries",json={"name":"A"}).json()
    b=alice.post("/api/libraries",json={"name":"B"}).json()
    speaker=alice.post(f"/api/libraries/{a['id']}/speakers",json={"employee_id":"1","name":"Иванов"}).json()
    bad=alice.post(f"/api/libraries/{b['id']}/presets",json={"name":"Wrong","speaker_ids":[speaker['id']]})
    assert bad.status_code == 422
    assert alice.post(f"/api/libraries/{a['id']}/grants",json={"email":"bob@example.com","permission":"read"}).status_code == 200
    assert bob.get(f"/api/libraries/{a['id']}").status_code == 200
    assert bob.post(f"/api/libraries/{a['id']}/speakers",json={"employee_id":"2","name":"Other"}).status_code == 404


def test_snapshot_is_immutable_after_preset_changes():
    client,_=account()
    library=client.post("/api/libraries",json={"name":"A"}).json()
    speaker=client.post(f"/api/libraries/{library['id']}/speakers",json={"employee_id":"1","name":"Original"}).json()
    preset=client.post(f"/api/libraries/{library['id']}/presets",json={"name":"P","speaker_ids":[speaker['id']]}).json()
    row=client.post("/api/meetings",data={"title":"Snapshot", "meeting_date":"2026-10-15", "meeting_number":"2", "preset_id":preset['id']},files={"file":("test.wav",b"audio")}).json()
    client.patch(f"/api/speakers/{speaker['id']}",json={"employee_id":"1","name":"Renamed"})
    saved=client.get('/api/meetings/'+row['id']).json()
    assert saved['preset_snapshot']['speakers'][0]['name']=='Original'


def test_revision_conflict_approval_and_export(web_database):
    client,_=account()
    row=meeting(client)
    seed_draft(web_database,row)
    url='/api/meetings/'+row['id']
    assert client.post(url+'/revisions',json={"text":"Update", "base_version":0}).status_code==409
    assert client.post(url+'/revisions',json={"text":"Update", "base_version":1}).json()['version']==2
    assert client.post(url+'/export',json={"version":2}).status_code==409
    assert client.post(url+'/approve',json={"version":2}).status_code==200
    assert client.post(url+'/export',json={"version":2}).status_code==200
    assert client.post(url+'/revisions',json={"text":"Next", "base_version":2}).status_code==200
    assert client.post(url+'/export',json={"version":3}).status_code==409


def test_stale_proposal_cannot_replace_current_revision(web_database):
    client,user=account()
    row=meeting(client)
    seed_draft(web_database,row)
    with web_database.begin() as db:
        message=Message(meeting_id=row['id'],author_id=user['id'],role='assistant',text='Правки',proposal='Proposed',base_version=1)
        db.add(message);db.flush();message_id=message.id
    url='/api/meetings/'+row['id']+'/revisions'
    assert client.post(url,json={"text":"Manual", "base_version":1}).status_code==200
    assert client.post(url,json={"text":"Proposed", "base_version":2,"message_id":message_id}).status_code==409


def test_edit_transcript_invalidates_approval(web_database):
    client,_=account();row=meeting(client);seed_draft(web_database,row)
    url='/api/meetings/'+row['id']
    assert client.post(url+'/approve',json={"version":1}).status_code==200
    segments=client.get(url).json()['transcript']['segments']
    segments[0]['text']='Исправленный текст'
    assert client.put(url+'/transcript',json={"base_version":1,"segments":segments}).status_code==200
    assert client.post(url+'/approve',json={"version":1}).status_code==409
    assert client.put(url+'/transcript',json={"base_version":1,"segments":segments}).status_code==409


def test_last_admin_and_blocked_user_sessions(web_database):
    alice,user=account();bob,buser=account('bob@example.com')
    with web_database.begin() as db:
        db.get(User,user['id']).role='admin'
    assert alice.patch('/api/admin/users/'+user['id'],json={"active":False,"role":"user"}).status_code==409
    assert alice.patch('/api/admin/users/'+buser['id'],json={"active":False,"role":"user"}).status_code==200
    assert bob.get('/api/auth/me').status_code==401


def docx_bytes(text):
    doc=Document();doc.add_paragraph(text);stream=io.BytesIO();doc.save(stream);return stream.getvalue()


def test_word_templates_reject_expressions_and_accept_known_fields():
    client,_=account()
    bad=client.post('/api/templates',data={"name":"Bad","kind":"word"},files={"file":('bad.docx',docx_bytes('{{ cycler.__init__.__globals__ }}'))})
    assert bad.status_code==422
    good=client.post('/api/templates',data={"name":"Good","kind":"word"},files={"file":('good.docx',docx_bytes('{{ protocol_text }}'))})
    assert good.status_code==200,good.text


def test_export_worker_uses_requested_version(web_database):
    from webapp.tasks import run_job
    client,_=account();row=meeting(client);seed_draft(web_database,row)
    url='/api/meetings/'+row['id']
    client.post(url+'/approve',json={"version":1})
    job=client.post(url+'/export',json={"version":1}).json()
    client.post(url+'/revisions',json={"text":"Newer version", "base_version":1})
    run_job(job['id'])
    saved=client.get(url).json()['jobs'][0]
    assert saved['status']=='succeeded',saved
    result=client.get('/api/files/'+saved['result']['file_id'])
    document=Document(io.BytesIO(result.content))
    text='\n'.join(p.text for p in document.paragraphs)
    assert 'Согласован план' in text
    assert 'Newer version' not in text
    run_job(job['id']) # duplicate delivery must not create another file
    assert client.get(url).json()['jobs'][0]['result']==saved['result']


def test_upload_quota_and_extension(monkeypatch):
    client,_=account()
    monkeypatch.setattr(settings(),'user_storage_mb',0)
    assert client.post('/api/meetings',data={'title':'A','meeting_date':'2026-10-15','meeting_number':'1'},files={'file':('a.wav',b'a')}).status_code==413
    assert client.post('/api/meetings',data={'title':'A','meeting_date':'2026-10-15','meeting_number':'1'},files={'file':('a.exe',b'a')}).status_code==422


def test_rejected_template_does_not_leak_orphan_files():
    client,_=account()
    response=client.post('/api/templates',data={'name':'Bad','kind':'word'},files={'file':('bad.docx',docx_bytes('{{ forbidden() }}'))})
    assert response.status_code==422
    assert not list(settings().data_root.rglob('*.docx'))


def test_chat_proposal_is_not_applied_until_user_accepts(web_database, monkeypatch):
    import json
    import ollama
    from types import SimpleNamespace
    from webapp.tasks import run_job
    monkeypatch.setattr(ollama,'Client',lambda **kw:SimpleNamespace(
        chat=lambda **kw:{'message':{'content':json.dumps({'answer':'Предлагаю уточнение','proposed_document':'Новая редакция','citations':[0]})}},
        generate=lambda **kw:{}))
    client,_=account();row=meeting(client);seed_draft(web_database,row)
    url='/api/meetings/'+row['id']
    job=client.post(url+'/chat',json={'text':'Уточни формулировку'}).json()
    run_job(job['id'])
    updated=client.get(url).json()
    assert updated['current_version']==1
    assert updated['messages'][-1]['proposal']=='Новая редакция'
    message=updated['messages'][-1]
    saved=client.post(url+'/revisions',json={'text':message['proposal'],'message_id':message['id'],'base_version':1})
    assert saved.status_code==200
    assert saved.json()['version']==2


def test_cancelled_job_does_not_create_export(web_database):
    from webapp.tasks import run_job
    client,_=account();row=meeting(client);seed_draft(web_database,row)
    url='/api/meetings/'+row['id']
    client.post(url+'/approve',json={'version':1})
    job=client.post(url+'/export',json={'version':1}).json()
    client.post('/api/jobs/'+job['id']+'/cancel')
    run_job(job['id'])
    assert client.get(url).json()['jobs'][0]['status']=='cancelled'
    assert not list(settings().data_root.rglob('*.docx'))


def test_migration_matches_current_schema(tmp_path):
    import subprocess
    import sys
    from sqlalchemy import inspect
    path=tmp_path/'migration.db'
    environment={**os.environ,'DATABASE_URL':'sqlite:///'+path.as_posix()}
    result=subprocess.run([sys.executable,'-m','alembic','upgrade','head'],env=environment,capture_output=True,text=True)
    assert result.returncode==0,result.stderr
    engine=create_engine(environment['DATABASE_URL'])
    inspector=inspect(engine)
    assert set(Base.metadata.tables).issubset(inspector.get_table_names())
    for table in Base.metadata.sorted_tables:
        assert set(table.columns.keys())=={c['name'] for c in inspector.get_columns(table.name)}
    engine.dispose()


def test_lost_worker_lease_cannot_complete_a_new_attempt(web_database):
    from webapp.tasks import LeaseLost, active_lease, complete
    client, user = account()
    with web_database.begin() as db:
        job = Job(owner_id=user['id'], kind='export', status='running', lease_token='new-attempt')
        db.add(job)
        db.flush()
        identifier = job.id
    context = active_lease.set((identifier, 'old-attempt'))
    try:
        with pytest.raises(LeaseLost), database.session_scope() as db:
            complete(db, identifier, {'unexpected': True})
    finally:
        active_lease.reset(context)
    with web_database() as db:
        job = db.get(Job, identifier)
        assert job.status == 'running'
        assert job.result == {}


def test_standard_word_export_renders_markdown_table():
    from webapp.documents import add_markdown
    doc = Document()
    add_markdown(doc, '| Task | Owner |\n| --- | --- |\n| Check | Alice |')
    assert len(doc.tables) == 1
    assert doc.tables[0].cell(1, 0).text == 'Check'


def test_proposal_from_old_transcript_cannot_be_applied(web_database):
    client, user = account()
    row = meeting(client)
    seed_draft(web_database, row)
    with web_database.begin() as db:
        message = Message(meeting_id=row['id'], author_id=user['id'], role='assistant',
                          text='Proposal', proposal='Suggested text', base_version=1,
                          details={'transcript_version': 0})
        db.add(message)
        db.flush()
        message_id = message.id
    response = client.post('/api/meetings/' + row['id'] + '/revisions',
                           json={'text': 'Suggested text', 'base_version': 1, 'message_id': message_id})
    assert response.status_code == 409


def test_shared_catalog_permissions_samples_and_admin(web_database):
    alice, owner = account()
    bob, other = account('bob@example.com')
    body = {'employee_id': 'common-1', 'name': 'Общий спикер'}
    response = alice.post('/api/speakers', json=body)
    assert response.status_code == 200, response.text
    speaker = response.json()
    assert speaker['owner_id'] == owner['id'] and speaker['can_edit']
    assert bob.get('/api/speakers').json()[0]['can_edit'] is False
    sample = alice.post('/api/speakers/' + speaker['id'] + '/samples',
                        files={'file': ('voice.wav', b'voice fixture')}).json()
    assert bob.get('/api/files/' + sample['file_id']).content == b'voice fixture'
    assert bob.patch('/api/speakers/' + speaker['id'], json=body).status_code == 403
    assert bob.post('/api/speakers/' + speaker['id'] + '/samples',
                    files={'file': ('other.wav', b'voice')}).status_code == 403
    assert bob.patch('/api/samples/' + sample['id'], json={'active': False}).status_code == 403
    assert bob.delete('/api/samples/' + sample['id']).status_code == 403
    with web_database.begin() as db:
        db.get(User, other['id']).role = 'admin'
    assert bob.patch('/api/speakers/' + speaker['id'], json={**body, 'name': 'Исправлено'}).status_code == 200
    assert bob.patch('/api/samples/' + sample['id'], json={'active': False}).status_code == 200


def test_shared_speakers_reused_in_libraries_presets_and_snapshots(web_database):
    alice, _ = account()
    bob, _ = account('bob@example.com')
    speaker = alice.post('/api/speakers', json={'employee_id': 'common-1', 'name': 'Общий'}).json()
    sample = alice.post('/api/speakers/' + speaker['id'] + '/samples', files={'file': ('voice.wav', b'audio')}).json()
    with web_database.begin() as db:
        db.get(Sample, sample['id']).status = 'ready'
        db.get(Sample, sample['id']).duration = 100
    for name in ('A', 'B'):
        library = bob.post('/api/libraries', json={'name': name}).json()
        url = '/api/libraries/' + library['id']
        preset = bob.post(url + '/presets', json={'name': 'Состав', 'speaker_ids': [speaker['id']]}).json()
        detail = bob.get(url).json()
        assert detail['speakers'][0]['id'] == speaker['id']
        assert detail['speakers'][0]['samples'][0]['file_id'] == sample['file_id']
        assert detail['speakers'][0]['can_edit'] is False
        # Repeated selection is idempotent and never copies samples or files.
        assert bob.post(url + '/catalog-speakers', json={'speaker_ids': [speaker['id'], speaker['id']]}).status_code == 200
        result = bob.post('/api/meetings', data={'title': name, 'meeting_date': '2026-10-19',
                          'meeting_number': '1', 'preset_id': preset['id']}, files={'file': ('m.wav', b'meeting')})
        assert result.status_code == 200, result.text
        snapshot = result.json()['preset_snapshot']['speakers'][0]
        assert snapshot['samples'][0]['file_id'] == sample['file_id']
        assert snapshot['name'] == 'Общий'
    with web_database() as db:
        assert len(list(db.scalars(select(Sample)))) == 1
        assert len(list(db.scalars(select(LibrarySpeaker)))) == 2


def test_catalog_selection_respects_library_grants_and_rejects_private_speakers():
    alice, _ = account()
    bob, _ = account('bob@example.com')
    library = alice.post('/api/libraries', json={'name': 'Личная'}).json()
    private = alice.post('/api/libraries/' + library['id'] + '/speakers', json={'name': 'Личный', 'employee_id': '1'}).json()
    shared = alice.post('/api/speakers', json={'name': 'Общий', 'employee_id': '2'}).json()
    assert all(s['id'] != private['id'] for s in bob.get('/api/speakers').json())
    alice.post('/api/libraries/' + library['id'] + '/grants', json={'email': 'bob@example.com', 'permission': 'read'})
    assert bob.post('/api/libraries/' + library['id'] + '/catalog-speakers', json={'speaker_ids': [shared['id']]}).status_code == 404
    target = bob.post('/api/libraries', json={'name': 'Другая'}).json()
    url = '/api/libraries/' + target['id']
    assert bob.post(url + '/catalog-speakers', json={'speaker_ids': [shared['id'], private['id']]}).status_code == 422
    assert bob.get(url).json()['speakers'] == []
    alice.patch('/api/speakers/' + shared['id'], json={'name': 'Общий', 'employee_id': '2', 'archived': True})
    assert bob.post(url + '/presets', json={'name': 'Состав', 'speaker_ids': [shared['id']]}).status_code == 422


def test_template_chat_before_draft_and_followup_after_processing(web_database, monkeypatch):
    import json
    from types import SimpleNamespace
    import webapp.tasks as tasks
    calls = []
    def respond(**kwargs):
        calls.append(kwargs['messages'])
        return {'message': {'content': json.dumps({'answer': 'Уточните состав разделов', 'proposed_document': 'Предложенный текст', 'citations': []})}}
    monkeypatch.setattr(tasks, 'SharedOllamaClient', lambda **kwargs: SimpleNamespace(chat=respond))
    client, _ = account()
    row = meeting(client)
    template = client.post('/api/templates', data={'name': 'План', 'kind': 'content'},
                           files={'file': ('plan.md', 'Решения и поручения'.encode())}).json()
    url = '/api/meetings/' + row['id']
    first = client.post(url + '/chat', json={'text': 'Сделай кратко, добавь ответственных', 'template_id': template['id']})
    assert first.status_code == 200, first.text
    assert client.post(url + '/chat', json={'text': 'Повтор'}).status_code == 409
    tasks.run_job(first.json()['id'])
    saved = client.get(url).json()
    assert saved['stage'] == 'queued' and saved['current_version'] == 0
    assert saved['messages'][-1]['text'] == 'Уточните состав разделов'
    assert saved['messages'][-1]['proposal'] is None
    assert 'Решения и поручения' in calls[0][-1]['content']
    assert 'Сделай кратко, добавь ответственных' in calls[0][-1]['content']
    seed_draft(web_database, row)
    second = client.post(url + '/chat', json={'text': 'Теперь примени требования к протоколу'})
    assert second.status_code == 200, second.text
    tasks.run_job(second.json()['id'])
    assert 'Решения и поручения' in calls[1][-1]['content']
    assert any('Сделай кратко' in message['content'] for message in calls[1][:-1])
    assert 'Согласован план' in calls[1][-1]['content']


def test_chat_dispatches_to_cpu_while_pipeline_stays_on_gpu(web_database, monkeypatch):
    import webapp.tasks as tasks
    client, _ = account()
    row = meeting(client)
    chat = client.post('/api/meetings/' + row['id'] + '/chat', json={'text': 'Обсудим шаблон'}).json()
    sent = {}
    monkeypatch.setattr(tasks.run_job, 'apply_async', lambda args, queue: sent.update({args[0]: queue}))
    tasks.dispatch()
    assert sent[chat['id']] == 'cpu'
    with web_database() as db:
        pipeline = db.scalar(select(Job).where(Job.meeting_id == row['id'], Job.kind == 'pipeline'))
        assert sent[pipeline.id] == 'gpu'


def test_shared_speaker_migration_preserves_existing_cards(tmp_path):
    import subprocess
    import sys
    path = tmp_path / 'existing.db'
    environment = {**os.environ, 'DATABASE_URL': 'sqlite:///' + path.as_posix()}
    def migrate(revision):
        result = subprocess.run([sys.executable, '-m', 'alembic', 'upgrade', revision],
                                env=environment, capture_output=True, text=True)
        assert result.returncode == 0, result.stderr
    migrate('0002_admin_passwords')
    engine = create_engine(environment['DATABASE_URL'])
    with engine.begin() as db:
        db.execute(text("INSERT INTO web_users (id, created, email, name, password_hash, role, active, theme) VALUES ('old-user', 1, 'old@example.com', 'Old', 'hash', 'user', true, 'light')"))
        db.execute(text("INSERT INTO web_libraries (id, created, owner_id, name, description, archived, grants) VALUES ('old-library', 1, 'old-user', 'Old library', '', false, '{}')"))
        db.execute(text("INSERT INTO web_speakers (id, created, library_id, employee_id, name, position, department, note, archived) VALUES ('old-speaker', 1, 'old-library', '001', 'Existing', '', '', '', false)"))
    migrate('head')
    with engine.connect() as db:
        row = db.execute(text("SELECT name, owner_id, library_id FROM web_speakers WHERE id = 'old-speaker'")).one()
        assert tuple(row) == ('Existing', 'old-user', 'old-library')
    engine.dispose()


def test_chat_rejects_word_and_archived_templates(web_database):
    client, _ = account()
    row = meeting(client)
    for kind in ('word', 'content'):
        upload = ('word.docx', docx_bytes('{{ protocol_text }}')) if kind == 'word' else ('plan.md', b'Plan')
        template = client.post('/api/templates', data={'name': kind, 'kind': kind}, files={'file': upload}).json()
        if kind == 'content':
            client.patch('/api/templates/' + template['id'], json={'active': False})
        assert client.post('/api/meetings/' + row['id'] + '/chat', json={'text': 'Правки', 'template_id': template['id']}).status_code == 422
