{{/* SPDX-License-Identifier: AGPL-3.0-or-later */}}
{{- define "studio.tag" -}}{{ .Values.image.tag | default .Chart.AppVersion }}{{- end -}}
{{- define "studio.apiImage" -}}{{ .Values.image.prefix }}/studio-api:{{ include "studio.tag" . }}{{- end -}}
{{- define "studio.labels" -}}
app.kubernetes.io/name: studio
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ include "studio.tag" . | quote }}
helm.sh/chart: {{ .Chart.Name }}-{{ .Chart.Version }}
{{- end -}}
{{- define "studio.secret" -}}
{{- required "existingSecret: create a Secret with secret-key, app-db-password and database-url (docs/self-hosting/helm.md)" .Values.existingSecret -}}
{{- end -}}
{{- define "studio.pgCluster" -}}{{ .Release.Name }}-pg{{- end -}}

{{/* the environment shared by the API, the workers and the migration Job */}}
{{- define "studio.env" -}}
- name: STUDIO_ENV
  value: prod
{{- if .Values.postgres.bundled }}
- name: STUDIO_PG_PASSWORD
  valueFrom: {secretKeyRef: {name: {{ include "studio.pgCluster" . }}-app, key: password}}
- name: STUDIO_DATABASE_URL
  value: postgresql+psycopg://studio:$(STUDIO_PG_PASSWORD)@{{ include "studio.pgCluster" . }}-rw:5432/studio
{{- else }}
- name: STUDIO_DATABASE_URL
  valueFrom: {secretKeyRef: {name: {{ include "studio.secret" . }}, key: database-url}}
{{- end }}
- name: STUDIO_APP_DB_PASSWORD
  valueFrom: {secretKeyRef: {name: {{ include "studio.secret" . }}, key: app-db-password}}
- name: STUDIO_SECRET_KEY
  valueFrom: {secretKeyRef: {name: {{ include "studio.secret" . }}, key: secret-key}}
- name: STUDIO_APP_ORIGIN
  value: {{ required "publicUrl is required (the address people open)" .Values.publicUrl | quote }}
- name: STUDIO_OBJECTS_BACKEND
  value: {{ .Values.objects.backend | quote }}
- name: STUDIO_OBJECTS_BUCKET
  value: {{ .Values.objects.bucket | quote }}
- name: STUDIO_OBJECTS_ENDPOINT
  value: {{ .Values.objects.endpoint | quote }}
- name: STUDIO_OBJECTS_REGION
  value: {{ .Values.objects.region | quote }}
- name: STUDIO_LLM_ADAPTER
  value: {{ .Values.llmAdapter | quote }}
- name: STUDIO_MAIL_BACKEND
  value: {{ .Values.mail.backend | quote }}
- name: STUDIO_MAIL_FROM
  value: {{ .Values.mail.from | quote }}
- name: OTEL_EXPORTER_OTLP_ENDPOINT
  value: {{ .Values.observability.otlpEndpoint | quote }}
- name: STUDIO_LOG_FORMAT
  value: {{ .Values.observability.logFormat | quote }}
{{- range $env, $key := dict "ANTHROPIC_API_KEY" "anthropic-api-key" "SENTRY_DSN" "sentry-dsn" "AWS_ACCESS_KEY_ID" "aws-access-key-id" "AWS_SECRET_ACCESS_KEY" "aws-secret-access-key" "STUDIO_SMTP_URL" "smtp-url" }}
- name: {{ $env }}
  valueFrom: {secretKeyRef: {name: {{ include "studio.secret" $ }}, key: {{ $key }}, optional: true}}
{{- end }}
{{- end -}}

{{- define "studio.objectsVolume" -}}
{{- if eq .Values.objects.backend "local" }}
- name: objects
  persistentVolumeClaim: {claimName: {{ .Release.Name }}-objects}
{{- end }}
{{- end -}}
{{- define "studio.objectsMount" -}}
{{- if eq .Values.objects.backend "local" }}
- {name: objects, mountPath: /srv/data/objects}
{{- end }}
{{- end -}}

{{- define "studio.podSecurity" -}}
securityContext:
  runAsNonRoot: true
  runAsUser: 10001
  fsGroup: 10001
  seccompProfile: {type: RuntimeDefault}
{{- end -}}
{{- define "studio.containerSecurity" -}}
securityContext:
  allowPrivilegeEscalation: false
  capabilities: {drop: [ALL]}
{{- end -}}
