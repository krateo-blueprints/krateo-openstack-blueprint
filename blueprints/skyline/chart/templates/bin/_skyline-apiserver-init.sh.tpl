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

set -ex

GENERATOR_ARGS="--output-file /etc/nginx/nginx.conf"
skyline-nginx-generator ${GENERATOR_ARGS}

{{- $workers := .Values.conf.nginx.worker_processes | toString }}
{{- if not (regexMatch "^[1-9][0-9]{0,2}$" $workers) }}
{{- fail (printf "conf.nginx.worker_processes takes a whole number above 0, not %s" ($workers | quote)) }}
{{- end }}
# Override nginx worker_processes. skyline-apiserver generates nginx.conf with
# "worker_processes auto;", which spawns one worker per visible host CPU. Inside
# a container/Kubernetes the cgroup CPU limit is not respected, so "auto" can
# spawn far more workers than intended and drive the pod into the OOMKiller.
sed -i 's/^worker_processes .*;/worker_processes {{ $workers }};/' /etc/nginx/nginx.conf

{{- if .Values.conf.nginx.default_language }}
{{- if not (regexMatch "^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*$" (.Values.conf.nginx.default_language | toString)) }}
{{- fail "conf.nginx.default_language takes a language code such as en or zh-hans" }}
{{- end }}
# Set default language via cookie so the SPA doesn't fall back to Chinese.
# The skyline-console JS checks: localStorage -> URL -> cookie -> navigator.language,
# and defaults to zh-cn if none match exactly. Chrome's navigator.language returns
# "en-US" which doesn't match the expected "en", so we set a cookie as a fallback.
sed -i '/add_header Cache-Control "public";/a\            add_header Set-Cookie "lang={{ .Values.conf.nginx.default_language }}; Path=/; SameSite=Lax";' /etc/nginx/nginx.conf
{{- end }}

# krateo (#444, upstream divergence skyline-444): resolve each catalog endpoint per request through the cluster DNS, so
# an endpoint whose host does not resolve (a removed component's leftover catalog entry) fails its own location
# instead of keeping nginx from starting. hack/validate-skyline-nginx.py runs this on upstream's template.
python3 /tmp/skyline-nginx-tolerant.py /etc/nginx/nginx.conf
