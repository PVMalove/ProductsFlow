# Payment

Payment владеет авторизацией, списанием, аннулированием и сверкой. Структура
сервиса следует общей схеме ProductsFlow.

- `src/core/domain` содержит агрегат авторизации, его состояния и порты.
- `src/core/application` содержит CQRS-сценарии и преобразование в публичные DTO.
- `src/contracts` содержит публичные DTO.
- `src/infrastructure` реализует хранение и подключение платёжного адаптера.
- `src/hosts` содержит HTTP API, мигратор, обработчики платёжных команд и публикацию outbox.

Docker Compose собирает отдельные цели `http_api`, `migrator`, `saga_worker` и
`outbox_worker`. HTTP API и обработчик команд используют тестовый платёжный
адаптер в явно заданном окружении dev/test. `prod`, `production` и пустой
`APP_ENV` блокируют запуск процессов, выполняющих операции PSP.

Из каталога `backend`:

```bash
make test pkg=payment-service
make check pkg=payment-service
make architecture-check
ORDER_PAYMENT_METHOD_TOKEN=unknown_capture uv run pytest tests/e2e/test_checkout_saga.py
```

### Доступ к авторизациям

HTTP API связывает новую авторизацию с субъектом JWT. Поиск, списание и
отмена доступны тому же субъекту. Повтор создания предъявляет тот же ключ,
владельца и параметры. Авторизации саги и строки, записанные до миграции
владельца, остаются доступны внутреннему обработчику команд Order. У старых
строк источник владельца отсутствует, поэтому HTTP API закрывает к ним доступ.

## Слои сервиса

- [Ядро](src/core/README.md)
- [Прикладной слой](src/core/application/README.md)
- [Доменный слой](src/core/domain/README.md)
- [Контракты](src/contracts/README.md)
- [Хосты](src/hosts/README.md)
- [Инфраструктура](src/infrastructure/README.md)
