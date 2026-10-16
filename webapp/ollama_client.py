"""Use the existing shared Ollama service without changing its model lifetime."""
from webapp.settings import settings


class SharedOllamaClient:
    def __init__(self, timeout=600):
        from ollama import Client
        self.client = Client(host=settings().protocall_ollama_host, timeout=timeout)

    def chat(self, *args, **kwargs):
        kwargs.pop("keep_alive", None)
        return self.client.chat(*args, **kwargs)

    def generate(self, *args, **kwargs):
        # Existing CLI diagnostics invoke unload_model() in finally blocks.
        # Suppress those requests when diagnostics run against the shared service.
        if kwargs.get("keep_alive") == 0 and not kwargs.get("prompt"):
            return {"response": ""}
        kwargs.pop("keep_alive", None)
        return self.client.generate(*args, **kwargs)

    def list(self, *args, **kwargs):
        return self.client.list(*args, **kwargs)
