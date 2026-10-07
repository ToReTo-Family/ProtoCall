"""Contracts for audio, diarization, voice embeddings and DiarizationLM."""

import re
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator

from source.models.asr_models import WordTimestamp


class Contract(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        allow_inf_nan=False,
        str_strip_whitespace=True,
        revalidate_instances="always",
    )


class TimeSpan(Contract):
    start: float = Field(ge=0)
    end: float = Field(ge=0)

    @model_validator(mode="after")
    def interval(self):
        if self.end <= self.start:
            raise ValueError("end must exceed start")
        return self


class AudioInput(Contract):
    path: Path
    duration: float = Field(gt=0)
    sample_rate: int = Field(default=16000, ge=16000, le=16000)
    channels: int = Field(default=1, ge=1, le=1)


class DiarizationTurn(TimeSpan):
    speaker_label: str = Field(min_length=1)


class DiarizationResult(Contract):
    turns: list[DiarizationTurn] = Field(min_length=1)


class SpeechSegment(TimeSpan):
    speaker_label: str = Field(min_length=1)
    text: str = Field(min_length=1)
    audio_path: Path
    timing_source: str = "word"
    words: list[WordTimestamp] = Field(default_factory=list)


class DiarizedSpeech(Contract):
    audio: AudioInput
    segments: list[SpeechSegment] = Field(min_length=1)

    @model_validator(mode="after")
    def timeline(self):
        if any(s.end > self.audio.duration + 0.1 for s in self.segments):
            raise ValueError("segment exceeds audio duration")
        if any(b.start < a.start for a, b in zip(self.segments, self.segments[1:])):
            raise ValueError("segments must be chronological")
        return self


class VoiceEmbedding(Contract):
    speaker_label: str
    model_id: str
    revision: str | None = None
    vector: list[float] = Field(min_length=1)

    @model_validator(mode="after")
    def nonzero(self):
        if sum(v * v for v in self.vector) <= 0:
            raise ValueError("zero embedding")
        return self


class SpeakerIdentity(Contract):
    speaker_label: str
    speaker_id: str | None = None
    speaker_name: str = Field(min_length=1)
    similarity: float = Field(ge=-1, le=1)


class DiarizationLMInput(Contract):
    hypothesis: str = Field(min_length=1)
    speaker_map: dict[int, str]
    words: list[str] = Field(min_length=1)

    @model_validator(mode="after")
    def tagged_text(self):
        pattern = r"<speaker:([1-9]\d*)>"
        if not re.match(pattern, self.hypothesis):
            raise ValueError("hypothesis must begin with a speaker tag")
        tags = re.findall(pattern, self.hypothesis)
        if not tags or any(int(n) not in self.speaker_map for n in tags):
            raise ValueError("unknown speaker tag")
        text = re.sub(pattern, "", self.hypothesis)
        if any(token in text for token in ["<", ">", "[eod]", "-->"]):
            raise ValueError("reserved DiarizationLM token in transcript")
        if text.split() != self.words:
            raise ValueError("hypothesis text differs from source words")
        if any(not part.strip() for part in re.split(pattern, self.hypothesis)[2::2]):
            raise ValueError("empty speaker turn")
        return self

    @property
    def prompt(self):
        return f"<|turn>user\n{self.hypothesis} --> <turn|>\n<|turn>model\n"
