"""Audio → ASR → acoustic diarization → identity → DiarizationLM → Qwen → DOCX."""

import gc
import hashlib
import json
import logging
import platform
import shutil
import time
import uuid
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from httpx import HTTPError, TimeoutException
from ollama import ResponseError
from pydantic import ValidationError

from source.configs.pipeline_config import PipelineConfig
from source.models.asr_models import ASRResult
from source.models.ml_models import AudioInput, DiarizationResult, DiarizedSpeech
from source.models.protocall_models import (
    MeetingTranscript,
    ProtocolDocument,
    ProtocolSummary,
)
from source.services.pipeline_errors import (
    PipelineControlError,
    PipelineError,
    PipelineFormatError,
)

logger = logging.getLogger(__name__)
OPTIONAL_ERRORS = (PipelineError, ValueError, AssertionError, OSError, ImportError, HTTPError, ResponseError, KeyError, TypeError)


class PipelineService:
    def __init__(
        self,
        config=None,
        *,
        asr_service=None,
        diarization_service=None,
        speaker_service=None,
        refinement_service=None,
        llm_service=None,
        doc_service=None,
        audio_preparer=None,
        ollama_client=None,
    ):
        self.config = config or PipelineConfig.load()
        self._owned_refinement = refinement_service is None
        self._owned_llm = llm_service is None
        self._owned_python_services = {
            "asr_service": asr_service is None,
            "diarization_service": diarization_service is None,
        }
        self.asr_service = asr_service
        self.diarization_service = diarization_service
        self.speaker_service = speaker_service
        self.refinement_service = refinement_service
        self.llm_service = llm_service
        self.doc_service = doc_service
        self.audio_preparer = audio_preparer
        self.ollama_client = ollama_client

    def _release_python_service(self, name):
        if self.config.release_python_models and self._owned_python_services[name]:
            setattr(self, name, None)
            gc.collect()
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()

    @staticmethod
    def _save(value, path):
        if hasattr(value, "model_dump"):
            value = value.model_dump(mode="json")
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(
            json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        temporary.replace(path)

    def process_meeting(
        self,
        audio_path: Path,
        meeting_date: str,
        meeting_number: str,
        meeting_title: str = "",
        secretary_name: str = "",
        location: str = "",
        *,
        draft_only: bool = False,
        stage_callback=None,
        stage_finished_callback=None,
        run_directory: Path | None = None,
        baseline_directory: Path | None = None,
    ) -> Path:
        from source.services.audio_service import prepare_audio
        from source.services.diarization_service import DiarizationService

        run_id = uuid.uuid4().hex
        run_dir = run_directory or self.config.output_dir / run_id
        run_dir.mkdir(parents=True, exist_ok=run_directory is not None)
        previous_manifest = None
        if run_directory and (run_dir / "manifest.json").is_file():
            previous_manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
            if previous_manifest.get("config") != self.config.model_dump(mode="json"):
                raise ValueError("Cannot resume a run with a different pipeline configuration")
        packages = {}
        for package in [
            "faster-whisper",
            "pyannote.audio",
            "sentence-transformers",
            "transformers",
            "diarizationlm",
            "ollama",
            "torch",
            "pydantic",
            "docxtpl",
        ]:
            try:
                packages[package] = version(package)
            except PackageNotFoundError:
                packages[package] = None
        manifest = {
            "run_id": run_id,
            "started_at": datetime.now(UTC).isoformat(),
            "status": "running",
            "config": self.config.model_dump(mode="json"),
            "python": platform.python_version(),
            "packages": packages,
            "stages": {},
        }
        manifest_path = run_dir / "manifest.json"
        self._save(manifest, manifest_path)
        total_start = time.perf_counter()
        refinement_state = {"status": "ok" if self.config.diarization_lm.enabled else "skipped"}
        refinement_unavailable = None

        def stage(name, operation, success_state=None):
            if stage_callback:
                stage_callback(name, run_dir)
            start = time.perf_counter()
            logger.info("[%s] %s", run_id, name)
            try:
                checkpoints = {
                    "audio": ("audio.json", AudioInput),
                    "asr": ("asr.json", ASRResult),
                    "diarization": ("diarization.json", DiarizationResult),
                    "alignment": ("speech.json", DiarizedSpeech),
                    "diarization_lm": ("transcript.json", MeetingTranscript),
                    "qwen": ("summary.json", ProtocolSummary),
                }
                cached = checkpoints.get(name) if run_directory else None
                if cached and (run_dir / cached[0]).is_file():
                    value = cached[1].model_validate_json((run_dir / cached[0]).read_text(encoding="utf-8"))
                    if name == "diarization_lm" and previous_manifest:
                        saved = previous_manifest.get("stages", {}).get(name, {})
                        success_state.update({k: saved[k] for k in ("status", "type", "reason", "reason_code", "model", "changed_words") if k in saved})
                else:
                    value = operation()
                manifest["stages"][name] = dict(success_state or {"status": "ok"})
                return value
            except Exception as exc:
                manifest["stages"][name] = {
                    "status": "failed",
                    "error": str(exc),
                    "type": type(exc).__name__,
                }
                if isinstance(exc, (PipelineError, PipelineControlError)):
                    raise
                error = (
                    PipelineFormatError
                    if isinstance(exc, ValidationError)
                    else PipelineError
                )
                raise error(name, str(exc)) from exc
            finally:
                manifest["stages"][name]["seconds"] = time.perf_counter() - start
                self._save(manifest, manifest_path)
                if stage_finished_callback:
                    state = manifest["stages"][name]
                    stage_finished_callback(name, {k: state[k] for k in ("status", "seconds", "type", "reason", "reason_code", "changed_words", "model") if k in state})

        try:

            def preflight():
                nonlocal refinement_unavailable
                datetime.strptime(meeting_date, "%d.%m.%Y").replace(tzinfo=UTC)
                if not meeting_number.strip():
                    raise ValueError("Meeting number is required")
                if not Path(audio_path).is_file():
                    raise FileNotFoundError(audio_path)
                if not draft_only and self.doc_service is None and not self.config.template_path.is_file():
                    raise FileNotFoundError(
                        f"Template missing: {self.config.template_path}; run generate-template"
                    )
                digest = hashlib.sha256()
                with Path(audio_path).open("rb") as stream:
                    for block in iter(lambda: stream.read(1024 * 1024), b""):
                        digest.update(block)
                audio_digest = digest.hexdigest()
                if previous_manifest and previous_manifest.get("audio_sha256") not in {None, audio_digest}:
                    manifest["audio_sha256"] = previous_manifest["audio_sha256"]
                    raise ValueError("Cannot resume a run with different input audio")
                manifest["audio_sha256"] = audio_digest
                if baseline_directory:
                    source_manifest = json.loads((baseline_directory / "manifest.json").read_text(encoding="utf-8"))
                    if source_manifest.get("audio_sha256") != audio_digest:
                        raise ValueError("Baseline belongs to different input audio")
                    manifest["baseline_run"] = baseline_directory.name
                    for key in ("audio_duration", "speaker_counts", "asr_revision", "diarization_revision", "embedding_revision"):
                        if key in source_manifest:
                            manifest[key] = source_manifest[key]
                if (
                    self.config.diarization_lm.enabled
                    and self.refinement_service is None
                ) or self.llm_service is None:
                    from source.services.ollama_runtime import (
                        check_models,
                        create_client,
                    )

                    client = self.ollama_client or create_client(self.config)
                    manifest["ollama_digests"] = {}
                    if self.llm_service is None:
                        manifest["ollama_digests"].update(check_models(client, [self.config.qwen.model_name]))
                    if (
                        self.config.diarization_lm.enabled
                        and self.refinement_service is None
                    ):
                        try:
                            manifest["ollama_digests"].update(check_models(client, [self.config.diarization_lm.ollama_model]))
                        except OPTIONAL_ERRORS as exc:
                            refinement_unavailable = exc

            stage("preflight", preflight)
            if baseline_directory:
                transcript = stage("baseline", lambda: MeetingTranscript.model_validate_json(
                    (baseline_directory / "transcript_before_refinement.json").read_text(encoding="utf-8")
                ))
                for name in ("asr.json", "diarization.json", "identities.json"):
                    source_artifact = baseline_directory / name
                    if source_artifact.is_file():
                        shutil.copyfile(source_artifact, run_dir / name)
            else:
                audio = stage(
                    "audio",
                    lambda: AudioInput.model_validate(
                        (self.audio_preparer or prepare_audio)(
                            Path(audio_path), run_dir / "audio.wav"
                        )
                    ),
                )
                manifest["audio_duration"] = audio.duration
                self._save(audio, run_dir / "audio.json")

                def recognize():
                    if self.asr_service is None:
                        from source.services.asr_service import ASRService

                        self.asr_service = ASRService(self.config.asr)
                    return ASRResult.model_validate(
                        self.asr_service.transcribe_audio(audio.path)
                    )

                asr = stage("asr", recognize)
                manifest["asr_revision"] = getattr(
                    self.asr_service, "resolved_revision", None
                )
                self._save(asr, run_dir / "asr.json")
                self._release_python_service("asr_service")

                def diarize():
                    if self.diarization_service is None:
                        self.diarization_service = DiarizationService(
                            self.config.diarization
                        )
                    return DiarizationResult.model_validate(
                        self.diarization_service.diarize(audio)
                    )

                turns = stage("diarization", diarize)
                self._save(turns, run_dir / "diarization.json")
                manifest["diarization_revision"] = getattr(
                    self.diarization_service, "resolved_revision", None
                )
                self._release_python_service("diarization_service")
                speech = stage(
                    "alignment",
                    lambda: DiarizedSpeech.model_validate(
                        DiarizationService.align(asr, turns, audio, run_dir / "clips")
                    ),
                )
                self._save(speech, run_dir / "speech.json")

                def identify():
                    if self.speaker_service is not None:
                        return self.speaker_service.identify(speech)
                    from source.database.db_manager import get_db_session, init_db
                    from source.database.speaker_repository import SpeakerRepository
                    from source.services.speaker_identification_service import (
                        SpeakerIdentificationService,
                    )

                    init_db()
                    with get_db_session() as session:
                        service = SpeakerIdentificationService(
                            self.config.speaker, SpeakerRepository(session)
                        )
                        value = service.identify(speech)
                        manifest["embedding_revision"] = getattr(
                            service.encoder, "resolved_revision", None
                        )
                        return value

                segments, identities, embeddings = stage("speaker_identification", identify)
                self._save(
                    [i.model_dump(mode="json") for i in identities],
                    run_dir / "identities.json",
                )
                self._save(
                    [e.model_dump(mode="json") for e in embeddings],
                    run_dir / "embeddings.json",
                )
                manifest["speaker_counts"] = {
                    "detected": len(identities),
                    "known": sum(i.speaker_id is not None for i in identities),
                    "unknown": sum(i.speaker_id is None for i in identities),
                }
                gc.collect()
                if self.config.release_python_models:
                    import torch

                    if torch.cuda.is_available():
                        torch.cuda.empty_cache()
                transcript = stage(
                    "transcript_validation",
                    lambda: MeetingTranscript(
                        meeting_id=run_id,
                        audio_file=str(Path(audio_path).resolve()),
                        segments=segments,
                        total_duration=audio.duration,
                    ),
                )
            self._save(transcript, run_dir / "transcript_before_refinement.json")

            def refine():
                if not self.config.diarization_lm.enabled:
                    return transcript
                if refinement_unavailable is not None:
                    raise refinement_unavailable
                if self.refinement_service is None:
                    from ollama import Client

                    from source.services.diarization_lm_service import (
                        DiarizationLMService,
                    )

                    self.refinement_service = DiarizationLMService(
                        self.config.diarization_lm,
                        self.ollama_client or Client(
                            host=self.config.ollama_host,
                            timeout=self.config.request_timeout,
                        ),
                    )
                return MeetingTranscript.model_validate(
                    self.refinement_service.refine(transcript.model_copy(deep=True), run_dir)
                )

            def optional_refine():
                refinement_state["model"] = self.config.diarization_lm.ollama_model
                try:
                    value = refine()
                    allowed_labels = {s.speaker_label for s in transcript.segments}
                    original_words = [(word, s.speaker_label) for s in transcript.segments for word in s.text.split()]
                    refined_words = [(word, s.speaker_label) for s in value.segments for word in s.text.split()]
                    if [w for w, _ in original_words] != [w for w, _ in refined_words]:
                        raise PipelineFormatError("diarization_lm_output", "Refinement changed source words")
                    if any(label not in allowed_labels for _, label in refined_words):
                        raise PipelineFormatError("diarization_lm_output", "Refinement returned unknown speaker")
                    refinement_state["changed_words"] = sum(a[1] != b[1] for a, b in zip(original_words, refined_words))
                    return value
                except OPTIONAL_ERRORS as exc:
                    # Expected optional-stage failures must not discard completed ASR.
                    # Control-flow exceptions (cancellation, leases, time limits) propagate.
                    reason_code = "model_unavailable" if refinement_unavailable is not None else (
                        "invalid_output" if isinstance(exc, PipelineFormatError) else
                        "timeout" if isinstance(exc, (TimeoutError, TimeoutException)) else
                        "dependency_unavailable" if isinstance(exc, ImportError) else "provider_error"
                    )
                    refinement_state.update(status="fallback", type=type(exc).__name__, reason_code=reason_code,
                                            reason="Уточнение DiarizationLM не выполнено. Протокол сформирован по исходной разметке.", changed_words=0)
                    diagnostic = {"error_type": type(exc).__name__, "reason_code": reason_code,
                                  "model": self.config.diarization_lm.ollama_model}
                    if isinstance(exc, PipelineFormatError):
                        diagnostic["format_error"] = str(exc)
                    self._save(diagnostic, run_dir / "diarization_lm_error.json")
                    logger.warning("[%s] DiarizationLM fallback: %s", run_id, type(exc).__name__)
                    return transcript

            owned_refinement = self._owned_refinement
            try:
                refined = stage("diarization_lm", optional_refine, refinement_state)
            finally:
                if owned_refinement and self.refinement_service is not None:
                    from source.services.ollama_runtime import unload_model

                    unload_model(
                        self.refinement_service.client,
                        self.config.diarization_lm.ollama_model,
                    )
            self._save(refined, run_dir / "transcript.json")
            (run_dir / "transcript.txt").write_text(
                "\n".join(
                    f"[{s.time_str}] {s.speaker_name}: {s.text}"
                    for s in refined.segments
                ),
                encoding="utf-8",
            )

            def summarize():
                if self.llm_service is None:
                    from ollama import Client

                    from source.services.llm_service import LLMService

                    self.llm_service = LLMService(
                        self.config.qwen,
                        self.ollama_client or Client(
                            host=self.config.ollama_host,
                            timeout=self.config.request_timeout,
                        ),
                    )
                return ProtocolSummary.model_validate(
                    self.llm_service.generate_summary(refined, artifact_dir=run_dir)
                )

            try:
                summary = stage("qwen", summarize)
            finally:
                if self._owned_llm and self.llm_service is not None:
                    from source.services.ollama_runtime import unload_model

                    unload_model(self.llm_service.client, self.config.qwen.model_name)
            self._save(summary, run_dir / "summary.json")
            protocol = stage(
                "document_validation",
                lambda: ProtocolDocument(
                    meeting_date=meeting_date,
                    meeting_number=meeting_number,
                    meeting_title=meeting_title,
                    secretary_name=secretary_name,
                    location=location,
                    summary=summary,
                    transcript=refined,
                ),
            )
            self._save(protocol, run_dir / "protocol.json")

            if draft_only:
                manifest["output"] = str(run_dir / "protocol.json")
                manifest["status"] = "draft_ready"
                self._save(manifest, manifest_path)
                return run_dir / "protocol.json"

            def document():
                if self.doc_service is None:
                    from source.configs.document_config import DocumentConfig
                    from source.services.document_service import DocumentService

                    service = DocumentService(
                        DocumentConfig(
                            template_path=self.config.template_path, output_dir=run_dir
                        )
                    )
                else:
                    service = self.doc_service
                return service.generate_protocol(protocol)

            output = stage("docx", document)
            manifest["output"] = str(output)
            manifest["status"] = "completed"
            return output
        except Exception as exc:
            manifest["status"] = "failed"
            manifest["error"] = str(exc)
            logger.error("[%s] Pipeline failed: %s", run_id, type(exc).__name__)
            raise
        finally:
            manifest["total_seconds"] = time.perf_counter() - total_start
            manifest["finished_at"] = datetime.now(UTC).isoformat()
            self._save(manifest, manifest_path)
