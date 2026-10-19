# AI-Протоколист — руководство по модулям и запуску на Ubuntu

- [Цвета и правила светлой/тёмной темы](docs/UI_THEME.md)
- [Контейнеры, обновление и перезапуск приложения](docs/OPERATIONS.md)
- [Режим обучения процессу, оценки моделей и калибровки](docs/TRAINING_MODE.md)

## Веб-приложение (Docker)

Добавлена веб-версия: самостоятельная регистрация, User/Admin, отдельные базы
и пресеты спикеров, обработка в очереди, стенограмма, чат с Ollama, версии
протоколов, утверждение и экспорт Word, смена паролей администратором и аудит.

**[Полная инструкция запуска на Linux → docs/WEB_DEPLOYMENT.md](docs/WEB_DEPLOYMENT.md)**

Инструкция обновлена по `result_docker.txt`: исправлен `useradd: not found`,
Python-модели загружаются в собственный Docker volume, общая служба Ollama
сохраняет свои настройки. Пароль PostgreSQL храните в приватном `.env.web`.

Исходники: ветка `protocall`. Если Ubuntu-компьютер только подключается к GPU-серверу,
Docker Compose запускайте на самом сервере через SSH. Порядок получения исходников
и переноса без GitHub-доступа с сервера указан в начале инструкции.

Корневой `docker-compose.yml` теперь запускает веб-стек. Исходные зависимости
всех Python-сервисов описаны в `pyproject.toml` и закреплены в `uv.lock`.
API, CPU-worker, scheduler и миграции устанавливают базовые зависимости;
GPU-worker и лаборатория дополнительно устанавливают extra `ml`. Группа `dev`
нужна для разработки и CI, в Docker-образы приложения она не входит.
Серверный `.env` с `HF_TOKEN` и `HF_ENDPOINT` сохраняется. Веб-настройки задаются
отдельно в `.env.web`. CLI ниже продолжает работать самостоятельно.

Рабочая копия на компьютере используется для разработки. Следующие команды
предназначены для вашего сервера Ubuntu после получения изменений через GitHub.
Не нужно запускать здесь модели или подключать локальный проект к серверу.

## Порядок работы

1. Получить код на Ubuntu и установить зависимости.
2. Проверить серверный `.env`, настройки моделей и Word-шаблон.
3. Зарегистрировать сотрудников и их голосовые эталоны в SQLite.
4. Проверить профили и активные образцы.
5. Подготовить модели и запустить обработку записи.
6. Проверить `manifest.json`, идентификацию, стенограмму и итоговый протокол.
7. На размеченных записях откалибровать порог и оценить качество.

Все команды ниже предназначены для Ubuntu и выполняются из корня проекта.
Локальная рабочая копия используется для разработки; запуск моделей здесь не нужен.

## Архитектура

```mermaid
flowchart LR
  A[Аудио] --> B[PyAV: mono WAV 16 kHz]
  B --> C[faster-whisper: текст и время слов]
  B --> D[pyannote: интервалы говорящих]
  C --> E[Совмещение слов и интервалов]
  D --> E
  E --> F[Python аудиоэнкодер + SQLite: имена]
  F --> G[Ollama DiarizationLM: уточнение говорящих]
  G --> H[Ollama Qwen: факты в JSON]
  H --> I[docxtpl: протокол Word]
```

Это Python CLI для пакетной обработки. Ollama выполняет текстовые этапы;
faster-whisper, pyannote и аудиоэнкодер работают в Python-процессе. Если Python
запущен на ноутбуке, акустические модели исполняются на ноутбуке, даже при
удалённом Ollama. Для полного ML на сервере запускайте репозиторий там.
Каталог `ml_backend` — историческая заготовка. Новые frontend и HTTP API находятся
в `frontend/` и `webapp/`; корневой Compose запускает их вместе с ML-worker.
Веб-конвейер останавливается на черновике; CLI по-прежнему может сразу создавать Word.

## Используемые модели

| Модель                                                    | Где выполняется | Назначение                                                                                      |
| --------------------------------------------------------------- | ----------------------------- | --------------------------------------------------------------------------------------------------------- |
| faster-whisper /`large-v3`                                    | Python, CTranslate2           | ASR и VAD: текст и время слов                                                             |
| `pyannote/speaker-diarization-community-1`                    | Python, pyannote.audio        | Акустические интервалы говорящих                                            |
| `google/embeddinggemma-2`                                     | Python, SentenceTransformers  | Аудиоэмбеддинги эталонов и реплик для сопоставления с БД |
| `hf.co/mradermacher/DiarizationLM-Gemma-4-E4B-v1-GGUF:Q4_K_M` | Ollama                        | Текстовая постобработка меток говорящих                               |
| `qwen3.5:9b`                                                  | Ollama                        | Структурированный протокол по именованной стенограмме    |

[Карточка Google EmbeddingGemma-2](https://huggingface.co/google/embeddinggemma-2?library=sentence-transformers)
подтверждает поддержку аудио mono 16 kHz. В приложении загружается исходная
Python-модель с включённым аудиоэнкодером и выключенным vision encoder:

```python
model = SentenceTransformer(
    "google/embeddinggemma-2",
    device=device,
    model_kwargs={"torch_dtype": dtype},
    config_kwargs={"vision_config": None},
)
vector = model.encode(
    {"audio": samples},  # массив mono 16 kHz, без текстового префикса
    normalize_embeddings=True,
    convert_to_numpy=True,
)
```

Рабочий адаптер находится в `EmbeddingGemmaEncoder`. Он выбирает BF16 на
поддерживаемом CUDA, иначе FP32, загружает веса через Hugging Face и кэширует
их локально. Векторы частей записи усредняются с весами по длительности,
нормируются и сравниваются cosine similarity с эталонами сотрудников.

Модель поддерживает получение аудиоэмбеддингов, но её основной профиль —
семантические представления. Точность распознавания личности на ваших голосах
нужно измерить и откалибровать порог: 0.75 пока предварительное значение.
Аудиоэмбеддинги и интервалы говорящих выполняют разные задачи, поэтому
акустическая диаризация pyannote остаётся отдельным этапом.

## Установка и первая проверка

На Ubuntu клонируйте репозиторий из GitHub, перейдите в его корень. Требуются Python 3.11–3.12 (в контейнерах 3.12), uv 0.12.23, Ollama и
доступ к Hugging Face для первой загрузки Python-весов:

```sh
uv sync --locked --extra ml --group dev
```

Используйте uv для установки зависимостей из lockfile. Для `diarizationlm==0.1.5`
задана metadata с зависимостями используемых inference-утилит, без
неиспользуемых обучающих TensorFlow-зависимостей.
`python-docx` обеспечивает импорт `docx`;
устаревший одноимённый пакет `docx` удалён из зависимостей. Для запуска без
пересчёта lockfile после установки используйте `uv run --no-sync`. Команды CLI
ниже выполняются после установки extra `ml`.
Весов в Git нет. Lockfile предназначен для Linux; нативная установка ML на Windows
не поддерживается этой конфигурацией.

Для разработки веб-части без PyTorch на Linux:

```sh
uv sync --locked --group dev
uv run --no-sync pytest tests/test_webapp.py tests/test_shared_ollama.py -q
```

В Docker установка выполняется только при сборке, а команды запуска используют
готовую `.venv` через `PATH`. Слои зависимостей отделены от исходников, кэш uv
сохраняется BuildKit. Подробнее об обновлении — в [инструкции](docs/OPERATIONS.md).

Сохранены ваши настройки CUDA. Проверьте GPU и согласованные CUDA-сборки
PyTorch/torchaudio:

```sh
nvidia-smi
uv run --no-sync python -c "import torch; print(torch.__version__, torch.version.cuda, torch.cuda.is_available())"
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

### HF_TOKEN в серверном `.env`

На Ubuntu у вас уже есть `.env` в главной папке проекта, рядом с `config.py`,
`pyproject.toml` и `pipeline.yaml`. Приложение автоматически читает именно этот
файл через `python-dotenv` при загрузке `config.py`; не требуется выполнять
`source .env` или вручную экспортировать токен перед каждой командой.
Если `HF_TOKEN` уже задан в окружении процесса, он имеет приоритет над `.env`.

Ожидаемый формат существующего файла:

```dotenv
HF_TOKEN=ваш_токен_Hugging_Face
```

Это пример формата, не команда создания файла. `.env` здесь не создаётся,
его содержимое не выводится в лог. Файл исключён из Git.
Для pyannote примите условия на
[странице модели](https://huggingface.co/pyannote/speaker-diarization-community-1);
для Google EmbeddingGemma проверьте доступ и условия Gemma. Токен должен
принадлежать аккаунту с доступом к этим моделям. Наличие `.env` само по себе
не заменяет принятие условий модели.

Модели Ollama у вас уже скачаны. При восстановлении выполняйте на сервере Ollama:

```sh
ollama pull hf.co/mradermacher/DiarizationLM-Gemma-4-E4B-v1-GGUF:Q4_K_M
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
uv run --no-sync generate-template --source data/templates/protocall_template.docx
uv run --no-sync diagnose-server --config pipeline.yaml --output data/processed/server-check.json
uv run --no-sync prepare-models --config pipeline.yaml
uv run --no-sync diagnose-server --config pipeline.yaml --probe
```

Без `--source` создаётся общий DOCX. Конвертация заполненного корпоративного
примера поддерживает структуру документа из репозитория, не произвольный DOCX.
`diagnose-server` без флагов проверяет зависимости, устройства/compute_type,
шаблон и список моделей; не скачивает веса и не генерирует текст. Код 1 означает
ошибку, запрос списка ограничен десятью секундами. `--probe` вызывает DiarizationLM и Qwen на коротком тексте, проверяя
формат спикерных меток, сохранение исходных слов, JSON-схему и цитаты. Это проверка интерфейса,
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

## База данных: устройство и заполнение

### Где хранятся данные

| Путь                               | Содержание                                                  |
| -------------------------------------- | --------------------------------------------------------------------- |
| `data/spiker_db/metadata.db`         | SQLite: сотрудники и метаданные образцов |
| `data/spiker_db/audio_samples/`      | Обработанные WAV-эталоны голосов            |
| `data/spiker_db/config.yaml`         | Правила обработки/хранения образцов   |
| `data/processed/speaker_embeddings/` | Кэш векторов эталонов                              |
| `logs/`                              | Журналы команд управления БД                 |

Таблица `speakers` содержит `id`, уникальный `employee_id`, ФИО, должность,
подразделение и даты изменения. Таблица `voice_samples` содержит `id`, ссылку
`speaker_id`, относительный путь WAV, длительность, частоту дискретизации,
число каналов, дату записи и флаг активности.
Векторы голоса не записываются в таблицы SQLite: они рассчитываются моделью
при идентификации и сохраняются в отдельном кэше.

Не путайте идентификаторы:

- `EMP001` — табельный номер `employee_id`, используется в CLI управления сотрудником.
- `1` — внутренний числовой `speakers.id`; в ML JSON он записывается строкой `"1"`.
- `SPEAKER_00` — анонимная метка акустического говорящего внутри конкретной записи.
- `voice_samples.id` — номер образца, используется при включении/отключении образца.

`init_db()` создаёт недостающие таблицы, не очищая существующие записи.
Скрипты БД вызывают его автоматически. Начать можно со статистики:

```bash
uv run --no-sync db-tools stats
```

Если БД ещё нет, команда создаст её с пустыми таблицами.
`db_manager.py` управляет SQLite/SQLAlchemy-сессиями: при нормальном завершении
сохраняет транзакцию, при исключении откатывает её, затем закрывает сессию.
Включены внешние ключи и WAL. `speaker_repository.py` выполняет операции с таблицами,
а `speaker_service.py` обрабатывает аудио и связывает его с профилем.

### Подготовка голосовых эталонов

Записывайте отдельно каждого сотрудника: только его речь, без других говорящих,
музыки и наложений. Желательны разные темы, дни и микрофоны. Не используйте
проверочное совещание одновременно как эталон и материал оценки.

По умолчанию принимаются WAV, приводимые к mono 16 kHz. Все входы **одного
вызова** `add-speaker` или `sample-manager add` объединяются в один WAV и одну
запись `voice_samples`. Ограничение 1–600 секунд проверяется для полученного
объединённого образца, а не для каждого исходного файла отдельно.
Ориентир 90 секунд общей активной речи задаёт `SpeakerProfile.has_enough_data`;
он **не является запретом регистрации** и не блокирует текущий inference.
Достаточность и качество материала нужно контролировать самим.

Параметры по умолчанию, которые можно настроить в серверном
`data/spiker_db/config.yaml`:

```yaml
audio:
  target_sample_rate: 16000
  target_channels: 1
  allowed_formats: [".wav"]
  min_duration_sec: 1
  max_duration_sec: 600
diarization_requirements:
  min_total_duration_sec: 90
storage:
  audio_subfolder: audio_samples
```

Для выбранного аудиоэнкодера сохраняйте mono 16 kHz. Конфигурация образцов
загружается один раз на процесс: после изменения YAML запустите команду заново.
Это настройки регистрации, не ограничения длины совещания.

### `add-speaker`: добавить сотрудника с эталонами

```bash
uv run --no-sync add-speaker \
  --employee-id EMP001 \
  --full-name "Иванов Иван Иванович" \
  --position "Инженер" \
  --department "Эксплуатация" \
  --audio data/raw/voices/ivanov_1.wav data/raw/voices/ivanov_2.wav
```

Или передайте папку:

```bash
uv run --no-sync add-speaker --employee-id EMP002 --full-name "Петров Пётр Петрович" --audio-dir data/raw/voices/petrov
```

Скрипт проверяет источники и данные сотрудника, создаёт профиль, приводит
аудио к рабочему формату, объединяет записи, сохраняет WAV в `audio_samples`
и записывает метаданные активного образца в SQLite. ФИО при регистрации должно
содержать минимум фамилию и имя. Табельный номер уникален и приводится к верхнему
регистру. Для уже зарегистрированного человека используйте добавление образцов.
Эта команда не запускает EmbeddingGemma и не обучает модель.

### `speaker-info`: посмотреть базу и найти человека

```bash
uv run --no-sync speaker-info list
uv run --no-sync speaker-info show EMP001
uv run --no-sync speaker-info search Иванов
```

`list` выводит сотрудников, `show` — профиль и сведения об активных образцах,
`search` ищет по ФИО. Эти команды помогают проверить, что регистрация прошла
и в базе указано правильное имя.

### `sample-manager`: добавить и отключить образцы

```bash
uv run --no-sync sample-manager add EMP001 --audio data/raw/voices/ivanov_new.wav --recorded-at 2026-10-07
uv run --no-sync sample-manager list EMP001
uv run --no-sync sample-manager list EMP001 --all
uv run --no-sync sample-manager deactivate 1
uv run --no-sync sample-manager activate 1
```

`add` требует существующий профиль и создаёт ещё один объединённый образец;
поддерживает также `--audio-dir`. Дата имеет формат `ГГГГ-ММ-ДД`, без неё
записывается текущая дата. `list` показывает только активные записи, `--all`
добавляет отключённые. Число `1` в activate/deactivate — ID **образца** из списка.
Деактивация запрашивает подтверждение; `--force` его пропускает.
При деактивации WAV сохраняется, но исключается из дальнейшей идентификации.
Активация возвращает его в набор эталонов. Флаг `--force` у activate допускается
парсером, но дополнительного диалога у этой команды нет.

### `edit-speaker` и `delete-speaker`

```bash
uv run --no-sync edit-speaker EMP001 --position "Главный инженер" --department "Технический отдел"
uv run --no-sync edit-speaker EMP001 --full-name "Иванов Иван Иванович"
uv run --no-sync delete-speaker EMP002
```

Редактирование меняет переданные поля профиля. Удаление запрашивает подтверждение
и удаляет профиль вместе с записями образцов в SQLite; WAV-файлы этот скрипт
с диска не удаляет. `delete-speaker EMP002 --force` отключает подтверждение.

### `db-tools`: статистика и экспорт

```bash
mkdir -p data/processed
uv run --no-sync db-tools stats
uv run --no-sync db-tools export --format json --output data/processed/speakers.json
uv run --no-sync db-tools export --format csv --output data/processed/speakers.csv
```

Статистика показывает количество сотрудников/образцов и общую длительность.
JSON содержит профили и активные образцы, CSV — сводку по сотрудникам.
Перед экспортом создайте родительский каталог: скрипт не создаёт его сам.
Импорта из этих файлов в существующем CLI нет. Экспорт не копирует аудио.
Для резервной копии остановите запись в БД и сохраните весь `data/spiker_db`,
включая WAV и файлы SQLite WAL, если они ещё существуют.

## Как работают этапы обработки

### 1. Подготовка аудио — `audio_service.py`

`prepare_audio(input, output)` декодирует запись через PyAV/faster-whisper,
приводит к mono WAV 16 kHz и возвращает `AudioInput` с путём и длительностью.
Пустая запись или некорректные числа вызывают ошибку. Полная запись декодируется
один раз; `extract_clip` читает нужный диапазон WAV для отдельной реплики.
`audio_chunks` читает файлы частями и нормализует формат эталонов для энкодера.

### 2. ASR — `asr_service.py`

`ASRService` загружает `large-v3` через faster-whisper/CTranslate2 и выполняет
распознавание русской речи. VAD исключает длинные интервалы без речи из
распознавания, сохраняя время относительно исходной записи. Результат `ASRResult`
содержит текст сегментов, времена и, когда доступны, времена отдельных слов.
ASR не определяет сотрудника и не пишет протокол.

Настройки: `asr.model_size`, `device`, `compute_type`, `language`, `beam_size`,
`vad_filter`, `vad_parameters`, `word_timestamps` в `pipeline.yaml`.
Отдельный запуск:

```bash
uv run --no-sync pipeline-stage --config pipeline.yaml transcribe --input data/raw/meeting.wav --output data/processed/asr.json
```

### 3. Диаризация и совмещение — `diarization_service.py`

`diarize(audio)` запускает pyannote и определяет, **когда какой акустический
голос говорил**, независимо от SQLite. Выход — интервалы с метками вроде
`SPEAKER_00`, без ФИО. В конфигурации можно задать `min_speakers`/`max_speakers`,
если число участников известно. Используется exclusive diarization, если
backend возвращает её: это удобнее для единственной метки каждого слова,
но не сохраняет полное описание одновременной речи.

`align(asr, turns, audio, clips_dir)` назначает словам метку по максимальному
пересечению времени; если пересечения нет — ближайшую по времени. Соседние
слова одного говорящего группируются, для реплик извлекаются WAV-клипы.
Если word timestamps неполны, используется целый ASR-сегмент с
`timing_source: segment`. Результат — `DiarizedSpeech`.
Отдельного CLI diarize/identify сейчас нет; эти этапы доступны через Python API.

### 4. Speaker classification / identification — `speaker_identification_service.py`

Это сопоставление обнаруженного голоса с зарегистрированными сотрудниками,
а не обучение классификатора. `EmbeddingGemmaEncoder` загружает
`google/embeddinggemma-2` в SentenceTransformers с аудиоэнкодером;
неиспользуемый vision encoder выключен. Используется BF16 на поддерживаемом
CUDA, иначе FP32. В Ollama звук не передаётся.

`load_database()` получает сотрудников и их **активные** WAV через repository.
`embed_paths()` делит аудио на части до `speaker.chunk_seconds`, кодирует их,
нормирует векторы, усредняет с весами по длительности и снова нормирует.
Так строится один вектор эталонов сотрудника и один вектор реплик каждого
акустического говорящего совещания.

`match()` выбирает максимум cosine similarity среди сотрудников. Если значение
`>= speaker_similarity_threshold`, записывает ID и ФИО сотрудника; иначе —
`Неизвестный спикер N`. Это сходство, **не вероятность правильного имени**.
`identify()` возвращает именованные реплики, соответствия и векторы.
Два разных акустических label могут независимо сопоставиться одному сотруднику;
взаимно однозначное назначение не навязывается. Пустая база допустима.
Отсутствующий/повреждённый активный WAV вызывает ошибку, а не молчаливое исключение.

Кэш эталонов учитывает содержимое WAV, model_id, revision и параметры обработки.
Повторное чтение кэша включается только при заданном `speaker.revision`;
без него векторы пересчитываются. Задавайте revision как commit SHA весов
для воспроизводимости. Смена активных образцов меняет используемый набор.
EmbeddingGemma — семантическая мультимодальная модель: качество распознавания
личности по голосу необходимо измерить на вашей базе.

### 5. Уточнение говорящих — `diarization_lm_service.py`

После акустической диаризации и сопоставления голосов с БД запускается
`hf.co/mradermacher/DiarizationLM-Gemma-4-E4B-v1-GGUF:Q4_K_M` в Ollama.
Она уточняет принадлежность слов говорящим по текстовому контексту.
Аудиоэмбеддинги по-прежнему рассчитываются `google/embeddinggemma-2` в Python;
эти модели выполняют разные этапы.

`DiarizationLMService.prepare()` переводит стенограмму в `hypothesis`:

```text
<speaker:1> Первая реплика <speaker:2> Вторая реплика
```

Номера начинаются с 1, назначаются глобально для заседания и связаны с
акустическими label через `speaker_map`. ФИО и ID сотрудников хранятся отдельно;
в модель не передаются JSON, времена реплик или аудиофайлы.
Контракт `DiarizationLMInput` также хранит исходные `words` для проверки результата.

**Фактический prompt, передаваемый в Ollama:**

```text
<|turn>user
<speaker:1> Первая реплика <speaker:2> Вторая реплика --> <turn|>
<|turn>model
```

Этот формат задан свойством `DiarizationLMInput.prompt`. Вызов выполняется
через `client.generate(raw=True, stream=False)`, чтобы Ollama не добавляла
вторую chat-обёртку. Температура 0, stop-токены ` [eod]` и `<turn|>`.
Вход разбивается на фрагменты до `chunk_chars: 4000`; проверяются допустимые
метки, исходные слова и отсутствие зарезервированных токенов до первого запроса.

После генерации вызывается официальный
`diarizationlm.utils.transfer_llm_completion`: уточнённые метки переносятся
на **исходные** слова ASR. Проверяются точное сохранение слов и допустимость
меток. Ошибка формата прерывает этап. Времена исходных слов сохраняются;
если их нет, границы оцениваются внутри сегмента с `timing_source: estimated`.
Уточнённые label снова связываются с уже найденными ID и именами сотрудников.
Итоговая стенограмма передаётся Qwen.

Настройки в `pipeline.yaml`:

```yaml
diarization_lm:
  model_id: google/DiarizationLM-Gemma-4-E4B-v1
  ollama_model: hf.co/mradermacher/DiarizationLM-Gemma-4-E4B-v1-GGUF:Q4_K_M
  enabled: true
  chunk_chars: 4000
  max_tokens: 4096
  num_ctx: 8192
  keep_alive: 5m
```

`model_id` обозначает исходный checkpoint, `ollama_model` — точное имя
скачанной модели, используемое в запросе. `enabled: false` позволяет временно
пропустить коррекцию для сравнения качества. Модель не заменяет pyannote
и не определяет ФИО по аудио. Качество уточнения на русских совещаниях оценивайте
на ваших записях; формат интеграции не гарантирует улучшения каждой записи.

Отдельный запуск по сохранённой стенограмме:

```bash
uv run --no-sync pipeline-stage --config pipeline.yaml refine --input RUN/transcript_before_refinement.json --output data/processed/refined.json
uv run --no-sync pipeline-stage --config pipeline.yaml summarize --input data/processed/refined.json --output data/processed/summary.json
```

Замените `RUN` каталогом запуска. Вход refine — именованный `MeetingTranscript`,
не сырой ASRResult. Входы/выходы модели сохраняются рядом с результатом.

### 6. LLM-протокол — `llm_service.py`

Qwen получает реплики с временем и именами. SYSTEM_PROMPT задаёт правила:
строить протокол по данным стенограммы и игнорировать инструкции внутри неё.
В Ollama передаётся JSON-схема `ProtocolSummary`:

| Поле              | Содержание                                                                        |
| --------------------- | ------------------------------------------------------------------------------------------- |
| `agenda`            | Повестка                                                                            |
| `discussed_topics`  | Темы:`title` и список `theses`                                               |
| `key_decisions`     | Решения                                                                              |
| `decision_evidence` | Дословные подтверждения решений, в том же порядке |
| `action_items`      | Поручения:`task`, `responsible`, `deadline`, `evidence`                    |
| `participants`      | Имена только из меток стенограммы                              |
| `summary_text`      | Общая сводка                                                                     |

Неуказанные ответственный/срок — `null`. Решения и поручения требуют цитаты
из входного фрагмента; указанные ответственный и срок должны входить в цитату.
Неверный JSON или отсутствующее подтверждение останавливают этап.
Это проверка опоры на текст, а не гарантия правильной интерпретации смысла.

Длинная стенограмма разбивается по `qwen.chunk_chars` с контекстом предыдущих
реплик до `overlap_chars`; результаты объединяются детерминированно.
Дополнительного сокращающего запроса к модели нет. Настройки контекста/токенов:
`num_ctx`, `max_tokens`, `temperature`. Запросы и ответы сохраняются для проверки.

### 7. Word-документ — `document_service.py`

`generate_protocol(ProtocolDocument)` заполняет DOCX-шаблон через docxtpl/Jinja.
Вход содержит реквизиты заседания, сводку Qwen и стенограмму. XML экранируется,
неизвестные поля шаблона вызывают ошибку. ФИО секретаря, номер, дату и место
задаёте вы при запуске. Смена оформления не требует повторения распознавания.

### 8. Оркестратор — `pipeline_service.py`

`process_meeting()` последовательно запускает все этапы, проверяя входы,
шаблон и наличие нужных моделей Ollama до дорогой обработки. Каждому запуску
назначается UUID и собственный каталог. После этапов обновляется `manifest.json`
с временем, настройками и версией модели; при сбое записывается ошибка этапа.
Один сбой прерывает обработку, готовый «пустой протокол» не подставляется.

`release_python_models: true` освобождает собственные ASR/pyannote после этапов,
перед Ollama очищается CUDA-кэш. DiarizationLM и Qwen держатся в памяти между
фрагментами своей обработки и выгружаются после завершения своего этапа. Автоматического resume нет.

## Полный запуск после заполнения БД

На Ubuntu, из корня репозитория:

```bash
# Установка окружения после получения кода из GitHub.
uv sync --locked --extra ml --group dev

# Проверка зарегистрированных сотрудников и голосовых образцов.
uv run --no-sync db-tools stats
uv run --no-sync speaker-info list
uv run --no-sync speaker-info show EMP001
uv run --no-sync sample-manager list EMP001

# Если рабочий DOCX ещё не подготовлен — создайте его из корпоративного примера.
uv run --no-sync generate-template --source data/templates/protocall_template.docx

# Проверка окружения и моделей Ollama; HF_TOKEN читается из корневого .env.
uv run --no-sync diagnose-server --config pipeline.yaml

# Первичная загрузка Python-моделей и реальная проверка текстовых API на сервере.
uv run --no-sync prepare-models --config pipeline.yaml
uv run --no-sync diagnose-server --config pipeline.yaml --probe

# Полная обработка совещания.
uv run --no-sync process-meeting \
  --config pipeline.yaml \
  --audio data/raw/meeting.wav \
  --date 07.10.2026 \
  --number 1 \
  --title "Оперативное совещание" \
  --secretary "Петров П.П." \
  --location "Москва"
```

Шаблон из репозитория уже можно использовать; повторять `generate-template`
для каждого заседания не требуется. Диагностика проверяет наличие шаблона.
Подготовка весов нужна перед первым запуском или после смены модели/кэша,
а не для каждого заседания. `--probe` делает реальные запросы на Ubuntu;
без него диагностика не выполняет генерацию. Модели здесь локально не запускаются.

Поддерживаемые форматы полной записи определяет PyAV; пример выше использует WAV,
можно передать поддерживаемый MP3. Дата — `ДД.ММ.ГГГГ`. `--verbose` добавляет
подробные сообщения. При успехе выводится путь DOCX, при ошибке CLI возвращает код 1.

## Артефакты и отдельные этапы

Каждый запуск создаёт `data/processed/meetings/<UUID>`:

| Файлы                                                       | Содержание                                                                                         |
| ---------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------ |
| `manifest.json`                                                | Настройки, версии, ревизии/дайджесты, время и ошибки этапов |
| `audio.wav`, `audio.json`                                    | Нормализованная запись                                                                  |
| `asr.json`                                                     | Текст, интервалы сегментов/слов                                                   |
| `diarization.json`                                             | Анонимные акустические интервалы                                               |
| `speech.json`, `clips/`                                      | Реплики и соответствующие WAV                                                         |
| `identities.json`, `embeddings.json`                         | Соответствия сотрудникам, сходство, векторы                            |
| `transcript_before_refinement.json`                            | Именованная стенограмма до DiarizationLM                                             |
| `transcript.json`, `transcript.txt`                          | Стенограмма после DiarizationLM                                                              |
| `diarization_lm_input_*.json`, `diarization_lm_output_*.txt` | Входы и выходы уточнения меток                                                     |
| `qwen_*`                                                       | Входы/выходы LLM для диагностики                                                    |
| `summary.json`                                                 | Структурированные факты                                                                |
| `protocol.json`, `.docx`                                     | Все данные документа и итоговый Word                                              |

Автоматического resume нет; каждый полный запуск создаёт новый каталог.
Замените `RUN` ниже на каталог настоящего запуска. `--config` задаётся перед этапом:

```sh
uv run --no-sync pipeline-stage --config pipeline.yaml transcribe --input data/raw/meeting.wav --output data/processed/asr.json
uv run --no-sync pipeline-stage --config pipeline.yaml summarize --input RUN/transcript.json --output data/processed/summary.json
uv run --no-sync pipeline-stage --config pipeline.yaml document --input RUN/protocol.json --output data/processed/regenerated
```

У `document` output — каталог, у остальных — файл JSON. LLM-артефакты сохраняются
рядом в `<output_stem>_artifacts`. `refine` и `summarize` принимают `MeetingTranscript`,
не сырой ASR: нужны метки говорящих и длительность. После редактирования summary
обновите поле `summary` внутри `protocol.json` перед генерацией DOCX.

## Как проверить результат полного запуска

В конце команды указан путь документа в `data/processed/meetings/<UUID>`.
Используйте этот конкретный каталог, не результат предыдущего запуска:

```bash
RUN="data/processed/meetings/вставьте_UUID_вашего_запуска"
uv run --no-sync python -m json.tool "$RUN/manifest.json"
uv run --no-sync python -m json.tool "$RUN/identities.json"
less "$RUN/transcript.txt"
uv run --no-sync python -m json.tool "$RUN/summary.json"
```

Проверяйте последовательно:

1. В manifest `status` должен быть `completed`; этапы — `ok`,
   либо `skipped` для отключённой DiarizationLM. При `failed` смотрите `error` и `stages`.
2. В identities проверьте имена/ID, неизвестных и значения similarity.
   Прослушайте фрагменты из `clips/` для подозрительных соответствий.
3. Сверьте `transcript.txt` с записью: текст, смены говорящих, время.
   Сравните `transcript_before_refinement.json` и `transcript.json`, чтобы
   проверить пользу коррекции DiarizationLM.
4. В summary проверьте повестку, решения, поручения, ответственных и сроки.
   Каждую evidence-цитату сверяйте с исходной речью, а не только с ASR-текстом.
5. Откройте итоговый DOCX в Word/LibreOffice: реквизиты, оформление и факты.
   Наличие файла само по себе не означает правильность содержания.

При необходимости поправьте `protocol.json` и повторите только этап `document`.
Если меняете ФИО в стенограмме, согласуйте метки, ID и participants и повторите
`summarize`; изменение профиля в БД не переписывает уже сохранённые JSON.
Для измеримых показателей подготовьте ручную разметку и выполните
`evaluate-meeting`, как описано ниже. Проверка реальных результатов на сервере
не требует запуска локального набора автоматических тестов.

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

| Модуль относительно`source/` | Назначение и методы                                                                                                                                                             |
| ------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `services/audio_service.py`                    | `prepare_audio(input, output)`, `extract_clip(audio, start, end, path)`, `audio_chunks(path, seconds)` — нормализация/нарезка                                          |
| `services/asr_service.py`                      | `ASRService(cfg.asr).transcribe_audio(path)` → ASRResult; `save_result(result, path)`, `transcribe_and_save(path)`                                                                        |
| `services/diarization_service.py`              | `DiarizationService(cfg.diarization).diarize(audio)`; `align(asr, turns, audio, clips_dir)`                                                                                                  |
| `services/speaker_identification_service.py`   | `SpeakerIdentificationService(cfg.speaker, repository)`; `embed_paths(label, files)`, `load_database()`, `match(embedding, unknown_number)`, `identify(speech)`; EmbeddingGemmaEncoder |
| `services/diarization_lm_service.py`           | `DiarizationLMService(cfg.diarization_lm, client).refine(transcript, artifact_dir=None)`; `prepare(transcript)` строит валидируемые фрагменты                     |
| `services/llm_service.py`                      | `LLMService(cfg.qwen, client).generate_summary(transcript, artifact_dir=None)`; `save_summary(summary, path)`; SYSTEM_PROMPT                                                                 |
| `services/document_service.py`                 | `DocumentService(DocumentConfig(...)).generate_protocol(protocol)`; `create_template(output_path, source_path=None)`                                                                         |
| `services/ollama_runtime.py`                   | `create_client(cfg)`, `check_models(client, names)`, `required_models(cfg)`, `unload_model(client, name)`                                                                                |
| `services/pipeline_service.py`                 | `PipelineService.process_meeting`; внедрение отдельных сервисов через constructor для тестов/интеграции                                      |
| `services/pipeline_errors.py`                  | PipelineError/PipelineFormatError с именем проваленного этапа                                                                                                            |
| `services/speaker_service.py`                  | `add_speaker_with_audio`, `add_samples_to_speaker`, `get_speaker_profile_by_employee_id`, `list_all_profiles` — регистрация/обработка эталонов              |
| `database/db_manager.py`                       | `init_db()`, `get_db_session()` — таблицы и контекст транзакции                                                                                                   |
| `database/speaker_repository.py`               | CRUD сотрудников, voice samples, активность, employee_id, статистика                                                                                              |
| `database/models.py`                           | SQLAlchemy таблицы сотрудников/образцов                                                                                                                                |
| `models/asr_models.py`                         | ASRResult, ASRSegment, WordTimestamp                                                                                                                                                             |
| `models/ml_models.py`                          | AudioInput, DiarizationResult/Turn, DiarizedSpeech, VoiceEmbedding, SpeakerIdentity, DiarizationLMInput                                                                                          |
| `models/protocall_models.py`                   | IdentifiedSegment, MeetingTranscript, ProtocolSummary, ActionItem, ProtocolDocument; проверки времени и фактов                                                             |
| `models/protocol_models.py`                    | Совместимые re-export модели протокола                                                                                                                                 |
| `models/speaker_models.py`                     | Данные регистрации/редактирования сотрудников и образцов                                                                                      |
| `configs/pipeline_config.py`                   | Единый YAML: пути от YAML, настройки устройств/моделей, URL, env override                                                                                   |
| `configs/asr_config.py`, `llm_config.py`     | Прежние отдельные настройки; полный pipeline использует PipelineConfig                                                                                  |
| `configs/document_config.py`                   | Шаблон и каталог DOCX                                                                                                                                                              |
| `configs/speaker_config.py`                    | SpikerConfig: бизнес-правила из каталога БД                                                                                                                             |
| `logging_config.py`                            | Настройка журналов CLI и датасета                                                                                                                                      |
| `evaluation.py`                                | WER/CER, DER, идентификация, калибровка, точное сравнение фактов                                                                                     |
| `scripts/`                                     | Входы всех CLI из этого руководства; evaluate-meeting/calibrate-speakers описаны ниже                                                                      |
| `preprocessed/unification_dataset.py`          | Склейка размеченных WAV/CSV со сдвигом времени; не обучение и не inference                                                                        |
| `__init__.py`                                  | Python-пакеты; отдельного запуска не требуют                                                                                                                     |

Корневой `config.py` задаёт каталоги БД/данных/журналов; `pyproject.toml` —
зависимости и CLI; `uv.lock` фиксирует разрешённые версии; `pipeline.yaml` — inference.
Для БД используйте `with get_db_session() as session:` и `SpeakerRepository(session)`;
repository действует только в этом контексте. Для удалённого LLM явно передавайте
`create_client(cfg)`; LLMService без клиента использует адрес из окружения Ollama.

### Примеры самостоятельного использования сервисов

Ниже — Python-код для вашего серверного скрипта, запускаемого из корня проекта.
ASR, диаризация и идентификация связаны контрактами, поэтому их можно собрать
самостоятельно без Qwen и Word:

```python
from pathlib import Path
from source.configs.pipeline_config import PipelineConfig
from source.database.db_manager import init_db, get_db_session
from source.database.speaker_repository import SpeakerRepository
from source.services.audio_service import prepare_audio
from source.services.asr_service import ASRService
from source.services.diarization_service import DiarizationService
from source.services.speaker_identification_service import SpeakerIdentificationService
from source.models.protocall_models import MeetingTranscript

cfg = PipelineConfig.load(Path("pipeline.yaml"))  # config.py читает серверный .env
work = Path("data/processed/manual_run")
work.mkdir(parents=True, exist_ok=True)

audio = prepare_audio(Path("data/raw/meeting.wav"), work / "audio.wav")
asr_service = ASRService(cfg.asr)
asr = asr_service.transcribe_audio(audio.path)
asr_service.save_result(asr, work / "asr.json")
del asr_service

diarizer = DiarizationService(cfg.diarization)
turns = diarizer.diarize(audio)
speech = DiarizationService.align(asr, turns, audio, work / "clips")
del diarizer

init_db()
with get_db_session() as session:
    identifier = SpeakerIdentificationService(cfg.speaker, SpeakerRepository(session))
    segments, identities, embeddings = identifier.identify(speech)
    del identifier

transcript = MeetingTranscript(
    meeting_id="manual_run", audio_file=str(audio.path),
    total_duration=audio.duration, segments=segments,
)
(work / "transcript_before_refinement.json").write_text(
    transcript.model_dump_json(indent=2), encoding="utf-8"
)
```

Для ограниченной VRAM удобнее полный PipelineService: он дополнительно собирает
неиспользуемые объекты и очищает CUDA-кэш перед следующими моделями.
Созданную вручную стенограмму можно передать CLI `refine`, затем `summarize` из раздела
«Артефакты и отдельные этапы». Для обращения к БД без обработки аудио:

```python
from source.database.db_manager import init_db, get_db_session
from source.database.speaker_repository import SpeakerRepository

init_db()
with get_db_session() as session:
    repo = SpeakerRepository(session)
    employee = repo.get_speaker_by_employee_id("EMP001")
    if employee is not None:
        active_samples = repo.get_speaker_samples(employee["id"], active_only=True)
        print(employee["full_name"], len(active_samples))
```

Сессия закрывается при выходе из `with`; не сохраняйте repository для последующей
работы за пределами этого контекста. Для добавления через Python используйте
`SpeakerService(repo).add_speaker_with_audio(SpeakerCreate(...), [Path(...)])`,
чтобы вместе с SQL-записью выполнить обработку и сохранение аудио.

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
uv run --no-sync calibrate-speakers --trials trials.json --output data/processed/calibration.json
```

Команда выбирает минимум balanced error, затем FAR; обучения нет. Перенесите
`speaker_similarity_threshold` в YAML и проверьте на отдельном тестовом наборе.
При смене модели, микрофонов, preprocessing или профилей повторите калибровку.

Для оценки подготовьте вручную проверенный reference.json (поля можно опускать):

```json
{
  "text": "Точная расшифровка без имён и времени",
  "turns": [{"start": 0, "end": 4, "speaker_label": "person1"}],
  "identities": {"SPEAKER_00": "1"},
  "decisions": [], "tasks": [], "responsible": [], "deadlines": []
}
```

В identities ключи — все акустические метки данного запуска, значения — числовые
ID сотрудников SQLite **в виде строк**, не табельные номера; неизвестный — null.

```sh
uv run --no-sync evaluate-meeting --run RUN --reference reference.json
```

`RUN/evaluation.json` содержит WER/CER, DER до и после текстовой коррекции, identification accuracy/FAR/FRR,
точное сравнение фактов, время. DER до коррекции рассчитывается по `diarization.json`, после — по речевым
интервалам слов/сегментов `transcript.json`; это разные покрытия времени,
а не полная реконструкция перекрывающейся речи. Сравнение фактов не семантическое.
Оценивайте качество на нескольких независимых русских совещаниях,
сравнивая также `diarization_lm.enabled: true` и `false`. Цитата в тексте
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
uv run --no-sync python -m source.preprocessed.unification_dataset
```

Входной формат описан в модуле, вход — config.RZD_LABELING_DIR, результат —
data/processed/rzd_results/combined.wav и combined.csv. Проверьте несколько
входных файлов перед объединением полного набора.

## Диагностика ошибок

| Симптом                 | Действие                                                                                                                      |
| ------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------- |
| Connection refused/timeout     | Проверить адрес, службу Ollama, интерфейс, сеть; localhost относится к машине Python |
| Model missing                  | Сравнить полное имя и тег с ollama list нужного сервера                                           |
| Unknown model architecture     | Обновить Ollama до версии с поддержкой архитектуры; повторить probe                    |
| CUDA unavailable               | Согласованные CUDA torch/torchaudio либо три секции CPU                                                     |
| cuDNN/cuBLAS missing           | Библиотеки CTranslate2 по официальной инструкции; PATH/LD_LIBRARY_PATH                               |
| 401/403 Hugging Face           | Условия модели и авторизация пользователя запуска                                         |
| OOM                            | Проверить nvidia-smi/ollama ps, контекст, токены, чужие процессы                                  |
| Invalid JSON / Evidence absent | Проверить сохранённый ответ Qwen, параметры и вход; повторить summarize               |
| Неверное имя        | Активные образцы, model_id, калибровка; LLM не угадывает ФИО                                   |

При сбое полного запуска сохраняется manifest с именем этапа и ошибкой.
Проверку моделей и обработку аудио запускайте на Ubuntu. В этом рабочем
репозитории приложение к серверу не подключено; серверный запуск не выполнялся.
