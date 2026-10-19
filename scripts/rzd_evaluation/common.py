"""Local artifacts, bounded paths and audio I/O for the standalone experiment."""
import csv
import hashlib
import json
import logging
import math
import re
import sqlite3
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOG = logging.getLogger("rzd_evaluation")


def save_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    temporary.replace(path)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save_csv(path, rows, fields=None):
    rows = list(rows)
    fields = fields or list(dict.fromkeys(key for row in rows for key in row))
    with Path(path).open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else value
                             for key, value in row.items()})


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def child(root, *parts):
    root = Path(root).resolve()
    target = root.joinpath(*parts).resolve()
    if target == root or not target.is_relative_to(root):
        raise ValueError("Path outside configured root")
    return target


def normalized_text(text):
    return " ".join(re.findall(r"\w+", text.lower().replace("ё", "е"), flags=re.UNICODE))


def speaker_key(text):
    return re.sub(r"\s+", "", text).casefold()


def wave_info(path):
    with wave.open(str(path), "rb") as stream:
        return {"seconds": stream.getnframes() / stream.getframerate(), "rate": stream.getframerate(),
                "channels": stream.getnchannels(), "width": stream.getsampwidth(), "frames": stream.getnframes()}


def read_audio(path, start=0, end=None, rate=16000):
    import numpy as np
    import soundfile as sf
    from scipy.signal import resample_poly
    with sf.SoundFile(path) as stream:
        source_rate = stream.samplerate
        stream.seek(max(0, round(start * source_rate)))
        count = -1 if end is None else max(0, round(end * source_rate) - stream.tell())
        audio = stream.read(count, dtype="float32", always_2d=True).mean(axis=1)
    if source_rate != rate:
        divisor = math.gcd(source_rate, rate)
        audio = resample_poly(audio, rate // divisor, source_rate // divisor)
    if not len(audio) or not np.isfinite(audio).all():
        raise ValueError(f"Empty or invalid audio: {path}")
    return audio


def load_database(path, *, allow_renamed=False):
    """Read SQLite including committed WAL data; never initialize or edit it."""
    path = Path(path).resolve()
    connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        speakers = [dict(row) for row in connection.execute("SELECT id, employee_id, full_name FROM speakers ORDER BY id")]
        samples = [dict(row) for row in connection.execute(
            "SELECT id, speaker_id, file_path, duration_sec, sample_rate, is_active FROM voice_samples ORDER BY id")]
    finally:
        connection.close()
    for sample in samples:
        expected = child(path.parent, sample["file_path"])
        resolved = expected
        resolution = "exact"
        candidates = []
        if not expected.is_file():
            candidates = sorted(p for p in expected.parent.glob(expected.stem + "_*" + expected.suffix)
                                if re.fullmatch(re.escape(expected.stem) + r"_\d+" + re.escape(expected.suffix), p.name))
            resolution = "missing"
            if allow_renamed and len(candidates) == 1:
                resolved, resolution = candidates[0], "unique_renamed_candidate"
        sample.update(expected_path=str(expected), resolved_path=str(resolved), resolution=resolution,
                      exists=resolved.is_file(), candidates=[str(p) for p in candidates])
        if sample["exists"]:
            sample.update(audio=wave_info(resolved), sha256=sha256(resolved))
    return {"path": str(path), "speakers": speakers, "samples": samples,
            "renamed_resolution_enabled": allow_renamed}
