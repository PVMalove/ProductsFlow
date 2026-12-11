# Test Support · Тестовая инфраструктура

- [PostgreSQL](src/test_support/postgres.py) предоставляет контейнер, движок и сессии.
- [RabbitMQ](src/test_support/rabbitmq.py) предоставляет брокер и настройки тестовых соединений.
- [Redis](src/test_support/redis.py) поднимает изолированное хранилище для тестов.
- [FakeUnitOfWork](src/test_support/unit_of_work.py) позволяет проверять транзакционное поведение прикладного сценария.

Пакет подключается к тестам. Интеграционные проверки используют отдельные контейнеры и не обращаются к данным рабочей среды.

Из `backend/` выполните `make check pkg=test-support` и `make test pkg=test-support`.

`test_support.sqlserver` предоставляет `sqlserver_connection`. Для вызова
`url()` с последующим подключением через SQLAlchemy нужны `aioodbc` и
Microsoft ODBC Driver 18. Образ можно выбрать через
`PRODUCTSFLOW_TEST_SQLSERVER_IMAGE`.
