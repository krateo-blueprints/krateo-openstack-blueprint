{{/*
keystone.policy: the content of /etc/keystone/policy.yaml: conf.policy, and with
oidc.memberLastingCredentials false four rules that let only administrators create an application
credential, an EC2 credential or a one-time-password seed. conf.policy wins over a rule of the same name.
identity:update_credential is one of them because an update replaces a credential's content (its key or seed).
identity:create_trust is not: Heat makes a trust in the person's own name for every stack.
*/}}
{{- define "keystone.policy" -}}
{{- $policy := deepCopy (.Values.conf.policy | default dict) -}}
{{- if eq (toString (.Values.oidc).memberLastingCredentials) "false" -}}
{{- $rules := dict
      "identity:create_application_credential" "rule:admin_required and user_id:%(user_id)s"
      "identity:ec2_create_credential" "rule:admin_required"
      "identity:create_credential" "rule:admin_required"
      "identity:update_credential" "rule:admin_required" -}}
{{- $policy = merge $policy $rules -}}
{{- end -}}
{{- toYaml $policy -}}
{{- end -}}
