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
