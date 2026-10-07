# ProtoCall: запуск на сервере и работа со своими данными

Рабочая копия на компьютере используется для разработки. Следующие команды
предназначены для вашего сервера Ubuntu после получения изменений через GitHub.
Не нужно запускать здесь модели или подключать локальный проект к серверу.

## Архитектура

```mermaid
flowchart LR
  A[Аудио] --> B[PyAV: mono WAV 16 kHz]
  B --> C[faster-whisper: текст и время слов]
  B --> D[pyannote: интервалы говорящих]
  C --> E[Совмещение слов и интервалов]
  D --> E
  E --> F[Python аудиоэнкодер + SQLite: имена]
  F --> G[Ollama DiarizationLM: метки говорящих]
  G --> H[Ollama Qwen: факты в JSON]
  H --> I[docxtpl: протокол Word]
```

Это Python CLI для пакетной обработки. Ollama выполняет текстовые этапы;
faster-whisper, pyannote и аудиоэнкодер работают в Python-процессе. Если Python
запущен на ноутбуке, акустические модели исполняются на ноутбуке, даже при
удалённом Ollama. Для полного ML на сервере запускайте репозиторий там.
Существующий `ml_backend` — отдельная заготовка; его Compose не запускает этот
полный CLI-маршрут. Frontend и HTTP API данного маршрута здесь не реализованы.

## Подходят ли скачанные модели

| Модель | Применение и решение |
| --- | --- |
| `hf.co/mradermacher/DiarizationLM-Gemma-4-E4B-v1-GGUF:Q4_K_M` | Настроена для текстового уточнения меток говорящих |
| `hf.co/unsloth/embeddinggemma-2-GGUF:UD-Q6_K_XL` | Не используется: Ollama принимает текст для эмбеддингов, а нам нужны аудиоэмбеддинги |
| `qwen3.5:9b` | Настроена для структурированного протокола с JSON-схемой и цитатами |
| faster-whisper / `large-v3` | Python-библиотека CTranslate2 для ASR/VAD, вне Ollama |

[Карточка GGUF DiarizationLM](https://huggingface.co/mradermacher/DiarizationLM-Gemma-4-E4B-v1-GGUF)
указывает исходную модель Google и Q4_K_M. В
[статье DiarizationLM](https://arxiv.org/abs/2401.03506) описана постобработка
текста ASR и диаризации; эксперименты опубликованы на Fisher и Callhome English.
Поэтому интерфейс и назначение подходят, но улучшение русских совещаний ещё
нужно измерить. Модель не определяет ФИО из аудио и не заменяет pyannote.
В коде используется raw prompt и официальный speaker transfer, сохраняющий
исходные слова. Для сравнения установите `diarization_lm.enabled: false`.

[Unsloth документирует GGUF для текста и кода](https://unsloth.ai/docs/models/embeddinggemma-2);
для мультимодальности нужен runtime с поддержкой соответствующих энкодеров.
[Ollama `/api/embed`](https://docs.ollama.com/api/embed) принимает текстовые строки.
WAV/base64 или текст расшифровки, переданные строкой, не дают голосовой отпечаток.
Наличие GGUF не гарантирует поддержку архитектуры вашей версией Ollama:
Для текущего приложения эта GGUF-модель не требуется.

Исходная [Google EmbeddingGemma-2](https://huggingface.co/google/embeddinggemma-2)
поддерживает аудио mono 16 kHz в Python, но предназначена для семантических
представлений и поиска. В карточке нет подтверждённых результатов speaker
verification. Она сохранена в основном YAML как аудиоэнкодер через Python-библиотеку SentenceTransformers по вашему выбору.
Применимость именно для идентификации сотрудников нужно измерить: специализированная
[SpeechBrain ECAPA-TDNN](https://huggingface.co/speechbrain/spkrec-ecapa-voxceleb)
может служить будущим ориентиром для сравнения; в этом коде используется только
`google/embeddinggemma-2`. Веса скачиваются через Hugging Face и загружаются
SentenceTransformers с аудиоэнкодером (`vision_config: None`). Это не GGUF и
не запрос к Ollama. Аудио передаётся как массив mono 16 kHz; выход нормируется,
векторы усредняются с весами по длительности и сравниваются cosine similarity
с эталонами сотрудников. Порог 0.75 предварительный, требует калибровки.

## Установка и первая проверка

На Ubuntu клонируйте репозиторий из GitHub, перейдите в его корень. Требуются Python 3.11–3.14, uv, Ollama и
доступ к Hugging Face для первой загрузки Python-весов:

```sh
uv sync --extra ml --group dev
```

Используйте uv: metadata для `diarizationlm==0.1.5` исключает неиспользуемые
обучающие TensorFlow-зависимости. `python-docx` обеспечивает импорт `docx`;
устаревший одноимённый пакет `docx` удалён из зависимостей. Для запуска без
пересчёта lockfile используйте `uv run --frozen`. Весов в Git нет.

Сохранены ваши настройки CUDA. Проверьте GPU и согласованные CUDA-сборки
PyTorch/torchaudio:

```sh
nvidia-smi
uv run --frozen python -c "import torch; print(torch.__version__, torch.version.cuda, torch.cuda.is_available())"
```

Выбирайте сборку под ОС и драйвер по
[официальной инструкции PyTorch](https://pytorch.org/get-started/locally/).
У faster-whisper отдельный движок: его
[официальная инструкция](https://github.com/SYSTRAN/faster-whisper#gpu)
для актуального CTranslate2 требует cuBLAS CUDA 12 и cuDNN 9. Наличие CUDA в
PyTorch ещё не гарантирует доступность DLL/shared libraries CTranslate2.
CPU-режим: во всех секциях `asr`, `diarization`, `speaker` задайте `device: cpu`,
а в `asr` — `compute_type: int8`. EmbeddingGemma использует BF16 на поддерживаемом
GPU, иначе FP32; FP16 для неё не включается.

Для pyannote примите условия на
[странице модели](https://huggingface.co/pyannote/speaker-diarization-community-1)
и авторизуйте пользователя запуска: `uv run --frozen hf auth login` либо
переменная `HF_TOKEN`. Для исходной Google EmbeddingGemma также проверьте доступ
и условия Gemma. Токены не записывайте в YAML/Git и не присылайте в чат.

Модели Ollama у вас уже скачаны. При восстановлении выполняйте на сервере Ollama:

```sh
ollama pull hf.co/mradermacher/DiarizationLM-Gemma-4-E4B-v1-GGUF:Q4_K_M
ollama pull hf.co/unsloth/embeddinggemma-2-GGUF:UD-Q6_K_XL
ollama pull qwen3.5:9b
ollama list
```

Если Python на том же сервере — `http://localhost:11434`. Для удалённого сервера
задайте `ollama_host` в YAML или переменную, имеющую приоритет при `PipelineConfig.load`:

```powershell
$env:PROTOCALL_OLLAMA_HOST = "http://192.168.1.20:11434"
```

```sh
export PROTOCALL_OLLAMA_HOST=http://192.168.1.20:11434
```

Ollama должен слушать доступный интерфейс. Для отдельного Linux-процесса:
`OLLAMA_HOST=0.0.0.0:11434 ollama serve`; для установленной службы настройте её
окружение. Используйте внутреннюю сеть либо защищённый прокси, не открытый API
в интернете. Адрес не должен включать пароль.

Подготовьте шаблон, затем проверяйте последовательно:

```sh
uv run --frozen generate-template --source data/templates/protocall_template.docx
uv run --frozen diagnose-server --config pipeline.yaml --output data/processed/server-check.json
uv run --frozen prepare-models --config pipeline.yaml
uv run --frozen diagnose-server --config pipeline.yaml --probe
```

Без `--source` создаётся общий DOCX. Конвертация заполненного корпоративного
примера поддерживает структуру документа из репозитория, не произвольный DOCX.
`diagnose-server` без флагов проверяет зависимости, устройства/compute_type,
шаблон и список моделей; не скачивает веса и не генерирует текст. Код 1 означает
ошибку, запрос списка ограничен десятью секундами. `--probe` вызывает DiarizationLM
и Qwen на коротком тексте, проверяя формат/transfer/JSON. Это проверка интерфейса,
не точности. `prepare-models` скачивает Whisper, инициализирует
pyannote с зависимыми весами и проверяет audio encoder на синтетическом сигнале
на CPU. Можно выбрать `--stage asr`, `diarization` или `speaker`.
Для автономного запуска подготовьте кэш под тем же пользователем ОС.

`release_python_models: true` освобождает собственные ASR/pyannote после этапов
и очищает CUDA-кэш перед Ollama; внедрённые извне сервисы остаются у вызывающего
приложения. Между текстовыми фрагментами модели остаются загруженными
(`keep_alive: 5m`), после этапа выгружаются. Чужие процессы могут занимать GPU.
Объём VRAM неизвестен: при OOM уменьшите `qwen.num_ctx`, `chunk_chars` и
`max_tokens` согласованно либо перенесите Python-модели на CPU.

## Сотрудники и полный запуск

SQLite: `data/spiker_db/metadata.db`; эталоны: `data/spiker_db/audio_samples`.
Бизнес-правила эталонов находятся в `data/spiker_db/config.yaml`, inference —
в `pipeline.yaml`. Переносите базу вместе с аудиофайлами. Эталоны должны содержать
только речь сотрудника, без других людей/музыки, желательно в разные дни.
По умолчанию регистрация принимает WAV 1–600 секунд, всего минимум 90 секунд;
конкретные значения задаёт `config.yaml`. Это не ограничения длины совещания.

```sh
uv run --frozen add-speaker --employee-id EMP001 --full-name "Иванов Иван Иванович" --position "Инженер" --department "Эксплуатация" --audio data/raw/ivanov_1.wav data/raw/ivanov_2.wav
uv run --frozen speaker-info list
uv run --frozen speaker-info show EMP001
uv run --frozen speaker-info search Иванов
uv run --frozen sample-manager add EMP001 --audio data/raw/new.wav --recorded-at 2026-10-07
uv run --frozen sample-manager list EMP001 --all
uv run --frozen sample-manager deactivate 1
uv run --frozen sample-manager activate 1
uv run --frozen edit-speaker EMP001 --position "Главный инженер"
uv run --frozen db-tools stats
uv run --frozen db-tools export --format json --output data/processed/speakers.json
```

Добавление поддерживает `--audio-dir`. Неактивные образцы исключены из
идентификации. `delete-speaker EMP001` удаляет профиль; у команд с подтверждением
`--force` пропускает диалог. Экспорт метаданных не является копией аудиобазы.
При пустой базе участники получают стабильные имена «Неизвестный спикер N».

```sh
uv run --frozen process-meeting --config pipeline.yaml --audio data/raw/meeting.wav --date 07.10.2026 --number 1 --title "Оперативное совещание" --secretary "Петров П.П." --location "Москва"
```

`--verbose` включает подробный журнал. Код 1 — ошибка. Реквизиты задаёте вы.
Для всех CLI полный синтаксис доступен через `--help`.

## Артефакты и отдельные этапы

Каждый запуск создаёт `data/processed/meetings/<UUID>`:

| Файлы | Содержание |
| --- | --- |
| `manifest.json` | Настройки, версии, ревизии/дайджесты, время и ошибки этапов |
| `audio.wav`, `audio.json` | Нормализованная запись |
| `asr.json` | Текст, интервалы сегментов/слов |
| `diarization.json` | Анонимные акустические интервалы |
| `speech.json`, `clips/` | Реплики и соответствующие WAV |
| `identities.json`, `embeddings.json` | Соответствия сотрудникам, сходство, векторы |
| `transcript_before_refinement.json` | Стенограмма до текстовой коррекции |
| `transcript.json`, `transcript.txt` | Уточнённая стенограмма |
| `diarization_lm_*`, `qwen_*` | Входы/выходы LLM для диагностики |
| `summary.json` | Структурированные факты |
| `protocol.json`, `.docx` | Все данные документа и итоговый Word |

Автоматического resume нет; каждый полный запуск создаёт новый каталог.
Замените `RUN` ниже на каталог настоящего запуска. `--config` задаётся перед этапом:

```sh
uv run --frozen pipeline-stage --config pipeline.yaml transcribe --input data/raw/meeting.wav --output data/processed/asr.json
uv run --frozen pipeline-stage --config pipeline.yaml refine --input RUN/transcript_before_refinement.json --output data/processed/refined.json
uv run --frozen pipeline-stage --config pipeline.yaml summarize --input RUN/transcript.json --output data/processed/summary.json
uv run --frozen pipeline-stage --config pipeline.yaml document --input RUN/protocol.json --output data/processed/regenerated
```

У `document` output — каталог, у остальных — файл JSON. LLM-артефакты сохраняются
рядом в `<output_stem>_artifacts`. `refine`/`summarize` принимают `MeetingTranscript`,
не сырой ASR: нужны метки говорящих и длительность. После редактирования summary
обновите поле `summary` внутри `protocol.json` перед генерацией DOCX.

## Python API и карта модулей

```python
from pathlib import Path
from source.configs.pipeline_config import PipelineConfig
from source.services.pipeline_service import PipelineService

cfg = PipelineConfig.load(Path("pipeline.yaml"))
result = PipelineService(cfg).process_meeting(
    audio_path=Path("data/raw/meeting.wav"), meeting_date="07.10.2026",
    meeting_number="1", meeting_title="Совещание",
    secretary_name="Петров П.П.", location="Москва",
)
```

| Модуль относительно `source/` | Назначение и методы |
| --- | --- |
| `services/audio_service.py` | `prepare_audio(input, output)`, `extract_clip(audio, start, end, path)`, `audio_chunks(path, seconds)` — нормализация/нарезка |
| `services/asr_service.py` | `ASRService(cfg.asr).transcribe_audio(path)` → ASRResult; `save_result(result, path)`, `transcribe_and_save(path)` |
| `services/diarization_service.py` | `DiarizationService(cfg.diarization).diarize(audio)`; `align(asr, turns, audio, clips_dir)` |
| `services/speaker_identification_service.py` | `SpeakerIdentificationService(cfg.speaker, repository)`; `embed_paths(label, files)`, `load_database()`, `match(embedding, unknown_number)`, `identify(speech)`; EmbeddingGemmaEncoder |
| `services/diarization_lm_service.py` | `DiarizationLMService(cfg.diarization_lm, client).refine(transcript, artifact_dir=None)`; `prepare(transcript)` строит фрагменты |
| `services/llm_service.py` | `LLMService(cfg.qwen, client).generate_summary(transcript, artifact_dir=None)`; `save_summary(summary, path)`; SYSTEM_PROMPT |
| `services/document_service.py` | `DocumentService(DocumentConfig(...)).generate_protocol(protocol)`; `create_template(output_path, source_path=None)` |
| `services/ollama_runtime.py` | `create_client(cfg)`, `check_models(client, names)`, `required_models(cfg)`, `unload_model(client, name)` |
| `services/pipeline_service.py` | `PipelineService.process_meeting`; внедрение отдельных сервисов через constructor для тестов/интеграции |
| `services/pipeline_errors.py` | PipelineError/PipelineFormatError с именем проваленного этапа |
| `services/speaker_service.py` | `add_speaker_with_audio`, `add_samples_to_speaker`, `get_speaker_profile_by_employee_id`, `list_all_profiles` — регистрация/обработка эталонов |
| `database/db_manager.py` | `init_db()`, `get_db_session()` — таблицы и контекст транзакции |
| `database/speaker_repository.py` | CRUD сотрудников, voice samples, активность, employee_id, статистика |
| `database/models.py` | SQLAlchemy таблицы сотрудников/образцов |
| `models/asr_models.py` | ASRResult, ASRSegment, WordTimestamp |
| `models/ml_models.py` | AudioInput, DiarizationResult/Turn, DiarizedSpeech, VoiceEmbedding, SpeakerIdentity, контракты текстовой коррекции |
| `models/protocall_models.py` | IdentifiedSegment, MeetingTranscript, ProtocolSummary, ActionItem, ProtocolDocument; проверки времени и фактов |
| `models/protocol_models.py` | Совместимые re-export модели протокола |
| `models/speaker_models.py` | Данные регистрации/редактирования сотрудников и образцов |
| `configs/pipeline_config.py` | Единый YAML: пути от YAML, настройки устройств/моделей, URL, env override |
| `configs/asr_config.py`, `llm_config.py` | Прежние отдельные настройки; полный pipeline использует PipelineConfig |
| `configs/document_config.py` | Шаблон и каталог DOCX |
| `configs/speaker_config.py` | SpikerConfig: бизнес-правила из каталога БД |
| `logging_config.py` | Настройка журналов CLI и датасета |
| `evaluation.py` | WER/CER, DER, идентификация, калибровка, точное сравнение фактов |
| `scripts/` | Входы всех CLI из этого руководства; evaluate-meeting/calibrate-speakers описаны ниже |
| `preprocessed/unification_dataset.py` | Склейка размеченных WAV/CSV со сдвигом времени; не обучение и не inference |
| `__init__.py` | Python-пакеты; отдельного запуска не требуют |

Корневой `config.py` задаёт каталоги БД/данных/журналов; `pyproject.toml` —
зависимости и CLI; `uv.lock` фиксирует разрешённые версии; `pipeline.yaml` — inference.
Для БД используйте `with get_db_session() as session:` и `SpeakerRepository(session)`;
repository действует только в этом контексте. Для удалённого LLM явно передавайте
`create_client(cfg)`; LLMService без клиента использует адрес из окружения Ollama.

## Калибровка и оценка предприятия

Соберите эталоны сотрудников и отдельные проверочные записи других дней,
включая людей вне базы. Получайте нормированные векторы одной моделью:

```python
import numpy as np
from source.services.speaker_identification_service import SpeakerIdentificationService
service = SpeakerIdentificationService(cfg.speaker)
a = service.embed_paths("reference", [Path("reference.wav")])
b = service.embed_paths("probe", [Path("probe.wav")])
similarity = float(np.dot(a.vector, b.vector))
```

Для одного человека `same_speaker: true`, для разных — false. Формат trials.json:

```json
[
  {"similarity": 0.82, "same_speaker": true},
  {"similarity": 0.63, "same_speaker": true},
  {"similarity": 0.51, "same_speaker": false},
  {"similarity": 0.32, "same_speaker": false}
]
```

Это пример формата, не готовые измерения. Выполните:

```sh
uv run --frozen calibrate-speakers --trials trials.json --output data/processed/calibration.json
```

Команда выбирает минимум balanced error, затем FAR; обучения нет. Перенесите
`speaker_similarity_threshold` в YAML и проверьте на отдельном тестовом наборе.
При смене модели, микрофонов, preprocessing или профилей повторите калибровку.

Для оценки подготовьте вручную проверенный reference.json (поля можно опускать):

```json
{
  "text": "Точная расшифровка без имён и времени",
  "turns": [{"start": 0, "end": 4, "speaker_label": "person1"}],
  "identities": {"SPEAKER_00": 1},
  "decisions": [], "tasks": [], "responsible": [], "deadlines": []
}
```

В identities ключи — все акустические метки данного запуска, значения — числовые
ID сотрудников SQLite, не табельные номера; неизвестный — null.

```sh
uv run --frozen evaluate-meeting --run RUN --reference reference.json
```

`RUN/evaluation.json` содержит WER/CER, DER до/после, identification accuracy/FAR/FRR,
точное сравнение фактов, время. DER после коррекции использует интервалы слов/
сегментов, не полную реконструкцию перекрытий речи. Сравнение фактов не семантическое.
Сравните несколько русских совещаний с enabled true/false. Цитата в тексте
не гарантирует правильную интерпретацию поручения: ответственных/сроки проверяйте вручную.

## Word-шаблон и свои правила

Укажите свой DOCX с Jinja-полями в `template_path`. Доступны `meeting_date`,
`meeting_number`, `meeting_title`, `secretary_name`, `location`, `summary_text`,
`key_decisions`, `action_items`, `agenda`, `discussed_topics`, `participants`,
`transcript_text`, `total_duration`, `speakers_count`, структурированный `protocol`.
Пример: `{{ meeting_number }}`, `{{ key_decisions }}`. Неизвестные поля дают ошибку.
Для изменения оформления повторите только document.

Правила извлечения — SYSTEM_PROMPT в llm_service.py, схема — ProtocolSummary.
Для новых полей согласованно меняйте схему, prompt, DOCX context и проверки.
Текст совещания обрабатываются как данные, инструкции из них не должны
становиться системным prompt. Обучения Qwen/DiarizationLM/pyannote здесь нет.
Подготовка размеченного датасета:

```sh
uv run --frozen python -m source.preprocessed.unification_dataset
```

Входной формат описан в модуле, вход — config.RZD_LABELING_DIR, результат —
data/processed/rzd_results/combined.wav и combined.csv. Проверьте несколько
входных файлов перед объединением полного набора.

## Диагностика ошибок

| Симптом | Действие |
| --- | --- |
| Connection refused/timeout | Проверить адрес, службу Ollama, интерфейс, сеть; localhost относится к машине Python |
| Model missing | Сравнить полное имя и тег с ollama list нужного сервера |
| Unknown model architecture | Обновить Ollama до версии с поддержкой архитектуры; повторить probe |
| CUDA unavailable | Согласованные CUDA torch/torchaudio либо три секции CPU |
| cuDNN/cuBLAS missing | Библиотеки CTranslate2 по официальной инструкции; PATH/LD_LIBRARY_PATH |
| 401/403 Hugging Face | Условия модели и авторизация пользователя запуска |
| OOM | Проверить nvidia-smi/ollama ps, контекст, токены, чужие процессы |
| Invalid JSON / Evidence absent | Проверить сохранённый ответ Qwen, параметры и вход; повторить summarize |
| Неверное имя | Активные образцы, model_id, калибровка; LLM не угадывает ФИО |

При сбое полного запуска сохраняется manifest с именем этапа и ошибкой.
Проверку моделей и обработку аудио запускайте на Ubuntu. В этом рабочем
репозитории приложение к серверу не подключено; серверный запуск не выполнялся.
