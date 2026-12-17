# Jenkins для сервисов ProductsFlow

Для каждого сервиса с Helm chart создайте Multibranch Pipeline с путём
`backend/services/<service>-service/ci/Jenkinsfile`. Агенту нужны Linux, Git,
Python 3.14, uv, Make, Docker с доступом к Testcontainers и Helm 3.
Jenkins использует плагины Pipeline, JUnit и Credentials Binding.

Пайплайн проверяет архитектуру и код пакета, запускает тесты с отчётом JUnit,
собирает образ и рендерит оба профиля Helm с его тегом. Catalog использует
sqlserver_runtime с ODBC, Storefront использует финальную стадию Dockerfile.
Для остальных сервисов команды хостов задаются в chart поверх runtime.

Публикация в GHCR включается через PUSH_IMAGES в сборке master. Предоставьте
данные доступа productsflow-registry-creds только доверенной задаче публикации.
По умолчанию тег состоит из sha- и первых 12 символов коммита.

Для GITOPS_ENV dev или prod установите на агенте Mike Farah yq v4.
После публикации Jenkins сохраняет патч values выбранного окружения.
Патч проходит через PR в master. Argo CD читает изменения после слияния.

## Проверка SLO

В доверенной сборке master включите `RUN_LOAD_TESTS` и выберите
`LOAD_PROFILE`. Установите k6 на агент. В Jenkins добавьте Secret Text
`productsflow-loadtest-<service>-url` с адресом тестового стенда и
`productsflow-loadtest-<service>-token` с токеном тестового пользователя.
Jenkins запускает только чтение, сохраняет JSON-отчёт даже при нарушении
порогов и останавливает публикацию при ошибке. Измеряется версия на стенде,
поэтому перед запуском проверьте, какой образ там развёрнут.
См. [сценарии](../loadtests/k6/README.md).

## GitOps PR

По умолчанию остаётся только патч. Для автоматического открытия PR после
публикации включите `OPEN_GITOPS_PR`, выберите `GITOPS_ENV` и установите
GitHub CLI. Secret Text `productsflow-gitops-token` должен иметь права
на запись Contents и Pull requests в PVMalove/ProductsFlow.
Скрипт проверяет текущий master, создаёт коммит только с выбранным
values-файлом и отправляет отдельную ветку без принудительной перезаписи.
Повторный запуск для той же ревизии может встретить существующую ветку.
Проверьте открытый PR перед повторной публикацией. Слияние и синхронизация
Argo CD остаются отдельными действиями. Локальный тест без сети и токенов
запускается из backend командой `bash ci/test-gitops.sh`.
