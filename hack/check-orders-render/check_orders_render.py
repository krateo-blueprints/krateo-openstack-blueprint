#!/usr/bin/env python3
"""Render existing Openstack orders with a release's charts, printing no value of any order.

Run by job.sh beside this file, in the Job of manifests.py; ../check-orders-render.sh creates that Job, and README.md
says how to read the result and what it does not cover. Standard library only: the Job's image carries python3 and
kubectl, its init container brings helm.

For every order it renders what core-provider renders for that release: the umbrella with the order's spec as values,
then each component the umbrella selects with the spec the umbrella builds for it, each with a `global` as
core-provider adds one (with_global). The umbrella's offline render emits no component (no CRD is served), so the spec
of each component is read from the umbrella's own spec-building lines of templates/compositions.yaml, rendered as a
probe (the technique of hack/umbrella_spec.py; hack/validate-check-orders-render.py checks both give the same specs).
Offline, a `lookup` finds nothing, as in the repository's gates; the platform's ConfigMap of allowed fields is the
exception: when it is read, its content replaces that one lookup.

An order is read at the version its krateo.io/composition-version label names, never at one the API server chooses: a
version that does not know a field leaves it out of the answer without a word.

Output (stdout), one line per order and component:
    <namespace>/<name> read at <version>
    <namespace>/<name> <component> renders
    <namespace>/<name> <component> refused: <field path> [<rule>]; <field path> [<rule>]
    <namespace>/<name> <component> refused: message withheld
    <namespace>/<name> <component> not measured: <reason>
"refused" is said only for an error helm reports of a chart's file or schema. helm killed, out of space, or failing in
any other way is "not measured": it says nothing about the order.
A field path shows a key only when the chart's schema declares it (or as a list index where the schema has a list);
any other key shows as <key>. A rule is a name of the render check's lists or a JSON Schema keyword. Nothing of helm's
error text is printed: a message that cannot be read this way prints "message withheld", with the template it came from
when that is a file of the chart.

The last line: "summary: N orders, A render, R refused, M not measured".

Exit: 0 when every order was measured, whatever was found; 2 a tool error, a failed control, an order that was not
measured, or a namespace without an order (without --allow-empty).

Two built-in control orders run first: one that must render and one that must be refused. If either does not do what
it must, no order is reported at all: every one is "not measured" and the run stops with exit 2.
"""
import argparse
import concurrent.futures
import hashlib
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile

UMBRELLA = "openstack"
TOOLKIT = "helm-toolkit"
GROUP = "composition.krateo.io"
RESOURCE = "openstacks"
VERSION_LABEL = "krateo.io/composition-version"
# compositions.yaml: the lines that build a component's spec (as hack/umbrella_spec.py reads them).
SPAN_START = "{{- $ov := "
SPAN_END = "{{- /* TWO PHASES"
# The render check's one read of the platform's ConfigMap (helm-toolkit snippets/_platform_limits.tpl).
LOOKUP = 'lookup "v1" "ConfigMap" $data.settings.namespace $data.settings.name'
UMBRELLA_CHECK = "templates/_platform-limits.tpl"
UMBRELLA_CHECK_GEN = "templates/_platform-limits-generated.tpl"
TOOLKIT_CHECK = "templates/snippets/_platform_limits.tpl"
TOOLKIT_CHECK_GEN = "templates/snippets/_platform_limits_generated.tpl"
HELM_TIMEOUT = 600
# The helm core-provider renders with: read it at the line helm.sh/helm/v3 of go/composition-dynamic-controller/go.mod
# (line 26 at 2.13.194) in krateo-platformops/core-provider, at the tag you run. Another helm can check a schema or a
# null differently, so a run with another one measures nothing.
HELM_PIN = "v3.22.2"

CONTROL_RENDER = {}
CONTROL_REFUSE = {"componentValues": {"keystone": {"conf": {"keystone": {"DEFAULT": {"debug": "control\nline"}}}}}}
CONTROL_REFUSE_RULE = "lineBreaks"

INDEX = re.compile(r"^[0-9]{1,6}$")
NAME = re.compile(r"^[A-Za-z0-9_:/-]{1,128}$")
RULE = re.compile(r"^[A-Za-z0-9_.*/-]{1,200}$")
SCHEMA_KEYWORDS = ("pattern", "minLength", "maxLength", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum",
                   "minItems", "maxItems", "uniqueItems", "minProperties", "maxProperties", "multipleOf", "enum",
                   "const", "required", "additionalProperties", "propertyNames", "format", "oneOf", "anyOf", "allOf",
                   "not", "type")
# santhosh-tekuri/jsonschema (helm 3.18 and later) and xeipuuv/gojsonschema (earlier) phrasings, by keyword.
SCHEMA_PHRASES = (
    (re.compile(r"does not match pattern", re.I), "pattern"),
    (re.compile(r"^got \S+, want ", re.I), "type"),
    (re.compile(r"^Invalid type\.", re.I), "type"),
    (re.compile(r"value must be one of|must be one of the following", re.I), "enum"),
    (re.compile(r"^value must be ", re.I), "const"),
    (re.compile(r"missing propert|is required", re.I), "required"),
    (re.compile(r"additional propert", re.I), "additionalProperties"),
    (re.compile(r"length must be >=|String length must be greater", re.I), "minLength"),
    (re.compile(r"length must be <=|String length must be less", re.I), "maxLength"),
    (re.compile(r"minItems|Array must have at least", re.I), "minItems"),
    (re.compile(r"maxItems|Array must have at most", re.I), "maxItems"),
    (re.compile(r"must be >=|greater than or equal", re.I), "minimum"),
    (re.compile(r"must be <=|less than or equal", re.I), "maximum"),
    (re.compile(r"is not valid .*format|Does not match format", re.I), "format"),
)
SCHEMA_HEADER = "values don't meet the specifications of the schema(s) in the following chart(s):"
PLATFORM_START = "Only the platform may set "
PLATFORM_END = ". The platform allows such a field in the ConfigMap "
REASONS = ("one line of plain text", "not a map", "a line break or a control character", "hostPath")
# Rules the render check names in its code, not in its lists.
CODE_RULES = {"lineBreaks", "registry", "pod.mounts.hostPath", "images.local_registry"}


class ToolError(Exception):
    """A failure of the tool, never of an order. Its message is this file's own text: no value, no helm output."""
    says = "tool error"


class Unmeasured(Exception):
    """One render gave no answer about the order. Its message is this file's own text, as ToolError's."""


class OtherHelm(ToolError):
    """The helm is not the one the check needs: nothing was measured, and the log's first words say so."""
    says = "not measured"


# ---- charts --------------------------------------------------------------------------------------------------------

def unpack_bundle(args, work):
    """The bundle (a .tgz of <chart>/ directories and helm-toolkit/), put together from its parts, checked against
    its index and against the sha256 this run was given, and unpacked into work/bundle; its directory."""
    parts = sorted(d for d in os.listdir(args.bundle_parts) if re.match(r"^[0-9]{3}$", d))
    if not parts:
        raise ToolError("no bundle part under " + args.bundle_parts)
    index = os.path.join(args.bundle_parts, "index", "sha256")
    src = os.path.join(work, "bundle.tgz")
    h = hashlib.sha256()
    with open(src, "wb") as out:
        for p in parts:
            with open(os.path.join(args.bundle_parts, p, "part"), "rb") as f:
                b = f.read()
            h.update(b)
            out.write(b)
    if not os.path.isfile(index) or open(index).read().strip() != h.hexdigest():
        raise ToolError("the bundle's parts do not add up to the bundle (sha256 differs from its index)")
    if h.hexdigest() != args.expect_bundle_sha256:
        raise ToolError("the bundle is not the one this run was made for (sha256 differs from --expect-bundle-sha256)")
    dest = os.path.join(work, "bundle")
    os.makedirs(dest)
    with tarfile.open(src) as t:
        if hasattr(tarfile, "data_filter"):
            t.extractall(dest, filter="data")
        else:
            for m in t.getmembers():
                if m.name.startswith("/") or ".." in m.name.split("/") or not (m.isfile() or m.isdir()):
                    raise ToolError("the bundle holds an entry that is not a plain file below it")
            t.extractall(dest)
    if not os.path.isfile(os.path.join(dest, UMBRELLA, "Chart.yaml")):
        raise ToolError("the bundle has no %s chart" % UMBRELLA)
    return dest


def depends_on_toolkit(chart):
    text = open(os.path.join(chart, "Chart.yaml")).read()
    return re.search(r"^\s*-\s*name:\s*['\"]?%s['\"]?\s*$" % TOOLKIT, text, re.M) is not None


def stage(bundle, work, settings):
    """Every chart of the bundle as helm renders it, in work/charts: helm-toolkit added where a chart depends on it and
    does not carry it, the probe added to the umbrella, and the platform's settings (when read) in place of the render
    check's lookup. Returns ({chart: dir}, nonce)."""
    root = os.path.join(work, "charts")
    os.makedirs(root)
    toolkit = os.path.join(bundle, TOOLKIT)
    charts = {}
    for name in sorted(os.listdir(bundle)):
        src = os.path.join(bundle, name)
        if name == TOOLKIT or not os.path.isfile(os.path.join(src, "Chart.yaml")):
            continue
        if not NAME.match(name):
            raise ToolError("the bundle holds a chart directory with an unexpected name")
        dst = os.path.join(root, name)
        shutil.copytree(src, dst)
        if "CHART_VERSION" in open(os.path.join(dst, "Chart.yaml")).read():
            raise ToolError("chart %s is not stamped with a version (CHART_VERSION)" % name)
        if depends_on_toolkit(dst) and not os.path.isdir(os.path.join(dst, "charts", TOOLKIT)):
            if not os.path.isdir(toolkit):
                raise ToolError("chart %s needs helm-toolkit and the bundle has none" % name)
            shutil.copytree(toolkit, os.path.join(dst, "charts", TOOLKIT))
        copies = [p for p in (os.path.join(dst, UMBRELLA_CHECK), os.path.join(dst, "charts", TOOLKIT, TOOLKIT_CHECK))
                  if os.path.isfile(p)]
        if not copies:
            raise ToolError("chart %s has no render check (%s): this release predates it" % (name, TOOLKIT_CHECK))
        for p in copies:
            text = open(p).read()
            if text.count(LOOKUP) != 1:
                raise ToolError("chart %s: the render check's read of the platform's ConfigMap is not where it was"
                                % name)
            if settings is not None:
                literal = "(fromJson %s)" % json.dumps(json.dumps({"data": settings}))
                open(p, "w").write(text.replace(LOOKUP, literal))
        charts[name] = dst
    if UMBRELLA not in charts:
        raise ToolError("the bundle has no %s chart" % UMBRELLA)
    nonce = os.urandom(12).hex()
    comp = open(os.path.join(charts[UMBRELLA], "templates", "compositions.yaml")).read()
    start = comp.find(SPAN_START)
    end = comp.find(SPAN_END, start)
    if start < 0 or end < 0:
        raise ToolError("compositions.yaml has no spec-building span: the umbrella's layout changed")
    span = comp[start:end]
    probe = (
        '{{ printf "\\n# CORSEL-%s %%s\\n" (include "osh.selected" (list $)) }}\n' % nonce
        + '{{- $sel := splitList " " (include "osh.selected" (list $)) }}\n'
        # As hack/umbrella_spec.py: $rot, compositions.yaml's RabbitMQ rotation state, is empty offline.
        + '{{- $dr := include "osh.deregistration" (list $ (splitList " " (include "osh.selected" (list $))) (list))'
          ' | fromYaml }}\n{{- range $c := .Values.components }}\n{{- $rot := dict }}\n'
        + span + "\n"
        + '{{ printf "\\n# CORSPEC-%s %%s %%s %%s\\n" $c.name $c.kind ($ov | toJson) }}\n{{- end }}\n' % nonce)
    with open(os.path.join(charts[UMBRELLA], "templates", "zz-check-orders-render-probe.yaml"), "w") as f:
        f.write(probe)
    return charts, nonce


def check_data(umbrella_dir):
    """(settings namespace, settings name, the rule names the render check can give) from the umbrella's copy."""
    def objects(path):
        text = open(path).read()
        out = []
        for m in re.finditer(r'define "[^"]+" -}}[ \t]*\n(\{)(?!\{)', text):
            try:
                out.append(json.JSONDecoder().raw_decode(text[m.start(1):])[0])
            except ValueError:
                raise ToolError("the render check's lists do not parse")
        return out

    def strings(o):
        if isinstance(o, str):
            yield o
        elif isinstance(o, dict):
            for k, v in o.items():
                yield k
                yield from strings(v)
        elif isinstance(o, list):
            for v in o:
                yield from strings(v)

    if not os.path.isfile(os.path.join(umbrella_dir, UMBRELLA_CHECK)):
        raise ToolError("the %s chart has no render check (%s): this release predates it" % (UMBRELLA, UMBRELLA_CHECK))
    data = [o for o in objects(os.path.join(umbrella_dir, UMBRELLA_CHECK)) if "settings" in o]
    if len(data) != 1:
        raise ToolError("the render check's data (settings) is not where it was")
    gen = objects(os.path.join(umbrella_dir, UMBRELLA_CHECK_GEN)) if os.path.isfile(
        os.path.join(umbrella_dir, UMBRELLA_CHECK_GEN)) else []
    rules = set(CODE_RULES) | {s for o in data + gen for s in strings(o) if RULE.match(s)}
    st = data[0]["settings"]
    return st["namespace"], st["name"], rules


def schemas_of(charts):
    out = {}
    for name, d in charts.items():
        p = os.path.join(d, "values.schema.json")
        try:
            out[name] = json.load(open(p)) if os.path.isfile(p) else {}
        except ValueError:
            raise ToolError("chart %s: values.schema.json does not parse" % name)
    return out


# ---- the paths it prints -------------------------------------------------------------------------------------------

def resolve(node, root):
    for _ in range(16):
        if not (isinstance(node, dict) and isinstance(node.get("$ref"), str)):
            break
        ref = node["$ref"]
        if not ref.startswith("#/"):
            return {}
        t = root
        for p in ref[2:].split("/"):
            p = p.replace("~1", "/").replace("~0", "~")
            t = t.get(p) if isinstance(t, dict) else None
        node = t
    return node if isinstance(node, dict) else {}


def children(node, root):
    node = resolve(node, root)
    members = [node] + [resolve(m, root) for k in ("allOf", "anyOf", "oneOf") for m in (node.get(k) or [])
                        if isinstance(m, dict)]
    props, items, addl = {}, None, None
    for n in members:
        if isinstance(n.get("properties"), dict):
            props.update(n["properties"])
        if items is None and isinstance(n.get("items"), dict):
            items = n["items"]
        if addl is None and isinstance(n.get("additionalProperties"), dict):
            addl = n["additionalProperties"]
    return props, items, addl


def shown(segs, chart, schemas):
    """The path `segs` below a chart's values, a segment as it is only where the schema declares it."""
    root = node = schemas.get(chart) or {}
    out = []
    for i, seg in enumerate(segs):
        if node is None:
            out.append("<key>")
            continue
        props, items, addl = children(node, root)
        if seg in props and NAME.match(seg):
            out.append(seg)
            node = props[seg]
            # The umbrella's componentValues.<component> is typed by that component's chart.
            if chart == UMBRELLA and i == 1 and segs[0] == "componentValues" and seg in schemas:
                root = node = schemas[seg]
        elif INDEX.match(seg) and items is not None:
            out.append(seg)
            node = items
        else:
            out.append("<key>")
            node = addl
    return ".".join(["spec"] + out)


def location(text, chart_dirs):
    """ "(at <chart>/templates/<file>)" when helm names a template file of a staged chart, else ""."""
    m = re.search(r"(?:execution error at \(|YAML parse error on |parse error at \(|\btemplate: )([A-Za-z0-9_.-]+(?:/charts/"
                  r"[A-Za-z0-9_.-]+)?/templates/[A-Za-z0-9_./-]+?\.(?:yaml|tpl|txt|json))", text)
    if not m:
        return ""
    path = m.group(1)
    top, rest = path.split("/", 1)
    if ".." in path.split("/") or top not in chart_dirs or not os.path.isfile(os.path.join(chart_dirs[top], rest)):
        return ""
    return " (at %s)" % path


def chart_refusal(rc, stderr, chart_dirs):
    """Whether a failed render is the chart's own refusal: helm ended with exit 1 and its error is one of the values
    schema, or names a template file of a staged chart. Everything else (a signal, no space, no memory, a file helm
    could not read) says nothing about the order."""
    err = re.search(r"^Error: .*", stderr, re.M | re.S)
    if rc != 1 or not err:
        return False
    first = err.group(0)
    return first.startswith("Error: " + SCHEMA_HEADER) or bool(re.match(
        r"^Error: (?:execution error at \(|YAML parse error on |parse error at \(|template: )", first)
        and location(first.split("\n", 1)[0], chart_dirs))


def why_failed(rc):
    return "helm was stopped by signal %d" % -rc if rc < 0 else (
        "helm ended with exit %d and no refusal of a chart" % rc)


def platform_entries(text, chart, schemas, rules):
    i = text.find(PLATFORM_START)
    j = text.rfind(PLATFORM_END)
    if i < 0 or j < i:
        return None
    body = text[i + len(PLATFORM_START):j]
    out = []
    for entry in re.split(r", (?=spec\.)", body):
        rule = None
        m = re.search(r" \[([^\[\]]*)\]$", entry)
        if m:
            rule = m.group(1) if m.group(1) in rules else "rule withheld"
            entry = entry[:m.start()]
        key = False
        m = re.search(r" \((%s)\)$" % "|".join(re.escape(r) for r in REASONS), entry)
        if m:
            entry = entry[:m.start()]
        elif rule is None and re.search(r"^spec\.(?:componentValues\.[A-Za-z0-9_-]+\.)?images\.tags\..* \([^()]*\)$",
                                        entry):
            rule = "registry"           # the repository it names is dropped with the parentheses
            entry = entry[:entry.rfind(" (")]
        if entry.endswith(" (a key)"):
            key = True
            entry = entry[:-len(" (a key)")]
        if not entry.startswith("spec.") or rule is None:
            out.append("message withheld")
            continue
        out.append("%s%s [%s]" % (shown(entry[len("spec."):].split("."), chart, schemas), " (a key)" if key else "",
                                  rule))
    return out


def schema_rule(msg):
    for rx, kw in SCHEMA_PHRASES:
        if rx.search(msg):
            return kw
    for kw in SCHEMA_KEYWORDS:
        if re.search(r"\b%s\b" % kw, msg):
            return kw
    return "schema"


def schema_entries(text, schemas):
    i = text.find(SCHEMA_HEADER)
    if i < 0:
        return None
    out, chart = [], None
    for line in text[i + len(SCHEMA_HEADER):].splitlines():
        s = line.strip()
        if not s:
            continue
        m = re.match(r"^([A-Za-z0-9_.-]+):$", s)
        if m and not line.startswith(" "):
            chart = m.group(1) if m.group(1) in schemas else None
            continue
        m = re.match(r"^- at '((?:/[^'/]*)*)': (.*)$", s)
        if m:
            ptr, msg = m.group(1), m.group(2)
            if re.match(r"^(allOf|anyOf|oneOf) failed$|^validation failed", msg):
                continue
            segs = [p.replace("~1", "/").replace("~0", "~") for p in ptr.split("/")[1:]]
            rule = schema_rule(msg)
        else:
            m = re.match(r"^- ([^:\s']+): (.*)$", s)       # gojsonschema: "- conf.a.0: Does not match pattern ..."
            if not m:
                if s.startswith("- "):
                    out.append("message withheld")
                continue
            segs = [] if m.group(1) == "(root)" else m.group(1).split(".")
            rule = schema_rule(m.group(2))
        if chart is None:
            out.append("message withheld")
        else:
            out.append("%s [%s]" % (shown(segs, chart, schemas), rule))
    return out or None


def refusal(stderr, chart, chart_dirs, schemas, rules):
    """What a failed render says, as field paths and rule names; never helm's text."""
    for parse in (lambda: platform_entries(stderr, chart, schemas, rules), lambda: schema_entries(stderr, schemas)):
        got = parse()
        if got:
            return dedupe(got)
    return ["message withheld" + location(stderr, chart_dirs)]


def dedupe(items):
    seen, out = set(), []
    for x in items:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


FIXED_WORDS = frozenset(("spec", "<key>", "message withheld", "rule withheld", "(a key)", "registry"))


def declared_names(schemas):
    """Every key a chart's schema declares (under any `properties`), in any of the charts."""
    out = set()

    def walk(o):
        if isinstance(o, dict):
            if isinstance(o.get("properties"), dict):
                out.update(k for k in o["properties"] if isinstance(k, str))
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    for sch in schemas.values():
        walk(sch)
    return out


def guard(details, spec, allowed=frozenset()):
    """Belt and braces: a detail that holds any text of the order's values (six signs or more) is withheld. A value
    that is one of the texts a detail is made of anyway (`allowed`: the keys the schemas declare, the charts' and
    components' names, the rule names, the fixed words) is not compared: it says nothing a detail does not say."""
    texts = set()

    def walk(o):
        if isinstance(o, str):
            if len(o) >= 6 and o not in allowed:
                texts.add(o)
        elif isinstance(o, dict):
            for k, v in o.items():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(spec)
    return [d if not any(t in d for t in texts) else "message withheld" for d in details]


# ---- rendering -----------------------------------------------------------------------------------------------------

class Renderer:
    def __init__(self, charts, nonce, schemas, rules, work, helm_args=(), version="0.0.0"):
        self.charts, self.nonce, self.schemas, self.rules, self.work = charts, nonce, schemas, rules, work
        self.helm_args, self.version = list(helm_args), version
        self.allowed = frozenset(declared_names(schemas) | set(charts) | set(rules) | FIXED_WORDS)
        self.n = itertools.count(1)          # next() is atomic: renders run in threads

    def values_file(self, values):
        p = os.path.join(self.work, "values", "%06d.json" % next(self.n))
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(values, f)
        return p

    def helm(self, release, chart, namespace, values):
        try:
            vf = self.values_file(values)
        except OSError:
            raise Unmeasured("the values file could not be written")
        try:
            r = subprocess.run(["helm", "template", release, self.charts[chart], "--namespace", namespace]
                               + self.helm_args + ["-f", vf],
                               capture_output=True, text=True, timeout=HELM_TIMEOUT)
        except subprocess.TimeoutExpired:
            raise Unmeasured("helm did not finish in %d s" % HELM_TIMEOUT)
        except (OSError, ValueError):
            raise Unmeasured("helm cannot be run")
        finally:
            os.unlink(vf)
        if r.returncode != 0 and not chart_refusal(r.returncode, r.stderr, self.charts):
            raise Unmeasured(why_failed(r.returncode))
        return r

    def probe(self, namespace, name, spec):
        """(helm's result, the selected components, {component: spec}, {component: kind}) of the umbrella's render for
        one order; the last three are None when the umbrella refuses it."""
        r = self.helm(name, UMBRELLA, namespace, with_global(spec, namespace, name, "Openstack", self.version))
        if r.returncode != 0:
            return r, None, None, None
        sel, specs, kinds = None, {}, {}
        for line in r.stdout.split("\n"):
            if line.startswith("# CORSEL-%s " % self.nonce) or line == "# CORSEL-%s" % self.nonce:
                if sel is not None:
                    raise Unmeasured("the selection probe printed twice")
                sel = line.split()[2:]
            elif line.startswith("# CORSPEC-%s " % self.nonce):
                _, _, comp, kind, js = line.split(" ", 4)
                if comp in specs:
                    raise Unmeasured("the spec probe printed a component twice")
                try:
                    specs[comp], kinds[comp] = json.loads(js), kind
                except ValueError:
                    raise Unmeasured("the spec probe's line does not parse")
        if not sel:
            raise Unmeasured("the selection probe printed nothing")
        return r, sel, specs, kinds

    def component(self, c, namespace, name, spec, kind):
        """None when it renders, [details] when the chart refuses it, Unmeasured when there is no answer."""
        try:
            r = self.helm(c, c, namespace, with_global(spec, namespace, c, kind, self.version))
        except BadGlobal:
            return ["spec.global [type]"]
        except Unmeasured as e:
            return e
        if r.returncode == 0:
            return None
        return guard(refusal(r.stderr, c, self.charts, self.schemas, self.rules), spec, self.allowed)

    def order(self, namespace, name, spec, pool):
        """[(component, None | [details] | Unmeasured)] for one order: the umbrella first, then each component it
        selects."""
        try:
            r, sel, specs, kinds = self.probe(namespace, name, spec)
        except BadGlobal:
            return [(UMBRELLA, ["spec.global [type]"])]
        except Unmeasured as e:
            return [(UMBRELLA, e)]
        if sel is None:
            return [(UMBRELLA, guard(refusal(r.stderr, UMBRELLA, self.charts, self.schemas, self.rules), spec,
                                     self.allowed))]
        if [c for c in sel if c not in specs or c not in self.charts]:
            return [(UMBRELLA, Unmeasured("the bundle or the probe has no chart or spec for a selected component"))]
        futures = {c: pool.submit(self.component, c, namespace, name, specs[c], kinds[c]) for c in sel}
        return [(UMBRELLA, None)] + [(c, futures[c].result()) for c in sel]


class BadGlobal(Exception):
    """spec.global is no object: core-provider refuses to merge into it."""


def with_global(spec, namespace, name, kind, version):
    """The values core-provider renders: the spec with `global` merged into spec.global, its own keys winning. As
    InjectGlobalValues of krateo-platformops/plumbing (helm/utils/values.go:45-93 at v1.149.3), called by core-provider
    (go/composition-dynamic-controller/internal/composition/composition.go:781 at 2.13.194) for the order and again
    for each component's own object. What this check cannot know is made up: the object's uid, and the platform's
    namespace as its default. The version is the one the release's definition would have."""
    user = spec.get("global")
    if user is not None and not isinstance(user, dict):
        raise BadGlobal()
    v = "v" + re.sub(r"[^0-9A-Za-z]", "-", version)
    merged = dict(user or {})
    merged.update({
        "compositionName": name, "compositionNamespace": namespace,
        "compositionId": "00000000-0000-4000-8000-000000000000", "compositionApiVersion": "%s/%s" % (GROUP, v),
        "compositionGroup": GROUP, "compositionKind": kind, "compositionResource": kind.lower() + "s",
        "compositionInstalledVersion": v, "gracefullyPaused": "false", "krateoNamespace": "krateo-system"})
    return dict(spec, **{"global": merged})


def line(ns, name, comp, details):
    if details is None:
        return "%s/%s %s renders" % (ns, name, comp)
    if isinstance(details, Unmeasured):
        return "%s/%s %s not measured: %s" % (ns, name, comp, details)
    return "%s/%s %s refused: %s" % (ns, name, comp, "; ".join(details))


def outcome(results):
    if any(isinstance(d, list) for _, d in results):
        return "refused"
    return "not measured" if any(d is not None for _, d in results) else "renders"


# ---- the orders ----------------------------------------------------------------------------------------------------

def kubectl(args):
    try:
        return subprocess.run(["kubectl"] + args, capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired):
        raise ToolError("kubectl cannot be run")


def why(stderr):
    for word, said in (("Forbidden", "forbidden"), ("forbidden", "forbidden"), ("NotFound", "not found"),
                       ("doesn't have a resource type", "the kind is not served"),
                       ("connection refused", "the API server cannot be reached"),
                       ("Unable to connect", "the API server cannot be reached")):
        if word in stderr:
            return said
    return "an error of kubectl"


def listed(ns, version=""):
    """The Openstack objects of a namespace at a version (the API server's choice without one); None when that version
    is not served."""
    kind = ".".join(x for x in (RESOURCE, version, GROUP) if x)
    r = kubectl(["get", kind, "-n", ns, "-o", "json"])
    if r.returncode != 0:
        if version and "doesn't have a resource type" in r.stderr:
            return None
        raise ToolError("cannot list the Openstack orders in namespace %s: %s" % (ns, why(r.stderr)))
    try:
        items = json.loads(r.stdout)["items"]
        assert isinstance(items, list)
    except (ValueError, KeyError, TypeError, AssertionError):
        raise ToolError("kubectl's list of orders does not parse")
    return items


def label_of(o):
    return ((o.get("metadata") or {}).get("labels") or {}).get(VERSION_LABEL) or ""


def read_orders(args):
    """[{ns, name, version, spec, reason}] of every order in the namespaces given: `spec` read at the version of the
    order's label, or None with the reason. The first list, at a version the API server chooses, gives names and labels
    only: its specs are not used."""
    out = []
    for ns in args.namespace:
        first, at = listed(ns), {}
        for o in first:
            name = (o.get("metadata") or {}).get("name") or ""
            if not re.match(r"^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?$", name) or o["metadata"].get("namespace") != ns:
                raise ToolError("an order has no namespace or name a Kubernetes object can have")
            v = label_of(o)
            row = {"ns": ns, "name": name, "version": v, "spec": None, "reason": None}
            out.append(row)
            if not v:
                row["reason"] = "it has no %s label, so the version to read it at is unknown" % VERSION_LABEL
                continue
            if not re.match(r"^v[0-9a-z]([0-9a-z-]{0,60}[0-9a-z])?$", v):
                row["reason"] = "its %s label is not a version" % VERSION_LABEL
                continue
            if v not in at:
                got = listed(ns, v)
                at[v] = got if got is None else {(x.get("metadata") or {}).get("name"): x for x in got}
            if at[v] is None:
                row["reason"] = "the version of its label is not served"
                continue
            o = at[v].get(name)
            if o is None or label_of(o) != v or o.get("apiVersion") != "%s/%s" % (GROUP, v):
                row["reason"] = "it changed while it was read"
                continue
            row["spec"] = o.get("spec") or {}
    return sorted(out, key=lambda x: (x["ns"], x["name"]))


def read_settings(args, ns, name):
    """(the platform's allowed fields and registries, or None for the render check's own lookup; what to say)."""
    if args.platform_settings == "skip":
        return None, "not read (a field the platform allows is reported as refused)"
    r = kubectl(["get", "configmap", "-n", ns, name, "-o", "json"])
    if r.returncode != 0:
        w = why(r.stderr)
        if w == "not found":
            return {}, "%s/%s absent (allows nothing more)" % (ns, name)
        raise ToolError("cannot read the platform's settings %s/%s: %s" % (ns, name, w))
    try:
        cm = json.loads(r.stdout)
    except ValueError:
        raise ToolError("kubectl's settings ConfigMap does not parse")
    data = cm.get("data") or {}
    return ({k: data[k] for k in ("fields", "registries") if isinstance(data.get(k), str)},
            "%s/%s read" % (ns, name))


# ---- main ----------------------------------------------------------------------------------------------------------

def controls(rd, ns, pool):
    ren = rd.order(ns, "control-renders", CONTROL_RENDER, pool)
    ref = rd.order(ns, "control-refused", CONTROL_REFUSE, pool)
    out = [line(ns, "control-renders", c, d) for c, d in ren] + [line(ns, "control-refused", c, d) for c, d in ref]
    if outcome(ren) != "renders":
        return out, "the order that must render does not"
    if not any(isinstance(d, list) and any(x.endswith("[%s]" % CONTROL_REFUSE_RULE) for x in d) for _, d in ref):
        return out, "the order that must be refused was not refused by the render check"
    return out, None


def helm_version():
    try:
        r = subprocess.run(["helm", "version", "--short"], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        raise ToolError("helm cannot be run")
    m = re.match(r"^(v[0-9]+\.[0-9]+\.[0-9]+)", r.stdout.strip())
    if r.returncode != 0 or not m:
        raise ToolError("helm version gives no version")
    return m.group(1)


def helm_control(work):
    """Whether helm refuses a chart whose own default is null where its schema wants a string. v3.22.2 keeps the null and
    refuses it; helm 4.3.3 drops it first and renders (measured 2026-12-31). So the helm in use is known by an answer,
    not only by the version it names."""
    d = os.path.join(work, "helm-control")
    os.makedirs(os.path.join(d, "templates"))
    for path, text in (("Chart.yaml", "apiVersion: v2\nname: helm-control\nversion: 0.1.0\n"),
                       ("values.yaml", "a: null\n"),
                       ("values.schema.json", '{"type": "object", "properties": {"a": {"type": "string"}}}\n'),
                       (os.path.join("templates", "a.yaml"), "# a\n")):
        with open(os.path.join(d, path), "w") as f:
            f.write(text)
    try:
        r = subprocess.run(["helm", "template", "helm-control", d], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        raise ToolError("helm cannot be run")
    if r.returncode != 0 and SCHEMA_HEADER not in r.stderr:
        raise ToolError("helm fails on the control chart, not by its schema")
    return r.returncode != 0


def capabilities():
    """helm's --kube-version and --api-versions as the cluster serves them (what core-provider's render sees).
    Discovery and /version are open to every authenticated account."""
    r = kubectl(["version", "-o", "json"])
    try:
        kv = json.loads(r.stdout)["serverVersion"]["gitVersion"] if r.returncode == 0 else ""
    except (ValueError, KeyError, TypeError):
        kv = ""
    if not re.match(r"^v[0-9]+\.[0-9]+\.[0-9]+", kv):
        raise ToolError("the API server's version cannot be read: %s" % why(r.stderr))
    r = kubectl(["api-versions"])
    if r.returncode != 0:
        raise ToolError("the API server's versions cannot be listed: %s" % why(r.stderr))
    out = ["--kube-version", re.match(r"^v[0-9]+\.[0-9]+\.[0-9]+", kv).group(0)]
    for v in r.stdout.split():
        if re.match(r"^[A-Za-z0-9.-]+(/[A-Za-z0-9.-]+)?$", v):
            out += ["--api-versions", v]
    return out


def summary(orders, counts):
    n = {k: counts.count(k) for k in ("renders", "refused")}
    print("summary: %d orders, %d render, %d refused, %d not measured" % (
        orders, n["renders"], n["refused"], orders - n["renders"] - n["refused"]))


def not_measured(args, seen):
    """After a tool error or a failed control: every order without a result, said to be not measured. An order that
    was not checked must never read as one that renders."""
    orders = seen["orders"]
    if orders is None:
        try:
            orders = read_orders(args)
        except Exception:                       # never its text: it can quote data
            print("not measured: every order (they could not be listed)")
            return
    for o in orders[len(seen["done"]):]:
        print("%s/%s not measured" % (o["ns"], o["name"]))
    summary(len(orders), seen["done"])


def main(argv):
    seen = {"orders": None, "done": []}         # what not_measured needs to know of the run
    args = arguments(argv)
    try:
        return check(args, seen)
    except ToolError as e:
        print("%s: %s" % (e.says, e))
    except Exception as e:                      # never a traceback: it can quote data
        print("tool error: %s" % type(e).__name__)
    not_measured(args, seen)
    return 2


def arguments(argv):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--workdir", required=True)
    p.add_argument("--run-id", required=True)
    p.add_argument("--namespace", action="append", required=True)
    p.add_argument("--bundle-parts", required=True)
    p.add_argument("--expect-bundle-sha256", required=True, help="the bundle this run was made for")
    p.add_argument("--expect-version", required=True, help="the version every chart of the bundle must have")
    p.add_argument("--platform-settings", choices=("read", "skip"), default="skip")
    p.add_argument("--jobs", type=int, default=4)
    p.add_argument("--allow-empty", action="store_true")
    return p.parse_args(argv)


def check(args, seen):
    hv = helm_version()
    if hv != HELM_PIN:
        raise OtherHelm("helm %s, the check needs %s (core-provider's)" % (hv, HELM_PIN))
    work = os.path.realpath(args.workdir)
    os.makedirs(os.path.join(work, "values"), mode=0o700)
    if not helm_control(work):
        raise OtherHelm("helm names itself %s and renders a null default that %s refuses" % (hv, HELM_PIN))
    bundle = unpack_bundle(args, work)
    sns, sname, _ = check_data(os.path.join(bundle, UMBRELLA))
    settings, said = read_settings(args, sns, sname)
    charts, nonce = stage(bundle, work, settings)
    for name in sorted(charts):
        if version_of(charts[name]) != args.expect_version:
            raise ToolError("chart %s of the bundle is not version %s" % (name, args.expect_version))
    _, _, rules = check_data(charts[UMBRELLA])
    rd = Renderer(charts, nonce, schemas_of(charts), rules, work, capabilities(), args.expect_version)
    orders = seen["orders"] = read_orders(args)
    print("check-orders-render: run %s; charts %s; bundle sha256 %s; helm %s; platform settings %s; %d orders" % (
        args.run_id, args.expect_version, args.expect_bundle_sha256, hv, said, len(orders)))
    print("control: helm refuses a null default its chart's schema does not allow, as %s does" % HELM_PIN)
    incomplete = False
    for ns in args.namespace:
        n = sum(o["ns"] == ns for o in orders)
        print("namespace %s: %s" % (ns, "%d orders" % n if n else "no order: nothing was checked there"))
        incomplete = incomplete or (not n and not args.allow_empty)
    sys.stdout.flush()
    done = seen["done"]
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        out, failed = controls(rd, "check-orders-render-control", pool)
        for x in out:
            print(x)
        if failed:
            print("control FAILED: %s" % failed)
            not_measured(args, seen)
            return 2
        print("control: passed (one order renders, one is refused, as they must be)")
        for o in orders:
            if o["spec"] is None:
                print("%s/%s not measured: %s" % (o["ns"], o["name"], o["reason"]))
                done.append("not measured")
                continue
            results = rd.order(o["ns"], o["name"], o["spec"], pool)
            print("%s/%s read at %s" % (o["ns"], o["name"], o["version"]))
            for comp, details in results:
                print(line(o["ns"], o["name"], comp, details))
                incomplete = incomplete or isinstance(details, Unmeasured)
            done.append(outcome(results))
            sys.stdout.flush()
    print("note: \"renders\" means helm renders the charts. What needs the cluster, the API server's validation and "
          "admission policies are not covered: README.md, \"What renders does not mean\"")
    summary(len(orders), done)
    return 2 if incomplete or "not measured" in done else 0


def version_of(chart):
    m = re.search(r"^version:\s*['\"]?([^'\"\s]+)", open(os.path.join(chart, "Chart.yaml")).read(), re.M)
    return m.group(1) if m else "unknown"


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
