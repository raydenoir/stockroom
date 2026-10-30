# Воспроизводимые проверки

## Линтер, схема и тесты

```sh
docker compose --profile test up -d --wait postgres-test
uv sync --locked
uv run ruff check .
uv run ruff format --check .
uv run alembic upgrade head
uv run alembic check
uv run python -m scripts.export_openapi --check
uv run pytest -q
```

TEST_DATABASE_URL читается из окружения или .env. Имя базы должно быть
stockroom_test: тесты очищают её таблицы. Общую тестовую БД нельзя использовать
для xdist без изоляции схем. Полный Docker-вариант указан в README.

В набор входят атомарность многопозиционного заказа, гонки резерва и переходов,
повтор после commit без ответа, остановка процесса до commit, восстановление API,
параллельные worker, права, согласованность отчёта, CSRF, deadline и disconnect.

## HTTP-демо

```sh
uv run python -m app.demo --base-url http://127.0.0.1:18080 --output .artifacts/demo.json
```

Скрипт создаёт новый товар с остатком 5. Двадцать покупателей получают токены
до замера, затем стартуют через barrier. Ожидаемые out_of_stock считаются
отдельно от технических ошибок. p50/p95 относятся только к этим 20 попыткам,
а не к длительной производственной нагрузке.

## SQL-эксперименты

```sh
uv run python -m scripts.explain_orders --output .artifacts/order-list.json
uv run python -m scripts.explain_expiry --output .artifacts/expiry.json
```

Первый сравнивает список выданных заказов confirmed до и после составного
индекса на 100 тысячах синтетических строк. Второй - отбор просроченных
резервов среди 50 тысяч строк при разных долях backlog и разных cutoff.
Есть ANALYZE, прогрев, повторные EXPLAIN ANALYZE BUFFERS и сравнение ID результата.
Оба используют временные таблицы и не меняют рабочие заказы.

JSON сохраняется локально в .artifacts. Условия и планы важнее коэффициента
ускорения; стоимость обслуживания индекса при записи отдельно не измерялась.
CI запускает линтер, миграции, проверку OpenAPI и pytest. Статус удалённого
запуска следует смотреть в самом GitHub Actions после публикации.
