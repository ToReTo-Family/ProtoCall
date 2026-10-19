"""Persistent, bounded event history and per-attempt inference reports."""
import json
import logging
import re
import time
import traceback
from pathlib import Path

from sqlalchemy import select

from webapp.models import Job, Meeting, ProcessingEvent, uid
from webapp.settings import settings

log = logging.getLogger("protocall.events")
log.setLevel(logging.INFO)
if not log.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))
    log.addHandler(handler)
log.propagate = False


def run_id(job):
    return f"{job.id}-{job.attempts}-{job.lease_token}"


def exception_details(exc):
    # Frames locate the problem without logging provider text, source lines or locals.
    return {"error_type": type(exc).__name__, "trace": [
        {"file": Path(frame.filename).name, "line": frame.lineno, "function": frame.name}
        for frame in traceback.extract_tb(exc.__traceback__)]}


def emit(db, stage, message, *, job=None, level="INFO", details=None, user_id=None):
    event = ProcessingEvent(id=uid(), created=time.time(), stage=stage, message=message,
                            level=level, details=details or {}, user_id=user_id)
    if job:
        event.user_id, event.meeting_id, event.job_id = job.owner_id, job.meeting_id, job.id
        event.run_id = run_id(job) if job.attempts else None
    db.add(event)
    payload = {key: getattr(event, key) for key in
               ("id", "created", "stage", "message", "level", "details", "user_id", "meeting_id", "job_id", "run_id")}
    log.log(getattr(logging, level, logging.INFO), json.dumps(payload, ensure_ascii=False))
    return event


def run_directory(meeting_id, identifier):
    root = settings().data_root.resolve() / "runs"
    target = (root / meeting_id / identifier).resolve()
    if not target.is_relative_to(root) or target == root:
        raise ValueError("Invalid run directory")
    return target


def read_json(path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def available_artifacts(work):
    fixed = {"protocol.json", "transcript.json", "transcript_before_refinement.json", "summary.json",
             "asr.json", "diarization.json", "identities.json", "diarization_lm_error.json"}
    diagnostic = re.compile(r"diarization_lm_(?:input_\d{4,}\.json|output_\d{4,}\.txt|response_\d{4,}\.json)")
    return sorted(p.name for p in work.iterdir() if p.is_file() and (p.name in fixed or diagnostic.fullmatch(p.name))) if work.is_dir() else []


def write_report(job_id, identifier, started, status):
    from webapp.db import session_scope
    with session_scope() as db:
        job = db.get(Job, job_id)
        if not job or not job.meeting_id:
            return
        meeting = db.get(Meeting, job.meeting_id)
        work = run_directory(meeting.id, identifier)
        manifest = read_json(work / "manifest.json", {})
        transcript = read_json(work / "transcript.json", {})
        segments = transcript.get("segments", [])
        duration = manifest.get("audio_duration") or transcript.get("total_duration")
        seconds = manifest.get("total_seconds") if status == "interrupted" else time.time() - started
        stages = {name: {k: value[k] for k in ("status", "seconds", "type", "reason", "reason_code", "model", "changed_words") if k in value}
                  for name, value in manifest.get("stages", {}).items()}
        intervals = sorted((max(0, s["start_time"]), min(duration, s["end_time"]))
                           for s in segments) if duration else []
        speech, end = 0.0, 0.0
        for left, right in intervals:
            speech += max(0, right - max(left, end))
            end = max(end, right)
        identities = read_json(work / "identities.json", [])
        llm_events = list(db.scalars(select(ProcessingEvent).where(
            ProcessingEvent.run_id == identifier, ProcessingEvent.stage == "llm")))
        report = {"run_id": identifier, "job_id": job.id, "kind": job.kind,
                  "attempt": int(identifier.split("-")[1]), "status": status, "started_at": started,
                  "finished_at": None if status == "interrupted" else time.time(), "observed_at": time.time(),
                  "queue_seconds": max(0, started - job.created),
                  "processing_seconds": seconds, "audio_seconds": duration,
                  "real_time_factor": seconds / duration if duration and seconds is not None else None,
                  "speech_seconds": speech if duration else None,
                  "speech_fraction": speech / duration if duration else None,
                  "segments": len(segments) if transcript else None,
                  "words": sum(len(s.get("text", "").split()) for s in segments) if transcript else None,
                  "speaker_counts": manifest.get("speaker_counts"),
                  "identities": identities, "stages": stages,
                  "llm_calls": [e.details for e in llm_events],
                  "reference_metrics": {"status": "unavailable", "reason": "Нет эталонной разметки",
                                        "wer": None, "cer": None, "der": None, "identification_accuracy": None},
                  "models": {k: manifest[k] for k in ("packages", "asr_revision", "diarization_revision", "embedding_revision", "ollama_digests") if k in manifest},
                  "speaker_threshold": manifest.get("config", {}).get("speaker", {}).get("speaker_similarity_threshold"),
                  "diarization_lm_enabled": manifest.get("config", {}).get("diarization_lm", {}).get("enabled"),
                  "refinement": stages.get("diarization_lm"),
                  "completed_with_warning": status == "succeeded" and stages.get("diarization_lm", {}).get("status") == "fallback",
                  "comparison": bool(job.payload.get("comparison")), "baseline_run": manifest.get("baseline_run"),
                  "error": job.error, "artifacts": []}
        report["artifacts"] = available_artifacts(work)
        work.mkdir(parents=True, exist_ok=True)
        target = work / "report.json"
        temporary = work / "report.tmp"
        temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(target)
        events = [{"id": e.id, "created": e.created, "stage": e.stage, "level": e.level, "message": e.message,
                   "details": e.details, "run_id": e.run_id, "job_id": e.job_id, "meeting_id": e.meeting_id}
                  for e in db.scalars(select(ProcessingEvent).where(ProcessingEvent.run_id == identifier)
                                      .order_by(ProcessingEvent.created))]
        (work / "journal.json").write_text(json.dumps(events, ensure_ascii=False, indent=2), encoding="utf-8")


def safe_artifact(value):
    """Never return internal audio/cache paths embedded in model output."""
    if isinstance(value, dict):
        return {k: safe_artifact(v) for k, v in value.items() if k not in {"path", "audio_file", "audio_path", "clip_path"}}
    if isinstance(value, list):
        return [safe_artifact(v) for v in value]
    return value
