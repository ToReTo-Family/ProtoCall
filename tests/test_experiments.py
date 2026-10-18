import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from source.evaluation import fact_metrics
from source.models.asr_models import ASRResult, ASRSegment
from source.models.protocall_models import (
    IdentifiedSegment,
    MeetingTranscript,
    ProtocolSummary,
)
from source.scripts.evaluate_meeting import evaluate_run
from source.scripts.experiment import (
    ExperimentOllamaClient,
    calibrate,
    compare,
    fingerprint,
    initialize,
    inside,
    run_experiment,
    save,
    score_trials,
    workspace,
)


def artifacts(root):
    root.mkdir(exist_ok=True)
    save(
        root / "asr.json",
        ASRResult(
            audio_file="a.wav",
            duration=2,
            segments=[ASRSegment(id=0, start=0, end=2, text="wrong")],
        ).model_dump(mode="json"),
    )
    transcript = MeetingTranscript(
        meeting_id="test",
        audio_file="a.wav",
        total_duration=2,
        segments=[
            IdentifiedSegment(
                start_time=0,
                end_time=2,
                speaker_label="A",
                speaker_name="Unknown",
                text="correct",
            )
        ],
    )
    save(root / "transcript.json", transcript.model_dump(mode="json"))
    save(root / "transcript_before_refinement.json", transcript.model_dump(mode="json"))
    save(
        root / "diarization.json",
        {"turns": [{"start": 0, "end": 2, "speaker_label": "A"}]},
    )
    summary = ProtocolSummary(
        key_decisions=[],
        decision_evidence=[],
        action_items=[],
        participants=[],
        summary_text="",
        agenda=[],
        discussed_topics=[],
    )
    save(root / "summary.json", summary.model_dump(mode="json"))
    save(
        root / "manifest.json",
        {
            "total_seconds": 4,
            "audio_duration": 2,
            "stages": {"asr": {"seconds": 1}},
            "config": {"speaker": {"speaker_similarity_threshold": 0.75}},
        },
    )


def test_raw_asr_is_not_refined_transcript(tmp_path):
    artifacts(tmp_path)
    report = evaluate_run(
        tmp_path,
        {
            "text": "correct",
            "turns": [{"start": 0, "end": 2, "speaker_label": "person"}],
        },
    )
    assert report["asr"]["wer"] == 1
    assert report["transcript_after_refinement"]["wer"] == 0
    assert report["diarization_aligned_before"]["der"] == 0
    assert report["performance"]["real_time_factor"] == 2
    assert report["performance"]["stage_real_time_factors"]["asr"] == 0.5
    assert not (tmp_path / "evaluation.json").exists()


def test_missing_reference_does_not_invent_quality(tmp_path):
    artifacts(tmp_path)
    report = evaluate_run(tmp_path, {})
    assert "asr" not in report and "diarization_after" not in report
    assert report["reference_fields"] == []


def test_init_isolated_and_never_overwrites(tmp_path):
    root = tmp_path / "lab"
    initialize(root, Path("pipeline.yaml"))
    assert workspace(root) == root.resolve()
    from source.configs.pipeline_config import PipelineConfig

    config = PipelineConfig.load(root / "pipeline.yaml")
    assert config.output_dir.is_relative_to(root)
    assert config.speaker.cache_dir.is_relative_to(root)
    with pytest.raises(ValueError, match="never replaced"):
        initialize(root, Path("pipeline.yaml"))


def test_workspace_path_escape_is_rejected(tmp_path):
    with pytest.raises(ValueError):
        inside(tmp_path, "../production.json")
    with pytest.raises(ValueError):
        workspace(tmp_path)


def test_pair_trials_include_genuine_impostor_and_unknown():
    scores = [
        {
            "speaker_label": "A",
            "candidates": [
                {"speaker_id": "1", "similarity": 0.9},
                {"speaker_id": "2", "similarity": 0.2},
            ],
        },
        {"speaker_label": "B", "candidates": [{"speaker_id": "1", "similarity": 0.3}]},
    ]
    trials = score_trials({"identities": {"A": "1", "B": None}}, scores)
    assert [t["same_speaker"] for t in trials] == [True, False, False]
    with pytest.raises(ValueError):
        score_trials({"identities": {"C": "1"}}, scores)


def test_no_threshold_selection_on_test_split(tmp_path):
    run = tmp_path / "runs" / "test"
    save(run / "experiment.json", {"split": "test"})
    with pytest.raises(ValueError, match="test split"):
        calibrate(tmp_path, "test")


def test_calibration_reports_current_and_does_not_change_config(tmp_path):
    run = tmp_path / "runs" / "validation"
    save(
        run / "experiment.json",
        {
            "split": "validation",
            "config": {"speaker": {"speaker_similarity_threshold": 0.75}},
        },
    )
    save(
        run / "calibration_trials.json",
        [
            {"similarity": 0.9, "same_speaker": True},
            {"similarity": 0.8, "same_speaker": False},
        ],
    )
    calibrate(tmp_path, "validation")
    report = json.loads(
        (tmp_path / "reports" / "validation-calibration.json").read_text()
    )
    assert report["current"]["false_accept_rate"] == 1
    assert report["selected"]["false_accept_rate"] == 0
    assert (
        json.loads((run / "experiment.json").read_text())["config"]["speaker"][
            "speaker_similarity_threshold"
        ]
        == 0.75
    )


def test_shared_ollama_model_lifecycle_is_preserved():
    calls = []
    wrapper = object.__new__(ExperimentOllamaClient)
    wrapper.client = SimpleNamespace(
        chat=lambda **kw: calls.append(kw), generate=lambda **kw: calls.append(kw)
    )
    wrapper.chat(model="test", keep_alive="5m")
    wrapper.generate(model="test", prompt="", keep_alive=0)
    assert calls == [{"model": "test"}]


def test_fact_f1_is_exact_not_semantic():
    assert fact_metrics(["Do A", "Do B"], ["do a", "do c"])["f1"] == 0.5
    assert fact_metrics([], [])["f1"] is None


def test_comparison_preserves_record_metrics(tmp_path):
    run = tmp_path / "runs" / "a"
    save(
        run / "experiment.json",
        {
            "split": "validation",
            "config": {},
            "status": "completed",
            "records": [{"id": "x", "status": "completed"}],
        },
    )
    save(run / "x" / "evaluation.json", {"asr": {"wer": 0.2}})
    compare(tmp_path, ["a"])
    report = json.loads(
        next((tmp_path / "reports").glob("comparison-*.json")).read_text()
    )
    assert report[0]["records"][0]["metrics"]["asr"]["wer"] == 0.2


@pytest.mark.parametrize("fail", [False, True])
def test_experiment_run_keeps_inputs_and_records_failures(tmp_path, monkeypatch, fail):
    root = tmp_path / "lab"
    initialize(root, Path("pipeline.yaml"))
    (root / "audio" / "a.wav").write_bytes(b"test fixture; models are mocked")
    save(root / "references" / "a.json", {"text": "correct"})
    save(
        root / "dataset.json",
        [
            {
                "id": "a",
                "audio": "audio/a.wav",
                "reference": "references/a.json",
                "split": "validation",
            }
        ],
    )
    original = fingerprint(root / "pipeline.yaml")

    class FakePipeline:
        def __init__(self, config, **kwargs):
            assert config.output_dir.is_relative_to(root / "runs")
            assert kwargs["speaker_service"].root == root

        def process_meeting(self, audio, date, number, **kwargs):
            folder = kwargs["run_directory"]
            assert kwargs["draft_only"] is True
            if fail:
                raise RuntimeError("ASR unavailable")
            artifacts(folder)
            save(folder / "speaker_scores.json", [])

    monkeypatch.setattr(
        "source.services.pipeline_service.PipelineService", FakePipeline
    )
    monkeypatch.setattr(
        "source.scripts.experiment.ExperimentOllamaClient", lambda config: None
    )
    if fail:
        with pytest.raises(RuntimeError, match="ASR unavailable"):
            run_experiment(root, "pipeline.yaml", "validation")
    else:
        run_experiment(root, "pipeline.yaml", "validation")
    manifest = json.loads(next((root / "runs").glob("*/experiment.json")).read_text())
    assert manifest["status"] == ("failed" if fail else "completed")
    assert manifest["records"][0]["status"] == manifest["status"]
    assert fingerprint(root / "pipeline.yaml") == original
    assert not list(root.rglob("*.db"))
