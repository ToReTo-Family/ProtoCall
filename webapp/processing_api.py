"""Optional refinement settings and isolated comparisons of a saved baseline."""
# ruff: noqa: B008
import time

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select

from webapp import schemas as s
from webapp.db import get_db
from webapp.domain import add_revision, meeting_access, public
from webapp.management import authorized_run
from webapp.models import ApplicationSetting, Job, TranscriptRevision
from webapp.observability import read_json
from webapp.processing import default_options
from webapp.security import admin, audit, current_user

router = APIRouter(prefix="/api")
ACTIVE = {"pending", "queued", "running"}


@router.get("/processing-options")
def processing_defaults(user=Depends(current_user), db=Depends(get_db)):
    return default_options(db)


@router.patch("/admin/processing-options")
def change_defaults(body: s.ProcessingOptions, user=Depends(admin), db=Depends(get_db)):
    # Last committed administrative change is the default for future jobs.
    row = db.scalar(select(ApplicationSetting).where(ApplicationSetting.key == "processing").with_for_update())
    if row is None:
        row = ApplicationSetting(key="processing")
        db.add(row)
    row.value = body.model_dump()
    audit(db, user, "processing.defaults", **body.model_dump())
    return row.value


@router.patch("/meetings/{identifier}/processing-options")
def change_options(identifier: str, body: s.ProcessingOptions, user=Depends(current_user), db=Depends(get_db)):
    meeting = meeting_access(db, identifier, user, True)
    meeting.processing_options = body.model_dump()
    audit(db, user, "meeting.processing_options", identifier, **body.model_dump())
    return meeting.processing_options


@router.post("/meetings/{identifier}/compare")
def compare(identifier: str, body: s.ComparisonInput, user=Depends(current_user), db=Depends(get_db)):
    from source.configs.pipeline_config import PipelineConfig
    from webapp.api import enqueue

    meeting = meeting_access(db, identifier, user, True)
    source = authorized_run(db, identifier, body.source_run, user)
    source_job = db.get(Job, body.source_run.split("-")[0])
    if not source_job or source_job.kind != "pipeline" or source_job.status in ACTIVE:
        raise HTTPException(409, "Дождитесь завершения исходного запуска")
    from webapp.settings import settings
    if source_job.started_at and not source_job.settled_at and time.time() < source_job.started_at + settings().task_timeout_seconds + 60:
        raise HTTPException(409, "Обработчик ещё сохраняет исходный результат")
    if db.scalar(select(Job.id).where(Job.meeting_id == identifier, Job.kind.in_(["pipeline", "summarize"]), Job.status.in_(ACTIVE))):
        raise HTTPException(409, "Дождитесь завершения обработки совещания")
    pending = db.scalar(select(func.count()).select_from(Job).where(Job.owner_id == user.id, Job.kind == "pipeline", Job.status.in_(ACTIVE)))
    if pending >= 5:
        raise HTTPException(429, "Можно поставить в очередь не более пяти записей")
    manifest = read_json(source / "manifest.json", {})
    if not (source / "transcript_before_refinement.json").is_file() or not manifest.get("audio_sha256") or not manifest.get("config"):
        raise HTTPException(409, "В этом запуске нет сохранённой исходной стенограммы для сравнения")
    config = PipelineConfig.model_validate(manifest["config"])
    config.diarization_lm.enabled = body.diarization_lm_enabled
    meeting.processing_options = {"diarization_lm_enabled": body.diarization_lm_enabled}
    job = enqueue(db, user, "pipeline", identifier, comparison=True, source_run=body.source_run,
                  pipeline_config=config.model_dump(mode="json"))
    audit(db, user, "meeting.compare", identifier, source_run=body.source_run, diarization_lm_enabled=body.diarization_lm_enabled)
    return {key: value for key, value in job.items() if key != "payload"}


@router.get("/meetings/{identifier}/runs/{run_id}/preview")
def preview(identifier: str, run_id: str, user=Depends(current_user), db=Depends(get_db)):
    from source.models.protocall_models import ProtocolDocument
    from webapp.documents import summary_to_text
    work = authorized_run(db, identifier, run_id, user)
    baseline = read_json(work / "transcript_before_refinement.json")
    result = read_json(work / "protocol.json")
    if not baseline or not result:
        raise HTTPException(404, "Результат ещё не готов")
    protocol = ProtocolDocument.model_validate(result)
    job = db.get(Job, run_id.split("-")[0])
    def words(data):
        return [{"word": word, "speaker": segment["speaker_name"], "label": segment.get("speaker_label")}
                for segment in data["segments"] for word in segment["text"].split()]
    return {"before": words(baseline), "after": words(protocol.transcript.model_dump()),
            "protocol": summary_to_text(protocol.summary),
            "can_apply": bool(job and job.status == "succeeded" and job.payload.get("comparison")
                              and job.result.get("run_id") == run_id and not job.result.get("applied_version"))}


@router.post("/meetings/{identifier}/runs/{run_id}/apply")
def apply_comparison(identifier: str, run_id: str, body: s.ApplyRunInput, user=Depends(current_user), db=Depends(get_db)):
    from source.models.protocall_models import ProtocolDocument
    from webapp.documents import summary_to_text

    meeting = meeting_access(db, identifier, user, True)
    if (meeting.current_version, meeting.transcript_version) != (body.base_version, body.transcript_version):
        raise HTTPException(409, "Протокол или стенограмма изменились. Обновите страницу перед применением")
    work = authorized_run(db, identifier, run_id, user)
    job = db.scalar(select(Job).where(Job.id == run_id.split("-")[0]).with_for_update())
    if not job or job.status != "succeeded" or not job.payload.get("comparison") or job.result.get("run_id") != run_id:
        raise HTTPException(409, "Нет завершённого результата сравнения")
    if job.result.get("applied_version"):
        raise HTTPException(409, "Этот результат уже применён")
    if db.scalar(select(Job.id).where(Job.meeting_id == identifier, Job.kind.in_(["pipeline", "summarize"]), Job.status.in_(ACTIVE))):
        raise HTTPException(409, "Дождитесь завершения обработки совещания")
    result = read_json(work / "protocol.json")
    if not result:
        raise HTTPException(404, "Результат не найден")
    protocol = ProtocolDocument.model_validate(result)
    meeting.transcript = protocol.transcript.model_dump(mode="json")
    meeting.transcript["audio_file"] = meeting.audio_id
    meeting.transcript_version += 1
    db.add(TranscriptRevision(meeting_id=identifier, author_id=user.id, version=meeting.transcript_version, data=meeting.transcript))
    revision = add_revision(db, meeting, user.id, summary_to_text(protocol.summary), "comparison")
    meeting.status, meeting.stage = "ready", "draft_ready"
    job.result = {**job.result, "applied_version": meeting.current_version}
    db.flush()
    audit(db, user, "meeting.comparison_applied", identifier, run_id=run_id, version=revision.version)
    return public(revision)
