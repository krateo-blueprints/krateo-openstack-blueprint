{{- /* Krateo blueprint addition (#640): the backup claim as JSON, or nothing when the backups go to a host path.
       job-backup-setup.yaml creates it; mariadb-backup-pvc.yaml keeps one that an earlier release made. */ -}}
{{- define "mariadb.backup_claim" -}}
{{- if and .Values.volume.backup.enabled .Values.manifests.pvc_backup -}}
{{- $spec := dict "accessModes" (list "ReadWriteOnce") "resources" (dict "requests" (dict "storage" .Values.volume.backup.size)) -}}
{{- if ne .Values.volume.backup.class_name "default" -}}
{{- $_ := set $spec "storageClassName" .Values.volume.backup.class_name -}}
{{- end -}}
{{- dict "apiVersion" "v1" "kind" "PersistentVolumeClaim" "metadata" (dict "name" "mariadb-backup-data" "namespace" .Release.Namespace) "spec" $spec | toJson -}}
{{- end -}}
{{- end -}}
