#!/bin/bash

{{/*
Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

   http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
*/}}

{{- $seconds := .Values.conf.nginx.catalog_refresh_seconds | toString }}
{{- if not (regexMatch "^[1-9][0-9]{1,5}$" $seconds) }}
{{- fail (printf "conf.nginx.catalog_refresh_seconds takes a whole number of seconds, 10 or more, not %s" ($seconds | quote)) }}
{{- end }}
# Writes nginx's configuration again when Keystone's catalog changed (Krateo blueprint addition). It runs the start
# script of api-init, which writes /etc/nginx/nginx.conf: here that is a file of this container, not nginx's. When
# Keystone does not answer, the script fails and the old configuration stays.
SHARED=/etc/nginx/.skyline
GENERATED=/etc/nginx/nginx.conf

trap 'exit 0' TERM
while true; do
  sleep {{ $seconds }} &
  wait $!
  if ! /tmp/skyline-apiserver-init.sh > /tmp/refresh.log 2>&1; then
    echo "skyline-catalog-refresh: the catalog could not be read, the old configuration stays:"
    tail -n 3 /tmp/refresh.log
    continue
  fi
  cmp -s "${GENERATED}" "${SHARED}/nginx.conf" && continue
  # In two steps, so that nginx never reads half a file.
  if cp "${GENERATED}" "${SHARED}/.nginx.conf.new" && mv "${SHARED}/.nginx.conf.new" "${SHARED}/nginx.conf"; then
    echo "skyline-catalog-refresh: the catalog changed, new configuration written"
  fi
done
