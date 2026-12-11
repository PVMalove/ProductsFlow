# security-identity

Python-пакет для области ответственности `ProductsFlow.Security.Identity`.

Клиенты Identity и Keycloak, проверка JWT по JWKS и обмен токенами.

Проверка из `backend/`

```bash
make check pkg=security-identity
make test pkg=security-identity
```

Обновление JWKS выполняется одним запросом на экземпляр клиента. При сбое
загрузки применяется пауза, а неизвестный `kid` имеет отдельный лимит
обновлений. Из набора принимаются RSA-ключи подписи от 2048 бит с уникальным
`kid`.
