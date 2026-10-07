"""Acoustic turns aligned to ASR words, independent of voice identity."""

import os
from pathlib import Path

from source.models.asr_models import ASRResult, WordTimestamp
from source.models.ml_models import (
    AudioInput,
    DiarizationResult,
    DiarizationTurn,
    DiarizedSpeech,
    SpeechSegment,
)
from source.services.audio_service import extract_clip


class DiarizationService:
    def __init__(self, config, backend=None):
        self.config = config
        self.backend = backend
        self.resolved_revision = None

    def diarize(self, audio: AudioInput) -> DiarizationResult:
        if self.backend is None:
            import torch
            from huggingface_hub import snapshot_download
            from pyannote.audio import Pipeline

            snapshot = snapshot_download(
                self.config.model_id,
                revision=self.config.revision,
                token=os.environ.get("HF_TOKEN"),
            )
            self.resolved_revision = Path(snapshot).name
            self.backend = Pipeline.from_pretrained(
                Path(snapshot) / "config.yaml", token=os.environ.get("HF_TOKEN")
            )
            self.backend.to(torch.device(self.config.device))
        import soundfile as sf
        import torch

        waveform, sr = sf.read(audio.path, dtype="float32", always_2d=True)
        options = {
            k: v
            for k, v in {
                "min_speakers": self.config.min_speakers,
                "max_speakers": self.config.max_speakers,
            }.items()
            if v is not None
        }
        result = self.backend(
            {"waveform": torch.from_numpy(waveform.T.copy()), "sample_rate": sr},
            **options,
        )
        annotation = getattr(result, "exclusive_speaker_diarization", None)
        if annotation is None:
            annotation = getattr(result, "speaker_diarization", result)
        return DiarizationResult(
            turns=[
                DiarizationTurn(start=t.start, end=t.end, speaker_label=str(label))
                for t, _, label in annotation.itertracks(yield_label=True)
            ]
        )

    @staticmethod
    def align(
        asr: ASRResult, turns: DiarizationResult, audio: AudioInput, clips_dir: Path
    ) -> DiarizedSpeech:
        def label_at(start, end):
            return max(
                turns.turns,
                key=lambda t: (
                    max(0, min(end, t.end) - max(start, t.start)),
                    -abs((start + end) / 2 - (t.start + t.end) / 2),
                ),
            ).speaker_label

        groups = []
        for segment in asr.segments:
            usable = [
                w for w in (segment.words or []) if w.word.strip() and w.end > w.start
            ]
            if (
                usable
                and "".join(w.word for w in usable).split() == segment.text.split()
            ):
                units = [(w.start, w.end, w.word, "word") for w in usable]
            else:
                units = [(segment.start, segment.end, segment.text, "segment")]
            for start, end, text, timing in units:
                if not text.strip():
                    continue
                end = min(end, audio.duration)
                label = label_at(start, end)
                if (
                    groups
                    and groups[-1]["speaker_label"] == label
                    and start - groups[-1]["end"] <= 0.5
                ):
                    groups[-1]["end"] = max(end, groups[-1]["end"])
                    groups[-1]["text"] += " " + text.strip()
                    if timing == "word":
                        groups[-1]["words"].append(
                            WordTimestamp(word=text, start=start, end=end)
                        )
                    if timing == "segment":
                        groups[-1]["timing_source"] = timing
                else:
                    groups.append(
                        {
                            "start": start,
                            "end": end,
                            "text": text.strip(),
                            "speaker_label": label,
                            "timing_source": timing,
                            "words": [WordTimestamp(word=text, start=start, end=end)]
                            if timing == "word"
                            else [],
                        }
                    )
        segments = []
        for i, group in enumerate(groups):
            path = clips_dir / f"{i:06d}.wav"
            extract_clip(audio, group["start"], group["end"], path)
            segments.append(SpeechSegment(**group, audio_path=path))
        return DiarizedSpeech(audio=audio, segments=segments)
