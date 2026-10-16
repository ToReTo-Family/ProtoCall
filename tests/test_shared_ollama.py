"""The web integration must respect the shared server's existing model lifetime."""
from types import SimpleNamespace


def test_shared_client_omits_keep_alive_and_suppresses_unload(monkeypatch):
    import ollama
    from webapp.ollama_client import SharedOllamaClient
    calls = []
    monkeypatch.setattr(ollama, 'Client', lambda **kwargs: SimpleNamespace(
        chat=lambda **values: calls.append(('chat', values)) or {'message': {'content': 'ok'}},
        generate=lambda **values: calls.append(('generate', values)) or {'response': 'ok'},
        list=lambda: {'models': []},
    ))
    client = SharedOllamaClient()
    client.chat(model='qwen3.5:9b', messages=[], keep_alive='5m')
    client.generate(model='diarization', prompt='words', keep_alive=-1)
    assert client.generate(model='qwen3.5:9b', prompt='', keep_alive=0) == {'response': ''}
    assert len(calls) == 2
    assert all('keep_alive' not in values for _, values in calls)
    assert client.list() == {'models': []}


def test_pipeline_accepts_shared_client_without_changing_cli_default():
    from source.services.pipeline_service import PipelineService
    injected = object()
    pipeline = PipelineService(config=SimpleNamespace(), ollama_client=injected)
    assert pipeline.ollama_client is injected
    assert PipelineService(config=SimpleNamespace()).ollama_client is None
