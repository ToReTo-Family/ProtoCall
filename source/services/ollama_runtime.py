"""Shared Ollama server checks and model lifecycle helpers."""

import logging

def create_client(config, *, timeout=None):
    from ollama import Client

    return Client(
        host=config.ollama_host,
        timeout=config.request_timeout if timeout is None else timeout,
    )


def required_models(config):
    names = [config.qwen.model_name]
    if config.diarization_lm.enabled:
        names.insert(0, config.diarization_lm.ollama_model)
    return names


def check_models(client, names):
    available = {m["model"].lower(): m["digest"] for m in client.list()["models"]}
    missing = [name for name in names if name.lower() not in available]
    if missing:
        raise ValueError(
            "Ollama models missing; run on the server: "
            + "; ".join(f"ollama pull {name}" for name in missing)
        )
    return {name: available[name.lower()] for name in names}


def unload_model(client, name):
    """Best-effort release after a stage; preserve the processing result on failure."""
    try:
        client.generate(model=name, prompt="", keep_alive=0, stream=False)
    except Exception:  # noqa: BLE001 - unloading must not invalidate completed work
        logging.getLogger(__name__).warning("Could not unload Ollama model %s", name)
