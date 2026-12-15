def runService(String service) {
    properties([
        disableConcurrentBuilds(),
        buildDiscarder(logRotator(numToKeepStr: '20', artifactNumToKeepStr: '10')),
        parameters([
            booleanParam(name: 'RUN_LOAD_TESTS', defaultValue: false, description: 'Проверить SLO тестового стенда'),
            choice(name: 'LOAD_PROFILE', choices: ['smoke', 'load', 'stress'], description: 'Профиль k6'),
            string(name: 'IMAGE_TAG', defaultValue: '', description: 'По умолчанию sha-<commit>'),
            booleanParam(name: 'PUSH_IMAGES', defaultValue: false, description: 'Опубликовать образ из master'),
            booleanParam(name: 'OPEN_GITOPS_PR', defaultValue: false, description: 'Создать PR с обновлением образа'),
            choice(name: 'GITOPS_ENV', choices: ['none', 'dev', 'prod'], description: 'Подготовить обновление Argo CD'),
        ])
    ])
    timeout(time: 40, unit: 'MINUTES') {
        def revision = sh(script: 'git rev-parse --short=12 HEAD', returnStdout: true).trim()
        def tag = params.IMAGE_TAG?.trim() ?: "sha-${revision}"
        if (!(tag ==~ /[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}/)) {
            error('Некорректный тег Docker')
        }
        def environment = params.GITOPS_ENV ?: 'none'
        if (!(environment in ['none', 'dev', 'prod'])) {
            error('Некорректное окружение')
        }
        if (params.PUSH_IMAGES && (env.BRANCH_NAME != 'master' || env.CHANGE_ID)) {
            error('Публикация разрешена только из master')
        }
        if (params.OPEN_GITOPS_PR && environment == 'none') {
            error('Выберите GITOPS_ENV для создания PR')
        }
        if (environment != 'none' && !params.PUSH_IMAGES) {
            error('Для обновления GitOps включите PUSH_IMAGES')
        }
        currentBuild.displayName = "#${env.BUILD_NUMBER} ${service} ${tag}"
        withEnv(["PF_SERVICE=${service}", "PF_TAG=${tag}", "PF_ENV=${environment}",
                 "PF_REPO=ghcr.io/pvmalove/productsflow/${service}-python"]) {
            dir('backend') {
                stage('Architecture and lint') {
                    sh 'make architecture-check'
                    sh 'make check pkg="$PF_SERVICE-service"'
                }
                stage('Tests') {
                    try {
                        sh 'PYTEST_ADDOPTS="--junitxml=$PWD/results-$PF_SERVICE.xml --cov-report=xml:$PWD/coverage-$PF_SERVICE.xml" make coverage pkg="$PF_SERVICE-service"'
                    } finally {
                        junit testResults: "results-${service}.xml", allowEmptyResults: true
                        archiveArtifacts artifacts: "coverage-${service}.xml", allowEmptyArchive: true
                    }
                }
                stage('Build and render') {
                    sh 'bash ci/build-service.sh'
                }
                if (params.RUN_LOAD_TESTS) {
                    stage('Load Test (k6 SLO gate)') {
                        if (env.BRANCH_NAME != 'master' || env.CHANGE_ID) {
                            error('Доступ к стенду разрешён только из master')
                        }
                        withCredentials([
                            string(credentialsId: "productsflow-loadtest-${service}-url", variable: 'BASE_URL'),
                            string(credentialsId: "productsflow-loadtest-${service}-token", variable: 'BEARER_TOKEN')
                        ]) {
                            try {
                                sh 'bash ci/load-service.sh'
                            } finally {
                                archiveArtifacts artifacts: "loadtest-${service}.json", allowEmptyArchive: true
                            }
                        }
                    }
                }
                if (params.PUSH_IMAGES) {
                    stage('Publish') {
                        withCredentials([usernamePassword(credentialsId: 'productsflow-registry-creds',
                            usernameVariable: 'PF_USER', passwordVariable: 'PF_TOKEN')]) {
                            sh '''
                                set +x
                                export DOCKER_CONFIG="$(mktemp -d)"
                                trap 'rm -rf "$DOCKER_CONFIG"' EXIT
                                printf '%s' "$PF_TOKEN" | docker login ghcr.io --username "$PF_USER" --password-stdin
                                docker push "$PF_REPO:$PF_TAG"
                            '''
                        }
                    }
                }
                if (environment != 'none') {
                    stage('GitOps values') {
                        sh '''
                            set -eu
                            chart="services/$PF_SERVICE-service/helm/$PF_SERVICE"
                            values="$chart/values-$PF_ENV.yaml"
                            yq -i '.image.repository = strenv(PF_REPO) | .image.tag = strenv(PF_TAG)' "$values"
                            helm lint "$chart" --strict --values "$values"
                            git diff -- "$values" > "gitops-$PF_SERVICE-$PF_ENV.patch"
                        '''
                        archiveArtifacts artifacts: "gitops-${service}-${environment}.patch", fingerprint: true
                        if (params.OPEN_GITOPS_PR) {
                            withCredentials([string(credentialsId: 'productsflow-gitops-token', variable: 'GH_TOKEN')]) {
                                sh 'bash ci/gitops-pr.sh'
                            }
                        }
                    }
                }
            }
        }
    }
}

return this
