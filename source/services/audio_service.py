"""Decode once, then seek in a normalized WAV for subsequent stages."""

from pathlib import Path

import numpy as np
import soundfile as sf

from source.models.ml_models import AudioInput


def prepare_audio(source: Path, target: Path) -> AudioInput:
    from faster_whisper.audio import decode_audio

    if not source.is_file():
        raise FileNotFoundError(source)
    audio = decode_audio(str(source), sampling_rate=16000)
    if len(audio) == 0 or not np.isfinite(audio).all():
        raise ValueError("Empty or non-finite audio")
    target.parent.mkdir(parents=True, exist_ok=True)
    sf.write(target, audio, 16000, subtype="PCM_16")
    return AudioInput(path=target, duration=len(audio) / 16000)


def extract_clip(audio: AudioInput, start: float, end: float, target: Path):
    with sf.SoundFile(audio.path) as stream:
        stream.seek(int(start * audio.sample_rate))
        samples = stream.read(int((end - start) * audio.sample_rate), dtype="float32")
    if not len(samples):
        raise ValueError("Empty speech clip")
    target.parent.mkdir(parents=True, exist_ok=True)
    sf.write(target, samples, audio.sample_rate)


def audio_chunks(path: Path, seconds: float):
    """Bound memory and EmbeddingGemma context; normalize references too."""
    import librosa

    with sf.SoundFile(path) as stream:
        for data in stream.blocks(
            blocksize=max(1, int(seconds * stream.samplerate)),
            dtype="float32",
            always_2d=True,
        ):
            mono = data.mean(axis=1)
            if stream.samplerate != 16000:
                mono = librosa.resample(
                    mono, orig_sr=stream.samplerate, target_sr=16000
                )
            if len(mono):
                yield mono
