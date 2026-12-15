# Запуск и эксплуатация

## Установка

Python 3.10+. Все команды выполняются из корня репозитория, где находятся `parser.py` и `pyproject.toml`. Внутрь папки `materials_pipeline` переходить не нужно. Строку приглашения PowerShell `PS ...>` копировать не нужно.

В Windows можно использовать окружение без активации:

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install .
.venv\Scripts\python.exe parser.py
```

Далее `python` означает интерпретатор выбранного окружения. Для разработки установите `python -m pip install -e ".[dev]"`; для PostgreSQL — `python -m pip install ".[postgres]"`. Установка только runtime-зависимостей также доступна через `requirements.txt`.

## Общий сбор

```powershell
python parser.py
python parser.py --limit 1 --max-documents 1 --norm-limit 3 --out output/check
```

Эквиваленты: `python parser.py --source all`, `python -m materials_pipeline run`, установленная команда `materials-pipeline run`.

Этапы: первая страница категории ТЕХНОНИКОЛЬ → первая страница Дом Лента → PDF производителя → подбор и загрузка нормативных кандидатов → общий JSONL. По умолчанию обрабатываются до пяти позиций каждого источника, до трёх PDF на материал и до трёх нормативных кандидатов. Пагинация категорий в общем режиме отключена; карточки и документы загружаются отдельными запросами.

`--category` задаёт категорию ТЕХНОНИКОЛЬ, `--retailer-url` — страницу Дом Лента. `--query` добавляет тематические слова к подбору нормативов. `--pdf-max-pages` ограничивает число страниц нормативного PDF (по умолчанию 1500). Большие документы обрабатываются с выводом прогресса. Общий сбор завершается после обработки; расписания нет.

```text
output/combined/
  latest.json
  runs/<run_id>/
    run_report.json
    technonicol/materials.json
    technonicol/materials.txt
    domlenta/listings.json
    corpus/
    normatives/search.json
    nlp.jsonl
```

При общем запуске `--timeout` задаёт тайм-аут сетевых операций в секундах для всех источников, включая PDF. `--attempts` ограничивает число попыток с учётом первой. При тайм-ауте или временной ошибке HTTP (например, 503) парсер повторяет запрос с задержкой. Для карточек повторяется вся задача рабочего процесса. `--task-timeout` должен превышать `--timeout`.

Если выгрузка содержит 0 записей, проверьте `errors` в `run_report.json`. При недоступности сайта можно заново экспортировать ранее собранные данные с помощью `export-nlp`, указав пути к корпусу и материалам одного предыдущего запуска. Дата сбора данных при этом сохраняется.

Каждый запуск изолирован. `latest.json` указывает на последний отчёт. Отчёт сохраняется после каждого этапа и содержит абсолютные пути, лимиты и ошибки. Корпус по умолчанию также изолирован; `--root` задаёт его базовую папку, внутри которой создаётся каталог запуска.

Код завершения 0 означает отсутствие зарегистрированных ошибок сбора; 2 — частичный результат. HTTP 503 у продавца не останавливает документы, нормативы и экспорт. `complete` не подтверждает качество фактов; `partial` не означает потерю всех результатов. Остановленный вручную запуск может остаться в статусе running.

## Проверка без сети

```powershell
python parser.py --source domlenta --text examples/domlenta_category.txt --root output/demo/corpus --out output/demo/listings.json
python -m materials_pipeline export-nlp --root output/demo/corpus --out output/demo/nlp.jsonl
```

Пример синтетический, без реальных цен и подтверждённого города. Подробности — [examples/README.md](../examples/README.md).

## Отдельные источники

```powershell
python parser.py --source technonicol --limit 5 --max-pages 20 --out output/foam
python -m materials_pipeline documents --materials output/foam/materials.json --root corpus --max-documents 3
python -m materials_pipeline export-nlp --root corpus --materials output/foam/materials.json --out output/foam/nlp.jsonl

python parser.py --source domlenta --limit 16 --refresh --out output/domlenta/listings.json
python parser.py --source domlenta --html path/to/category.html
python parser.py --source domlenta --text path/to/category.txt

python parser.py --source normative --match 30244
```

Прямой доступ Дом Лента может возвращать 503; код не обходит защиту. Для явного импорта в общем запуске есть `--domlenta-html` и `--domlenta-text`. Ранее сохранённый снимок автоматически вместо сети не используется.

В отдельных режимах кеш используется повторно; `--refresh` запрашивает исходники заново. Для общего запуска создаётся новый корпус, поэтому старые выгрузки в него не подмешиваются. Интервал запросов регулируется по источнику через `.materials_network/`; для нескольких процессов/контейнеров нужен общий `MATERIALS_RATE_LIMIT_ROOT`.

## Нормативы и локальные файлы

```powershell
python -m materials_pipeline sources
python -m materials_pipeline registry config/registry_manifest.json --root corpus --download-text
python -m materials_pipeline collect config/normative_manufacturer_copies.json --root corpus
python -m materials_pipeline import-document path/to/document.pdf --url https://source.example/document.pdf --kind normative_document --metadata path/to/metadata.json --root corpus
```

Манифест содержит конкретные `source`, `url`, `kind`, `metadata`. Источник должен быть явно разрешён. Страница публикации не обязательно является полным текстом: команда `collect` не обходит вложения. Для поиска прямых PDF на одной странице используется `normative-page` (`parser.py --source normative`). Карточка реестра, документ и копия производителя различаются. Ссылка, введённая при локальном импорте, — заявленное, а не проверенное происхождение.

## Передача в отдельный NLP-проект

После общего сбора перейдите в корень NLP-репозитория и прочитайте указатель последнего запуска парсера. Для текущего расположения соседних папок в PowerShell:

```powershell
$run = Get-Content ..\tn_materials_parser\output\combined\latest.json -Raw | ConvertFrom-Json
python -B -m materials_nlp extract $run.outputs.nlp --out output/annotations.jsonl
```

При другом имени папки парсера скорректируйте путь к latest.json. Если использовали `--out output/check`, указатель будет в output/check/latest.json. Перед обработкой смотрите status и run_report.json: partial содержит полезные результаты и явные пропуски источников. Архивные JSONL можно передавать напрямую по их новому пути.

## Предложения продавцов

```powershell
python -m materials_pipeline offers-import config/offers.example.json --out output/offers.json
python -m materials_pipeline offers-compare output/offers.json --material-id MATERIAL_ID --variant-id VARIANT_ID --city Москва --quantity 10 --unit m2 --out output/comparison.json
```

Пример намеренно содержит неподтверждённое и устаревшее наблюдение; он не должен попасть в рекомендации. Для сравнения нужны подтверждённое исполнение производителя, свежая цена, наличие, единица, валюта и налоговый контекст. `--lat`, `--lon`, `--radius-km` фильтруют магазины по прямому расстоянию; `--include-nearby` допускает соседние города, `--district` сравнивает указанное текстовое поле района. Для доставки требуются `--delivered --delivery-destination ...` и известная цена именно до этого назначения. Неизвестная доставка не равна нулю.

## PostgreSQL и Docker

Для обычного сбора БД не нужна. Расширение postgres добавляет драйвер, `DATABASE_URL` задаёт подключение.

```powershell
python -m materials_pipeline db-init
python -m materials_pipeline db-import --root corpus --materials output/foam/materials.json
python -m materials_pipeline enqueue config/normative_manufacturer_copies.json --run-id norms-001
python -m materials_pipeline queue-worker --agent-id agent-a --root corpus
```

В `.env.example` приведены только шаблоны. Для Docker создайте `.env`, задайте пароль и выполните `docker compose up --build -d`. БД и два агента используют общий том. Задачи создаются отдельно: `docker compose run --rm agent-a enqueue /app/config/normative_manufacturer_copies.json --run-id norms-001`.

Очередь сейчас обрабатывает документы, а не весь конвейер каталогов. Исходники и ограничитель запросов должны быть общими для агентов. Доступна начальная идемпотентная схема; автоматических миграций будущих версий нет. Интеграционный запуск на реальной БД требует отдельной проверки.

## Проверки и разработка

```powershell
python -m pip install -e ".[dev]"
python -B -m unittest discover -s tests -v
python -m ruff check --no-cache .
python -m ruff format --check --no-cache .
python -m pip wheel --no-deps . --wheel-dir dist
```

Основные тесты используют версионируемые синтетические исходники, временные папки и подмену HTTP. Для них не нужны сеть, предыдущий output, PDF-корпус или соседний NLP-проект. PostgreSQL-тесты включаются только при `RUN_POSTGRES_TESTS=1` и `DATABASE_URL` отдельной тестовой БД; они создают изолированную временную схему.

CI проверяет установку, код и тесты на Windows/Linux, Python 3.10/3.13, и сборку wheel. Наличие workflow не означает, что удалённый запуск уже прошёл. Изменения адаптера проверяйте на разрешённых контрольных примерах; реальные выгрузки и секреты в Git не добавляются.

## Локальные данные после уборки

Предыдущие output, corpus, validation_live и sample_output сохранены рядом с репозиторием в `../parser_artifacts/cleanup-*/`. Внутри есть `manifest.json` с соответствием старых и новых путей, а также копия прежней документации. Сами исходники не редактировались; абсолютные пути исторических отчётов описывают старое расположение. Для NLP укажите фактический архивный JSONL. Новый запуск снова создаст нужные рабочие папки автоматически.
