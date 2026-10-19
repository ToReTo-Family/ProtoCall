# Работа с действующим ProtoCall: контейнеры и обновления

Команды ниже выполняются в терминале **Linux-сервера с Docker и GPU**, из корня
проекта. Редактирование файлов на другом компьютере само по себе сервер не обновляет.
Сначала перенесите или получите нужную версию исходников на сервере.

## Сколько контейнеров и кто за что отвечает

В `docker-compose.yml` объявлено **8 сервисов**: обычно работают **7 постоянных
контейнеров**, а `migrate` завершается после применения миграций. Фактическое число
запущенных контейнеров зависит от состояния сервера и масштабирования; проверить
его можно командами ниже. Ollama в этом Compose не запускается — это внешняя служба.

| Сервис   | Назначение                                                                               | Образ               |
| -------------- | -------------------------------------------------------------------------------------------------- | ------------------------ |
| `web`        | Nginx, собранный React-интерфейс, проксирование `/api`            | `protocall-web:local`  |
| `api`        | FastAPI: пользователи, совещания, файлы, задания                  | `protocall-api:local`  |
| `worker-cpu` | Celery CPU-очередь, чат с Ollama, экспорт и диспетчеризация | `protocall-api:local`  |
| `worker-gpu` | ASR, диаризация, идентификация, LLM и голосовые образцы    | `protocall-ml:local`   |
| `scheduler`  | Celery Beat: периодический запуск диспетчера заданий           | `protocall-api:local`  |
| `migrate`    | Однократное обновление схемы БД через Alembic                     | `protocall-api:local`  |
| `postgres`   | Постоянные данные пользователей, совещаний и заданий | `postgres:17-bookworm` |
| `redis`      | Очередь Celery и служебное состояние                                     | `redis:7.4-alpine`     |

GPU-worker работает с concurrency=1. CPU-worker — concurrency=2.
Настройки устройств NVIDIA применяются к машине Docker Engine.

```bash
docker compose --env-file .env.web ps -a
docker compose --env-file .env.web config --services
docker compose --env-file .env.web images
docker compose --env-file .env.web logs --tail=100 api worker-gpu
```

`.env.web` нужен не только контейнерам: `--env-file` передаёт значения для
подстановки `${POSTGRES_PASSWORD}`, порта и других параметров в Compose.
Полный `docker compose config` может раскрыть секреты; для списка сервисов достаточно
`config --services`.

## Где лежат постоянные данные

| Volume          | Что хранится                                                                                            |
| --------------- | ------------------------------------------------------------------------------------------------------------------ |
| `pg_data`     | PostgreSQL                                                                                                         |
| `redis_data`  | AOF Redis                                                                                                          |
| `app_data`    | Загруженные записи, рабочие файлы и результаты веб-приложения |
| `model_cache` | Кэш Python-моделей GPU-worker                                                                            |

При стандартном имени проекта Docker обычно добавляет префикс `protocall_`.
Фактические имена проверяются через `docker volume ls` и `docker inspect`.
Каталог `data/web` на хосте не является автоматической копией именованного volume.

Не выполнять `down -v` или `docker volume prune` как способ обновления: это может
удалить постоянные данные. Обычное пересоздание контейнера сохраняет подключённые volumes.

## Чем отличаются restart, build и up

- `restart` перезапускает существующий контейнер с прежним образом и окружением.
- `build` создаёт новый образ из исходников, но не заменяет работающий контейнер.
- `up -d` создаёт/пересоздаёт контейнер при изменении образа или конфигурации.
- `--force-recreate` принудительно пересоздаёт указанный контейнер.
- `--no-deps` ограничивает операцию выбранными сервисами; зависимости должны уже работать.

Исходники копируются в образы через Dockerfile. Поэтому после изменения CSS,
React или Python простой `restart` новый код не подхватит. Поведение подтверждено
документацией Docker: [restart](https://docs.docker.com/reference/cli/docker/compose/restart/),
[up](https://docs.docker.com/reference/cli/docker/compose/up/).

Для обычного перезапуска без изменения кода, образов и окружения:

```bash
docker compose --env-file .env.web restart api worker-cpu scheduler worker-gpu web
docker compose --env-file .env.web ps
```

После изменения исходников используйте build/up из разделов ниже. После изменения
схемы БД сначала выполните порядок из раздела «Миграции».

## Обновить только интерфейс

Для изменений в `frontend/`:

```bash
git status --short
docker compose --env-file .env.web build web
docker compose --env-file .env.web up -d --no-deps web
docker compose --env-file .env.web ps
docker compose --env-file .env.web logs --tail=50 web
```

После обновления проверить вход, обе темы и основные экраны. При необходимости
выполнить принудительное обновление страницы браузера. GPU-worker не пересобирается.

## Обновить Python-код

`webapp/` копируется и в API-образ, и в ML-образ. При изменении общих контрактов,
заданий или ML-адаптера обновлять потребителей согласованно.

```bash
docker compose --env-file .env.web build api worker-gpu
# После сборки выбрать окно без активной обработки записей.
docker compose --env-file .env.web up -d --no-deps api worker-cpu scheduler worker-gpu
docker compose --env-file .env.web ps
docker compose --env-file .env.web logs --tail=100 api worker-cpu scheduler worker-gpu
```

При изменении ML-сервисов или скриптов в `source/` достаточно собрать и пересоздать
`worker-gpu`. При изменении общих `source/models/` обновлять также API/CPU-образы:
они тоже содержат эти модели.
У него `stop_grace_period: 10m`, но не стоит считать это гарантией завершения любой
длинной записи: перед обновлением проверить активные задания в администрировании.
Не запускать массовое пересоздание во время обработки без необходимости.

## Изменить настройки

### Обновление Python-зависимостей через uv

Единственный источник Python-зависимостей — `pyproject.toml` и `uv.lock`.
После изменения версий или групп на Linux выполните uv 0.12.23:

```bash
uv lock
uv lock --check
git diff -- pyproject.toml uv.lock
```

Оба файла должны попасть в один коммит. Для локальной веб-разработки используйте
`uv sync --locked --group dev`; для полного ML-окружения добавьте `--extra ml`.
Последующие команды запускайте через `uv run --no-sync`, чтобы не менять уже
установленное окружение. Обычный `uv sync` без `--extra ml` удаляет ML-пакеты.

Docker устанавливает зависимости только при сборке: база без ML для API,
CPU-worker, scheduler и миграций; база с extra `ml` для GPU-worker и лаборатории.
Исходники копируются после слоя сторонних зависимостей. При изменении только
кода Docker повторно использует этот слой; кэш BuildKit `/root/.cache/uv`
помогает при изменении lockfile. Не используйте `--no-cache` и очистку build-кэша
при обычном обновлении. Первый запуск сборки на новой машине требует загрузки
пакетов; uv сам по себе не устраняет эту загрузку.

При переходе с прежних образов один раз пересоберите Python-образы и примените
их в согласованное окно без активной обработки:

```bash
git pull --ff-only origin protocall
docker compose --env-file .env.web build api worker-gpu
docker compose --env-file .env.web stop api worker-cpu scheduler worker-gpu
docker compose --env-file .env.web run --rm --no-deps migrate
docker compose --env-file .env.web up -d --no-deps api worker-cpu scheduler worker-gpu
```

Лаборатория использует отдельный образ, его обновление:

```bash
docker compose -f docker-compose.lab.yml build lab
```

Рестарт готового контейнера не устанавливает зависимости. Загрузка весов моделей
отдельна от установки Python-пакетов; веса сохраняются в `model_cache`
(лаборатория использует `lab_model_cache`).

### Настройки приложения

| Изменение                              | Действие                                                                                                                      |
| ----------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------- |
| CSS/React                                       | Сборка и пересоздание `web`                                                                                      |
| ML-сервисы и скрипты `source/` | Сборка и пересоздание `worker-gpu`                                                                               |
| Общие `source/models/`                   | Сборка API и ML, пересоздание потребителей                                                             |
| Общий `webapp/`                          | Сборка API и ML, пересоздание соответствующих сервисов                                      |
| Зависимости                          | Согласованное обновление lock-файла и сборка затронутых образов                   |
| `.env.web`                                    | Пересоздание сервисов, использующих изменённые переменные                         |
| `pipeline.yaml`                               | Применение к новым заданиям GPU-worker; см. пояснение ниже                                     |
| Миграция БД                           | Резервная копия, сборка нового API-образа, `migrate`, обновление потребителей |

`pipeline.yaml` подключён в `worker-gpu` как read-only bind mount и читается при
создании конфигурации задания. Для однозначного применения файла, особенно после
замены редактором через новый inode, пересоздать GPU-worker после окончания работ:

```bash
docker compose --env-file .env.web up -d --no-deps --force-recreate worker-gpu
```

Изменение `.env.web` требует пересоздания, а не простого restart. Внешняя Ollama
обслуживается отдельно; перезапускать её для обновления интерфейса не требуется.

## Миграции

Общий справочник спикеров требует миграции `0003_shared_speakers`.
Она сохраняет существующие базы, карточки и образцы, добавляет владельцев
спикеров и связи для использования общих карточек в нескольких базах.
Перед обновлением дождитесь завершения обработки и сделайте резервную копию.
Из корня проекта на Linux-сервере:

```bash
git pull --ff-only origin protocall
docker compose --env-file .env.web build api worker-gpu web
# Остановить Python-сервисы, чтобы старый код не писал в новую схему.
docker compose --env-file .env.web stop api worker-cpu scheduler worker-gpu
docker compose --env-file .env.web run --rm --no-deps migrate
docker compose --env-file .env.web up -d --no-deps api worker-cpu scheduler worker-gpu web
docker compose --env-file .env.web ps
docker compose --env-file .env.web logs --tail=100 migrate api worker-cpu worker-gpu
```

PostgreSQL и Redis при обновлении существующего стека должны уже работать;
для первого запуска следуйте [WEB_DEPLOYMENT.md](WEB_DEPLOYMENT.md).
Одноразовый `run` создаёт отдельный контейнер:
[документация Docker](https://docs.docker.com/reference/cli/docker/compose/run/).

После обновления общий справочник открывается через «Базы спикеров → Общая база
спикеров». Пользователь добавляет и редактирует свои карточки и образцы,
администратор может изменять любые. Общих спикеров можно подключать к нескольким
базам и выбирать прямо в пресетах. Администрирование находится в
«Настройки → Администрирование» и доступно только администратору.

Чат доступен сразу после создания совещания: перетащите DOCX/TXT/MD в большую
зону загрузки и введите требования в поле сообщения. Файл и запрос отправляются
вместе. До окончания обработки можно обсуждать шаблон; после обработки —
уточнять факты и предлагать правки к протоколу. Последующие вопросы сохраняют
последний шаблон. Задания чата выполняются CPU-worker через внешнюю Ollama;
сами ML-этапы остаются в GPU-очереди. Правки документа применяются кнопкой.

## Запустить тестовый режим и увидеть метрики

Лаборатория работает отдельным Compose-проектом и не требует перезапуска
рабочего приложения. При изменении исходников достаточно пересобрать её образ:

```bash
docker compose -f docker-compose.lab.yml build lab
docker compose -f docker-compose.lab.yml run --rm lab --help
docker compose -f docker-compose.lab.yml run --rm lab run --split validation
```

До первого прогона подготовьте `experiments/dataset.json`, `gallery.json`, аудио
и эталонную разметку по [TRAINING_MODE.md](TRAINING_MODE.md). `init` выполняйте
только для нового пустого каталога; существующие эксперименты переинициализировать
не нужно. Каждый `run --rm` создаёт новый одноразовый контейнер, поэтому отдельная
команда `restart lab` не требуется.

В конце прогона выводится `/lab/runs/RUN_ID`. На хосте результаты доступны в
`experiments/runs/RUN_ID/`; в `evaluation.json` каждой записи находятся WER/CER,
DER и метрики идентификации, если они поддержаны эталоном, а в `manifest.json` —
время этапов. Просмотр отчёта и калибровка:

```bash
# Вместо RUN_ID укажите имя каталога завершённого прогона.
docker compose -f docker-compose.lab.yml run --rm lab compare --runs RUN_ID
docker compose -f docker-compose.lab.yml run --rm lab calibrate --run RUN_ID
```

`compare` печатает метрики по записям и сохраняет JSON в `experiments/reports/`.
Для `calibrate` нужны истинные и ложные пары в validation-наборе; test-набор для
подбора порога не используется. Без эталонной разметки сохраняются результаты и
время, но качество не вычисляется. На общей GPU выделяйте окно без рабочих заданий.

## Резервная копия и откат

Перед изменениями БД или существенным обновлением согласовать окно без записи,
сохранить PostgreSQL и файловый volume в одном согласованном состоянии.
Пример резервной копии PostgreSQL для Linux shell:

```bash
mkdir -p backups
docker compose --env-file .env.web exec -T postgres pg_dump -U protocall -d protocall -Fc > backups/protocall-before-update.dump
test -s backups/protocall-before-update.dump
docker compose --env-file .env.web exec -T postgres pg_restore -l < backups/protocall-before-update.dump
```

Файловый `app_data` копировать отдельно: дамп БД не содержит аудио и документов.
Записать текущий Git commit и сохранить предыдущие образы отдельными тегами перед
сборкой (`docker image tag OLD_IMAGE backup-tag`). Пересборка использует те же теги
`:local`, поэтому сам по себе этот тег не является историей версий.

При откате вернуть сохранённый образ под используемый тег и выполнить `up -d --no-deps`
для затронутых сервисов. Откат кода не откатывает схему БД: это отдельная операция,
которая зависит от конкретной миграции и проверенной резервной копии.

## HTTPS

Если сервер запущен с `docker-compose.https.yml`, во всех командах обновления
использовать тот же набор файлов:

```bash
docker compose --env-file .env.web -f docker-compose.yml -f docker-compose.https.yml up -d --no-deps web
```

## Эксперименты

Использовать отдельный `docker-compose.lab.yml` и инструкцию
[TRAINING_MODE.md](TRAINING_MODE.md). Не объединять лабораторный Compose с основным.
У лаборатории свой образ, проект и кэш; рабочие PostgreSQL, Redis и `app_data`
к ней не подключаются. Общие GPU и Ollama всё равно означают конкуренцию за ресурсы.
