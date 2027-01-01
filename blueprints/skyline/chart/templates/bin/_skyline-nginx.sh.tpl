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

set -e

# nginx with the configuration the other containers of this pod write to /etc/nginx/.skyline (Krateo blueprint addition):
# api-init before the start, catalog-refresh whenever Keystone's catalog changed. nginx reloads without dropping a request.
SOURCE=/etc/nginx/.skyline/nginx.conf
TARGET=/etc/nginx/nginx.conf

follow () {
  while sleep 5; do
    cmp -s "${SOURCE}" "${TARGET}" && continue
    cmp -s "${SOURCE}" "${TARGET}.refused" && continue
    cp "${SOURCE}" "${TARGET}.next" || continue
    if nginx -t -q -c "${TARGET}.next"; then
      mv "${TARGET}.next" "${TARGET}"
      echo "skyline-nginx: the catalog changed, nginx reloads"
      nginx -s reload || echo "skyline-nginx: the reload failed"
    else
      mv "${TARGET}.next" "${TARGET}.refused"
      echo "skyline-nginx: nginx refuses the new configuration and keeps the old one"
    fi
  done
}

cp "${SOURCE}" "${TARGET}"
follow &
exec nginx -g 'daemon off;'
