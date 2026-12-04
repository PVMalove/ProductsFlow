# Общие пакеты ProductsFlow

- [kernel-domain](kernel-domain/README.md). Доменное ядро.
- [kernel-platform](kernel-platform/README.md). Общие адаптеры и контракты.
- [observability](observability/README.md). Инструментация процессов.
- [test-support](test-support/README.md). Тестовая инфраструктура.

Библиотеки не импортируют код сервисов. Сервисы объявляют зависимость в своём `pyproject.toml`, workspace фиксирует версии в общем `uv.lock`.
