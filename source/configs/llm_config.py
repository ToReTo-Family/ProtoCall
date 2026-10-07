"""Конфигурация для LLM сервиса (Qwen через Ollama)."""

from dataclasses import dataclass
from pathlib import Path


@dataclass
class LLMConfig:
    """Конфигурация языковой модели."""
    
    # Параметры подключения к Ollama
    ollama_host: str = "http://localhost:11434"
    model_name: str = "qwen3.5:9b"
    
    # Параметры генерации
    temperature: float = 0.3
    top_p: float = 0.9
    max_tokens: int = 4096
    
    # Таймауты
    request_timeout: int = 300  # 5 минут для длинных транскрипций
    
    # Промпты
    summary_prompt_template: str = """Ты - профессиональный помощник для составления протоколов заседаний.
На основе транскрипции создай структурированное саммари.

ТРАНСКРИПЦИЯ:
{transcript}

ТРЕБОВАНИЯ:
1. Выдели ключевые решения (key_decisions)
2. Определи задачи с ответственными (action_items)
3. Перечисли участников (participants)
4. Напиши краткое содержание (summary_text)

ВЕРНИ РЕЗУЛЬТАТ В ФОРМАТЕ JSON:
{{
    "key_decisions": ["решение 1", "решение 2"],
    "action_items": ["задача 1 (ответственный: ФИО)", "задача 2"],
    "participants": ["Иванов И.И.", "Петров П.П."],
    "summary_text": "Краткое содержание заседания..."
}}"""
    
    format_prompt_template: str = """Отформатируй следующую транскрипцию заседания в структурированный вид.

ТРЕБОВАНИЯ:
1. Каждая реплика должна быть в формате: **[Время] ФИО:** Текст реплики
2. Время в формате ЧЧ:ММ:СС
3. Сохрани все реплики без сокращений

ТРАНСКРИПЦИЯ:
{transcript}

ВЕРНИ ОТФОРМАТИРОВАННЫЙ ТЕКСТ."""
    
    # Пути
    output_dir: Path = Path("data/processed/summaries")
    
    def __post_init__(self):
        """Создание директорий при инициализации."""
        self.output_dir.mkdir(parents=True, exist_ok=True)
