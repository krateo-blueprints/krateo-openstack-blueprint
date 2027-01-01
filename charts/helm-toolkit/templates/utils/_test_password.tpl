{{/*
Krateo blueprint addition: the test pod (`helm test`) makes a Keystone user and signs in with it. Without a password of its own that
user would keep the one written in values.yaml, which is the same in every install, so the switch is refused.

  {{- dict "envAll" . "service" "glance" | include "helm-toolkit.utils.require_test_password" }}

Call it in templates/validate.yaml. Renders nothing. The umbrella passes a reference to a generated password.
*/}}
{{- define "helm-toolkit.utils.require_test_password" -}}
{{- $values := .envAll.Values -}}
{{- $test := ((($values.endpoints).identity).auth).test | default dict -}}
{{- if and ($values.manifests | default dict).pod_rally_test (not $test.passwordFrom) (has ($test.password | default "" | toString) (list "" "password")) }}
{{- fail (printf "%s: manifests.pod_rally_test creates the Keystone user %s-test: set endpoints.identity.auth.test.passwordFrom (store, secret, key) so that its password comes from a Secret, or leave the test pod off." .service .service) }}
{{- end }}
{{- end -}}
