"""Model-card prompt adapter and transcript-preserving speaker transfer."""

import json
import re

from pydantic import ValidationError

from source.models.asr_models import WordTimestamp
from source.models.ml_models import DiarizationLMInput
from source.models.protocall_models import IdentifiedSegment, MeetingTranscript
from source.services.pipeline_errors import PipelineFormatError

TAG = re.compile(r"<speaker:([1-9]\d*)>")


def clean_completion(text: str) -> str:
    """Remove only terminal transport markers and an enclosing code fence."""
    text = text.strip()
    if text.startswith("```") and text.endswith("```"):
        lines = text.splitlines()
        if len(lines) >= 3 and re.fullmatch(r"```(?:text|xml)?", lines[0]):
            text = "\n".join(lines[1:-1]).strip()
    return re.sub(r"\s*(?:\[eod\]|<turn\|>)\s*$", "", text).strip()


def parse_tagged(text: str, mapping: dict[int, str]):
    text = clean_completion(text)
    if not TAG.match(text):
        raise ValueError("Missing initial speaker tag")
    words, labels = [], []
    matches = list(TAG.finditer(text))
    for i, match in enumerate(matches):
        number = int(match.group(1))
        if number not in mapping:
            raise ValueError(f"Unknown speaker ID {number} at offset {match.start()}")
        content = text[
            match.end() : matches[i + 1].start() if i + 1 < len(matches) else len(text)
        ].strip()
        if not content:
            raise ValueError(f"Empty speaker turn at offset {match.start()}")
        if any(token in content for token in ["<", ">", "[eod]", "-->"]):
            raise ValueError(f"Invalid marker in speaker turn at offset {match.start()}")
        turn_words = content.split()
        words.extend(turn_words)
        labels.extend([mapping[number]] * len(turn_words))
    return words, labels


class DiarizationLMService:
    def __init__(self, config, client, transfer=None):
        self.config = config
        self.client = client
        self.transfer = transfer

    def prepare(self, transcript):
        transcript = MeetingTranscript.model_validate(transcript.model_dump())
        labels = list(dict.fromkeys(s.speaker_label for s in transcript.segments))
        if any(not label for label in labels):
            raise PipelineFormatError(
                "diarization_lm_input", "Missing acoustic speaker label"
            )
        mapping = {i + 1: label for i, label in enumerate(labels)}
        reverse = {label: number for number, label in mapping.items()}
        records, parts, batches = [], [], []
        chars = 0
        # Split even very long monologues, carrying the global speaker mapping.
        for segment in transcript.segments:
            words = segment.text.split()
            timed_words = segment.words
            exact = (
                len(timed_words) == len(words)
                and [w.word.strip() for w in timed_words] == words
            )
            for i, word in enumerate(words):
                part = f"<speaker:{reverse[segment.speaker_label]}> {word}"
                if chars + len(part) + 1 > self.config.chunk_chars and parts:
                    batches.append((self._input(parts, mapping), records))
                    records, parts, chars = [], [], 0
                if len(part) > self.config.chunk_chars:
                    raise PipelineFormatError(
                        "diarization_lm_input", "Word exceeds chunk limit"
                    )
                start = (
                    timed_words[i].start
                    if exact
                    else segment.start_time + segment.duration * i / len(words)
                )
                end = (
                    timed_words[i].end
                    if exact
                    else segment.start_time + segment.duration * (i + 1) / len(words)
                )
                records.append(
                    (word, segment, start, end, "word" if exact else "estimated")
                )
                parts.append(part)
                chars += len(part) + 1
        if parts:
            batches.append((self._input(parts, mapping), records))
        return batches

    @staticmethod
    def _input(parts, mapping):
        # Collapse redundant tags without changing words or their order.
        hypothesis = " ".join(parts)
        words, labels = parse_tagged(hypothesis, mapping)
        reverse = {v: k for k, v in mapping.items()}
        output, previous = [], None
        for word, label in zip(words, labels):
            if label != previous:
                output.append(f"<speaker:{reverse[label]}>")
            output.append(word)
            previous = label
        try:
            return DiarizationLMInput(
                hypothesis=" ".join(output), speaker_map=mapping, words=words
            )
        except ValidationError as exc:
            raise PipelineFormatError("diarization_lm_input", str(exc)) from exc

    def refine(
        self, transcript: MeetingTranscript, artifact_dir=None
    ) -> MeetingTranscript:
        # All batches validated before the first inference request.
        try:
            batches = self.prepare(transcript)
        except (ValueError, ValidationError) as exc:
            raise PipelineFormatError("diarization_lm_input", str(exc)) from exc
        transfer = self.transfer
        if transfer is None:
            from diarizationlm.utils import transfer_llm_completion

            transfer = transfer_llm_completion
        identities = {s.speaker_label: s for s in transcript.segments}
        refined = []
        for index, (request, records) in enumerate(batches):
            if artifact_dir:
                (artifact_dir / f"diarization_lm_input_{index:04d}.json").write_text(
                    request.model_dump_json(indent=2), encoding="utf-8"
                )
            response = self.client.generate(
                model=self.config.ollama_model,
                prompt=request.prompt,
                raw=True,
                stream=False,
                keep_alive=self.config.keep_alive,
                options={
                    "temperature": 0,
                    "num_predict": self.config.max_tokens,
                    "num_ctx": self.config.num_ctx,
                    "stop": [" [eod]", "<turn|>"],
                },
            )
            raw_completion = response["response"]
            completion = clean_completion(raw_completion)
            if artifact_dir:
                (artifact_dir / f"diarization_lm_output_{index:04d}.txt").write_text(
                    raw_completion, encoding="utf-8"
                )
                metadata = {key: response[key] for key in (
                    "done", "done_reason", "eval_count", "prompt_eval_count"
                ) if key in response}
                (artifact_dir / f"diarization_lm_response_{index:04d}.json").write_text(
                    json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8"
                )
            try:
                if response.get("done_reason") == "length":
                    raise ValueError("Model response truncated by token limit")
                parse_tagged(completion, request.speaker_map)
                transferred = transfer(completion, request.hypothesis)
                words, labels = parse_tagged(transferred, request.speaker_map)
                if words != request.words:
                    raise ValueError("Speaker transfer changed source words")
            except (ValueError, AssertionError) as exc:
                raise PipelineFormatError("diarization_lm_output", f"Batch {index}: {exc}") from exc
            for (word, original, start, end, timing), label in zip(records, labels):
                identity = identities[label]
                if (
                    refined
                    and refined[-1].speaker_label == label
                    and start - refined[-1].end_time <= 0.5
                ):
                    refined[-1].text += " " + word
                    refined[-1].end_time = max(end, refined[-1].end_time)
                    refined[-1].words.append(
                        WordTimestamp(word=word, start=start, end=end)
                    )
                    if timing == "estimated":
                        refined[-1].timing_source = timing
                else:
                    refined.append(
                        IdentifiedSegment(
                            start_time=start,
                            end_time=end,
                            text=word,
                            speaker_label=label,
                            speaker_id=identity.speaker_id,
                            speaker_name=identity.speaker_name,
                            confidence=identity.confidence,
                            words=[WordTimestamp(word=word, start=start, end=end)],
                            timing_source=timing,
                        )
                    )
        data = transcript.model_dump()
        data["segments"] = [s.model_dump() for s in refined]
        return MeetingTranscript.model_validate(data)
