# Identity · Безопасность

Адаптеры хеширования паролей, JWT и JWKS.

## Состав

- [`keys.py`](keys.py)
- [`password_hasher.py`](password_hasher.py)
- [`tokens.py`](tokens.py)
- [`verifier.py`](verifier.py)

## Правило слоя

Роли и правила доступа проверяют хост и прикладной слой. Секреты передаются процессу через конфигурацию.

[Описание родительского слоя](../README.md)
