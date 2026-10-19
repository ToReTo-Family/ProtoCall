"""Freeze model settings at enqueue time; defaults affect only future runs."""
from source.configs.pipeline_config import PipelineConfig
from webapp.models import ApplicationSetting
from webapp.settings import settings


def default_options(db):
    row = db.get(ApplicationSetting, "processing")
    if row:
        return row.value
    return {"diarization_lm_enabled": PipelineConfig.load(settings().pipeline_config).diarization_lm.enabled}


def pipeline_snapshot(db, options=None):
    config = PipelineConfig.load(settings().pipeline_config)
    config.diarization_lm.enabled = (options or default_options(db))["diarization_lm_enabled"]
    return config.model_dump(mode="json")
