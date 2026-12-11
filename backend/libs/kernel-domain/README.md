# Kernel Domain · Доменное ядро

- [Entity](src/kernel_domain/entity.py) принимает идентификатор в обычном конструкторе и хранит доменные события.
- [ValueObject](src/kernel_domain/value_object.py) задаёт сравнение доменных значений.
- [Result](src/kernel_domain/result.py) и [ошибки](src/kernel_domain/errors.py) описывают ожидаемые исходы.
- [DomainEvent](src/kernel_domain/domain_event.py) определяет контракт события.

Пакет зависит от стандартной библиотеки Python. Правила отдельных предметных областей находятся в сервисах.

Из `backend/` выполните `make check pkg=kernel-domain` и `make test pkg=kernel-domain`.

`Enumeration` задаёт неизменяемый набор членов со стабильными числовыми ID,
строковыми именами и атрибутами поведения. Типы доменных событий хранят в нём
контрактные имена, которые используются при записи outbox и передаче по сети.
