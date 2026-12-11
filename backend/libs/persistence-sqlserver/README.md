# persistence-sqlserver

Адаптер `ProductsFlow.Persistence.SqlServer` на SQLAlchemy для Python. Хранит
потоки событий, inbox и outbox в SQL Server. Транзакция принадлежит вызывающему.
Существующие сервисы продолжают использовать свои настроенные хранилища.

Для асинхронного подключения установите ODBC Driver 18 и `aioodbc`, затем
передайте открытое SQLAlchemy-подключение `mssql+aioodbc` адаптеру. Схемы
`event_store_metadata` и `messaging_metadata` предназначены для миграций
потребителя.

Для установки драйвера Python используйте extra `persistence-sqlserver[odbc]`.
`SqlServerLeasedOutbox` и `SqlServerOutboxRetentionPruner` открывают короткие
транзакции через `AsyncEngine`. Интеграционная проверка запускается с
`PRODUCTSFLOW_TEST_SQLSERVER_DSN`, указывающим на выделенную тестовую БД.
