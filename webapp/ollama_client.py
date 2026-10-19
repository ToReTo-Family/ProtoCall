"""Use the existing shared Ollama service without changing its model lifetime."""
import time

from webapp.settings import settings


class SharedOllamaClient:
    def __init__(self, timeout=600):
        from ollama import Client
        self.client = Client(host=settings().protocall_ollama_host, timeout=timeout)

    def chat(self, *args, **kwargs):
        kwargs.pop("keep_alive", None)
        return self._request("chat", *args, **kwargs)

    def generate(self, *args, **kwargs):
        # Existing CLI diagnostics invoke unload_model() in finally blocks.
        # Suppress those requests when diagnostics run against the shared service.
        if kwargs.get("keep_alive") == 0 and not kwargs.get("prompt"):
            return {"response": ""}
        kwargs.pop("keep_alive", None)
        return self._request("generate", *args, **kwargs)

    def _request(self, method, *args, **kwargs):
        from webapp.db import session_scope
        from webapp.models import Job
        from webapp.observability import emit
        from webapp.tasks import active_lease
        start = time.perf_counter()
        lease = active_lease.get()
        details = {"method": method, "model": kwargs.get("model")}
        try:
            result = getattr(self.client, method)(*args, **kwargs)
            for key in ("prompt_eval_count", "eval_count", "total_duration", "load_duration", "prompt_eval_duration", "eval_duration"):
                value = result.get(key)
                if isinstance(value, (int, float)):
                    details[key] = value
            details["status"] = "ok"
            return result
        except Exception as exc:
            details.update(status="failed", error_type=type(exc).__name__)
            raise
        finally:
            if lease:
                details["seconds"] = time.perf_counter() - start
                with session_scope() as db:
                    job = db.get(Job, lease[0])
                    if job and job.lease_token == lease[1]:
                        emit(db, "llm", "Запрос к модели завершён", job=job, details=details,
                             level="ERROR" if details.get("status") == "failed" else "INFO")

    def list(self, *args, **kwargs):
        return self.client.list(*args, **kwargs)
