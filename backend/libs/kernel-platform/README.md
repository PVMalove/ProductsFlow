# Kernel Platform · Платформенные адаптеры

- [HTTP](src/kernel_platform/http) связывает доменные результаты с ответами REST и Problem Details.
- [Unit of Work](src/kernel_platform/unit_of_work.py) определяет явную фиксацию транзакции и откат.
- [Outbox](src/kernel_platform/outbox) сохраняет события для доставки в RabbitMQ и Kafka.
- [Consumer](src/kernel_platform/consumer.py) подтверждает обработку и использует повторную доставку.
- [gRPC-контракты](src/kernel_platform/grpc_contracts) определяют сообщения Catalog, Identity и Order.
- [Барьер владельца](src/kernel_platform/owner_barrier.py) связывает подпись подтверждения с пользователем, операцией и версией события.

Пакет содержит транспортные и транзакционные механизмы. Каждую очередь и обработчик компонует сервис, который им владеет.

Из `backend/` выполните `make check pkg=kernel-platform` и `make test pkg=kernel-platform`.
