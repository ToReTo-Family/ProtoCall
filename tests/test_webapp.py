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


def test_private_speakers_cannot_mix_libraries_and_read_grant_cannot_edit():
    alice,_=account()
    bob,_=account("bob@example.com")
    a=alice.post("/api/libraries",json={"name":"A"}).json()
    b=alice.post("/api/libraries",json={"name":"B"}).json()
    speaker=alice.post(f"/api/libraries/{a['id']}/speakers",json={"employee_id":"1","name":"Иванов"}).json()
    bad=alice.post(f"/api/libraries/{b['id']}/catalog-speakers",json={"speaker_ids":[speaker['id']]})
    assert bad.status_code == 422
    assert alice.post(f"/api/libraries/{a['id']}/grants",json={"email":"bob@example.com","permission":"read"}).status_code == 200
    assert bob.get(f"/api/libraries/{a['id']}").status_code == 200
    assert bob.post(f"/api/libraries/{a['id']}/speakers",json={"employee_id":"2","name":"Other"}).status_code == 404


def test_snapshot_is_immutable_after_library_changes():
    client,_=account()
    library=client.post("/api/libraries",json={"name":"A"}).json()
    speaker=client.post(f"/api/libraries/{library['id']}/speakers",json={"employee_id":"1","name":"Original"}).json()
    row=client.post("/api/meetings",data={"title":"Snapshot", "meeting_date":"2026-10-15", "meeting_number":"2", "library_id":library['id']},files={"file":("test.wav",b"audio")}).json()
    client.patch(f"/api/speakers/{speaker['id']}",json={"employee_id":"1","name":"Renamed"})
    saved=client.get('/api/meetings/'+row['id']).json()
    assert saved['library_snapshot']['speakers'][0]['name']=='Original'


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


def test_shared_speakers_reused_in_libraries_and_snapshots(web_database):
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
        assert bob.post(url + '/catalog-speakers', json={'speaker_ids': [speaker['id']]}).status_code == 200
        detail = bob.get(url).json()
        assert detail['speakers'][0]['id'] == speaker['id']
        assert detail['speakers'][0]['samples'][0]['file_id'] == sample['file_id']
        assert detail['speakers'][0]['can_edit'] is False
        # Repeated selection is idempotent and never copies samples or files.
        assert bob.post(url + '/catalog-speakers', json={'speaker_ids': [speaker['id'], speaker['id']]}).status_code == 200
        result = bob.post('/api/meetings', data={'title': name, 'meeting_date': '2026-10-19',
                          'meeting_number': '1', 'library_id': library['id']}, files={'file': ('m.wav', b'meeting')})
        assert result.status_code == 200, result.text
        snapshot = result.json()['library_snapshot']['speakers'][0]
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
    assert bob.post(url + '/catalog-speakers', json={'speaker_ids': [shared['id']]}).status_code == 422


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


def test_delete_permissions_and_legacy_write_grant(web_database):
    from webapp.models import Library
    alice, a = account()
    bob, b = account('bob@example.com')
    library = alice.post('/api/libraries', json={'name': 'Owned'}).json()
    speaker = alice.post('/api/libraries/' + library['id'] + '/speakers', json={'name': 'Own', 'employee_id': '1'}).json()
    row = meeting(alice)
    with web_database.begin() as db:
        db.get(Library, library['id']).grants = {b['id']: 'write'}
    assert bob.get('/api/libraries/' + library['id']).json()['can_edit'] is False
    assert bob.delete('/api/libraries/' + library['id']).status_code == 404
    assert bob.patch('/api/speakers/' + speaker['id'], json={'name': 'Bad', 'employee_id': '1'}).status_code == 403
    assert bob.delete('/api/speakers/' + speaker['id']).status_code == 403
    assert bob.delete('/api/meetings/' + row['id']).status_code == 404
    assert alice.post('/api/libraries/' + library['id'] + '/grants', json={'email': b['email'], 'permission': 'write'}).status_code == 422
    with web_database.begin() as db:
        db.get(User, b['id']).role = 'admin'
    assert bob.delete('/api/speakers/' + speaker['id']).status_code == 200
    assert bob.delete('/api/libraries/' + library['id']).status_code == 200
    assert bob.delete('/api/meetings/' + row['id']).status_code == 200
    assert alice.get('/api/meetings/' + row['id']).status_code == 404


def test_unlink_and_library_delete_preserve_shared_samples_and_snapshot(web_database):
    from webapp.cleanup import collect
    from webapp.models import Speaker, StoredFile
    from webapp.storage import file_path
    alice, _ = account()
    bob, _ = account('bob@example.com')
    speaker = alice.post('/api/speakers', json={'name': 'Shared', 'employee_id': '1'}).json()
    sample = alice.post('/api/speakers/' + speaker['id'] + '/samples', files={'file': ('v.wav', b'voice')}).json()
    with web_database.begin() as db:
        db.get(Sample, sample['id']).status = 'ready'
        for job in db.scalars(select(Job).where(Job.kind == 'sample')):
            job.status = 'succeeded'
        stored_path = file_path(db.get(StoredFile, sample['file_id']))
    libraries = [bob.post('/api/libraries', json={'name': name}).json() for name in ('A', 'B')]
    for library in libraries:
        assert bob.post('/api/libraries/' + library['id'] + '/catalog-speakers', json={'speaker_ids': [speaker['id']]}).status_code == 200
    row = bob.post('/api/meetings', data={'title': 'Snapshot', 'meeting_date': '2026-10-19', 'meeting_number': '1', 'library_id': libraries[1]['id']}, files={'file': ('m.wav', b'audio')}).json()
    assert bob.delete('/api/libraries/' + libraries[0]['id'] + '/speakers/' + speaker['id']).status_code == 200
    assert len(bob.get('/api/libraries/' + libraries[1]['id']).json()['speakers']) == 1
    assert bob.delete('/api/libraries/' + libraries[0]['id']).status_code == 200
    with web_database.begin() as db:
        collect(db)
    assert stored_path.is_file()
    assert len(bob.get('/api/speakers').json()) == 1
    assert alice.delete('/api/speakers/' + speaker['id']).status_code == 200
    with web_database.begin() as db:
        collect(db)
    assert stored_path.is_file()  # Historical snapshot retains immutable audio.
    assert bob.get('/api/speakers').json() == []
    assert bob.get('/api/meetings/' + row['id']).json()['library_snapshot']['speakers'][0]['name'] == 'Shared'
    assert bob.delete('/api/meetings/' + row['id']).status_code == 200
    with web_database.begin() as db:
        collect(db)
        assert db.get(Speaker, speaker['id']) is None
        assert db.get(StoredFile, sample['file_id']) is None
    assert not stored_path.exists()


def test_deleting_running_meeting_cancels_worker_before_cleanup(web_database, monkeypatch):
    import webapp.tasks as tasks
    from webapp.cleanup import collect
    from webapp.models import StoredFile
    from webapp.storage import file_path
    client, _ = account()
    row = meeting(client)
    job = client.get('/api/meetings/' + row['id']).json()['jobs'][0]
    with web_database() as db:
        path = file_path(db.get(StoredFile, row['audio_id']))
    def processing(identifier):
        assert client.delete('/api/meetings/' + row['id']).status_code == 200
        assert client.get('/api/files/' + row['audio_id']).status_code == 404
        assert client.post('/api/jobs/' + identifier + '/retry').status_code == 409
        with web_database.begin() as db:
            collect(db)
        assert path.exists()  # A running worker may still be reading audio.
        tasks.checkpoint(identifier, 'asr')
        raise AssertionError('Cancelled worker continued')
    monkeypatch.setattr(tasks, 'pipeline_job', processing)
    tasks.run_job(job['id'])
    with web_database.begin() as db:
        assert db.get(Job, job['id']).status == 'cancelled'
        collect(db)
    assert client.get('/api/meetings').json() == []
    assert not path.exists()


def test_avatar_validation_normalization_replacement_and_logout(web_database):
    from PIL import Image
    from webapp.cleanup import collect
    from webapp.models import StoredFile
    from webapp.storage import file_path
    client, _ = account()
    assert client.post('/api/auth/avatar', files={'file': ('avatar.png', b'not an image')}).status_code == 422
    data = io.BytesIO()
    Image.new('RGB', (800, 600), 'red').save(data, 'PNG')
    response = client.post('/api/auth/avatar', files={'file': ('photo.png', data.getvalue())})
    assert response.status_code == 200, response.text
    first = response.json()['avatar_file_id']
    image = Image.open(io.BytesIO(client.get('/api/files/' + first).content))
    assert image.size == (512, 512) and image.format == 'JPEG'
    with web_database() as db:
        path = file_path(db.get(StoredFile, first))
    assert client.delete('/api/auth/avatar').json()['avatar_file_id'] is None
    with web_database.begin() as db:
        collect(db)
    assert not path.exists()
    assert client.post('/api/auth/logout').status_code == 200
    assert client.get('/api/auth/me').status_code == 401


def test_reports_are_per_attempt_scoped_and_keep_partial_failures(web_database, monkeypatch):
    import json
    import webapp.tasks as tasks
    from webapp.observability import run_directory, run_id
    client, _ = account()
    stranger, _ = account('other@example.com')
    row = meeting(client)
    url = '/api/meetings/' + row['id']
    job_id = client.get(url).json()['jobs'][0]['id']
    def processing(identifier):
        tasks.checkpoint(identifier, 'asr')
        with web_database() as db:
            job = db.get(Job, identifier)
            work = run_directory(row['id'], run_id(job))
            work.mkdir(parents=True)
            (work/'manifest.json').write_text(json.dumps({'audio_duration': 10, 'stages': {'asr': {'status': 'ok', 'seconds': 2}}, 'config': {'speaker': {'speaker_similarity_threshold': .7}}}))
            (work/'transcript.json').write_text(json.dumps({'audio_file': '/private/audio.wav', 'total_duration': 10, 'segments': [{'start_time': 0, 'end_time': 6, 'text': 'one two'}, {'start_time': 4, 'end_time': 8, 'text': 'three'}]}))
            if job.attempts == 1:
                raise RuntimeError('provider-secret-must-not-leak')
        with web_database.begin() as db:
            tasks.complete(db, identifier)
    monkeypatch.setattr(tasks, 'pipeline_job', processing)
    tasks.run_job(job_id)
    first = client.get(url + '/runs').json()[0]
    assert first['status'] == 'failed' and first['speech_seconds'] == 8
    assert first['words'] == 3 and first['speaker_threshold'] == .7
    assert first['reference_metrics']['wer'] is None
    assert first['artifacts'] == ['transcript.json']
    assert stranger.get(url + '/runs').status_code == 404
    run_url = url + '/runs/' + first['run_id']
    assert stranger.get(run_url + '/report.json').status_code == 404
    assert client.get(run_url + '/manifest.json').status_code == 404
    downloaded = client.get(run_url + '/transcript.json')
    assert 'audio_file' not in downloaded.json()
    assert client.get(run_url + '/report.json').status_code == 200
    assert 'provider-secret' not in client.get(url + '/logs').text
    assert 'provider-secret' not in client.get(url + '/runs').text
    assert client.post('/api/jobs/' + job_id + '/retry').status_code == 200
    tasks.run_job(job_id)
    reports = client.get(url + '/runs').json()
    assert len(reports) == 2 and reports[0]['status'] == 'succeeded'
    assert reports[0]['run_id'] != reports[1]['run_id']
    assert client.get(run_url + '/journal.json').json()


def test_processing_journal_access_filters_and_retention(web_database, monkeypatch):
    from webapp.models import ProcessingEvent
    from webapp.observability import emit
    from webapp.cleanup import collect
    client, user = account()
    stranger, _ = account('stranger@example.com')
    row = meeting(client)
    with web_database.begin() as db:
        job = db.scalar(select(Job).where(Job.meeting_id == row['id']))
        emit(db, 'asr', 'Test diagnostic', job=job, level='ERROR', details={'error_type': 'ValueError'})
        old = emit(db, 'old', 'Expired event', job=job)
        old.created = time.time() - 40*86400
        db.get(User, user['id']).role = 'admin'
    assert stranger.get('/api/meetings/' + row['id'] + '/logs').status_code == 404
    assert stranger.get('/api/admin/logs').status_code == 403
    result = client.get('/api/admin/logs', params={'meeting_id': row['id'], 'level': 'ERROR', 'stage': 'asr'}).json()
    assert len(result) == 1 and result[0]['message'] == 'Test diagnostic'
    assert client.get('/api/admin/logs', params={'since': time.time()+10}).json() == []
    with web_database.begin() as db:
        collect(db)
        assert not db.scalar(select(ProcessingEvent.id).where(ProcessingEvent.stage == 'old'))


def test_cleanup_waits_for_report_and_lost_worker_hard_limit(web_database):
    from webapp.cleanup import collect
    client, _ = account()
    row = meeting(client)
    with web_database.begin() as db:
        job = db.scalar(select(Job).where(Job.meeting_id == row['id']))
        job.status, job.started_at = 'succeeded', time.time()
        job_id = job.id
    assert client.delete('/api/meetings/' + row['id']).status_code == 200
    with web_database.begin() as db:
        collect(db)
        assert db.get(Meeting, row['id']) is not None
        job = db.get(Job, job_id)
        job.settled_at = time.time()
        job.cleanup_after = time.time()+60
        collect(db)
        assert db.get(Meeting, row['id']) is not None
        job.cleanup_after = time.time()-1
        collect(db)
        assert db.get(Meeting, row['id']) is None


def test_lost_worker_keeps_partial_report_with_unknown_total_time(web_database, monkeypatch):
    import webapp.tasks as tasks
    from webapp.models import uid
    client, _ = account()
    row = meeting(client)
    with web_database.begin() as db:
        job = db.scalar(select(Job).where(Job.meeting_id == row['id']))
        job.status, job.attempts, job.lease_token = 'running', 1, uid()
        job.started_at = time.time()-300
        job.heartbeat = time.time()-200
    monkeypatch.setattr(tasks.run_job, 'apply_async', lambda **kwargs: None)
    tasks.dispatch()
    reports = client.get('/api/meetings/' + row['id'] + '/runs').json()
    assert len(reports) == 1 and reports[0]['status'] == 'interrupted'
    assert reports[0]['processing_seconds'] is None
    assert reports[0]['real_time_factor'] is None


def test_llm_measurements_are_recorded_without_prompts_or_tokens(web_database, monkeypatch):
    from types import SimpleNamespace
    import ollama
    import webapp.tasks as tasks
    from webapp.ollama_client import SharedOllamaClient
    client, _ = account()
    row = meeting(client)
    job = client.get('/api/meetings/' + row['id']).json()['jobs'][0]
    monkeypatch.setattr(ollama, 'Client', lambda **kwargs: SimpleNamespace(chat=lambda **kwargs: {
        'message': {'content': 'private-reply'}, 'eval_count': 12, 'prompt_eval_count': 24, 'total_duration': 100}))
    def processing(identifier):
        SharedOllamaClient().chat(model='test', messages=[{'role': 'user', 'content': 'private-prompt'}])
        with web_database.begin() as db:
            tasks.complete(db, identifier)
    monkeypatch.setattr(tasks, 'pipeline_job', processing)
    tasks.run_job(job['id'])
    response = client.get('/api/meetings/' + row['id'] + '/runs')
    assert response.json()[0]['llm_calls'][0]['eval_count'] == 12
    assert 'private-prompt' not in response.text and 'private-reply' not in response.text


def test_workspace_migration_preserves_historical_snapshot(tmp_path):
    import subprocess
    import sys
    import json
    from sqlalchemy import inspect
    path = tmp_path/'snapshot.db'
    environment = {**os.environ, 'DATABASE_URL': 'sqlite:///' + path.as_posix()}
    def migrate(revision):
        result = subprocess.run([sys.executable, '-m', 'alembic', 'upgrade', revision], env=environment, capture_output=True, text=True)
        assert result.returncode == 0, result.stderr
    migrate('0003_shared_speakers')
    engine = create_engine(environment['DATABASE_URL'])
    snapshot = {'id': 'old-preset', 'name': 'Historical', 'speakers': [{'id': 'speaker', 'samples': [{'file_id': 'voice', 'path': 'voice.wav'}]}]}
    with engine.begin() as db:
        db.execute(text("INSERT INTO web_users (id, created, email, name, password_hash, role, active, theme) VALUES ('u', 1, 'old@example.com', 'Old', 'hash', 'user', true, 'light')"))
        db.execute(text("INSERT INTO web_files (id, created, owner_id, name, path, size, sha256, kind) VALUES ('a', 1, 'u', 'audio.wav', 'audio.wav', 1, 'hash', 'audio')"))
        db.execute(text("INSERT INTO web_meetings (id, created, owner_id, title, metadata_json, audio_id, preset_snapshot, status, stage, archived, transcript_version, current_version) VALUES ('m', 1, 'u', 'Historical', '{}', 'a', :snapshot, 'ready', 'draft_ready', false, 0, 0)"), {'snapshot': json.dumps(snapshot)})
    migrate('head')
    with engine.connect() as db:
        assert json.loads(db.scalar(text("SELECT library_snapshot FROM web_meetings WHERE id='m'"))) == snapshot
    assert 'web_presets' not in inspect(engine).get_table_names()
    engine.dispose()
