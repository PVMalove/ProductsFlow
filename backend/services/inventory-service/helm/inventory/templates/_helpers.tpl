{{- define "inventory.fullname" -}}
{{- $name := default .Chart.Name .Values.nameOverride -}}
{{- if .Values.fullnameOverride -}}
{{- .Values.fullnameOverride | trunc 47 | trimSuffix "-" -}}
{{- else if contains $name .Release.Name -}}
{{- .Release.Name | trunc 47 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name $name | trunc 47 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}

{{- define "inventory.labels" -}}
app.kubernetes.io/part-of: productsflow
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}

{{- define "inventory.selector" -}}
app.kubernetes.io/name: {{ include "inventory.fullname" .root }}-{{ .component }}
app.kubernetes.io/instance: {{ .root.Release.Name }}
{{- end -}}

{{- define "inventory.podSecurity" -}}
automountServiceAccountToken: false
{{- with .Values.image.pullSecrets }}
imagePullSecrets:
  {{- toYaml . | nindent 2 }}
{{- end }}
securityContext:
  runAsNonRoot: true
  runAsUser: 10001
  runAsGroup: 10001
  fsGroup: 10001
  seccompProfile:
    type: RuntimeDefault
{{- end -}}

{{- define "inventory.container" -}}
image: "{{ .Values.image.repository }}:{{ .Values.image.tag }}"
imagePullPolicy: {{ .Values.image.pullPolicy }}
securityContext:
  allowPrivilegeEscalation: false
  readOnlyRootFilesystem: true
  capabilities:
    drop: ["ALL"]
{{- end -}}

{{- define "inventory.runtimeEnv" -}}
- name: APP_ENV
  value: {{ .Values.config.environment | quote }}
- name: INVENTORY_DATABASE_URL
  valueFrom:
    secretKeyRef:
      name: {{ .Values.secrets.database }}
      key: url
{{- with .Values.observability.otlpEndpoint }}
- name: OTEL_EXPORTER_OTLP_ENDPOINT
  value: {{ . | quote }}
{{- end }}
{{- end -}}

{{- define "inventory.mongoEnv" -}}
- name: INVENTORY_MONGO_URL
  valueFrom:
    secretKeyRef: {name: {{ .Values.secrets.mongo }}, key: url}
- name: INVENTORY_MONGO_DATABASE
  value: {{ .Values.mongo.database | quote }}
- name: INVENTORY_MONGO_WRITE_CONCERN
  value: {{ .Values.mongo.writeConcern | quote }}
- name: INVENTORY_MONGO_READ_PREFERENCE
  value: {{ .Values.mongo.readPreference | quote }}
{{- end -}}
