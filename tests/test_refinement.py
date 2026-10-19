"""Optional refinement must preserve completed work and worker control flow."""
import json
import wave
from types import SimpleNamespace

import pytest

from source.configs.pipeline_config import PipelineConfig
from source.models.asr_models import ASRResult, ASRSegment
from source.models.ml_models import (
    AudioInput,
    DiarizationResult,
    DiarizationTurn,
    SpeakerIdentity,
)
from source.models.protocall_models import (
    IdentifiedSegment,
    MeetingTranscript,
    ProtocolSummary,
)
from source.services.diarization_lm_service import DiarizationLMService, parse_tagged
from source.services.pipeline_errors import (
    PipelineError,
    PipelineFormatError,
)
from source.services.pipeline_service import PipelineService


@pytest.fixture
def pipeline(tmp_path):
    cfg = PipelineConfig.load()
    cfg.release_python_models = False
    cfg.output_dir = tmp_path / "runs"
    audio = tmp_path / "input.wav"
    with wave.open(str(audio), "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        stream.writeframes(b"\x00\x00" * 64000)
    identity = SpeakerIdentity(speaker_label="A", speaker_name="Alice", similarity=0)
    def identify(speech):
        return ([IdentifiedSegment(start_time=0, end_time=4, speaker_label="A", speaker_name="Alice", text="First second")], [identity], [])
    summary = ProtocolSummary(key_decisions=[], decision_evidence=[], action_items=[], participants=[],
                              summary_text="Summary", agenda=[], discussed_topics=[])
    service = PipelineService(cfg,
        audio_preparer=lambda *_: AudioInput(path=audio, duration=4),
        asr_service=SimpleNamespace(transcribe_audio=lambda _: ASRResult(audio_file=str(audio), duration=4,
            segments=[ASRSegment(id=0, start=0, end=4, text="First second")])),
        diarization_service=SimpleNamespace(diarize=lambda _: DiarizationResult(turns=[DiarizationTurn(start=0, end=4, speaker_label="A")])),
        speaker_service=SimpleNamespace(identify=identify), refinement_service=SimpleNamespace(refine=lambda t, _: t),
        llm_service=SimpleNamespace(generate_summary=lambda *_args, **_kw: summary))
    def run(**kw):
        output = service.process_meeting(audio, "19.10.2026", "1", draft_only=True, **kw)
        manifest = json.loads((output.parent / "manifest.json").read_text(encoding="utf-8"))
        result = json.loads(output.read_text(encoding="utf-8"))
        return output, manifest, result
    return service, run


@pytest.mark.parametrize("error", [PipelineFormatError("diarization_lm_output", "Empty turn"), TimeoutError(), ConnectionError()])
def test_refinement_failure_continues_with_whole_original(pipeline, error):
    service, run = pipeline
    def broken(value, _):
        value.segments[0].text = "Mutated partial result"
        raise error
    service.refinement_service.refine = broken
    finished = []
    output, manifest, result = run(stage_finished_callback=lambda name, state: finished.append((name, state)))
    assert result["transcript"]["segments"][0]["text"] == "First second"
    assert manifest["status"] == "draft_ready"
    assert manifest["stages"]["diarization_lm"]["status"] == "fallback"
    assert manifest["stages"]["qwen"]["status"] == "ok"
    assert dict(finished)["diarization_lm"]["status"] == "fallback"
    assert (output.parent / "diarization_lm_error.json").is_file()


def test_disabled_refinement_never_checks_or_calls_model(pipeline):
    service, run = pipeline
    service.config.diarization_lm.enabled = False
    service.refinement_service = None
    service.ollama_client = SimpleNamespace(list=lambda: pytest.fail("Disabled model was checked"))
    finished = []
    _, manifest, _ = run(stage_finished_callback=lambda name, state: finished.append((name, state)))
    assert manifest["stages"]["diarization_lm"]["status"] == "skipped"
    assert dict(finished)["diarization_lm"]["status"] == "skipped"


def test_missing_optional_model_does_not_block_asr_or_qwen(pipeline):
    service, run = pipeline
    service.refinement_service = None
    service.ollama_client = SimpleNamespace(list=lambda: {"models": []}, generate=lambda **kw: pytest.fail("Missing model invoked"))
    _, manifest, _ = run()
    assert manifest["stages"]["preflight"]["status"] == "ok"
    assert manifest["stages"]["diarization_lm"]["status"] == "fallback"
    assert manifest["stages"]["qwen"]["status"] == "ok"


def test_required_qwen_model_still_fails_preflight(pipeline):
    service, run = pipeline
    service.llm_service = None
    service.ollama_client = SimpleNamespace(list=lambda: {"models": []})
    with pytest.raises(PipelineError, match="preflight"):
        run()


@pytest.mark.parametrize("invalid", ["words", "label"])
def test_invalid_refinement_cannot_modify_source(pipeline, invalid):
    service, run = pipeline
    def malformed(value, _):
        if invalid == "words":
            value.segments[0].text = "Invented words"
        else:
            value.segments[0].speaker_label = "unknown"
        return value
    service.refinement_service.refine = malformed
    _, manifest, result = run()
    assert manifest["stages"]["diarization_lm"]["status"] == "fallback"
    assert result["transcript"]["segments"][0]["text"] == "First second"
    assert result["transcript"]["segments"][0]["speaker_label"] == "A"


def test_cancellation_and_lease_loss_do_not_become_fallback(pipeline):
    from webapp.tasks import Cancelled, LeaseLost
    service, run = pipeline
    for exception in (Cancelled, LeaseLost):
        def interrupted(*_args, exception_type=exception):
            raise exception_type()
        service.refinement_service.refine = interrupted
        with pytest.raises(exception):
            run()


def test_unexpected_programming_error_is_not_hidden(pipeline):
    service, run = pipeline
    def broken(*_args):
        raise RuntimeError("Implementation bug")
    service.refinement_service.refine = broken
    with pytest.raises(PipelineError, match="diarization_lm"):
        run()


def test_compare_reuses_baseline_and_preserves_fallback_on_resume(pipeline, tmp_path):
    service, run = pipeline
    original, _, _ = run(run_directory=tmp_path / "original")
    service.config.diarization_lm.enabled = False
    def no_acoustics(*_args):
        pytest.fail("Comparison repeated acoustic processing")
    service.audio_preparer = no_acoustics
    service.asr_service.transcribe_audio = no_acoustics
    service.speaker_service.identify = no_acoustics
    new, manifest, result = run(run_directory=tmp_path / "comparison", baseline_directory=original.parent)
    assert manifest["baseline_run"] == "original"
    assert manifest["stages"]["diarization_lm"]["status"] == "skipped"
    assert "asr" not in manifest["stages"]
    assert result["transcript"]["segments"][0]["text"] == "First second"
    assert new != original
    # A saved fallback checkpoint must remain a warning when resumed.
    service.config.diarization_lm.enabled = True
    service.refinement_service.refine = lambda *_: (_ for _ in ()).throw(TimeoutError())
    _, failed_manifest, _ = run(run_directory=tmp_path / "fallback", baseline_directory=original.parent)
    assert failed_manifest["stages"]["diarization_lm"]["status"] == "fallback"
    _, resumed, _ = run(run_directory=tmp_path / "fallback", baseline_directory=original.parent)
    assert resumed["stages"]["diarization_lm"]["status"] == "fallback"
    source_manifest = json.loads((original.parent / "manifest.json").read_text())
    source_manifest["audio_sha256"] = "wrong-audio-hash"
    (original.parent / "manifest.json").write_text(json.dumps(source_manifest))
    with pytest.raises(PipelineError, match="different input audio"):
        run(baseline_directory=original.parent)


@pytest.mark.parametrize("response", ["<speaker:1>", "<speaker:1> first <speaker:1>", "<speaker:2> first", "<speaker:1> first <speaker:", "<speaker:1> first [eod] garbage"])
def test_bad_responses_are_rejected_with_diagnostics(response):
    with pytest.raises(ValueError):
        parse_tagged(response, {1: "A"})


def test_terminal_markers_and_code_fence_are_safe_to_remove():
    assert parse_tagged("```xml\n<speaker:1> first\n```", {1: "A"}) == (["first"], ["A"])
    assert parse_tagged("<speaker:1> first[eod]", {1: "A"}) == (["first"], ["A"])


def test_raw_response_saved_even_when_truncated(tmp_path):
    transcript = MeetingTranscript(meeting_id="test", audio_file="test.wav", total_duration=4,
        segments=[IdentifiedSegment(start_time=0, end_time=4, speaker_label="A", speaker_name="Alice", text="First second")])
    raw = "<speaker:1> First"
    service = DiarizationLMService(PipelineConfig.load().diarization_lm,
        SimpleNamespace(generate=lambda **kw: {"response": raw, "done_reason": "length"}), transfer=lambda a, b: a)
    with pytest.raises(PipelineFormatError, match="Batch 0: Model response truncated"):
        service.refine(transcript, tmp_path)
    assert (tmp_path / "diarization_lm_output_0000.txt").read_text() == raw
    assert json.loads((tmp_path / "diarization_lm_response_0000.json").read_text())["done_reason"] == "length"
