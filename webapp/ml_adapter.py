"""Immutable, access-scoped speaker snapshot adapter for the existing ML service."""
import gc
import hashlib
import json

from webapp.settings import settings


class SnapshotIdentifier:
    def __init__(self, config, snapshot):
        self.config, self.snapshot = config, snapshot

    def identify(self, speech):
        from source.models.ml_models import VoiceEmbedding
        from source.services.speaker_identification_service import SpeakerIdentificationService, normalize
        snapshot = self.snapshot
        class Identifier(SpeakerIdentificationService):
            def load_database(service):
                service.config.cache_dir.mkdir(parents=True, exist_ok=True)
                for speaker in snapshot.get("speakers", []):
                    if not speaker["samples"]:
                        continue
                    root = settings().data_root.resolve()
                    paths = [(root / item["path"]).resolve() for item in speaker["samples"]]
                    if any(not path.is_relative_to(root) for path in paths):
                        raise ValueError("Invalid sample storage path")
                    key = hashlib.sha256(json.dumps({"samples": speaker["samples"], "config": service.config.model_dump(mode="json")}, sort_keys=True).encode()).hexdigest()
                    cache = service.config.cache_dir / f"{speaker['id']}_{key}.json"
                    if cache.is_file() and service.config.revision:
                        embedding = VoiceEmbedding.model_validate_json(cache.read_text(encoding="utf-8"))
                    else:
                        embedding = service.embed_paths(speaker["id"], paths)
                        cache.write_text(embedding.model_dump_json(), encoding="utf-8")
                    service.speaker_embeddings[speaker["id"]] = speaker["name"], normalize(embedding.vector)
        service = Identifier(self.config)
        try:
            return service.identify(speech)
        finally:
            del service
            gc.collect()
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
