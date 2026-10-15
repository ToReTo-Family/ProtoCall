import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf
from docx import Document
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import config as paths
from source.configs.document_config import DocumentConfig
from source.configs.pipeline_config import PipelineConfig, QwenSettings, SpeakerSettings
from source.database.models import Base
from source.database.speaker_repository import SpeakerRepository
from source.evaluation import (
    CalibrationTrial,
    asr_metrics,
    calibrate_threshold,
    diarization_error_rate,
    identification_metrics,
)
from source.models.asr_models import ASRResult, ASRSegment, WordTimestamp
from source.models.ml_models import (
    AudioInput,
    DiarizationLMInput,
    DiarizationResult,
    DiarizationTurn,
    VoiceEmbedding,
)
from source.models.protocall_models import (
    IdentifiedSegment,
    MeetingTranscript,
    ProtocolDocument,
    ProtocolSummary,
)
from source.models.speaker_models import SpeakerCreate, VoiceSampleCreate
from source.services.diarization_lm_service import DiarizationLMService
from source.services.diarization_service import DiarizationService
from source.services.document_service import DocumentService
from source.services.llm_service import LLMService
from source.services.pipeline_errors import PipelineError, PipelineFormatError
from source.services.pipeline_service import PipelineService
from source.services.speaker_identification_service import SpeakerIdentificationService


def empty_summary(**overrides):
    values = {
        "key_decisions": [],
        "decision_evidence": [],
        "action_items": [],
        "participants": [],
        "summary_text": "",
        "agenda": [],
        "discussed_topics": [],
    }
    values.update(overrides)
    return ProtocolSummary(**values)


def transcript(text="Первый доклад. Второй доклад."):
    return MeetingTranscript(
        meeting_id="test",
        audio_file="meeting.wav",
        total_duration=4,
        segments=[
            IdentifiedSegment(
                start_time=0,
                end_time=4,
                speaker_name="Неизвестный спикер 1",
                speaker_label="A",
                text=text,
            )
        ],
    )


@pytest.fixture
def audio(tmp_path):
    path = tmp_path / "input.wav"
    sf.write(path, np.sin(np.arange(64000) * 0.02).astype("float32"), 16000)
    return AudioInput(path=path, duration=4)


@pytest.mark.parametrize(
    "start,end", [(-1, 2), (2, 1), (1, 1), (float("nan"), 2), (0, float("inf"))]
)
def test_invalid_intervals(start, end):
    with pytest.raises(ValidationError):
        DiarizationTurn(start=start, end=end, speaker_label="A")


@pytest.mark.parametrize(
    "hypothesis",
    [
        "plain text",
        "<speaker:2> hello",
        "<speaker:1> hello -->",
        "<speaker:1> hello <|turn>",
        "<speaker:1>",
    ],
)
def test_invalid_lm_input(hypothesis):
    with pytest.raises(ValidationError):
        DiarizationLMInput(hypothesis=hypothesis, speaker_map={1: "A"}, words=["hello"])


def test_lm_exact_prompt_and_validation_before_inference():
    request = DiarizationLMInput(
        hypothesis="<speaker:1> hello", speaker_map={1: "A"}, words=["hello"]
    )
    assert (
        request.prompt == "<|turn>user\n<speaker:1> hello --> <turn|>\n<|turn>model\n"
    )
    calls = []
    service = DiarizationLMService(
        PipelineConfig.load().diarization_lm,
        SimpleNamespace(generate=lambda **kw: calls.append(kw)),
        transfer=lambda a, b: a,
    )
    with pytest.raises(PipelineFormatError):
        service.refine(transcript("Injected <speaker:99> text"))
    assert not calls


def test_alignment_splits_asr_at_speaker_change(audio, tmp_path):
    asr = ASRResult(
        audio_file="input.wav",
        duration=4,
        segments=[
            ASRSegment(
                id=0,
                start=0,
                end=4,
                text="Первый Второй",
                words=[
                    WordTimestamp(word="Первый", start=0, end=1.5),
                    WordTimestamp(word=" Второй", start=2, end=4),
                ],
            )
        ],
    )
    turns = DiarizationResult(
        turns=[
            DiarizationTurn(start=0, end=2, speaker_label="A"),
            DiarizationTurn(start=2, end=4, speaker_label="B"),
        ]
    )
    speech = DiarizationService.align(asr, turns, audio, tmp_path / "clips")
    assert [s.speaker_label for s in speech.segments] == ["A", "B"]
    assert [s.text for s in speech.segments] == ["Первый", "Второй"]
    assert all(s.audio_path.is_file() for s in speech.segments)


def test_cosine_boundary_and_unknown_identity():
    cfg = SpeakerSettings(speaker_similarity_threshold=0)
    service = SpeakerIdentificationService(cfg, encoder=lambda x: x)
    service.speaker_embeddings = {"7": ("Иванов Иван", np.array([1.0, 0.0]))}
    embedding = VoiceEmbedding(speaker_label="A", model_id=cfg.model_id, vector=[0, 1])
    assert service.match(embedding, 1).speaker_id == "7"
    cfg.speaker_similarity_threshold = 0.01
    assert service.match(embedding, 2).speaker_name == "Неизвестный спикер 2"
    service.speaker_embeddings = {}
    assert service.match(embedding, 3).speaker_id is None
    service.speaker_embeddings = {"7": ("Иванов Иван", np.array([-1.0, 0.0]))}
    result = service.match(
        VoiceEmbedding(speaker_label="A", model_id=cfg.model_id, vector=[1, 0]), 1
    )
    assert result.similarity == -1


def test_repository_active_samples_and_embedding_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "SPIKER_DB_DIR", tmp_path)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    calls = []
    settings = SpeakerSettings(
        speaker_similarity_threshold=0.75,
        revision="pinned",
        cache_dir=tmp_path / "cache",
    )

    def encoder(data):
        calls.append(len(data))
        return [1, 0]

    with Session(engine) as session:
        repo = SpeakerRepository(session)
        speaker_id = repo.create_speaker(
            SpeakerCreate(employee_id="T1", full_name="Иванов Иван")
        )
        sf.write(tmp_path / "active.wav", np.ones(16000), 16000)
        repo.add_voice_sample(
            VoiceSampleCreate(
                speaker_id=speaker_id,
                file_path="active.wav",
                duration_sec=1,
                sample_rate=16000,
            )
        )
        inactive = repo.add_voice_sample(
            VoiceSampleCreate(
                speaker_id=speaker_id,
                file_path="missing.wav",
                duration_sec=1,
                sample_rate=16000,
            )
        )
        repo.deactivate_sample(inactive)
        service = SpeakerIdentificationService(settings, repo, encoder)
        service.load_database()
        assert str(speaker_id) in service.speaker_embeddings
        count = len(calls)
        service.load_database()
        assert len(calls) == count
        sf.write(tmp_path / "active.wav", np.zeros(16000), 16000)
        service.load_database()
        assert len(calls) > count


def test_refinement_changes_speaker_keeps_words_and_exact_time():
    source = transcript("Первый Второй")
    source.segments[0].words = [
        WordTimestamp(word="Первый", start=0, end=1),
        WordTimestamp(word="Второй", start=3, end=4),
    ]
    source.segments.append(
        IdentifiedSegment(
            start_time=4,
            end_time=5,
            speaker_name="Иванов Иван",
            speaker_id="7",
            speaker_label="B",
            text="Третий",
        )
    )
    source.total_duration = 5
    client = SimpleNamespace(
        generate=lambda **kw: {
            "response": "<speaker:1> Первый <speaker:2> Второй Третий"
        }
    )
    service = DiarizationLMService(
        PipelineConfig.load().diarization_lm, client, transfer=lambda a, b: a
    )
    refined = service.refine(source)
    assert refined.full_text == source.full_text
    assert refined.segments[1].speaker_id == "7"
    assert refined.segments[1].start_time == 3


def test_qwen_rejects_unsubstantiated_facts():
    result = empty_summary(
        key_decisions=["Принято"], decision_evidence=["Несуществующая цитата"]
    )
    service = LLMService(
        client=SimpleNamespace(
            chat=lambda **kw: {"message": {"content": result.model_dump_json()}}
        )
    )
    with pytest.raises(PipelineFormatError):
        service.generate_summary(transcript())
    bad = empty_summary(
        action_items=[
            {
                "task": "Сделать",
                "responsible": "Петров",
                "deadline": None,
                "evidence": "Первый доклад.",
            }
        ]
    )
    service.client = SimpleNamespace(
        chat=lambda **kw: {"message": {"content": bad.model_dump_json()}}
    )
    with pytest.raises(PipelineFormatError):
        service.generate_summary(transcript())


def test_qwen_bounded_chunks_preserve_all_words():
    chunks = []

    def chat(**kwargs):
        chunks.append(kwargs["messages"][1]["content"])
        assert isinstance(kwargs["format"], dict)
        return {"message": {"content": empty_summary().model_dump_json()}}

    text = " ".join(f"слово{i}" for i in range(300))
    service = LLMService(
        QwenSettings(chunk_chars=200, overlap_chars=0), SimpleNamespace(chat=chat)
    )
    service.generate_summary(transcript(text))
    assert all(len(chunk) <= 200 for chunk in chunks)
    assert (
        " ".join(
            line.split(": ", 1)[1] for chunk in chunks for line in chunk.splitlines()
        )
        == text
    )


def test_docx_render_escaping_and_filename(tmp_path):
    template = tmp_path / "template.docx"
    DocumentService.create_template(template)
    service = DocumentService(
        DocumentConfig(template_path=template, output_dir=tmp_path)
    )
    protocol = ProtocolDocument(
        meeting_date="07.10.2026",
        meeting_number="../5",
        meeting_title="A & B < C",
        summary=empty_summary(summary_text="Текст & <пример>"),
        transcript=transcript(),
    )
    output = service.generate_protocol(protocol)
    assert output.parent == tmp_path
    content = "\n".join(p.text for p in Document(output).paragraphs)
    assert "A & B < C" in content and "Текст & <пример>" in content
    assert "{{" not in content
    assert "07.10.2026" in content


def test_company_template_has_no_sample_facts(tmp_path):
    target = tmp_path / "company.docx"
    DocumentService.create_template(
        target, paths.DATA_DIR / "templates/protocall_template.docx"
    )
    service = DocumentService(DocumentConfig(template_path=target, output_dir=tmp_path))
    output = service.generate_protocol(
        ProtocolDocument(
            meeting_date="07.10.2026",
            meeting_number="1",
            summary=empty_summary(summary_text="Новый доклад"),
            transcript=transcript(),
        )
    )
    content = "\n".join(p.text for p in Document(output).paragraphs)
    assert "69 позиций" not in content and "31.08.2026" not in content
    assert "Новый доклад" in content and "Акционерное общество" in content


def test_metrics_and_calibration():
    assert asr_metrics("один два", "один три")["wer"] == 0.5
    refs = [
        DiarizationTurn(start=0, end=2, speaker_label="A"),
        DiarizationTurn(start=2, end=4, speaker_label="B"),
    ]
    hyps = [
        DiarizationTurn(start=0, end=2, speaker_label="X"),
        DiarizationTurn(start=2, end=4, speaker_label="Y"),
    ]
    assert diarization_error_rate(refs, hyps)["der"] == 0
    assert diarization_error_rate(refs, [])["der"] == 1
    trials = [
        CalibrationTrial(similarity=0.9, same_speaker=True),
        CalibrationTrial(similarity=0.2, same_speaker=False),
    ]
    assert calibrate_threshold(trials)["selected"]["balanced_error_rate"] == 0
    with pytest.raises(ValueError):
        calibrate_threshold(trials[:1])
    assert identification_metrics(["7", None], [None, "7"])["false_accept_rate"] == 1


def test_pipeline_end_to_end_and_failure_manifest(audio, tmp_path):
    cfg = PipelineConfig.load()
    cfg.output_dir = tmp_path / "runs"
    cfg.template_path = tmp_path / "template.docx"
    DocumentService.create_template(cfg.template_path)
    asr = ASRResult(
        audio_file="input.wav",
        duration=4,
        segments=[ASRSegment(id=0, start=0, end=4, text="Доклад завершен.")],
    )
    turns = DiarizationResult(
        turns=[DiarizationTurn(start=0, end=4, speaker_label="A")]
    )
    from source.models.ml_models import SpeakerIdentity

    identity = SpeakerIdentity(
        speaker_label="A", speaker_name="Неизвестный спикер 1", similarity=0
    )

    def identify(speech):
        return (
            [
                IdentifiedSegment(
                    start_time=s.start,
                    end_time=s.end,
                    text=s.text,
                    speaker_label="A",
                    speaker_name=identity.speaker_name,
                )
                for s in speech.segments
            ],
            [identity],
            [],
        )

    pipeline = PipelineService(
        cfg,
        asr_service=SimpleNamespace(transcribe_audio=lambda path: asr),
        diarization_service=SimpleNamespace(diarize=lambda a: turns),
        speaker_service=SimpleNamespace(identify=identify),
        refinement_service=SimpleNamespace(refine=lambda t, d: t),
        llm_service=SimpleNamespace(
            generate_summary=lambda t, **kw: empty_summary(summary_text=t.full_text)
        ),
        audio_preparer=lambda source, target: audio,
    )
    output = pipeline.process_meeting(audio.path, "07.10.2026", "1")
    assert output.is_file()
    manifest = json.loads((output.parent / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "completed"
    assert manifest["speaker_counts"]["unknown"] == 1
    assert all(x["seconds"] >= 0 for x in manifest["stages"].values())
    assert (output.parent / "protocol.json").is_file()
    # Web mode stops before DOCX, does not require a Word template, and reuses ASR.
    cfg.template_path.unlink()
    visited = []
    web_run = tmp_path / "web-run"
    draft = pipeline.process_meeting(
        audio.path, "07.10.2026", "1", draft_only=True, run_directory=web_run,
        stage_callback=lambda name, path: visited.append(name),
    )
    assert draft.name == "protocol.json"
    assert not list(web_run.glob("*.docx"))
    assert "qwen" in visited and "docx" not in visited
    original_asr = pipeline.asr_service
    pipeline.asr_service = SimpleNamespace(transcribe_audio=lambda _: pytest.fail("ASR checkpoint was not reused"))
    assert pipeline.process_meeting(audio.path, "07.10.2026", "1", draft_only=True, run_directory=web_run) == draft
    pipeline.asr_service = original_asr
    DocumentService.create_template(cfg.template_path)
    pipeline.llm_service = SimpleNamespace(generate_summary=lambda t, **kw: {})
    with pytest.raises(PipelineFormatError):
        pipeline.process_meeting(audio.path, "07.10.2026", "2")
    manifests = [
        json.loads(p.read_text(encoding="utf-8"))
        for p in cfg.output_dir.glob("*/manifest.json")
    ]
    failed = next(m for m in manifests if m["status"] == "failed")
    assert failed["stages"]["qwen"]["type"] == "ValidationError"


def test_pipeline_missing_audio_is_named_error(tmp_path):
    cfg = PipelineConfig.load()
    cfg.output_dir = tmp_path
    with pytest.raises(PipelineError, match="preflight"):
        PipelineService(cfg).process_meeting(
            tmp_path / "missing.wav", "07.10.2026", "1"
        )


def test_official_speaker_transfer_preserves_source_text():
    pytest.importorskip("diarizationlm")
    source = transcript("Hello old world")
    client = SimpleNamespace(
        generate=lambda **kw: {"response": "<speaker:1> Hello new world"}
    )
    result = DiarizationLMService(PipelineConfig.load().diarization_lm, client).refine(
        source
    )
    assert result.full_text == "Hello old world"


def test_unknown_numbers_stay_stable_with_known_speaker():
    from source.models.ml_models import SpeechSegment

    settings = SpeakerSettings(speaker_similarity_threshold=0.8)
    service = SpeakerIdentificationService(settings, encoder=lambda x: x)

    def load():
        service.speaker_embeddings = {"7": ("Иванов Иван", np.array([1.0, 0.0, 0.0]))}

    service.load_database = load
    vectors = {"A": [1, 0, 0], "B": [0, 1, 0], "C": [0, 0, 1]}
    service.embed_paths = lambda label, files: VoiceEmbedding(
        speaker_label=label, model_id=settings.model_id, vector=vectors[label]
    )
    segments = [
        SpeechSegment(
            start=i,
            end=i + 1,
            speaker_label=label,
            text="Доклад",
            audio_path=Path("clip.wav"),
        )
        for i, label in enumerate(["A", "B", "C", "B"])
    ]
    identified, identities, _ = service.identify(SimpleNamespace(segments=segments))
    assert [s.speaker_name for s in identified] == [
        "Иванов Иван",
        "Неизвестный спикер 1",
        "Неизвестный спикер 2",
        "Неизвестный спикер 1",
    ]
    assert len(identities) == 3


def test_diarization_backend_uses_waveform(audio):
    calls = []
    annotation = SimpleNamespace(
        itertracks=lambda **kw: [(SimpleNamespace(start=0, end=4), None, "A")]
    )

    def backend(value, **kwargs):
        calls.append(value)
        return SimpleNamespace(exclusive_speaker_diarization=annotation)

    service = DiarizationService(PipelineConfig.load().diarization, backend)
    assert service.diarize(audio).turns[0].speaker_label == "A"
    assert calls[0]["sample_rate"] == 16000
    assert calls[0]["waveform"].shape == (1, 64000)


def test_qwen_overlap_stays_bounded_and_persists_requests(tmp_path):
    calls = []

    def chat(**kw):
        calls.append(kw["messages"][1]["content"])
        return {"message": {"content": empty_summary().model_dump_json()}}

    source = transcript(" ".join(f"слово{i}" for i in range(100)))
    LLMService(
        QwenSettings(chunk_chars=400, overlap_chars=100), SimpleNamespace(chat=chat)
    ).generate_summary(source, tmp_path)
    assert len(calls) > 1 and all(len(c) <= 400 for c in calls)
    assert list(tmp_path.glob("qwen_*.input.txt")) and list(
        tmp_path.glob("qwen_*.output.json")
    )


def test_asr_json_dates_and_invalid_mutated_contract(tmp_path):
    value = ASRResult(
        audio_file="audio.wav",
        duration=1,
        segments=[ASRSegment(id=0, start=0, end=1, text="Доклад")],
    )
    target = tmp_path / "asr.json"
    value.save_to_json(target)
    assert (
        ASRResult.model_validate_json(target.read_text(encoding="utf-8")).full_text
        == "Доклад"
    )
    value.segments[0].end = -1
    with pytest.raises(ValidationError):
        ASRResult.model_validate(value)
