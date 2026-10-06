"""Сервис работы с языковой моделью (Qwen через Ollama)."""

import logging
import json
from typing import Optional
from ollama import Client
from source.configs.llm_config import LLMConfig
from source.models.protocol_models import ProtocolSummary

logger = logging.getLogger(__name__)


class LLMService:
    """Сервис для генерации саммари и форматирования через LLM."""
    
    def __init__(self, config: Optional[LLMConfig] = None):
        """
        Инициализация LLM сервиса.
        
        Args:
            config: Конфигурация LLM.
        """
        self.config = config or LLMConfig()
        self.client = Client(host=self.config.ollama_host)
        self._check_connection()
    
    def _check_connection(self) -> None:
        """Проверка подключения к Ollama."""
        try:
            self.client.list()
            logger.info(f"Подключение к Ollama успешно: {self.config.ollama_host}")
        except Exception as e:
            logger.error(f"Не удалось подключиться к Ollama: {e}")
            raise ConnectionError(f"Ollama недоступен: {e}")
    
    def generate_summary(self, transcript_text: str) -> ProtocolSummary:
        """
        Генерация саммари протокола.
        
        Args:
            transcript_text: Текст транскрипции.
            
        Returns:
            ProtocolSummary с результатами.
        """
        logger.info("Генерация саммари через LLM...")
        
        prompt = self.config.summary_prompt_template.format(
            transcript=transcript_text
        )
        
        try:
            response = self.client.chat(
                model=self.config.model_name,
                messages=[{'role': 'user', 'content': prompt}],
                options={
                    'temperature': self.config.temperature,
                    'top_p': self.config.top_p,
                    'num_predict': self.config.max_tokens
                },
                format='json'
            )
            
            summary_data = json.loads(response['message']['content'])
            summary = ProtocolSummary(**summary_data)
            
            logger.info(f"Саммари сгенерировано. Решений: {summary.decisions_count}, "
                       f"Задач: {summary.action_items_count}")
            
            return summary
            
        except json.JSONDecodeError as e:
            logger.error(f"Ошибка парсинга JSON ответа LLM: {e}")
            logger.error(f"Полученный ответ: {response['message']['content']}")
            raise
        except Exception as e:
            logger.error(f"Ошибка генерации саммари: {e}")
            raise
    
    def format_transcript(self, transcript_text: str) -> str:
        """
        Форматирование транскрипции в читаемый вид.
        
        Args:
            transcript_text: Текст транскрипции.
            
        Returns:
            Отформатированный текст.
        """
        logger.info("Форматирование транскрипции через LLM...")
        
        prompt = self.config.format_prompt_template.format(
            transcript=transcript_text
        )
        
        try:
            response = self.client.chat(
                model=self.config.model_name,
                messages=[{'role': 'user', 'content': prompt}],
                options={
                    'temperature': self.config.temperature,
                    'top_p': self.config.top_p,
                    'num_predict': self.config.max_tokens
                }
            )
            
            formatted_text = response['message']['content']
            logger.info("Транскрипция отформатирована")
            
            return formatted_text
            
        except Exception as e:
            logger.error(f"Ошибка форматирования: {e}")
            raise
    
    def extract_participants(self, transcript_text: str) -> list:
        """
        Извлечение списка участников из транскрипции.
        
        Args:
            transcript_text: Текст транскрипции.
            
        Returns:
            Список участников.
        """
        prompt = f"""Извлеки список всех участников заседания из транскрипции.
Верни только список имен в формате JSON массива.

Транскрипция:
{transcript_text}

Формат ответа: ["Иванов И.И.", "Петров П.П.", ...]"""
        
        try:
            response = self.client.chat(
                model=self.config.model_name,
                messages=[{'role': 'user', 'content': prompt}],
                format='json'
            )
            
            participants = json.loads(response['message']['content'])
            return participants
            
        except Exception as e:
            logger.error(f"Ошибка извлечения участников: {e}")
            return []
    
    def save_summary(self, summary: ProtocolSummary, output_path: Path) -> None:
        """
        Сохранение саммари в JSON файл.
        
        Args:
            summary: Саммари протокола.
            output_path: Путь для сохранения.
        """
        with open(output_path, 'w', encoding='utf-8') as f:
            json.dump(summary.model_dump(), f, ensure_ascii=False, indent=2)
        
        logger.info(f"Саммари сохранено: {output_path}")