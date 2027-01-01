#!/usr/bin/env python3
"""Fields that only the platform may set: openstack-capabilities' policy (privilegedFields) and the render-time check
of the component charts and the umbrella (helm-toolkit snippets/_platform_limits.tpl).

    hack/validate-privileged-fields.py [repo-root]

  1. privilegedFields.kinds is Openstack plus every components[].kind of the umbrella's values.yaml.
  2. The render-time check is one file: helm-toolkit's copy and the umbrella's are identical (the hand-written one and
     the generated one), and every component chart that depends on helm-toolkit includes it.
  3. Every field the charts render as a template (values_template_renderer, and `tpl` over a value) is listed in
     privilegedFields.componentFields, and so is every field the render-time check refuses: a new one cannot be missed.
  4. The generated lists are what hack/gen-privileged-fields.py makes of the charts as they are (its --check): the
     fields the scripts write as they are (shell and Python inside a manifest included), the exact repositories of the
     default images, the fields the manifests write as they are, and the number of insertions in helper templates
     that are not scanned (printed), and README's table of fields. The templates held in the charts' default values
     are read too, by kind: Python, shell, a configuration file or YAML. Every script insertion written as it is lies
     under a listed field; a key of a map with a key rule is none. A planted counter-example (a script and a manifest
     that write values as they are, shell and Python inside a manifest, a value a script gives to a helper, a default
     image of a repository not listed, templates in default values of each kind) must turn each of these red, and the
     --check names each entry that differs.
  5. The policy renders on by default: CREATE and UPDATE of every resource of composition.krateo.io, narrowed to the
     kinds; failurePolicy Fail; a validation per field; the role, aggregated to no predefined role; the controller's
     binding, by namespace and exact name: this version, the versions of controller.versions, or a pool's account.
  6. The policy decides as intended. Evaluated here by validate-order-limits.py's evaluator of the CEL it uses (the
     apiserver's own evaluation is a test on a cluster: hack/smoke-privileged-fields.sh):
       - an order with the schema's defaults passes; an order with a field set is refused for a user without the right,
         by that field's validation, and passes for a holder; the same for a component object;
       - an update that leaves a field as it is passes, one that changes it is refused, one that removes it passes;
       - {} passes; null, "" and [] are refused, at the field and above it, unless unchanged; a key removed from a map
         passes, a key added is refused;
       - a value of another shape where a path needs a map (null, a list, a string) is refused at every depth unless it
         is unchanged; below a "*" such a value passes, unless it is null, "" or [];
       - the timing keys of a probe pass with an integer, anything else below the probe is refused;
       - a closed part (openstackClosedFields: blueprintContract): the fields it leaves open are those orderLimits
         releases, and exist in the umbrella's schema; every other field the schema declares, at every level, and a key
         the schema does not have, is refused when set, changed or removed, as is a null, "", [] or a replaced map above
         it; the open fields and the schema's defaults pass, on create and on update, also beside values the platform
         set; a holder passes;
       - the must-pass orders (hack/fixtures/privileged-fields) are refused without the right and pass with it, among
         others by conf.software.apache2, which they set.
     Wrong policies must each fail a case.
  7. The render-time check: each field it refuses is refused, by name, in a component chart and in the umbrella; the
     defaults render; the must-pass orders render; an image of a default repository renders; null, "" and [] in an
     order are refused at a field and above it, {} renders and keeps the chart's default; control characters, U+0085,
     U+2028, U+2029, the C1 range, U+FEFF, U+FFFE and U+FFFF are refused in a one-line value and in a key, in
     componentValues and in the rest of an order's spec; in a field of many lines of text a carriage return alone and
     U+FEFF are refused, a carriage return before a line feed renders; the YAML signs of a one-line value; Horizon's raw settings: a value of two
     lines stays in its JSON string, a key that is not a name in capitals is refused; a switch of `manifests` turned
     on renders (the admission check decides it). Without a cluster the
     platform's ConfigMap cannot be read, so the opt-in is a test on a cluster.
  8. Every componentValues example in README.md and docs/ passes the umbrella's render-time check (a port of its rules
     here), unless its block says that only the platform may set what it shows.

Requires: pyyaml, helm.
"""
import base64
import copy
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import privileged_fields_scan as scan  # noqa: E402

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
CAPS = ROOT / "blueprints/openstack/capabilities"
UMBRELLA = ROOT / "blueprints/openstack/chart"
TOOLKIT = ROOT / "charts/helm-toolkit"
TOOLKIT_COPY = TOOLKIT / "templates/snippets/_platform_limits.tpl"
UMBRELLA_COPY = UMBRELLA / "templates/_platform-limits.tpl"
TOOLKIT_GEN = TOOLKIT / "templates/snippets/_platform_limits_generated.tpl"
UMBRELLA_GEN = UMBRELLA / "templates/_platform-limits-generated.tpl"
FIXTURES = ROOT / "hack/fixtures/privileged-fields"
NAME = "openstack-privileged-fields"
GROUP = "approvals.openstack.krateo.io"
bad = []


def check(label, ok, detail=""):
    print(f"  {'ok  ' if ok else 'FAIL'} {label}" + ("" if ok or not detail else f": {str(detail)[:600]}"))
    if not ok:
        bad.append(f"{label}: {detail}" if detail else label)


spec = importlib.util.spec_from_file_location("order_limits", ROOT / "hack/validate-order-limits.py")
ol = importlib.util.module_from_spec(spec)
sys.argv, _argv = [sys.argv[0], str(ROOT)], sys.argv
spec.loader.exec_module(ol)
sys.argv = _argv


class Cel(ol.Cel):
    """The order-limits evaluator, with map literals that hold entries (a default the schema fills in) and the type
    `int` (a probe's timing)."""

    def primary(self):
        kind, value = self.t[self.i]
        if kind == "id" and value == "int" and (self.i + 1 >= len(self.t) or self.t[self.i + 1][1] != "("):
            self.i += 1
            return lambda e: int
        if value == "{" and kind == "op" and self.t[self.i + 1][1] != "}":
            self.i += 1
            entries = []
            while self.peek() != "}":
                k = self.ternary()
                self.take(":")
                v = self.ternary()
                entries.append((k, v))
                if self.peek() == ",":
                    self.take()
            self.take("}")
            return lambda e: {k(e): v(e) for k, v in entries}
        return super().primary()


class Authorizer(ol.Authorizer):
    def allowed(self):
        return self.allow and self.path == {"group": GROUP, "resource": "privilegedfields", "namespace": "ns",
                                            "name": "os", "verb": "update"}


class Policy:
    def __init__(self, doc):
        s = doc["spec"]
        self.match = [Cel(m["expression"]) for m in s.get("matchConditions") or []]
        self.variables = {v["name"]: Cel(v["expression"]) for v in s["variables"]}
        self.validations = []
        for v in s["validations"]:
            m = re.search(r"set or change (spec\.)?(\S+?)[ ]", v["message"])
            self.validations.append((m.group(2) if m else v["message"], Cel(v["expression"])))

    def decide(self, kind, spec, old=None, granted=False):
        """None when the policy does not match; else the list of fields whose validation refuses (or errs)."""
        env = {
            "request": {"kind": {"kind": kind}},
            "object": {"metadata": {"namespace": "ns", "name": "os"}, "spec": spec},
            "oldObject": None if old is None else {"metadata": {"namespace": "ns", "name": "os"}, "spec": old},
            "authorizer": Authorizer(granted, "privilegedfields"),
        }
        for m in self.match:
            if not ol.boolean(m.run(env)):
                return None
        lazy = ol.Lazy(self.variables, env)
        refused = []
        for field, v in self.validations:
            try:
                if not ol.boolean(v.run({**env, "variables": lazy})):
                    refused.append(field)
            except Exception as e:  # noqa: BLE001
                refused.append(f"{field} (evaluation error: {type(e).__name__}: {e})")
        return refused


def stage(src, dst, toolkit=True):
    shutil.copytree(src, dst)
    for f in ("Chart.yaml", "values.yaml", "values.schema.json"):
        p = dst / f
        if p.is_file():
            p.write_text(p.read_text().replace("CHART_VERSION", "0.0.0-validate"))
    if toolkit and "helm-toolkit" in (dst / "Chart.yaml").read_text():
        (dst / "charts").mkdir(exist_ok=True)
        shutil.copytree(TOOLKIT, dst / "charts/helm-toolkit")
    return dst


_gv = importlib.util.spec_from_file_location("gate_values", ROOT / "hack/gate_values.py")
gate_values = importlib.util.module_from_spec(_gv)
_gv.loader.exec_module(gate_values)


def helm(chart, values=None, extra=()):
    """helm template with hack/gate_values.py's arguments for a component chart, as the other gates render them."""
    args = gate_values.helm_args(chart) if (Path(chart) / "charts/helm-toolkit").is_dir() else []
    cmd = ["helm", "template", "t", str(chart), "--namespace", "openstack", *args, *extra]
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
        yaml.safe_dump(values or {}, f)
    cmd += ["-f", f.name]
    r = subprocess.run(cmd, capture_output=True, text=True)
    Path(f.name).unlink()
    return r.returncode, r.stdout, r.stderr


def put(tree, path, value):
    node = tree
    parts = [("x" if p == "*" else p) for p in path.split(".")]
    for p in parts[:-1]:
        if not isinstance(node.get(p), dict):
            node[p] = {}
        node = node[p]
    node[parts[-1]] = value


# ---- 1-3: the lists --------------------------------------------------------------------------------------------------

print("lists:")
caps_values = yaml.safe_load((CAPS / "values.yaml").read_text())
pf = caps_values["privilegedFields"]
umbrella_values = yaml.safe_load((UMBRELLA / "values.yaml").read_text())
want_kinds = ["Openstack"] + [c["kind"] for c in umbrella_values["components"]]
check("1 privilegedFields.kinds is Openstack and the umbrella's components[].kind",
      sorted(pf["kinds"]) == sorted(want_kinds),
      f"missing {sorted(set(want_kinds) - set(pf['kinds']))}, extra {sorted(set(pf['kinds']) - set(want_kinds))}")

check("2 helm-toolkit's and the umbrella's render-time check are one file",
      TOOLKIT_COPY.read_bytes() == UMBRELLA_COPY.read_bytes())
# The render check's character classes, as its template writes them, are the scanner's (one test of a string for both).
_cls = [x.replace("\\\\", "\\") for x in re.findall(r'"(\[\\\\x00-[^"]*)"', TOOLKIT_COPY.read_text())]
check("2 the render check's character classes are the scanner's (text, one-line, key)",
      _cls == [scan.BAD_TEXT_CHARS_RE2, scan.BAD_CHARS_RE2, scan.BAD_CHARS_RE2], _cls)
check("2 helm-toolkit's and the umbrella's generated lists are one file",
      TOOLKIT_GEN.is_file() and UMBRELLA_GEN.is_file() and TOOLKIT_GEN.read_bytes() == UMBRELLA_GEN.read_bytes())
INCLUDE = '{{- include "helm-toolkit.snippets.platform_limits" . -}}'
charts = sorted(p.parent for p in ROOT.glob("blueprints/*/chart/Chart.yaml")
                if "name: helm-toolkit" in p.read_text() and p.parent != UMBRELLA)
missing = [str(c.relative_to(ROOT)) for c in charts
           if INCLUDE not in ((c / "templates/platform-limits.yaml").read_text()
                              if (c / "templates/platform-limits.yaml").is_file() else "")]
check(f"2 every component chart that depends on helm-toolkit includes it ({len(charts)})", charts and not missing,
      missing or "no chart found")


def tpl_json(path, name):
    return json.loads(re.search(r'define "' + re.escape(name) + r'" -\}\}\n(.*?)\n\{\{- end', path.read_text(),
                                re.S).group(1))


data = tpl_json(TOOLKIT_COPY, "helm-toolkit.platform_limits.data")
gen = tpl_json(TOOLKIT_GEN, "helm-toolkit.platform_limits.generated")
script_file = json.loads((CAPS / "files/generated-fields.json").read_text())
templated = set()
for t in ROOT.glob("blueprints/*/chart/templates/**/*"):
    if not t.is_file():
        continue
    txt = t.read_text(errors="replace")
    templated.update(re.findall(r'"template" \$?(?:envAll)?\.Values\.([A-Za-z0-9_.]+)', txt))
    for parent, key in re.findall(r'"template" \( index \$envAll\.Values\.([A-Za-z0-9_.]+) "([^"]+)" \)', txt):
        templated.add(f"{parent}.{key}")
    templated.update(re.findall(r'\btpl \(?\.Values\.([A-Za-z0-9_.]+)', txt))
hand = list(pf["componentFields"])
listed = set(hand)
fields_all = list(dict.fromkeys(hand + script_file["fields"]))


def covered(path, patterns):
    return any(scan.covers(q, path) for q in patterns)


check(f"3 every field rendered as a template is listed ({len(templated)})", templated <= listed,
      sorted(templated - listed))
need = (set(data["lists"]) | set(data["orderSet"]) | set(data["text"]) | set(data["orderSetExcept"]) | set(gen["multiLine"])
        | {"images.*", "pod.mounts", "volume.use_local_path", "volume.use_local_path_for_single_pod_cluster"}
        | {re.sub(r"[.](enabled|active)$", "", f) for f in data["flags"]})
check("3 every field the render-time check refuses is listed", all(covered(f, fields_all) for f in need)
      and "ociRepo" in pf["openstackFields"], sorted(f for f in need if not covered(f, fields_all)))
check("3 the switches anybody may turn off are the same for both checks",
      (pf.get("componentOffSwitches") or []) == data["offSwitches"], [pf.get("componentOffSwitches"), data["offSwitches"]])
check("3 the keys anybody may set below a field are the same for both checks",
      (pf.get("componentOpenKeys") or {}) == data["openKeys"], [pf.get("componentOpenKeys"), data["openKeys"]])
check("3 the must-pass orders' conf.software.apache2 and conf.wsgi_keystone are exempt at render only",
      data["orderSetExcept"] == ["conf.software.apache2", "conf.wsgi_keystone"]
      and all(covered(f, fields_all) for f in data["orderSetExcept"]), data["orderSetExcept"])

# ---- 4: the generated lists ------------------------------------------------------------------------------------------

print("generated:")
r = subprocess.run([sys.executable, str(ROOT / "hack/gen-privileged-fields.py"), str(ROOT), "--check"],
                   capture_output=True, text=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
check("4 the generated lists are what hack/gen-privileged-fields.py makes of the charts", r.returncode == 0,
      (r.stdout + r.stderr)[-1500:])
print(f"     {r.stdout.strip().splitlines()[0] if r.stdout.strip() else ''}")
found_now = scan.scan(ROOT)
text_scripts = [e for e in found_now["scripts"] if e["cls"] == "text"
                and not (e["path"].endswith("." + scan.KEY) and e["path"][:-len(scan.KEY) - 1] in data["keyPatterns"])]


def field_of(path):
    """The field an insertion's path names: cut at the first "*" or key."""
    parts = path.split(".")
    for stop in ("*", scan.KEY):
        if stop in parts:
            parts = parts[:parts.index(stop)]
    return ".".join(parts)


uncovered = sorted({e["path"] for e in text_scripts if not covered(field_of(e["path"]), fields_all)})
check(f"4 every script insertion written as it is lies under a listed field ({len(text_scripts)})",
      text_scripts and not uncovered, uncovered or "no insertion found")
repos = scan.default_repositories(ROOT)
check("4 the allowed repositories are exactly those of the default images",
      sorted(repos) == gen["registries"],
      f"missing {sorted(set(repos) - set(gen['registries']))}, unused {sorted(set(gen['registries']) - set(repos))}")
check("4 no repository is a prefix", not any(e.endswith("/") for e in gen["registries"]))

# The counter-example: values written as they are, planted where the scan must see them.
PLANT_SH = """#!/bin/bash
echo {{ .Values.planted.a }}
{{- $b := .Values.planted.b }}
run {{ $b }}
{{- range .Values.planted.c }}
x {{ . }}
{{- end }}
y {{ .Values.planted.d | quote }}
z {{ index .Values.planted "e" }}
n {{ .Values.planted.n | int }}
"""
PLANT_YAML = """kind: ConfigMap
data:
  a: {{ .Values.planted.y }}
  b: {{ .Values.planted.z | quote }}
"""
planted = scan.scan_text(PLANT_SH, "sh", {})
want = {"planted.a": "text", "planted.b": "text", "planted.c.*": "text", "planted.d": "text", "planted.e": "text",
        "planted.n": "safe"}
got = {e["path"]: e["cls"] for e in planted}
check("4 counter-example: the scan sees every way a script writes a value", got == want, got)
red = scan.script_fields(planted, hand)
check("4 counter-example: its fields are not covered, so the gate turns red",
      {"planted.a", "planted.b", "planted.c", "planted.d", "planted.e"} <= set(red) and "planted.n" not in red, red)
my = {e["path"]: e["cls"] for e in scan.scan_text(PLANT_YAML, "yaml", {})}
check("4 counter-example: the scan sees a manifest that writes a value as it is",
      my == {"planted.y": "text", "planted.z": "safe"}, my)
# Shell and Python inside a manifest count as a script: `quote` is no protection there, a number is.
PLANT_MANIFEST_SCRIPT = """kind: Pod
spec:
  containers:
    - name: a
      command:
        - python3
        - -c
        - |
          import os
          d = "{{ .Values.planted.py }}"
{{- if .Values.planted.on }}
          n = {{ .Values.planted.pn | int }}
{{- end }}
      args:
        - --x={{ .Values.planted.arg | quote }}
      readinessProbe:
        exec:
          command:
            - /bin/sh
            - -c
            - |
              echo {{ .Values.planted.sh | quote }}
{{ toYaml .Values.planted.params | indent 8 }}
      env:
        - name: B
          value: {{ .Values.planted.env | quote }}
---
kind: ConfigMap
data:
  run.sh: |
    echo {{ .Values.planted.cm }}
  conf.ini: |
    [a]
    b = {{ .Values.planted.ini }}
  other: |
    #!/bin/sh
    echo {{ .Values.planted.bang }}
"""
ctx = scan.script_lines(PLANT_MANIFEST_SCRIPT)
ms = {e["path"]: (e["cls"], e["kind"]) for e in scan.scan_text(PLANT_MANIFEST_SCRIPT, "yaml", {}, ctx)}
want_ms = {"planted.py": ("text", "py"), "planted.pn": ("safe", "py"), "planted.arg": ("text", "sh"),
           "planted.sh": ("text", "sh"), "planted.params": ("safe", "yaml"), "planted.env": ("safe", "yaml"),
           "planted.cm": ("text", "sh"), "planted.ini": ("text", "yaml"), "planted.bang": ("text", "sh")}
check("4 counter-example: shell and Python inside a manifest are scanned as scripts", ms == want_ms,
      {k: (ms.get(k), w) for k, w in want_ms.items() if ms.get(k) != w})
hs = {e["path"]: e["cls"] for e in scan.scan_text('echo {{ include "x" .Values.planted.h }}\n', "sh", {})}
check("4 counter-example: a value a script gives to a helper counts as written as it is", hs == {"planted.h": "text"},
      hs)
# A helper whose actions only decide, assign or fail writes only its own words: True/False in Python is safe; a helper
# that writes the value, calls another helper or writes another word in Python is not.
PLANT_HELPERS = scan.literal_helpers([
    '{{/* only True or False */}}\n'
    '{{- define "p.bool" -}}\n{{- $v := index . 1 -}}\n{{- if eq (toString $v) "true" -}}\nTrue\n'
    '{{- else if eq (toString $v) "false" -}}\nFalse\n{{- else -}}\n{{- fail (printf "no %v" $v) -}}\n{{- end -}}\n'
    '{{- end -}}\n'
    '{{- define "p.echo" -}}{{- if . -}}{{ . }}{{- end -}}{{- end -}}\n'
    '{{- define "p.calls" -}}{{ include "p.bool" . }}{{- end -}}\n'
    '{{- define "p.word" -}}{{- if . -}}yes{{- else -}}no{{- end -}}{{- end -}}\n'])
check("4 counter-example: only a helper that writes nothing but its own text is read as its words",
      PLANT_HELPERS == {"p.bool": {"True", "False"}, "p.word": {"yes", "no"}}, PLANT_HELPERS)
hl = {e["path"]: e["cls"] for e in scan.scan_text(
    'import os\nA = {{ include "p.bool" (list "a" .Values.planted.a) }}\nB = {{ include "p.echo" .Values.planted.b }}\n'
    'C = {{ include "p.calls" .Values.planted.c }}\nD = {{ include "p.word" .Values.planted.d }}\n'
    'E = {{ include "p.bool" .Values.planted.e | lower }}\n', "py", {}, None, PLANT_HELPERS)}
want_hl = {"planted.a": "safe", "planted.b": "text", "planted.c": "text", "planted.d": "text", "planted.e": "text"}
check("4 counter-example: a value given to a helper that writes only True or False is safe in Python, no other",
      hl == want_hl, {k: (hl.get(k), w) for k, w in want_hl.items() if hl.get(k) != w})
hw = {e["path"]: e["cls"] for e in scan.scan_text('X={{ include "p.word" .Values.planted.w }}\n', "sh", {}, None,
                                                  PLANT_HELPERS)}
check("4 counter-example: a helper that writes only plain words is safe in a shell script", hw == {"planted.w": "safe"},
      hw)
# Helm uses the definition of a name it loads last: a name defined twice is never read as its words, whichever comes
# first, and wherever the second one is (a manifest, helm-toolkit, a default value).
DUP_LIT = '{{- define "p.dup" -}}{{- if . -}}True{{- else -}}False{{- end -}}{{- end -}}\n'
DUP_ECHO = '{{- define "p.dup" -}}{{ . }}{{- end -}}\n'
check("4 counter-example: a name defined literally, then as an echo, is not literal",
      "p.dup" not in scan.literal_helpers([DUP_LIT, DUP_ECHO]), scan.literal_helpers([DUP_LIT, DUP_ECHO]))
check("4 counter-example: a name defined as an echo, then literally, is not literal",
      "p.dup" not in scan.literal_helpers([DUP_ECHO, DUP_LIT]), scan.literal_helpers([DUP_ECHO, DUP_LIT]))
check("4 counter-example: a name defined literally twice is not literal either",
      "p.dup" not in scan.literal_helpers([DUP_LIT, DUP_LIT]), scan.literal_helpers([DUP_LIT, DUP_LIT]))
with tempfile.TemporaryDirectory() as dup_dir:
    dup = Path(dup_dir)
    (dup / "chart/templates").mkdir(parents=True)
    (dup / "toolkit").mkdir()
    (dup / "chart/templates/_a.tpl").write_text(DUP_LIT + DUP_LIT.replace("p.dup", "p.only")
                                                + DUP_LIT.replace("p.dup", "p.tk") + DUP_LIT.replace("p.dup", "p.val"))
    (dup / "chart/templates/x.yaml").write_text(DUP_ECHO + "kind: ConfigMap\n")
    (dup / "toolkit/_t.tpl").write_text(DUP_ECHO.replace("p.dup", "p.tk"))
    (dup / "chart/values.yaml").write_text(yaml.safe_dump({"conf": {"t": DUP_ECHO.replace("p.dup", "p.val")}}))
    dh = scan.chart_helpers(dup / "chart", dup / "toolkit")
check("4 counter-example: a second definition in a manifest, in helm-toolkit or in a default value makes a name not "
      "literal", set(dh) == {"p.only"}, dh)
# Templates held in default values: Python written bare, shell bare and in double quotes, an unquoted here-document,
# a configuration file and a YAML file, and a text of no known kind (read as a configuration file); a key of a map
# with a key rule; toJson, a number, an enum of True and False and a plain pattern of a string in a script are safe; an
# enum of other words in Python is not (a word is a name there), nor a pattern without a string type.
PLANT_SCHEMA = {"type": "object", "properties": {"planted": {"type": "object", "properties": {
    "pyflag": {"type": "string", "enum": ["True", "False"]},
    "pyword": {"type": "string", "enum": ["a", "b"]},
    "shpat": {"type": ["string", "null"], "pattern": "^[A-Za-z0-9_.:-]{1,15}$"},
    "shloose": {"type": "string", "pattern": "^[A-Za-z0-9 ;]+$"},
    "shnotype": {"pattern": "^[A-Za-z0-9_.:-]{1,15}$"},
    "confpat": {"type": "string", "pattern": "^[0-9A-Fa-f.:]{1,45}$"}}}}}
PLANT_VALUES = {
    "py": ("conf.x.local_settings.template", "import os\nDEBUG = {{ .Values.planted.pybare }}\n"
           "NAME = {{ .Values.planted.pyjson | toJson }}\nUSE = {{ .Values.planted.pyflag }}\n"
           "WORD = {{ .Values.planted.pyword }}\n"
           "{{- range $k, $v := .Values.planted.raw }}\n{{ $k }} = {{ $v | toJson | toJson }}\n{{- end }}\n"),
    "sh": ("conf.x.script", "#!/bin/bash\nA={{ .Values.planted.shbare }}\nB=\"{{ .Values.planted.shdq }}\"\n"
           "N={{ .Values.planted.shn | int }}\nI={{ .Values.planted.shpat }}\nJ={{ .Values.planted.shloose }}\n"
           "K={{ .Values.planted.shnotype }}\n"
           "cat << EOF\n{{ include \"x\" .Values.planted.heredoc }}\nEOF\n"),
    "conf": ("conf.x.store", "[{{ .Values.planted.section }}]\nkey = {{ .Values.planted.conf }}\n"
             "addr = {{ .Values.planted.confpat }}\n"),
    "apache": ("conf.x.apache", "Listen 0.0.0.0:{{ .Values.planted.port }}\n"),
    "yaml": ("conf.x.pools", "- name: default\n  host: {{ .Values.planted.yaml }}\n"),
    "unknown": ("conf.x.text", "some words {{ .Values.planted.unknown }}\n"),
}
pv = {}
for name, (where, text) in PLANT_VALUES.items():
    kind = scan.value_template_kind(where, text)
    pv[name] = (kind, {e["path"]: e["cls"] for e in scan.scan_text(text, kind, PLANT_SCHEMA)})
want_pv = {"py": ("py", {"planted.pybare": "text", "planted.pyjson": "safe", "planted.pyflag": "safe",
                         "planted.pyword": "text", "planted.raw.<key>": "text", "planted.raw.*": "safe"}),
           "sh": ("sh", {"planted.shbare": "text", "planted.shdq": "text", "planted.shn": "safe",
                         "planted.shpat": "safe", "planted.shloose": "text", "planted.shnotype": "text",
                         "planted.heredoc": "text"}),
           "conf": ("conf", {"planted.section": "text", "planted.conf": "text", "planted.confpat": "safe"}),
           "apache": ("conf", {"planted.port": "text"}),
           "yaml": ("yaml", {"planted.yaml": "text"}),
           "unknown": ("conf", {"planted.unknown": "text"})}
check("4 counter-example: templates held in default values are scanned by kind", pv == want_pv,
      {k: (pv.get(k), w) for k, w in want_pv.items() if pv.get(k) != w})
planted_entries = [{"path": p, "cls": c} for k, (_, m) in pv.items() if k != "yaml" for p, c in m.items()]
got_f = scan.script_fields(planted_entries, [], {"planted.raw"})
want_f = ["planted.conf", "planted.heredoc", "planted.port", "planted.pybare", "planted.pyword", "planted.section",
          "planted.shbare", "planted.shdq", "planted.shloose", "planted.shnotype", "planted.unknown"]
check("4 counter-example: their script fields; a key with a key rule is none", got_f == want_f, got_f)
got_f = scan.script_fields(planted_entries, [], set())
check("4 counter-example: a key without a key rule is the map's field", "planted.raw" in got_f, got_f)
n_unscanned = sum(e["cls"] != "safe" for e in found_now["unscanned"])
print(f"     {n_unscanned} insertions in helper templates are not scanned")
check("4 the number of insertions in helper templates that are not scanned is the generated one",
      script_file["insertions"].get("unscanned") == n_unscanned,
      f"generated {script_file['insertions'].get('unscanned')}, now {n_unscanned}")

# The same, through the generator on a copy of the charts: a script and a default image planted in memcached must make
# its --check fail, and its output must then list them.
plant_root = Path(tempfile.mkdtemp())
try:
    for d in ("blueprints", "charts/helm-toolkit", "docs"):
        shutil.copytree(ROOT / d, plant_root / d, ignore=shutil.ignore_patterns(".git", "charts", "__pycache__")
                        if d == "blueprints" else shutil.ignore_patterns(".git", "__pycache__"))
    shutil.copy2(ROOT / "README.md", plant_root / "README.md")
    mc_dir = plant_root / "blueprints/memcached/chart"
    (mc_dir / "templates/bin").mkdir(parents=True, exist_ok=True)
    (mc_dir / "templates/bin/_planted.sh.tpl").write_text(PLANT_SH)
    mv = yaml.safe_load((mc_dir / "values.yaml").read_text())
    mv["images"]["tags"]["planted"] = "registry.example/planted:1"
    mv.setdefault("conf", {})["planted_script"] = "#!/bin/sh\nA={{ .Values.planted.vt }}\n"
    (mc_dir / "values.yaml").write_text(yaml.safe_dump(mv))
    gen_cmd = [sys.executable, str(ROOT / "hack/gen-privileged-fields.py"), str(plant_root)]
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    r1 = subprocess.run(gen_cmd + ["--check"], capture_output=True, text=True, env=env)
    check("4 counter-example: the generator's --check turns red on the planted charts",
          r1.returncode != 0 and "generated-fields.json differs" in r1.stdout
          and "_platform_limits_generated.tpl differs" in r1.stdout and "README.md differs" in r1.stdout
          and "README.md: table + | `planted.vt` | platform |" in r1.stdout, r1.stdout[-800:])
    r2 = subprocess.run(gen_cmd, capture_output=True, text=True, env=env)
    pf_fields = json.loads((plant_root / "blueprints/openstack/capabilities/files/generated-fields.json").read_text())
    pg = tpl_json(plant_root / "charts/helm-toolkit/templates/snippets/_platform_limits_generated.tpl",
                  "helm-toolkit.platform_limits.generated")
    check("4 counter-example: written again, the lists hold the planted fields and repository",
          r2.returncode == 0 and {"planted.a", "planted.b", "planted.c", "planted.d", "planted.e"} <= set(pf_fields["fields"])
          and "planted.n" not in pf_fields["fields"] and "registry.example/planted" in pg["registries"]
          and "planted.vt" in pf_fields["fields"]
          and "| `planted.vt` | platform |" in (plant_root / "README.md").read_text(),
          (r2.stdout[-400:], pf_fields["fields"][-8:], [x for x in pg["registries"] if "example" in x]))
finally:
    shutil.rmtree(plant_root, ignore_errors=True)
check("4 counter-example: a multi-line default of a single-line field is caught",
      not scan.single_line_ok("a\n  b: c") and not scan.single_line_ok("{a: 1}") and scan.single_line_ok("a-b_c/d:1"))


def repository(ref):
    return scan.repository(ref)


def allowed_repo(repo, registries):
    return any(repo == e or (e.endswith("/") and repo.startswith(e)) for e in registries)


def matches(node, parts, path=""):
    return scan.values_at(node, parts, path)


def is_set(v):
    return v is not None and not (isinstance(v, (str, list, dict)) and not v)


def not_maps(node, parts, path=""):
    """A port of helm-toolkit.platform_limits.notMaps: the paths above the end of `parts` whose value is not a map
    (at a key a "*" reached: null, "" or [] only)."""
    out = []
    if len(parts) > 1 and isinstance(node, dict):
        head = parts[0]
        for k in (sorted(node) if head == "*" else [head] if head in node else []):
            p, v = f"{path}.{k}" if path else str(k), node[k]
            if isinstance(v, dict):
                out += not_maps(v, parts[1:], p)
            elif head != "*" or v is None or v == "" or v == []:
                out.append(p)
    return out


def found(values, prefix, order=True):
    """A port of helm-toolkit.platform_limits.found: the fields refused, as "<field> [<id>]"."""
    out = []

    def add(field, ident):
        if not any(o.startswith(field + " [") or o == field for o in out):
            out.append(f"{field} [{ident}]" if ident else field)

    for path in data["lists"]:
        for _, v in matches(values, path.split(".")):
            if (order and v != {}) or is_set(v):
                add(prefix + path, path)
    for path, rx in sorted(data["keyPatterns"].items()):
        for at, v in matches(values, path.split(".")):
            for k in sorted(v) if isinstance(v, dict) else []:
                if not re.fullmatch(rx.strip("^$"), str(k)):
                    add(f"{prefix}{at}.{re.sub(r'[^A-Za-z0-9_.-]', '?', str(k))} (a key)", path)
    for path in data["flags"]:
        for _, v in matches(values, path.split(".")):
            if v is True:
                add(prefix + path, re.sub(r"[.](enabled|active)$", "", path))

    def host_paths(node, path):
        if isinstance(node, dict):
            for k, v in node.items():
                if k == "hostPath" and v:
                    add(path + " (hostPath)", "pod.mounts.hostPath")
                else:
                    host_paths(v, f"{path}.{k}")
        elif isinstance(node, list):
            for i, v in enumerate(node):
                host_paths(v, f"{path}[{i}]")
    pod = values.get("pod") if isinstance(values.get("pod"), dict) else {}
    host_paths(pod.get("mounts"), prefix + "pod.mounts")
    images = values.get("images") if isinstance(values.get("images"), dict) else {}
    for k, v in sorted((images.get("tags") or {}).items()):
        if v and not allowed_repo(repository(v), gen["registries"]):
            add(f"{prefix}images.tags.{k} ({repository(v)})", "")
    for pattern in gen["singleLine"]:
        for path, v in matches(values, pattern.split(".")):
            if isinstance(v, str) and not scan.single_line_ok(v):
                add(f"{prefix}{path} (one line of plain text)", pattern)
    if order:
        sets = [p for p in dict.fromkeys(data["orderSet"] + gen["scriptFields"] + gen["multiLine"])
                if not any(p == e or p.startswith(e + ".") for e in data["orderSetExcept"])]
        for pattern in sets:
            for path in not_maps(values, pattern.split(".")):
                add(f"{prefix}{path} (not a map)", pattern)
            open_ = data["openKeys"].get(pattern) or []
            for path, v in matches(values, pattern.split(".")):
                refuse = v != {}
                if refuse and pattern in data["offSwitches"] and isinstance(v, dict):
                    refuse = any(x is not False for x in v.values())
                if refuse and open_ and isinstance(v, dict):
                    refuse = any(k not in open_ or not isinstance(x, (int, float)) or isinstance(x, bool)
                                 for k, x in v.items())
                if refuse:
                    add(prefix + path, pattern)
    skip = gen["multiLine"] + data["text"] + data["textOpen"]

    def breaks(node, rel, pat):
        if isinstance(node, dict):
            for k, v in node.items():
                k = str(k)
                r, q = (f"{rel}.{k}", f"{pat}.{k}") if rel else (k, k)
                if scan.BAD_CHARS.search(k):
                    add(f"{prefix}{scan.BAD_CHARS.sub('?', r)} (a key)", "lineBreaks")
                else:
                    breaks(v, r, q)
        elif isinstance(node, list):
            for i, v in enumerate(node):
                breaks(v, f"{rel}[{i}]", f"{pat}.*" if pat else "*")
        elif isinstance(node, str) and scan.BAD_CHARS.search(node) and (
                not covered(pat, skip) or scan.BAD_TEXT_CHARS.search(node)):
            add(f"{prefix}{rel} (a line break or a control character)", "lineBreaks")
    breaks(values, "", "")
    return out


def merge(base, over):
    """Helm's coalescing of values: maps merge, null deletes a key the defaults hold, anything else replaces."""
    if isinstance(base, dict) and isinstance(over, dict):
        out = dict(base)
        for k, v in over.items():
            if v is None and k in base:
                del out[k]
            else:
                out[k] = merge(base.get(k), v) if k in base else v
        return out
    return over


# Fields of the charts that must stay text: each, set to two lines, must be refused by the render-time check of its
# chart (map keys: a key of two lines below it). Taken from the published 0.3.87 charts, with every text field set to
# text of two lines and the rendered objects compared.
TEXT_FIELDS = {
    "aodh": ["conf.aodh.DEFAULT.log_config_append", "conf.aodh.oslo_concurrency.lock_path"],
    "barbican": ["conf.barbican.DEFAULT.log_config_append", "conf.barbican.oslo_concurrency.lock_path"],
    "blazar": ["conf.blazar.DEFAULT.log_config_append", "conf.blazar.oslo_concurrency.lock_path"],
    "cyborg": ["conf.cyborg.oslo_concurrency.lock_path"],
    "ceilometer": ["conf.ceilometer.oslo_concurrency.lock_path"],
    "cloudkitty": ["conf.cloudkitty.oslo_concurrency.lock_path"],
    "designate": ["conf.designate.DEFAULT.log_config_append", "conf.designate.oslo_concurrency.lock_path"],
    "freezer": ["conf.freezer.oslo_concurrency.lock_path", "endpoints.backup.hosts.internal"],
    "glance": ["conf.glance.DEFAULT.log_config_append", "conf.glance.file.filesystem_store_datadir",
               "conf.glance.oslo_concurrency.lock_path", "conf.glance.swift.swift_store_config_file"],
    "gnocchi": ["conf.gnocchi.oslo_concurrency.lock_path"],
    "horizon": ["conf.horizon.custom_panels (key)", "conf.horizon.local_settings_d (key)", "conf.horizon.policy (key)"],
    "heat": ["conf.heat.DEFAULT.log_config_append", "conf.heat.DEFAULT.trusts_delegated_roles",
             "conf.heat.oslo_concurrency.lock_path"],
    "keystone": ["conf.keystone.DEFAULT.log_config_append", "conf.keystone.credential.key_repository",
                 "conf.keystone.fernet_tokens.key_repository", "conf.keystone.identity.domain_config_dir",
                 "conf.keystone.oslo_concurrency.lock_path"],
    "memcached": ["endpoints.oslo_cache.hosts.default", "pod.affinity.anti.zone.weight",
                  "pod.lifecycle.termination_grace_period.memcached.timeout"],
    "libvirt": ["conf.ceph.cinder.external_ceph.secret_uuid", "conf.ceph.cinder.external_ceph.user_secret_name",
                "conf.ceph.cinder.secret_uuid", "pod.dns_policy", "pod.lifecycle.upgrades.daemonsets.libvirt.max_unavailable",
                "pod.lifecycle.upgrades.daemonsets.libvirt.min_ready_seconds",
                "pod.lifecycle.upgrades.daemonsets.pod_replacement_strategy", "release_group"],
    "magnum": ["conf.magnum.DEFAULT.log_config_append", "conf.magnum.cluster.temp_cache_dir",
               "conf.magnum.oslo_concurrency.lock_path"],
    "masakari": ["conf.masakari.oslo_concurrency.lock_path"],
    "mariadb": ["conf.database.mysql_histfile", "endpoints.oslo_db.auth.admin.username",
                "endpoints.oslo_db.auth.audit.username", "endpoints.oslo_db.auth.sst.username",
                "endpoints.oslo_db.hosts.default", "endpoints.oslo_db.hosts.direct", "endpoints.oslo_db.hosts.discovery",
                "endpoints.oslo_db.namespace"],
    "mistral": ["conf.mistral.DEFAULT.log_config_append", "conf.mistral.oslo_concurrency.lock_path"],
    "openvswitch": ["pod.dns_policy", "pod.lifecycle.upgrades.daemonsets.ovs.max_unavailable",
                    "pod.lifecycle.upgrades.daemonsets.ovs.min_ready_seconds",
                    "pod.lifecycle.upgrades.daemonsets.pod_replacement_strategy"],
    "nova": ["bootstrap.wait_for_computes.remaining_wait", "bootstrap.wait_for_computes.wait_percentage"],
    "octavia": ["conf.octavia.DEFAULT.log_config_append"],
    "redis": ["extraObjects.krkey", "network.port", "pod.affinity.anti.zone.weight",
              "pod.lifecycle.upgrades.deployments.pod_replacement_strategy",
              "pod.lifecycle.upgrades.deployments.revision_history",
              "pod.lifecycle.upgrades.deployments.rolling_update.max_surge"],
    "powerdns": ["conf.pdns (key)", "conf.pdns.api", "conf.pdns.autosecondary", "conf.pdns.cache-ttl",
                 "conf.pdns.disable-axfr", "conf.pdns.include-dir", "conf.pdns.krkey", "conf.pdns.launch",
                 "conf.pdns.local-address", "conf.pdns.local-port", "conf.pdns.log-dns-details", "conf.pdns.loglevel",
                 "conf.pdns.negquery-cache-ttl", "conf.pdns.primary", "conf.pdns.query-cache-ttl", "conf.pdns.secondary",
                 "conf.pdns.trusted-notification-proxy", "conf.pdns.webserver", "conf.pdns.webserver-address",
                 "conf.pdns.webserver-allow-from", "conf.pdns.webserver-port", "conf.pdns.zone-cache-refresh-interval",
                 "endpoints.cluster_domain_suffix", "endpoints.oslo_db.auth.powerdns.username",
                 "endpoints.oslo_db.host_fqdn_override.default", "endpoints.oslo_db.hosts.default", "endpoints.oslo_db.path",
                 "endpoints.powerdns.hosts.default", "images.tags.db_init", "pod.affinity.anti.zone.weight",
                 "pod.lifecycle.termination_grace_period.powerdns.timeout",
                 "pod.lifecycle.upgrades.deployments.revision_history", "secrets.oslo_db.admin",
                 "secrets.oslo_db.powerdns", "secrets.powerdns.api_key"],
    "openstack-monitoring": ["endpoints.cluster_domain_suffix", "endpoints.oslo_messaging.host_fqdn_override.default",
                             "endpoints.oslo_messaging.hosts.default", "images.tags.ks_user", "mysqld_exporter.port",
                             "openstack_exporter.cloud", "openstack_exporter.endpoint_type", "openstack_exporter.port",
                             "rabbitmq.metrics_port", "secrets.identity.admin", "secrets.identity.openstack_exporter",
                             "secrets.mysqld_exporter_cnf"],
    "placement": ["conf.placement.DEFAULT.log_config_append", "conf.placement.oslo_concurrency.lock_path"],
    "rabbitmq": ["conf.feature_flags", "conf.rabbit_advanced_config.default_consumer_prefetch",
                 "conf.rabbitmq.management.load_definitions", "endpoints.cluster_domain_suffix",
                 "endpoints.oslo_messaging.host_fqdn_override.default", "endpoints.oslo_messaging.hosts.default",
                 "endpoints.oslo_messaging.hosts.public", "images.tags.rabbitmq_init", "pod.affinity.anti.zone.weight"],
    "skyline": ["endpoints.skyline.hosts.default", "endpoints.skyline.hosts.public", "images.tags.db_init",
                "images.tags.ks_user", "network.skyline.node_port.port", "pod.affinity.anti.zone.weight",
                "pod.lifecycle.upgrades.deployments.pod_replacement_strategy",
                "pod.lifecycle.upgrades.deployments.revision_history",
                "pod.lifecycle.upgrades.deployments.rolling_update.max_surge"],
    "trove": ["conf.trove.DEFAULT.log_config_append", "conf.trove.oslo_concurrency.lock_path"],
    "watcher": ["conf.watcher.DEFAULT.log_config_append", "conf.watcher.oslo_concurrency.lock_path"],
    "zaqar": ["conf.zaqar.DEFAULT.log_config_append", "conf.zaqar.oslo_concurrency.lock_path"],
}
TWO_LINES = "a\nb: c"


def text_field_values(field):
    """The override that sets a field of TEXT_FIELDS to two lines (a key of two lines for "<map> (key)")."""
    v = {}
    if field.endswith(" (key)"):
        put(v, field[:-len(" (key)")], {"a\nb: c": "x"})
    else:
        put(v, field, TWO_LINES)
    return v


print("text fields:")
missed = []
for chart, fields in TEXT_FIELDS.items():
    cdir = ROOT / f"blueprints/{chart}/chart"
    if not (cdir / "values.yaml").is_file():
        missed.append(f"{chart}: no chart")
        continue
    defaults = yaml.safe_load((cdir / "values.yaml").read_text()) or {}
    for field in fields:
        hits_ = found(merge(defaults, text_field_values(field)), "spec.", order=False)
        if not hits_:
            missed.append(f"{chart}: {field}")
total = sum(len(f) for f in TEXT_FIELDS.values())
check(f"text fields: each of the {total} fields that must stay text, set to two lines, is refused by its chart's check",
      not missed, missed)


# ---- 5-6: the policy -------------------------------------------------------------------------------------------------

print("policy:")
tmp = Path(tempfile.mkdtemp())
try:
    caps = stage(CAPS, tmp / "caps", toolkit=False)
    rc, out, err = helm(caps)
    if rc:
        sys.exit(f"helm template openstack-capabilities failed:\n{err[:2000]}")
    docs = [d for d in yaml.safe_load_all(out) if isinstance(d, dict)]
    by = {(d["kind"], d["metadata"]["name"]): d for d in docs}
    vap = by.get(("ValidatingAdmissionPolicy", NAME))
    check("5 the policy renders by default", vap is not None)
    if vap is None:
        sys.exit("\n".join(bad))
    s = vap["spec"]
    rules = s["matchConstraints"]["resourceRules"]
    check("5 CREATE and UPDATE of every resource of composition.krateo.io, failurePolicy Fail",
          s["failurePolicy"] == "Fail" and rules == [{"apiGroups": ["composition.krateo.io"], "apiVersions": ["*"],
                                                      "operations": ["CREATE", "UPDATE"], "resources": ["*"]}], rules)
    closed = pf["openstackClosedFields"]
    check(f"5 one validation per listed field ({len(fields_all)} of components, of which {len(script_file['fields'])} "
          f"generated, {len(pf['openstackFields'])} of Openstack and {len(closed)} closed parts)",
          len(s["validations"]) == len(fields_all) + len(pf["openstackFields"]) + len(closed), len(s["validations"]))
    umbrella_schema = json.loads((UMBRELLA / "values.schema.json").read_text())

    def below(node, path=()):
        """[(path, whether the schema declares fields below it)] of every field the schema declares below `node`."""
        for key, prop in (node.get("properties") or {}).items():
            yield path + (key,), bool(prop.get("properties"))
            yield from below(prop, path + (key,))

    contract = list(below(umbrella_schema["properties"]["blueprintContract"]))
    contract_open = closed.get("blueprintContract") or []
    released = [p.split(".", 1)[1] for p in caps_values["orderLimits"]["allowedFields"]
                if p.startswith("blueprintContract.")]
    check("5 blueprintContract is closed, open are the fields of it that orderLimits.allowedFields releases",
          contract_open and sorted(contract_open) == sorted(released), f"open {contract_open}, released {released}")
    check("5 every open field of blueprintContract is a field of the umbrella's schema with no field below it",
          all((tuple(p.split(".")), False) in contract for p in contract_open), contract_open)
    closed_console = {p[0] for p, _ in below(umbrella_schema["properties"]["console"])} - set(closed.get("console") or [])
    check("5 of console, horizonUrl alone is the platform's", "console" in closed and closed_console == {"horizonUrl"},
          closed_console)
    nullable = sorted(f for f in closed if "null" in (umbrella_schema["properties"][f].get("type") or []))
    null_empty = tpl_json(CAPS / "templates/_privileged-fields.tpl", "privilegedFields.nullIsEmpty")
    check("5 the closed parts whose null is an empty part are the ones the umbrella's schema lets be null",
          nullable and sorted(null_empty) == nullable, f"template {null_empty}, schema {nullable}")
    check("5 the contract's schema is read whole (sections and fields below them)",
          len(contract) > 30 and {("sso", "logout", "backchannelLogoutUrl"), ("ticketing", "routing", "queue")}
          <= {p for p, _ in contract}, len(contract))
    readme_ = (ROOT / "README.md").read_text()
    unlisted = [p for p in [*pf["openstackFields"], *closed] if f"\n| `{p}` | platform" not in readme_]
    check("5 README's table names every field and closed part of an Openstack object", not unlisted, unlisted)
    vb = by.get(("ValidatingAdmissionPolicyBinding", NAME))
    check("5 the binding denies", vb is not None and vb["spec"]["validationActions"] == ["Deny"])
    role = by.get(("ClusterRole", NAME))
    check("5 the role holds update on privilegedfields and aggregates to no role",
          role is not None and role["rules"] == [{"apiGroups": [GROUP], "resources": ["privilegedfields"],
                                                  "verbs": ["update"]}]
          and not any(k.startswith("rbac.authorization.k8s.io/aggregate-to")
                      for k in (role["metadata"].get("labels") or {})))
    crb = by.get(("ClusterRoleBinding", NAME + "-controller"))
    check("5 the controller's binding names one ServiceAccount by namespace and name",
          crb is not None and crb["subjects"] == [{"kind": "ServiceAccount", "namespace": "krateo-system",
                                                   "name": "openstacks-v0-0-0-validate"}],
          crb and crb["subjects"])
    def subjects(values):
        rc_, out_, err_ = helm(caps, {"privilegedFields": values})
        if rc_:
            return err_[-300:]
        d_ = [d for d in yaml.safe_load_all(out_) if isinstance(d, dict) and d.get("kind") == "ClusterRoleBinding"
              and d["metadata"]["name"] == NAME + "-controller"]
        return d_[0]["subjects"] if d_ else None

    def sa(name):
        return {"kind": "ServiceAccount", "namespace": "krateo-system", "name": name}

    got = subjects({"controller": {"namespace": "krateo-system", "versions": ["0.3.88", "0.3.89-main.G1a2b3c4"]}})
    check("5 during a version change both versions' controllers are bound, by exact name",
          got == [sa("openstacks-v0-0-0-validate"), sa("openstacks-v0-3-88"), sa("openstacks-v0-3-89-main-g1a2b3c4")],
          got)
    got = subjects({"controller": {"namespace": "krateo-system", "pool": "openstack", "versions": ["0.3.88"]}})
    check("5 in a controller pool the pool's account is bound, and no per-version one", got == [sa("cdc-pool-openstack")],
          got)
    rc, out2, err = helm(caps, {"privilegedFields": {"enabled": False}})
    check("5 off renders none of it", rc == 0 and NAME not in out2, err[:300])

    defaults = json.loads((CAPS / "files/order-defaults.json").read_text())

    def cases(policy):
        """[(label, ok)] for one policy."""
        out = []

        def add(label, got, want):
            out.append((label, got == want, f"got {got}, want {want}"))

        base = copy.deepcopy(defaults)
        add("an order with the schema's defaults passes", policy.decide("Openstack", base), [])
        add("a kind outside the list is not matched", policy.decide("Foo", {"extraObjects": ["x"]}), None)
        for path in fields_all:
            short = path not in listed
            o = copy.deepcopy(base)
            put(o.setdefault("componentValues", {}).setdefault("keystone", {}), path, "v")
            add(f"Openstack componentValues.keystone.{path}: refused without the right", policy.decide("Openstack", o), [path])
            add(f"Openstack componentValues.keystone.{path}: a holder passes",
                policy.decide("Openstack", o, granted=True), [])
            if short:
                continue
            add(f"Openstack componentValues.keystone.{path}: unchanged with another change passes",
                policy.decide("Openstack", {**o, "profile": "full"}, old=o), [])
            o2 = copy.deepcopy(o)
            put(o2["componentValues"]["keystone"], path, "w")
            add(f"Openstack componentValues.keystone.{path}: changed is refused", policy.decide("Openstack", o2, old=o),
                [path])
            add(f"Openstack componentValues.keystone.{path}: removed passes", policy.decide("Openstack", base, old=o), [])
            c = {}
            put(c, path, "v")
            add(f"Keystone spec.{path}: refused without the right", policy.decide("Keystone", c), [path])
            add(f"Keystone spec.{path}: a holder passes", policy.decide("Keystone", c, granted=True), [])
        for path in pf["openstackFields"]:
            o = copy.deepcopy(base)
            put(o, path, "v")
            add(f"Openstack {path}: refused without the right", policy.decide("Openstack", o), [path])
            add(f"Openstack {path}: a holder passes", policy.decide("Openstack", o, granted=True), [])
            add(f"Openstack {path}: unchanged with another change passes",
                policy.decide("Openstack", {**o, "profile": "full"}, old=o), [])
            add(f"Openstack {path}: removed passes", policy.decide("Openstack", base, old=o), [])
        # A closed part that is one value, with nothing open below it: its removal is the platform's too.
        for path in (f for f, open_ in closed.items() if not open_):
            o = {**copy.deepcopy(base), path: "v"}
            add(f"Openstack {path}: refused without the right", policy.decide("Openstack", o), [path])
            add(f"Openstack {path}: a holder passes", policy.decide("Openstack", o, granted=True), [])
            add(f"Openstack {path}: unchanged with another change passes",
                policy.decide("Openstack", {**o, "profile": "full"}, old=o), [])
            add(f"Openstack {path}: removed is refused", policy.decide("Openstack", base, old=o), [path])
            add(f"Openstack {path}: a holder may remove it", policy.decide("Openstack", base, old=o, granted=True), [])
            add(f"Openstack {path}: added to an order without it is refused", policy.decide("Openstack", o, old=base), [path])
            for value in ("w", {}, None, "", []):
                add(f"Openstack {path}: changed to {value!r} is refused",
                    policy.decide("Openstack", {**o, path: value}, old=o), [path])
        # blueprintContract, a closed part. `full` is an order that holds the contract as the platform sets it: the
        # chart's own, and a value for each field of the schema that the chart leaves out.
        def contract_of(tree):
            return {**{k: v for k, v in base.items() if k != "blueprintContract"}, "blueprintContract": tree}

        def without(tree, path):
            tree = copy.deepcopy(tree)
            node = tree
            for part in path[:-1]:
                node = node[part]
            del node[path[-1]]
            return tree

        def with_(tree, path, value):
            tree = copy.deepcopy(tree)
            put(tree, ".".join(path), value)
            return tree

        def at(tree, path):
            for part in path:
                if not isinstance(tree, dict) or part not in tree:
                    return None
                tree = tree[part]
            return tree

        BC = ["blueprintContract"]
        bare = {"profile": "identity"}
        full = {k: v for k, v in copy.deepcopy(umbrella_values["blueprintContract"]).items() if k != "capabilities"}
        for path, inner in contract:
            if not inner and at(full, path) is None:
                put(full, ".".join(path), "set")
        filled = defaults["blueprintContract"]
        for path, inner in contract:
            name = ".".join(path)
            free = name in contract_open
            holds_open = any(p.startswith(name + ".") for p in contract_open)
            value = {"x": "v"} if inner else "v"
            want = [] if free else BC
            add(f"contract {name} set in a new order: " + ("passes" if free else "refused"),
                policy.decide("Openstack", {**bare, "blueprintContract": with_({}, path, value)}), want)
            add(f"contract {name} added to an order without a contract: " + ("passes" if free else "refused"),
                policy.decide("Openstack", {**bare, "blueprintContract": with_({}, path, value)}, old=bare), want)
            add(f"contract {name} set beside the schema's defaults: " + ("passes" if free else "refused"),
                policy.decide("Openstack", contract_of(with_(filled, path, value)), old=base), want)
            add(f"contract {name} set by a holder passes",
                policy.decide("Openstack", {**bare, "blueprintContract": with_({}, path, value)}, granted=True), [])
            add(f"contract {name} set by a holder later passes",
                policy.decide("Openstack", {**bare, "blueprintContract": with_({}, path, value)}, old=bare,
                              granted=True), [])
            if at(full, path) is None:
                continue
            add(f"contract {name} changed: " + ("passes" if free else "refused"),
                policy.decide("Openstack", contract_of(with_(full, path, value)), old=contract_of(full)), want)
            for empty in (None, "", []):
                if at(full, path) == empty:
                    continue
                add(f"contract {name} {empty!r} over the platform's value: " + ("passes" if free else "refused"),
                    policy.decide("Openstack", contract_of(with_(full, path, empty)), old=contract_of(full)), want)
                add(f"contract {name} {empty!r} in a new order: " + ("passes" if free else "refused"),
                    policy.decide("Openstack", {**bare, "blueprintContract": with_({}, path, empty)}), want)
            # Removed: back to the chart's value, which is not the platform's. The value the schema fills in is the same
            # present and absent.
            kept = free or (at(filled, path) is not None and at(filled, path) == at(full, path))
            add(f"contract {name} removed: " + ("passes" if kept else "refused"),
                policy.decide("Openstack", contract_of(without(full, path)), old=contract_of(full)), [] if kept else BC)
            if inner:
                add(f"contract {name} replaced by a map with one other key: refused",
                    policy.decide("Openstack", contract_of(with_(full, path, {"planted": "v"})), old=contract_of(full)), BC)
                add(f"contract {name}: a key the schema does not have is refused",
                    policy.decide("Openstack", {**bare, "blueprintContract": with_({}, path + ("planted",), "v")}), BC)
                # {} is nothing set. Below a section that is compared as a whole it is a key the old section lacks.
                walked = (len(path) == 1 or isinstance(at(filled, path[:-1]), dict)
                          or any(p.startswith(".".join(path[:-1]) + ".") for p in contract_open))
                add(f"contract {name} {{}} in a new order " + ("passes" if walked else "is refused"),
                    policy.decide("Openstack", {**bare, "blueprintContract": with_({}, path, {})}),
                    [] if walked else BC)
        add("contract: a section the schema does not have is refused",
            policy.decide("Openstack", {**bare, "blueprintContract": {"planted": {"a": "v"}}}), BC)
        for empty in (None, "", [], "x", ["x"]):
            add(f"contract {empty!r} in place of the map, new order: refused",
                policy.decide("Openstack", {**bare, "blueprintContract": empty}), BC)
            add(f"contract {empty!r} in place of the platform's: refused",
                policy.decide("Openstack", contract_of(empty), old=contract_of(full)), BC)
            add(f"contract {empty!r} held already, another field changed: passes",
                policy.decide("Openstack", {**contract_of(empty), "profile": "full"}, old=contract_of(empty)), [])
        three = {"ticketing": {"category": "a", "subcategory": "b", "routing": {"defaultPriority": "high"}}}
        add("contract: a new order with the three open fields alone passes",
            policy.decide("Openstack", {**bare, "blueprintContract": three}), [])
        add("contract: a new order with the three open fields and the schema's defaults passes",
            policy.decide("Openstack", contract_of(merge(filled, three))), [])
        add("contract: a new order with the three open fields and one other is refused",
            policy.decide("Openstack", {**bare, "blueprintContract": {**three, "tagging": {"native": True}}}), BC)
        add("contract: held already, another field changed passes",
            policy.decide("Openstack", {**contract_of(full), "profile": "full"}, old=contract_of(full)), [])
        add("contract: held already, the three open fields changed pass",
            policy.decide("Openstack", contract_of(merge(full, three)), old=contract_of(full)), [])
        add("contract: held already, removed whole is refused", policy.decide("Openstack", bare, old=contract_of(full)), BC)
        add("contract: removed whole by a holder passes",
            policy.decide("Openstack", bare, old=contract_of(full), granted=True), [])
        add("contract: an order that holds the three open fields alone may drop it",
            policy.decide("Openstack", bare, old={**bare, "blueprintContract": three}), [])
        url = {"sso": {"logout": {"backchannelLogoutUrl": "https://horizon.example.com/l/"}}}
        add("contract: one address of the platform held already, the three added pass",
            policy.decide("Openstack", {**bare, "blueprintContract": {**url, **three}},
                          old={**bare, "blueprintContract": url}), [])
        add("contract: one address of the platform held already, the part replaced by the three is refused",
            policy.decide("Openstack", {**bare, "blueprintContract": three}, old={**bare, "blueprintContract": url}), BC)
        # console: horizonUrl is the platform's, its neighbours are open.
        own_ = {"horizonUrl": "https://horizon.test"}
        opened = {"url": "https://c.test/", "label": "L", "projectId": "p", "requiresAcr": "1"}
        CO = ["console"]
        add("console.horizonUrl in a new order: refused", policy.decide("Openstack", {**bare, "console": own_}), CO)
        add("console.horizonUrl in a new order: a holder passes",
            policy.decide("Openstack", {**bare, "console": own_}, granted=True), [])
        add("console.horizonUrl added: refused", policy.decide("Openstack", {**bare, "console": own_}, old=bare), CO)
        add("console.horizonUrl added later: a holder passes",
            policy.decide("Openstack", {**bare, "console": own_}, old=bare, granted=True), [])
        add("console's other fields in a new order pass", policy.decide("Openstack", {**bare, "console": opened}), [])
        add("console with the schema's defaults passes", policy.decide("Openstack", {**bare, "console": defaults["console"]}), [])
        held_ = {**bare, "console": own_}
        add("console.horizonUrl held already, the other fields changed pass",
            policy.decide("Openstack", {**bare, "console": {**own_, **opened}}, old=held_), [])
        for label_, value_ in (("changed", {"horizonUrl": "https://other.test"}), ("emptied", {"horizonUrl": ""}),
                               ("null", {"horizonUrl": None}), ("removed", {}), ("with console null", None)):
            add(f"console.horizonUrl held already, {label_}: refused",
                policy.decide("Openstack", {**bare, "console": value_}, old=held_), CO)
        # console is null or a map in the umbrella's schema: null is an empty console, on both sides.
        empty_ = {**bare, "console": None}
        add("console null in a new order passes", policy.decide("Openstack", empty_), [])
        add("console null added passes", policy.decide("Openstack", empty_, old=bare), [])
        add("console null removed passes", policy.decide("Openstack", bare, old=empty_), [])
        for label_, value_ in (("{}", {}), ("the open fields", opened), ("the schema's defaults", defaults["console"])):
            add(f"console null held already, set to {label_}: passes",
                policy.decide("Openstack", {**bare, "console": value_}, old=empty_), [])
        add("console null in place of the open fields alone passes",
            policy.decide("Openstack", empty_, old={**bare, "console": opened}), [])
        add("console null held already, horizonUrl set: refused",
            policy.decide("Openstack", {**bare, "console": own_}, old=empty_), CO)
        add("console null held already, horizonUrl set beside url: refused",
            policy.decide("Openstack", {**bare, "console": {**own_, **opened}}, old=empty_), CO)
        add("console null held already, horizonUrl set by a holder passes",
            policy.decide("Openstack", {**bare, "console": own_}, old=empty_, granted=True), [])
        for value_ in ("", [], "x"):
            add(f"console {value_!r} is refused, in a new order and over null",
                (policy.decide("Openstack", {**bare, "console": value_}),
                 policy.decide("Openstack", {**bare, "console": value_}, old=empty_)), (CO, CO))
        pod_fields = sorted(f for f in fields_all if f.startswith("pod."))
        # null, "" and []: Helm deletes or replaces a chart's default with them, so they count as set; {} is merged.
        add("extraObjects {} passes", policy.decide("Keystone", {"extraObjects": {}}), [])
        for empty in ([], "", None):
            add(f"Keystone spec.extraObjects {empty!r}: refused without the right",
                policy.decide("Keystone", {"extraObjects": empty}), ["extraObjects"])
            add(f"Keystone spec.pod.security_context {empty!r}: refused without the right",
                policy.decide("Keystone", {"pod": {"security_context": empty}}), ["pod.security_context"])
            add(f"Openstack componentValues.keystone.pod.security_context {empty!r}: refused without the right",
                policy.decide("Openstack", {**base, "componentValues": {"keystone": {"pod": {
                    "security_context": empty}}}}), ["pod.security_context"])
            add(f"Keystone spec.pod {empty!r}: refused by every field below pod",
                sorted(policy.decide("Keystone", {"pod": empty}) or []), pod_fields)
            add(f"Openstack componentValues.keystone.pod {empty!r}: refused by every field below pod",
                sorted(policy.decide("Openstack", {**base, "componentValues": {"keystone": {"pod": empty}}}) or []),
                pod_fields)
            add(f"Keystone spec.endpoints.identity {empty!r} (below a '*'): refused",
                "endpoints.*.namespace" in (policy.decide("Keystone", {"endpoints": {"identity": empty}}) or []), True)
            held = {"pod": {"security_context": empty}}
            add(f"Keystone spec.pod.security_context {empty!r} held already, another change passes",
                policy.decide("Keystone", {**held, "replicas": 2}, old=held), [])
        # A value of another shape where a path needs a map, at every depth; below a "*" it passes.
        add("Keystone spec.pod a list: refused by every field below pod",
            sorted(policy.decide("Keystone", {"pod": ["x"]}) or []), pod_fields)
        add("Keystone spec.pod a string: refused by every field below pod",
            sorted(policy.decide("Keystone", {"pod": "x"}) or []), pod_fields)
        add("Keystone spec.pod a list, unchanged, with another change passes",
            policy.decide("Keystone", {"pod": ["x"], "replicas": 2}, old={"pod": ["x"]}), [])
        got = policy.decide("Keystone", {"conf": {"software": ["a"]}})
        out.append(("Keystone spec.conf.software a list: refused at depth 2", "conf.software.apache2" in (got or []),
                    got))
        got = policy.decide("Keystone", {"conductor": {"pxe": ["a"]}})
        out.append(("Keystone spec.conductor.pxe a list: refused at depth 2",
                    {"conductor.pxe.script", "conductor.pxe.init_script"} <= set(got or []), got))
        got = policy.decide("Openstack", {**base, "componentValues": {"keystone": {"pod": ["x"]}}})
        add("Openstack componentValues.keystone.pod a list: refused by every field below pod", sorted(got or []),
            pod_fields)
        add("below a '*' a string passes (endpoints.cluster_domain_suffix)",
            policy.decide("Keystone", {"endpoints": {"cluster_domain_suffix": "cluster.local"}}), [])
        add("below a '*' a list passes (network.backend)", policy.decide("Keystone", {"network": {"backend": ["ovn"]}}),
            [])
        # The timing keys of a probe.
        probe = "pod.probes.*.*.*.params"

        def params(v):
            return {"pod": {"probes": {"api": {"api": {"liveness": {"params": v}}}}}}
        add("a probe's timing set to an integer passes", policy.decide("Keystone", params({"timeoutSeconds": 5})), [])
        add("a probe's timing set to a string is refused", policy.decide("Keystone", params({"timeoutSeconds": "5"})),
            [probe])
        add("a probe's other keys refused without the right", policy.decide("Keystone", params({"other": 1})), [probe])
        add("a probe's timing added beside a key the platform set passes",
            policy.decide("Keystone", params({"other": 1, "timeoutSeconds": 5}),
                          old=params({"other": 1})), [])
        add("a switch turned off passes", policy.decide("Keystone", {"manifests": {"job_rabbit_init": False}}), [])
        add("a switch turned on is refused", policy.decide("Keystone", {"manifests": {"job_rabbit_init": True}}),
            ["manifests"])
        add("a switch turned off beside one the platform turned on passes",
            policy.decide("Keystone", {"manifests": {"a": True, "b": False}}, old={"manifests": {"a": True}}), [])
        two = {"images": {"tags": {"a": "x", "b": "y"}}}
        add("an image key removed passes", policy.decide("Keystone", {"images": {"tags": {"a": "x"}}}, old=two), [])
        add("an image key added is refused",
            policy.decide("Keystone", {"images": {"tags": {"a": "x", "b": "y", "c": "z"}}}, old=two), ["images.*"])
        for f in sorted(FIXTURES.glob("*.yaml")):
            order = yaml.safe_load(f.read_text())
            got = policy.decide("Openstack", order)
            out.append((f"must-pass {f.stem}: refused without the right, among others by conf.software.apache2",
                        bool(got) and {"images.*", "conf.wsgi_keystone", "conf.software.apache2"} <= set(got), got))
            add(f"must-pass {f.stem}: a holder passes", policy.decide("Openstack", order, granted=True), [])
            add(f"must-pass {f.stem}: an update that leaves it alone passes",
                policy.decide("Openstack", {**order, "profile": "full"}, old=order), [])
        return out

    real = Policy(vap)
    results = cases(real)
    for label, ok, detail in results:
        if not ok:
            check(f"6 {label}", ok, detail)
    check(f"6 the policy decides {len(results)} cases as intended", all(ok for _, ok, _ in results),
          sum(not ok for _, ok, _ in results))

    def mutant(fn):
        d = copy.deepcopy(vap)
        fn(d["spec"])
        return Policy(d), d != vap

    def strip(spec_, pattern, repl=""):
        for v in spec_["validations"]:
            v["expression"] = re.sub(pattern, repl, v["expression"])

    mutants = {
        "no right asked for": lambda s: strip(s, r" \|\| variables\.holder$"),
        "componentValues not read": lambda s: s["variables"].__setitem__(
            0, {"name": "isOpenstack", "expression": "false"}),
        "the schema's defaults do not pass": lambda s: strip(s, r' \|\| n\d+ == (?:\{"|"|true|false)[^|]*?(?= \|\| \(type)'),
        "Keystone not matched": lambda s: s["matchConditions"][0].__setitem__(
            "expression", s["matchConditions"][0]["expression"].replace(", 'Keystone'", "")),
        "a removed key counts as a change": lambda s: strip(
            s, r" \|\| \(type\(n\d+\) == map && type\(p\d+\) == map && n\d+\.all\(k\d+, k\d+ in p\d+ && [^)]*\)\)", ""),
        "an empty value counts as set": lambda s: strip(s, r" \|\| n\d+ == \[\]"),
        # The branch for a value that is not a map, after a literal step and after a "*" step.
        "a value of another shape passes": lambda s: (
            strip(s, r": \((n\d+|variables\.newSpec) == (p\d+|variables\.oldSpec)\)\)", ": (true))"),
            strip(s, r"(n\d+) == (p\d+) \|\| !\(\1 == null \|\| \1 == '' \|\| \1 == \[\]\)", "true")),
        "a probe's keys take any value": lambda s: strip(s, r"type\(n\d+\[k\d+\]\) == int", "true"),
        "a closed part lets a key it does not know pass": lambda s: strip(
            s, r"(n\d+)\[(k\d+)\] == \(\2 in (p\d+) \? \3\[\2\] : dyn\(\{\}\)\)", "true"),
        "a closed part lets a field be removed": lambda s: strip(s, r"(k\d+) in n\d+ \|\| p\d+\[\1\] == \{\}", "true"),
        "a closed part leaves no field open": lambda s: strip(
            s, r"'category', 'routing', 'subcategory'", "'routing'"),
        "a closed part opens a field beside the open ones": lambda s: strip(
            s, r"(k\d+ in \[)'defaultPriority'\]", r"\1'defaultPriority', 'queue']"),
        "a closed part does not know the schema's defaults": lambda s: strip(
            s, r"dyn\((\"[^\"]*\"|true|false)\)", 'dyn("planted")'),
        "a closed part takes a value of another shape": lambda s: strip(
            s, r"\((n\d+) == (p\d+) \|\| \(type\(\1\) == map && type\(\2\) == map",
            r"(\1 == \2 || !(type(\1) == map) || (type(\1) == map && type(\2) == map"),
        "a null console is no empty console": lambda s: strip(s, r" && variables\.(?:new|old)Spec\['console'\] != null"),
        "a null console of the order before is no empty console": lambda s: strip(
            s, r" && variables\.oldSpec\['console'\] != null"),
        "a null contract is an empty contract": lambda s: strip(
            s, r"('blueprintContract' in (variables\.\w+Spec))", r"\1 && \2['blueprintContract'] != null"),
        "a switch may be turned on": lambda s: strip(s, r"\|\| n\d+\[k\d+\] == false", "|| true"),
    }
    for label, fn in mutants.items():
        policy_, changed = mutant(fn)
        # A mutant that changes nothing has lost its pattern: that is a broken check, not a caught mutant.
        check(f"6 the wrong policy is made: {label}", changed)
        got = cases(policy_)
        check(f"6 a wrong policy fails a case: {label}", changed and not all(ok for _, ok, _ in got))

    # ---- 7: the render-time check ------------------------------------------------------------------------------------

    print("render:")
    mc = stage(ROOT / "blueprints/memcached/chart", tmp / "memcached")
    rc, _, err = helm(mc)
    check("7 memcached renders at its defaults", rc == 0, err[:400])
    refused = {
        "spec.extraObjects": {"extraObjects": [{"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": "x"}}]},
        "spec.memcached.extraContainers": {"memcached": {"extraContainers": [{"name": "x", "image": "x"}]}},
        "spec.memcached.extraServicePorts": {"memcached": {"extraServicePorts": [{"name": "x", "port": 1}]}},
        "spec.pod.mounts.memcached.memcached.volumes[0] (hostPath)": {"pod": {"mounts": {"memcached": {"memcached": {
            "volumes": [{"name": "h", "hostPath": {"path": "/"}}]}}}}},
        "spec.images.local_registry.active": {"images": {"local_registry": {"active": True}}},
        "spec.images.tags.memcached (registry.example/x/memcached)": {"images": {"tags": {
            "memcached": "registry.example/x/memcached:1"}}},
    }
    for field, values in refused.items():
        rc, _, err = helm(mc, values)
        check(f"7 memcached refuses {field}", rc != 0 and "Only the platform may set" in err and field in err,
              err[-400:])
    mc_default = (yaml.safe_load((ROOT / "blueprints/memcached/chart/values.yaml").read_text())["images"]["tags"]
                  ["memcached"])
    rc, _, err = helm(mc, {"images": {"tags": {"memcached": repository(mc_default) + ":other@sha256:00"}}})
    check("7 another tag of a default image's repository renders", rc == 0, err[:400])
    rc, _, err = helm(mc, {"images": {"tags": {"memcached": "ghcr.io/krateo-blueprints/images/planted:1"}}})
    check("7 a repository beside the default ones is refused: the list is exact",
          rc != 0 and "(ghcr.io/krateo-blueprints/images/planted)" in err, err[-400:])
    ir = stage(ROOT / "blueprints/ironic/chart", tmp / "ironic")
    rc, _, err = helm(ir, {"conductor": {"initContainers": [{"name": "x", "image": "x"}]}})
    check("7 ironic refuses spec.conductor.initContainers",
          rc != 0 and "spec.conductor.initContainers" in err, err[-400:])
    for chart, path in (("rabbitmq", "volume.use_local_path"), ("mariadb", "volume.use_local_path_for_single_pod_cluster")):
        st = stage(ROOT / f"blueprints/{chart}/chart", tmp / chart)
        v = {}
        put(v, path + ".enabled", True)
        rc, _, err = helm(st, v)
        check(f"7 {chart} refuses spec.{path}.enabled without the platform's opt-in",
              rc != 0 and f"spec.{path}.enabled [{path}]" in err, err[-400:])
    # keystone's extra containers and volumes are maps of lists, and a uWSGI option can run a command.
    kx = stage(ROOT / "blueprints/keystone/chart", tmp / "keystone-extra")
    for field, values in {
        "spec.pod.extraContainers.keystone_api": {"pod": {"extraContainers": {"keystone_api": [{"name": "x", "image": "x"}]}}},
        "spec.pod.extraVolumes.keystone_api": {"pod": {"extraVolumes": {"keystone_api": [{"name": "h", "hostPath": {"path": "/"}}]}}},
    }.items():
        rc, _, err = helm(kx, values)
        check(f"7 keystone refuses {field}", rc != 0 and "Only the platform may set" in err and field in err, err[-400:])
    # A field a manifest writes as it is, set to more than one line of plain text.
    picked = None
    for chart in ("memcached", "keystone", "nova"):
        cv_ = yaml.safe_load((ROOT / f"blueprints/{chart}/chart/values.yaml").read_text())
        for pattern in gen["singleLine"]:
            if "*" not in pattern:
                hits_ = scan.values_at(cv_, pattern.split("."))
                if hits_ and isinstance(hits_[0][1], str):
                    picked = (chart, pattern)
                    break
        if picked:
            break
    check("7 a single-line field to try exists", picked is not None)
    if picked:
        st = mc if picked[0] == "memcached" else stage(ROOT / f"blueprints/{picked[0]}/chart", tmp / f"sl-{picked[0]}")
        v = {}
        put(v, picked[1], "a\n  b: c")
        rc, _, err = helm(st, v)
        # Two reasons, each with its id: not plain text (the first singleLine pattern that covers the field), and a
        # line break.
        check(f"7 {picked[0]} refuses spec.{picked[1]} that is not one line of plain text, naming both reasons",
              rc != 0 and f"spec.{picked[1]} (one line of plain text) [" in err
              and f"spec.{picked[1]} (a line break or a control character) [lineBreaks]" in err, err[-400:])
        for text_ in ("a:", "a:\tb", "a\t#b", "?", "? a", "-", "]a", "}a", ",a", "#a"):
            v = {}
            put(v, picked[1], text_)
            rc, _, err = helm(st, v)
            check(f"7 {picked[0]} refuses spec.{picked[1]} {text_!r}",
                  rc != 0 and f"spec.{picked[1]}" in err and "Only the platform may set" in err, err[-400:])

    for chart, field in (("keystone", "conf.keystone.DEFAULT.log_config_append"), ("powerdns", "conf.pdns (key)"),
                         ("mariadb", "endpoints.oslo_db.auth.admin.username")):
        st = stage(ROOT / f"blueprints/{chart}/chart", tmp / f"tf-{chart}")
        rc, _, err = helm(st, text_field_values(field))
        check(f"7 {chart} refuses {field} of two lines", rc != 0 and "[lineBreaks]" in err, err[-400:])

    um = stage(UMBRELLA, tmp / "umbrella", toolkit=False)
    rc, _, err = helm(um, {"componentValues": {"keystone": {"extraObjects": [{"kind": "ConfigMap"}]}}})
    check("7 the umbrella refuses spec.componentValues.keystone.extraObjects",
          rc != 0 and "spec.componentValues.keystone.extraObjects" in err, err[-400:])
    rc, _, err = helm(um, {"ociRepo": "oci://registry.example/charts"})
    check("7 the umbrella refuses spec.ociRepo other than its default", rc != 0 and "spec.ociRepo" in err, err[-400:])
    rc, _, err = helm(um, {"componentValues": {"keystone": {"conf": {"keystone_api_uwsgi": {"uwsgi": {"processes": 2}}}}}})
    check("7 the umbrella refuses spec.componentValues.keystone.conf.keystone_api_uwsgi",
          rc != 0 and "[conf.keystone_api_uwsgi]" in err, err[-400:])
    rc, _, err = helm(um, {"componentValues": {"horizon": {"conf": {"horizon": {"local_settings_d": {"_99_x": "DEBUG = False"}}}}}})
    check("7 the umbrella refuses spec.componentValues.horizon.conf.horizon.local_settings_d",
          rc != 0 and "[conf.horizon.local_settings_d]" in err, err[-400:])
    check("7 componentFields lists conf.horizon.local_settings_d", "conf.horizon.local_settings_d" in hand)
    # null, "" and [] count as set in an order, at the end of a field and above it; {} passes.
    for empty in (None, "", []):
        rc, _, err = helm(um, {"componentValues": {"keystone": {"pod": {"security_context": empty}}}})
        check(f"7 the umbrella refuses spec.componentValues.keystone.pod.security_context {empty!r}",
              rc != 0 and "spec.componentValues.keystone.pod.security_context [pod.security_context]" in err,
              err[-400:])
        rc, _, err = helm(um, {"componentValues": {"keystone": {"pod": empty}}})
        check(f"7 the umbrella refuses spec.componentValues.keystone.pod {empty!r}",
              rc != 0 and "spec.componentValues.keystone.pod (not a map)" in err, err[-400:])
    rc, _, err = helm(um, {"componentValues": {"keystone": {"pod": {"security_context": {}}}}})
    check("7 the umbrella renders spec.componentValues.keystone.pod.security_context {}", rc == 0, err[-400:])
    ks = stage(ROOT / "blueprints/keystone/chart", tmp / "ks-null")
    rc, out_, err = helm(ks, {"pod": {"security_context": {}}})
    check("7 keystone with pod.security_context {} keeps the chart's default",
          rc == 0 and "allowPrivilegeEscalation: false" in out_, err[-400:])
    n_keep = out_.count("readOnlyRootFilesystem: true") if rc == 0 else -1
    rc, out_, err = helm(ks, {"pod": {"security_context": None}})
    n_null = out_.count("readOnlyRootFilesystem: true") if rc == 0 else -1
    # Reported, not decided: what null does to a chart's default is Helm's; both lines refuse null either way.
    print(f"     measured: keystone renders readOnlyRootFilesystem: true {n_keep} times with pod.security_context {{}}, "
          f"{n_null} times with null")
    # Characters YAML reads as line breaks, and control characters: in a one-line value and in a key, in the umbrella
    # and in a component chart; tab passes in a field of many lines of text, U+2028 does not.
    for name, ch in (("U+0085", "\x85"), ("U+2028", "\u2028"), ("U+2029", "\u2029"), ("U+0001", "\x01"),
                     ("tab", "\t"), ("carriage return", "\r"), ("U+0080", "\x80"), ("U+009F", "\x9f"),
                     ("U+FEFF", "\ufeff"), ("U+FFFE", "\ufffe"), ("U+FFFF", "\uffff")):
        rc, _, err = helm(um, {"componentValues": {"nova": {"conf": {"nova": {"DEFAULT": {"host": f"a{ch}b"}}}}}})
        check(f"7 the umbrella refuses {name} in a one-line value",
              rc != 0 and "spec.componentValues.nova.conf.nova.DEFAULT.host (a line break or a control character)"
              in err, err[-400:])
        rc, _, err = helm(um, {"componentValues": {"nova": {"conf": {"nova": {"DEFAULT": {f"k{ch}": "x"}}}}}})
        check(f"7 the umbrella refuses {name} in a key",
              rc != 0 and "spec.componentValues.nova.conf.nova.DEFAULT.k? (a key) [lineBreaks]" in err, err[-400:])
        rc, _, err = helm(mc, {"labels": {"server": {"node_selector_value": f"a{ch}b"}}})
        check(f"7 memcached refuses {name} in a one-line value",
              rc != 0 and "spec.labels.server.node_selector_value (a line break or a control character)" in err,
              err[-400:])
    # The rest of an order's spec: the same characters, in a value and in a key, outside componentValues.
    for name, ch in (("line feed", "\n"), ("U+0080", "\x80"), ("U+FEFF", "\ufeff"), ("U+FFFE", "\ufffe")):
        rc, _, err = helm(um, {"blueprintContract": {"blueprint": {"description": f"a{ch}b"}}})
        check(f"7 the umbrella refuses {name} in spec.blueprintContract.blueprint.description",
              rc != 0 and "spec.blueprintContract.blueprint.description (a line break or a control character)" in err,
              err[-400:])
    rc, _, err = helm(um, {"blueprintContract": {"blueprint": {"description": "one line"}}})
    check("7 the umbrella renders one line in spec.blueprintContract.blueprint.description", rc == 0, err[-400:])
    check("7 the umbrella's own single-line fields are generated", bool(gen.get("umbrellaSingleLine")),
          gen.get("umbrellaSingleLine"))
    # Horizon's raw settings: a value of many lines stays inside the JSON string the chart writes; a key must be a
    # Python name, with or without an index of plain words, since it is written as it is.
    hz = stage(ROOT / "blueprints/horizon/chart", tmp / "hz-raw")
    rc, out_, err = helm(hz, {"conf": {"horizon": {"local_settings": {"config": {"raw": {"KR_TEXT": "a\nb"}}}}}})
    settings_ = [base64.b64decode(d["data"]["local_settings"]).decode() for d in yaml.safe_load_all(out_ if rc == 0 else "")
                 if isinstance(d, dict) and d.get("kind") == "Secret" and "local_settings" in (d.get("data") or {})]
    lines_ = [x for t_ in settings_ for x in t_.splitlines() if "KR_TEXT = " in x]
    check("7 horizon renders a raw value of two lines inside one JSON string",
          rc == 0 and len(lines_) == 1 and lines_[0].rstrip().endswith(")") and "\\\\n" in lines_[0],
          lines_ or err[-400:])
    rc, out_, err = helm(hz, {"conf": {"horizon": {"local_settings": {"config": {"raw": {
        "kr_lower": 1, 'HORIZON_CONFIG["kr"]': 2, "KR_MAP['a-b'][0]": 3}}}}}})
    settings_ = [base64.b64decode(d["data"]["local_settings"]).decode() for d in yaml.safe_load_all(out_ if rc == 0 else "")
                 if isinstance(d, dict) and d.get("kind") == "Secret" and "local_settings" in (d.get("data") or {})]
    got = sorted(x.split(" = ")[0] for t_ in settings_ for x in t_.splitlines() if "__import__('json').loads(" in x)
    check("7 horizon renders raw keys that are a Python name, with or without an index",
          rc == 0 and got == sorted(["kr_lower", 'HORIZON_CONFIG["kr"]', "KR_MAP['a-b'][0]", "WEBSSO_USE_HTTP_REFERER"]),
          got or err[-400:])
    for key in ("KR TEXT", "KR=1", "1KR", "a.b", 'KR["a b"]', 'KR["a"];x', "KR[a]"):
        rc, _, err = helm(hz, {"conf": {"horizon": {"local_settings": {"config": {"raw": {key: 1}}}}}})
        check(f"7 horizon refuses the raw key {key!r}", rc != 0 and "[conf.horizon.local_settings.config.raw]" in err,
              err[-400:])
    # The umbrella writes storage.ceph.sourceNamespace into a manifest: empty or a namespace name.
    for value, ok in (("", True), ("rook-ceph", True), ("Bad_NS", False), ('a"b', False), ("a: b", False),
                      ("-a", False)):
        rc, _, err = helm(um, {"storage": {"ceph": {"sourceNamespace": value}}})
        check(f"7 the umbrella {'renders' if ok else 'refuses'} storage.ceph.sourceNamespace {value!r}",
              (rc == 0) if ok else (rc != 0 and "sourceNamespace" in err), err[-400:])
    # Horizon's True/False settings: each value an earlier release took (a YAML boolean, the text true or false in any
    # case, a number, the text None) is written as True or False; any other value is refused by name.
    for value, want in (("True", "True"), ("False", "False"), (True, "True"), (False, "False"), ("true", "True"),
                        ("FALSE", "False"), (" True ", "True"), (1, "True"), (0, "False"), (2.5, "True"),
                        ("0", "False"), ("1", "True"), ("-1.5e2", "True"), ("0.0", "False"), ("None", "False")):
        rc, out_, err = helm(hz, {"conf": {"horizon": {"local_settings": {"config": {
            "use_ssl": value, "openstack_neutron_network": {"enable_router": value}}}}}})
        settings_ = [base64.b64decode(d["data"]["local_settings"]).decode()
                     for d in yaml.safe_load_all(out_ if rc == 0 else "")
                     if isinstance(d, dict) and d.get("kind") == "Secret" and "local_settings" in (d.get("data") or {})]
        got = [x.strip() for t_ in settings_ for x in t_.splitlines()
               if x.startswith("USE_SSL = ") or x.strip().startswith("'enable_router': ")]
        check(f"7 horizon writes use_ssl and enable_router {value!r} as {want}",
              rc == 0 and got == [f"USE_SSL = {want}", f"'enable_router': {want},"], got or err[-400:])
    # A text setting given a YAML boolean or a number, and a list of such items, are written as texts, as before.
    rc, out_, err = helm(hz, {"conf": {"horizon": {"local_settings": {"config": {
        "password_autocomplete": False, "keystone_default_domain": 123, "allowed_hosts": [True, 1, "a.example"]}}}}})
    settings_ = [base64.b64decode(d["data"]["local_settings"]).decode() for d in yaml.safe_load_all(out_ if rc == 0 else "")
                 if isinstance(d, dict) and d.get("kind") == "Secret" and "local_settings" in (d.get("data") or {})]
    got = [x for t_ in settings_ for x in t_.splitlines()
           if x.startswith(("HORIZON_CONFIG[\"password_autocomplete\"] = ", "OPENSTACK_KEYSTONE_DEFAULT_DOMAIN = ",
                            "ALLOWED_HOSTS = "))]
    check("7 horizon writes a boolean or a number given to a text setting, or in a list, as a text",
          rc == 0 and got == ['ALLOWED_HOSTS = ["true","1","a.example"] + [\'%s\' % (os.environ.get("MY_POD_IP"))]',
                              'OPENSTACK_KEYSTONE_DEFAULT_DOMAIN = "123"',
                              'HORIZON_CONFIG["password_autocomplete"] = "false"'], got or err[-400:])
    # A null text setting is written as an empty text, as before (not "<nil>"); so is a domain label given a number.
    rc, out_, err = helm(hz, {"conf": {"horizon": {"local_settings": {"config": {
        "keystone_default_domain": None, "keystone_multidomain_dropdown": "True", "keystone_domains": {"dom": 123}}}}}})
    settings_ = [base64.b64decode(d["data"]["local_settings"]).decode() for d in yaml.safe_load_all(out_ if rc == 0 else "")
                 if isinstance(d, dict) and d.get("kind") == "Secret" and "local_settings" in (d.get("data") or {})]
    got = [x.strip() for t_ in settings_ for x in t_.splitlines()
           if x.startswith("OPENSTACK_KEYSTONE_DEFAULT_DOMAIN = ") or x.strip().startswith('("dom", ')]
    check("7 horizon writes a null text setting as an empty text, and a number label as a text",
          rc == 0 and got == ['("dom", _("123")),', 'OPENSTACK_KEYSTONE_DEFAULT_DOMAIN = ""'], got or err[-400:])
    for value in ("True or 1", "yes", "none", "", "__import__('os')", [True], {"a": True}):
        rc, _, err = helm(hz, {"conf": {"horizon": {"local_settings": {"config": {"use_ssl": value}}}}})
        check(f"7 horizon refuses use_ssl {value!r}", rc != 0 and "config.use_ssl takes true or false" in err,
              err[-400:])
    lv = stage(ROOT / "blueprints/libvirt/chart", tmp / "lv-listen")
    for field, value, ok in (("listen_interface", "br-ex", True), ("listen_address", "192.0.2.1", True),
                             ("listen_address", "::1", True), ("listen_address", "compute-0.example", True),
                             ("listen_interface", "", True), ("listen_address", "", True),
                             ("listen_interface", "eth0;x", False), ("listen_interface", "eth0 x", False),
                             ("listen_interface", "a" * 16, False), ("listen_address", "$(x)", False)):
        rc, _, err = helm(lv, {"conf": {"dynamic_options": {"libvirt": {field: value}}}})
        check(f"7 libvirt {'renders' if ok else 'refuses'} {field} {value!r}",
              (rc == 0) if ok else (rc != 0 and field in err), err[-400:])
    # rabbitmq's plugins are names: its default renders, with every name it lists; a name of other signs is refused.
    rb = stage(ROOT / "blueprints/rabbitmq/chart", tmp / "rb-plugins")
    rb_default = yaml.safe_load((ROOT / "blueprints/rabbitmq/chart/values.yaml").read_text())["conf"]["enabled_plugins"]
    rc, out_, err = helm(rb)
    check("7 rabbitmq renders its default conf.enabled_plugins",
          rc == 0 and f"[{','.join(rb_default)}]." in out_, err[-400:])
    for value in ("a,b", "a].", "A"):
        rc, _, err = helm(rb, {"conf": {"enabled_plugins": [value]}})
        check(f"7 rabbitmq refuses conf.enabled_plugins {value!r}", rc != 0 and "enabled_plugins" in err, err[-400:])
    rc, _, err = helm(um, {"componentValues": {"horizon": {"conf": {"horizon": {"local_settings": {"config": {
        "raw": {"kr lower": 1}}}}}}}})
    check("7 the umbrella refuses a raw key that is not a Python name",
          rc != 0 and "[conf.horizon.local_settings.config.raw]" in err, err[-400:])
    rc, _, err = helm(um, {"componentValues": {"keystone": {"conf": {"wsgi_keystone": "Listen 1\n\tListen 2\n"}}}})
    check("7 the umbrella renders a tab in a field of many lines of text", rc == 0, err[-400:])
    rc, _, err = helm(um, {"componentValues": {"keystone": {"conf": {"wsgi_keystone": "Listen 1\u2028Listen 2\n"}}}})
    check("7 the umbrella refuses U+2028 in a field of many lines of text",
          rc != 0 and "spec.componentValues.keystone.conf.wsgi_keystone (a line break" in err, err[-400:])
    # In a field of many lines of text a carriage return passes only before a line feed (at the end too); U+FEFF does
    # not pass.
    for name, text in (("a carriage return alone", "Listen 1\rListen 2\n"), ("a carriage return last", "Listen 1\r"),
                       ("U+FEFF", "Listen 1\ufeffListen 2\n")):
        rc, _, err = helm(um, {"componentValues": {"keystone": {"conf": {"wsgi_keystone": text}}}})
        check(f"7 the umbrella refuses {name} in a field of many lines of text",
              rc != 0 and "spec.componentValues.keystone.conf.wsgi_keystone (a line break" in err, err[-400:])
    rc, _, err = helm(ks, {"conf": {"wsgi_keystone": "Listen 1\rListen 2\n"}})
    check("7 keystone refuses a carriage return alone in a field of many lines of text",
          rc != 0 and "spec.conf.wsgi_keystone (a line break" in err, err[-400:])
    for chart_, name_, vals in ((um, "the umbrella", {"componentValues": {"keystone": {"conf": {
            "wsgi_keystone": "Listen 1\r\nListen 2\r\n"}}}}),
                                (ks, "keystone", {"conf": {"wsgi_keystone": "Listen 1\r\nListen 2\r\n"}})):
        rc, out_, err = helm(chart_, vals)
        try:
            docs_ = list(yaml.safe_load_all(out_)) if rc == 0 else []
        except yaml.YAMLError as e:
            docs_, err = [], str(e)
        check(f"7 {name_} renders a carriage return before a line feed in a field of many lines of text",
              rc == 0 and bool(docs_), err[-400:])
    # Every field an order may not set at all, set at once: each one must be named.
    order_set = [q for q in dict.fromkeys(data["orderSet"] + gen["scriptFields"] + gen["multiLine"])
                 if not any(q == e or q.startswith(e + ".") for e in data["orderSetExcept"])]
    ks = {}
    for q in sorted(order_set, key=lambda x: (x.count("."), x)):
        put(ks, q, {"x": "v"})
    rc, _, err = helm(um, {"componentValues": {"keystone": ks}})
    unnamed = [q for q in order_set if f"spec.componentValues.keystone.{q.replace('*', 'x')} [" not in err]
    check(f"7 the umbrella refuses each of the {len(order_set)} fields an order may not set at all, by name",
          rc != 0 and not unnamed, unnamed[:20] or err[-300:])
    for label, cv_, ok in (
            ("a probe's timing", {"pod": {"probes": {"api": {"api": {"liveness": {"params": {"timeoutSeconds": 5}}}}}}},
             True),
            ("conf.software.apache2.a2enmod, which the must-pass orders set", {"conf": {"software": {"apache2": {
                "a2enmod": ["auth_openidc"]}}}}, True),
            ("a line break in a field of many lines", {"conf": {"wsgi_keystone": "Listen 1\nListen 2\n"}}, True),
            ("a switch turned off", {"manifests": {"job_rabbit_init": False}}, True),
            ("a switch turned on (decided at admission only)", {"manifests": {"job_rabbit_init": True}}, True),
            ("a probe key other than its timing",
             {"pod": {"probes": {"api": {"api": {"liveness": {"params": {"other": 1}}}}}}}, False),
            ("a line break elsewhere", {"conf": {"keystone": {"DEFAULT": {"debug": "a\nb"}}}}, False)):
        rc, _, err = helm(um, {"componentValues": {"keystone": cv_}})
        if ok:
            check(f"7 the umbrella renders {label}", rc == 0, err[-400:])
        else:
            check(f"7 the umbrella refuses {label}", rc != 0 and "Only the platform may set" in err, err[-400:])
    for f in sorted(FIXTURES.glob("*.yaml")):
        order = yaml.safe_load(f.read_text())
        rc, _, err = helm(um, order)
        check(f"7 the umbrella renders must-pass {f.stem}", rc == 0, err[-400:])
        hits_ = [h for c_, cv_ in (order.get("componentValues") or {}).items() if isinstance(cv_, dict)
                 for h in found(cv_, f"spec.componentValues.{c_}.")]
        check(f"7 must-pass {f.stem}: the port of the render-time check refuses nothing either", not hits_, hits_)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

# ---- 8: the documented examples --------------------------------------------------------------------------------------

print("docs:")
blocks = []
for md in [ROOT / "README.md", *sorted((ROOT / "docs").glob("**/*.md"))]:
    for b in re.findall(r"```ya?ml\n(.*?)```", md.read_text(), re.S):
        if "componentValues:" in b:
            blocks.append((md.relative_to(ROOT), b))
parsed, hits = 0, []


def walk(node, where):
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "componentValues" and isinstance(v, dict):
                for c, cv in v.items():
                    if isinstance(cv, dict):
                        hits.extend(f"{where}: {h}" for h in found(cv, f"spec.componentValues.{c}."))
            else:
                walk(v, where)
    elif isinstance(node, list):
        for v in node:
            walk(v, where)


for where, b in blocks:
    if re.search(r"only the platform may set", b, re.I):
        continue
    try:
        docs_ = list(yaml.safe_load_all(b))
    except yaml.YAMLError:
        continue
    parsed += 1
    for d in docs_:
        walk(d, where)
check(f"8 the documented componentValues examples ({parsed} of {len(blocks)} parsed, those that say only the "
      f"platform may set them left out) set nothing it refuses",
      parsed > 0 and not hits, hits or "no example parsed")

print()
if bad:
    print(f"FAIL: {len(bad)}")
    sys.exit(1)
print("OK: fields that only the platform may set")
