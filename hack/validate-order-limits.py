#!/usr/bin/env python3
"""Settings the platform can limit (openstack-capabilities, orderLimits), and the approval for the compute tier
(compute-tier-guard).

    hack/validate-order-limits.py [repo-root]

  1. OFF, the default, renders nothing of it: the render with orderLimits.enabled false is the render with no values, and
     neither holds an order-settings object.
  2. ON renders one ValidatingAdmissionPolicy (failurePolicy Fail, CREATE and UPDATE of openstacks), its binding and a
     ClusterRole with the one right, aggregated into no predefined role, and changes no other object. None carries
     helm.sh/resource-policy: keep, so turning the option off removes them.
  3. The values schema refuses an empty or malformed list, and the render a path that reaches below a single value.
  4. files/order-defaults.json holds the defaults of the umbrella's spec schema, and the umbrella's values.yaml agrees
     with each: core-provider writes the values.yaml value into the CRD. files/order-fields.json holds every field of that
     schema, and for each whether `""` and `[]` count as not set: its default (the schema's, else values.yaml's) is empty
     or missing.
  5. The rendered expression decides orders as intended. It is evaluated here by a small evaluator of the CEL it uses,
     over cases for every field of the umbrella's schema, the empty values included. A list of wrong expressions must each fail at least one case.
     The apiserver's own evaluation is not this one: that is a test on a cluster.
  6. The approval for the compute tier applies to the profiles full and full-strict, and to component lists that include
     Nova. The list of components in the expression is the one derived from the umbrella's components[].deps: those that
     do not reach nova. Evaluated by the same evaluator, with wrong expressions that must each fail a case.

Requires: pyyaml, helm.
"""
import copy
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

NAME = "openstack-order-settings"
GROUP = "approvals.openstack.krateo.io"
bad = []


def check(label, ok, detail=""):
    if not ok:
        bad.append(f"{label}: {detail}" if detail else label)
        print(f"  FAIL {label}: {str(detail)[:600]}")


# ---- the CEL the policy uses -------------------------------------------------------------------------------------------

TOKEN = re.compile(r"""\s*(?:(?P<str>'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*")|(?P<int>\d+)|(?P<id>[A-Za-z_]\w*)"""
                   r"""|(?P<op>\|\||&&|==|!=|[!?:.,()\[\]{}>]))""")


def tokens(src):
    out, i = [], 0
    src = src.rstrip()
    while i < len(src):
        m = TOKEN.match(src, i)
        if not m:
            raise SyntaxError(f"at {src[i:i + 30]!r}")
        out.append((m.lastgroup, m.group(m.lastgroup)))
        i = m.end()
    return out


def same(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, dict):
        return isinstance(b, dict) and a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return isinstance(b, list) and len(a) == len(b) and all(map(same, a, b))
    return a == b


class Cel:
    """Parses into closures over an environment. An evaluation error raises: none is allowed to happen."""

    def __init__(self, src):
        self.t, self.i = tokens(src), 0
        self.run = self.ternary()
        if self.i != len(self.t):
            raise SyntaxError(f"trailing {self.t[self.i:self.i + 5]}")

    def peek(self):
        return self.t[self.i][1] if self.i < len(self.t) and self.t[self.i][0] == "op" else None

    def take(self, op=None):
        kind, value = self.t[self.i]
        if op is not None and value != op:
            raise SyntaxError(f"wanted {op}, got {value}")
        self.i += 1
        return value

    def ternary(self):
        c = self.chain("||", self.conjunction)
        if self.peek() != "?":
            return c
        self.take()
        a = self.ternary()
        self.take(":")
        b = self.ternary()
        return lambda e: a(e) if boolean(c(e)) else b(e)

    def conjunction(self):
        return self.chain("&&", self.relation)

    def chain(self, op, part):
        parts = [part()]
        while self.peek() == op:
            self.take()
            parts.append(part())
        if len(parts) == 1:
            return parts[0]
        fold = any if op == "||" else all
        return lambda e: fold(boolean(p(e)) for p in parts)

    def relation(self):
        a = self.unary()
        if self.peek() in ("==", "!="):
            op = self.take()
            b = self.unary()
            return (lambda e: same(a(e), b(e))) if op == "==" else (lambda e: not same(a(e), b(e)))
        if self.peek() == ">":
            self.take()
            b = self.unary()
            return lambda e: a(e) > b(e)
        if self.i < len(self.t) and self.t[self.i] == ("id", "in"):
            self.take()
            b = self.unary()
            return lambda e: a(e) in b(e)
        return a

    def unary(self):
        if self.peek() == "!":
            self.take()
            a = self.unary()
            return lambda e: not boolean(a(e))
        return self.postfix()

    def args(self):
        self.take("(")
        out = []
        while self.peek() != ")":
            out.append(self.ternary())
            if self.peek() == ",":
                self.take()
        self.take(")")
        return out

    def postfix(self):
        a = self.primary()
        while self.peek() in (".", "["):
            if self.take() == "[":
                k = self.ternary()
                self.take("]")
                a = (lambda x, k: lambda e: x(e)[k(e)])(a, k)
                continue
            name = self.take()
            if name == "all":
                self.take("(")
                var = self.take()
                self.take(",")
                body = self.ternary()
                self.take(")")
                a = (lambda x, v, b: lambda e: all([boolean(b({**e, v: item})) for item in mapping(x(e))]))(a, var, body)
            elif self.peek() == "(":
                a = (lambda x, n, args: lambda e: getattr(x(e), n)(*[p(e) for p in args]))(a, name, self.args())
            else:
                a = (lambda x, n: lambda e: x(e)[n])(a, name)
        return a

    def primary(self):
        kind, value = self.t[self.i]
        self.i += 1
        if kind == "str":
            text = value[1:-1] if value[0] == "'" else json.loads(value)
            return lambda e: text
        if kind == "int":
            return lambda e: int(value)
        if value == "(":
            a = self.ternary()
            self.take(")")
            return a
        if value == "[":
            items = []
            while self.peek() != "]":
                items.append(self.ternary())
                if self.peek() == ",":
                    self.take()
            self.take("]")
            return lambda e: [x(e) for x in items]
        if value == "{":
            self.take("}")
            return lambda e: {}
        if value in ("true", "false", "null"):
            constant = {"true": True, "false": False, "null": None}[value]
            return lambda e: constant
        if value == "has":
            self.take("(")
            start = self.i
            self.postfix()
            self.take(")")
            path = [v for k, v in self.t[start:self.i - 1] if k == "id"]

            def has(e):
                node = e[path[0]]
                for part in path[1:-1]:
                    node = node[part]
                return path[-1] in node
            return has
        if value in ("dyn", "type", "size"):
            (arg,) = self.args()
            if value == "dyn":
                return arg
            function = type if value == "type" else len
            return lambda e: function(arg(e))
        if value == "map":
            return lambda e: dict
        return lambda e: e[value]


def boolean(v):
    if not isinstance(v, bool):
        raise TypeError(f"not a bool: {v!r}")
    return v


def mapping(v):
    if not isinstance(v, (dict, list)):
        raise TypeError(f"all() on {v!r}")
    return list(v)


class Authorizer:
    def __init__(self, allow, resource):
        self.allow, self.resource_wanted = allow, resource
        self.path = {}

    def group(self, v):
        self.path = {"group": v}
        return self

    def resource(self, v):
        self.path["resource"] = v
        return self

    def namespace(self, v):
        self.path["namespace"] = v
        return self

    def name(self, v):
        self.path["name"] = v
        return self

    def check(self, v):
        self.path["verb"] = v
        return self

    def allowed(self):
        return self.allow and self.path == {"group": GROUP, "resource": self.resource_wanted, "namespace": "ns",
                                            "name": "os", "verb": "update"}


class Lazy(dict):
    """`variables`: each evaluated when read, once."""

    def __init__(self, compiled, env):
        super().__init__()
        self.compiled, self.env = compiled, env

    def __missing__(self, key):
        self[key] = self.compiled[key].run({**self.env, "variables": self})
        return self[key]


class Policy:
    def __init__(self, variables, expression, resource="ordersettings"):
        self.resource = resource
        self.variables = {v["name"]: Cel(v["expression"]) for v in variables}
        self.expression = Cel(expression)

    def admits(self, spec, old=None, granted=False, annotations=None, old_annotations=None):
        """True or False; an evaluation error is its own answer, equal to neither."""

        def thing(spec, annotations):
            meta = {"namespace": "ns", "name": "os"}
            if annotations is not None:
                meta["annotations"] = annotations
            return {"metadata": meta, "spec": spec}

        env = {
            "object": thing(spec, annotations),
            "oldObject": None if old is None else thing(old, old_annotations),
            "authorizer": Authorizer(granted, self.resource),
        }
        try:
            return boolean(self.expression.run({**env, "variables": Lazy(self.variables, env)}))
        except Exception as e:  # noqa: BLE001
            return f"evaluation error: {type(e).__name__}: {e}"


# ---- the cases ---------------------------------------------------------------------------------------------------------

def defaults_of(node):
    out = {}
    for name, prop in (node.get("properties") or {}).items():
        if "properties" in prop:
            below = defaults_of(prop)
            if below:
                out[name] = below
        elif "default" in prop:
            out[name] = prop["default"]
    return out


def fields(node, path=()):
    """(path, schema) of every field of spec that is not an object with declared properties."""
    for name, prop in (node.get("properties") or {}).items():
        if "properties" in prop and name != "componentValues":
            yield from fields(prop, path + (name,))
        else:
            yield path + (name,), prop


def other_than_default(prop):
    kinds = prop.get("type")
    kind = kinds[0] if isinstance(kinds, list) else kinds
    default = prop.get("default")
    if kind == "boolean":
        return not default
    if kind == "integer":
        return (default or 0) + 1
    if kind == "array":
        return ["x"]
    if kind == "object" or "properties" in prop:
        return {"x": "y"}
    return (default or "") + "x"


def put(spec, path, value):
    out = copy.deepcopy(spec)
    node = out
    for part in path[:-1]:
        node = node.setdefault(part, {})
    node[path[-1]] = value
    return out


def drop(spec, path):
    out = copy.deepcopy(spec)
    node = out
    for part in path[:-1]:
        node = node[part]
    del node[path[-1]]
    return out


def nodes(node, path=()):
    """The path of every object of spec with declared properties, componentValues aside."""
    for name, prop in (node.get("properties") or {}).items():
        if "properties" in prop and name != "componentValues":
            yield path + (name,)
            yield from nodes(prop, path + (name,))


def empty_counts(path, prop, umbrella_values):
    """Whether `""` and `[]` count as not set: the umbrella's default is empty or missing."""
    if path == ("componentValues",):
        return False
    if "default" in prop:
        return prop["default"] in (None, "", [], {})
    node = umbrella_values
    for part in path:
        node = node.get(part) if isinstance(node, dict) else None
    return node in (None, "", [], {})


def fields_tree(schema, umbrella_values, path=()):
    return {name: fields_tree(prop, umbrella_values, path + (name,))
            if "properties" in prop and path + (name,) != ("componentValues",)
            else empty_counts(path + (name,), prop, umbrella_values)
            for name, prop in schema["properties"].items()}


def empty_cases(schema, umbrella_values, filled, admin, is_free):
    out = []
    for path, prop in fields(schema):
        if is_free(path):
            continue
        dotted = ".".join(path)
        counts = empty_counts(path, prop, umbrella_values)
        content = other_than_default(prop)
        for empty, admitted in (({}, True), ("", counts), ([], counts)):
            with_it = put(filled, path, empty)
            without = drop(with_it, path)
            label = f"{dotted} = {json.dumps(empty)}"
            out += [
                (f"create with {label}", with_it, None, False, admitted),
                (f"update from absent to {label}", with_it, without, False, admitted),
                (f"update from {label} to absent", without, with_it, False, admitted),
                (f"update that empties a value, {label}", with_it, put(filled, path, content), False, False),
            ]
        out.append((f"create with {dotted} = null", put(filled, path, None), None, False, False))
    for path in nodes(schema):
        if is_free(path):
            continue
        dotted = ".".join(path)
        out += [
            (f"create with {dotted} = {{}}", put(filled, path, {}), None, False, True),
            (f"create with {dotted} = null", put(filled, path, None), None, False, False),
        ]
    for label, spec, admitted in (
        ("storage {}", {"storage": {}}, True),
        ("ociRepo empty", {"ociRepo": ""}, False),
        ("tolerations []", {"tolerations": []}, True),
        ("console url empty", {"console": {"url": ""}}, True),
        ("external networks []", {"external": {"networks": []}}, True),
        ("compute virtType empty", {"compute": {"virtType": ""}}, False),
        ("componentValues {}", {"componentValues": {}}, True),
        ("an entry under componentValues, {}", {"componentValues": {"nova": {}}}, False),
    ):
        out.append((f"create with {label}", spec, None, False, admitted))
    for name in ("storage", "publicEndpoints", "componentValues"):
        out.append((f"update that empties {name}", put(admin, (name,), {}), admin, False, False))
    return out


def cases(schema, umbrella_values, released):
    """(label, spec, old or None, granted, admitted)."""
    defaults = defaults_of(schema)
    # What the apiserver stores for an order that says nothing: the objects with `required` are not created.
    filled = {k: v for k, v in defaults.items() if k not in ("blueprintContract", "scheduling")}
    free = {tuple(p.split(".")) for p in released}

    def is_free(path):
        return any(path[:len(f)] == f for f in free)

    out = [
        ("an order with no settings", {}, None, False, True),
        ("an order with every default filled in", filled, None, False, True),
        ("an order with every default, of every object", defaults, None, False, True),
        ("an order with only a profile", {"profile": "identity"}, None, False, True),
        ("an empty object above defaults", put(filled, ("blueprintContract",), {}), None, False, True),
    ]
    samples = {
        ("profile",): "full-strict",
        ("enabled",): ["keystone", "horizon"],
        ("blueprintContract", "ticketing", "category"): "a-b",
        ("blueprintContract", "ticketing", "subcategory"): "c",
        ("blueprintContract", "ticketing", "routing", "defaultPriority"): "high",
    }
    for path, value in samples.items():
        if is_free(path):
            out.append((f"create with released {'.'.join(path)}", put(filled, path, value), None, False, True))
    # An installation the holder of the right configured.
    admin = put(put(put(filled, ("publicEndpoints", "enabled"), True), ("storage", "backend"), "ceph-rook"),
                ("componentValues",), {"nova": {"a": [1, 2]}})
    out.append(("update that leaves spec alone", admin, admin, False, True))
    for path, value in samples.items():
        if is_free(path):
            out.append((f"update of released {'.'.join(path)} beside administrator-set fields",
                        put(admin, path, value), admin, False, True))
    out += [
        ("update to a version that fills in one more default", filled, drop(filled, ("console", "requiresAcr")), False, True),
        ("update to a version that fills in one more object", filled, drop(filled, ("console",)), False, True),
        ("update that leaves out a field that held the default", drop(filled, ("installDefinitions",)), filled, False, True),
        ("update that removes an administrator's componentValues", drop(admin, ("componentValues",)), admin, False, False),
        ("update that puts a default over an administrator's value", put(admin, ("storage", "backend"), "none"), admin,
         False, False),
        ("update that drops the object of an administrator's value", drop(admin, ("publicEndpoints",)), admin, False, False),
        ("update that changes a componentValues entry", put(admin, ("componentValues", "nova"), {"a": [1, 3]}), admin,
         False, False),
        ("an unknown field", put(filled, ("notInTheSchema",), "x"), None, False, False),
    ]
    for path, prop in fields(schema):
        if is_free(path):
            continue
        dotted = ".".join(path)
        value = other_than_default(prop)
        out.append((f"create with {dotted}", put(filled, path, value), None, False, False))
        current = admin
        for part in path:
            current = current.get(part) if isinstance(current, dict) else None
        # Another value than the administrator's: where the sample is that value, the default over it.
        changed = prop.get("default") if same(value, current) else value
        out.append((f"update of {dotted}", put(admin, path, changed), admin, False, False))
        out.append((f"create with {dotted}, holding the right", put(filled, path, value), None, True, True))
    for name in schema["properties"]:
        if not is_free((name,)):
            out.append((f"create with {name}: null", put(filled, (name,), None), None, False, False))
    return out + empty_cases(schema, umbrella_values, filled, admin, is_free)


def failures(policy, all_cases):
    return [f"{label}: admitted={got!r}, want {want}"
            for label, spec, old, granted, want in all_cases
            for got in [policy.admits(spec, old, granted)] if got is not want]


# ---- the approval for the compute tier ----------------------------------------------------------------------------------

ANNOTATION = "openstack.krateo.io/compute-approved"


def without_nova(components):
    """The components an `enabled` list may hold whose deps do not reach nova. One marked `monitoring: true` is not among
    them: osh.selected refuses an `enabled` list that names it, so the guard's list has no use for it."""
    deps = {c["name"]: c.get("deps") or [] for c in components}

    def reaches(name, seen):
        return name == "nova" or any(d not in seen and reaches(d, seen | {d}) for d in deps.get(name, []))

    return sorted(c["name"] for c in components if not c.get("monitoring") and not reaches(c["name"], {c["name"]}))


def guard_cases(components):
    """(label, kwargs of Policy.admits, admitted)."""
    free = without_nova(components)
    with_nova = sorted(c["name"] for c in components if c["name"] not in free and not c.get("monitoring"))
    ok = {ANNOTATION: "yes"}
    selected = [
        {"profile": "full"}, {"profile": "full-strict"}, {"profile": "full-strict", "enabled": []},
        {"profile": "full-strict", "enabled": None}, {"profile": "full", "enabled": ["keystone"]},
        {"profile": "identity", "enabled": ["keystone", with_nova[-1]]}, {"enabled": ["not-a-component"]},
    ] + [{"profile": "identity", "enabled": [n]} for n in with_nova]
    other = [
        {}, {"profile": "identity"}, {"profile": "identity", "enabled": []}, {"profile": "identity", "enabled": None},
        {"profile": "full-strict", "enabled": ["keystone", "horizon"]},
    ] + [{"profile": "identity", "enabled": [n]} for n in free]
    out = []
    for spec in selected:
        out += [
            (f"{spec} without the annotation", dict(spec=spec), False),
            (f"{spec} without the annotation, holding the right", dict(spec=spec, granted=True), False),
            (f"{spec} with an annotation the user may not set", dict(spec=spec, annotations=ok), False),
            (f"{spec} with the annotation, holding the right", dict(spec=spec, annotations=ok, granted=True), True),
            (f"{spec} approved, an update by anybody", dict(spec=spec, old=spec, annotations=ok, old_annotations=ok), True),
        ]
    out += [(f"{spec}", dict(spec=spec), True) for spec in other]
    strict = {"profile": "full-strict"}
    listed = {"profile": "identity", "enabled": ["nova"]}
    identity = {"profile": "identity", "enabled": []}
    full = {"profile": "full"}
    for label, spec, old, admitted in (
        ("full-strict, another setting", {**strict, "network": {"underlayMTU": 1400}}, strict, True),
        ("full-strict, the empty list written out", {**strict, "enabled": []}, strict, True),
        ("full-strict, the empty list left out", strict, {**strict, "enabled": []}, True),
        ("a list with nova, unchanged", listed, listed, True),
        ("a list with nova, the default profile left out", {"enabled": ["nova"]}, listed, True),
        ("a list with nova, another setting", {**listed, "ha": {"enabled": True}}, listed, True),
        ("from identity to full-strict", strict, identity, False),
        ("from identity to a list with nova", listed, identity, False),
        ("from full-strict to full", full, strict, False),
        ("a longer list with nova", {**listed, "enabled": ["nova", "heat"]}, listed, False),
        ("from full-strict to a list with nova", {**strict, "enabled": ["nova"]}, strict, False),
        ("from full-strict to identity", {"profile": "identity"}, strict, True),
        ("profile full, unchanged", full, full, False),
    ):
        out.append((label, dict(spec=spec, old=old), admitted))
    out += [
        ("profile full, the annotation removed", dict(spec=full, old=full, old_annotations=ok), False),
        ("full-strict, the annotation removed", dict(spec=strict, old=strict, old_annotations=ok), True),
        ("the annotation added without the right", dict(spec=strict, old=strict, annotations=ok), False),
        ("the annotation added with the right", dict(spec=strict, old=strict, annotations=ok, granted=True), True),
        ("the annotation changed without the right",
         dict(spec=strict, old=strict, annotations={ANNOTATION: "other"}, old_annotations=ok), False),
    ]
    return out


def check_guard(objects_by_name, components) -> None:
    spec = objects_by_name[("ValidatingAdmissionPolicy", "openstack-compute-tier-guard")]["spec"]
    expression = spec["validations"][0]["expression"]
    message = spec["validations"][0].get("message", "")
    check("the guard's message names the annotation and the capability",
          ANNOTATION in message and "approve-compute-tier" in message and "compute tier" in message, message)
    free = without_nova(components)
    check("nova is a component", "nova" in [c["name"] for c in components])
    written = re.search(r"\bc in \[([^\]]*)\]", expression)
    listed = sorted(re.findall(r"'([^']*)'", written.group(1))) if written else []
    check("the guard's list is the components whose deps do not reach nova", listed == free,
          f"missing {sorted(set(free) - set(listed))}, too many {sorted(set(listed) - set(free))}: edit compute-tier-guard "
          "in blueprints/openstack/capabilities/values.yaml and run hack/gen-capabilities-chart.py")
    all_cases = guard_cases(components)

    def wrong_in(text):
        policy = Policy(spec.get("variables") or [], text, "computetiers")
        return [f"{label}: admitted={got!r}, want {want}" for label, kwargs, want in all_cases
                for got in [policy.admits(**kwargs)] if got is not want]

    wrong = wrong_in(expression)
    check(f"the guard decides all {len(all_cases)} cases", not wrong, f"{len(wrong)}: " + " | ".join(wrong[:6]))
    mutants = {
        "only profile full selects": (r"object\.spec\.profile != 'identity'", "object.spec.profile == 'full'"),
        "the list is not looked at": (r"size\(object\.spec\.enabled\) > 0", "size(object.spec.enabled) > 999"),
        "nova in the list of the others": (r"'neutron', ", "'neutron', 'nova', "),
        "profile full passes unchanged": (r"!\(has\(object\.spec\.profile\) && object\.spec\.profile == 'full'\) &&", ""),
        "a change of profile passes": (r"\(has\(object\.spec\.profile\) \? object\.spec\.profile : 'identity'\)",
                                       "(has(oldObject.spec.profile) ? oldObject.spec.profile : 'identity')"),
        "another right is asked for": (r"resource\('computetiers'\)", "resource('ordersettings')"),
    }
    for label, (pattern, repl) in mutants.items():
        mutant, n = re.subn(pattern, lambda _: repl, expression)
        check(f"wrong guard '{label}' is built", n > 0, "its pattern matches nothing: update the mutant")
        check(f"wrong guard '{label}' is noticed", bool(wrong_in(mutant)))


# ---- the render --------------------------------------------------------------------------------------------------------

def helm(chart, *extra):
    return subprocess.run(["helm", "template", "openstack-capabilities", str(chart), "-n", "openstack-system", *extra],
                          capture_output=True, text=True)


def objects(r):
    if r.returncode != 0:
        sys.exit(f"FAIL: helm template failed, nothing measured:\n{r.stderr[:2000]}")
    return {(d["kind"], d["metadata"]["name"]): d for d in yaml.safe_load_all(r.stdout) if d}


def main() -> int:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    source = root / "blueprints/openstack/capabilities"
    umbrella = root / "blueprints/openstack/chart"
    schema = json.loads((umbrella / "values.schema.json").read_text())
    values = yaml.safe_load((source / "values.yaml").read_text())
    released = values["orderLimits"]["allowedFields"]
    check("orderLimits is off by default", values["orderLimits"]["enabled"] is False)

    defaults = json.loads((source / "files/order-defaults.json").read_text())
    check("files/order-defaults.json holds the umbrella schema's defaults", defaults == defaults_of(schema),
          "run hack/gen-capabilities-chart.py")
    umbrella_values = yaml.safe_load((umbrella / "values.yaml").read_text())
    check("files/order-fields.json holds the umbrella schema's fields",
          json.loads((source / "files/order-fields.json").read_text()) == fields_tree(schema, umbrella_values),
          "run hack/gen-capabilities-chart.py")
    for path, prop in fields(schema):
        if "default" not in prop or path[0] == "componentValues":
            continue
        node = umbrella_values
        for part in path:
            node = node.get(part) if isinstance(node, dict) else None
        if node is not None:
            check(f"umbrella values.yaml agrees with the schema default of {'.'.join(path)}", same(node, prop["default"]),
                  f"{node!r} and {prop['default']!r}")

    with tempfile.TemporaryDirectory() as td:
        chart = Path(td) / "chart"
        shutil.copytree(source, chart)
        meta = chart / "Chart.yaml"
        meta.write_text(meta.read_text().replace("CHART_VERSION", "0.0.0-validate"))
        plain = objects(helm(chart))
        off = objects(helm(chart, "--set", "orderLimits.enabled=false"))
        on = objects(helm(chart, "--set", "orderLimits.enabled=true"))
        check("the default render holds objects", bool(plain))
        check("off renders what no values render", off == plain)
        check("off renders no order-settings object", not [k for k in plain if k[1] == NAME], sorted(plain))
        check_guard(plain, umbrella_values["components"])
        added = {k for k in on if k not in plain}
        want = {("ValidatingAdmissionPolicy", NAME), ("ValidatingAdmissionPolicyBinding", NAME), ("ClusterRole", NAME)}
        check("on adds the policy, the binding and the role", added == want, sorted(added))
        check("on changes no other object", all(on.get(k) == v for k, v in plain.items()))
        for label, args in (
            ("an empty list", ["--set-json", "orderLimits.allowedFields=[]"]),
            ("an empty list, off", ["--set-json", 'orderLimits={"enabled":false,"allowedFields":[]}']),
            ("a text for a list", ["--set", "orderLimits.allowedFields=profile"]),
            ("an empty path", ["--set-json", 'orderLimits.allowedFields=[""]']),
            ("a path with an empty part", ["--set-json", 'orderLimits.allowedFields=["a..b"]']),
            ("a path with a quote", ["--set-json", 'orderLimits.allowedFields=["a\'b"]']),
            ("a repeated path", ["--set-json", 'orderLimits.allowedFields=["profile","profile"]']),
            ("an unknown key", ["--set", "orderLimits.allowed=true"]),
            ("a path below a single value", ["--set-json", 'orderLimits.allowedFields=["profile.x"]']),
        ):
            r = helm(chart, "--set", "orderLimits.enabled=true", *args)
            check(f"{label} is refused", r.returncode != 0 and "orderLimits" in r.stderr,
                  f"exit {r.returncode}: {r.stderr[:300]}")
        if bad or added != want:
            return report()

        policy = on[("ValidatingAdmissionPolicy", NAME)]["spec"]
        check("failurePolicy is Fail", policy.get("failurePolicy") == "Fail")
        rules = policy["matchConstraints"]["resourceRules"]
        check("the policy matches CREATE and UPDATE of openstacks, every version",
              rules == [{"apiGroups": ["composition.krateo.io"], "apiVersions": ["*"], "operations": ["CREATE", "UPDATE"],
                         "resources": ["openstacks"]}], rules)
        message = policy["validations"][0].get("message", "")
        check("the message names the option and the right",
              "orderLimits.allowedFields" in message and f"ordersettings.{GROUP}" in message and NAME in message, message)
        check("the binding denies", on[("ValidatingAdmissionPolicyBinding", NAME)]["spec"] ==
              {"policyName": NAME, "validationActions": ["Deny"]})
        role = on[("ClusterRole", NAME)]
        check("the role holds the one right",
              role["rules"] == [{"apiGroups": [GROUP], "resources": ["ordersettings"], "verbs": ["update"]}], role["rules"])
        check("the role is aggregated nowhere",
              not [k for k in role["metadata"]["labels"] if k.startswith("rbac.")] and "aggregationRule" not in role)
        for kind, name in want:
            ann = on[(kind, name)]["metadata"].get("annotations") or {}
            check(f"{kind} is removed with the option", "helm.sh/resource-policy" not in ann)

        expression = policy["validations"][0]["expression"]
        all_cases = cases(schema, umbrella_values, released)
        wrong = failures(Policy(policy["variables"], expression), all_cases)
        check(f"the expression decides all {len(all_cases)} cases", not wrong, f"{len(wrong)}: " + " | ".join(wrong[:6]))

        mutants = {
            "every leaf may be set where it was absent": (r"!\(k in variables\.old\d+\) && ", "", 0),
            "one node is enough": (r"\)\)\) && \(variables\.new", "))) || (variables.new", 0),
            "removals are not looked at": (r"variables\.old0\.all\(k, ", "variables.old0.all(k, true || ", 1),
            "another right is asked for": (r"resource\('ordersettings'\)", "resource('computetiers')", 1),
            "a released field is missing": (r"'enabled', 'profile'", "'enabled'", 0),
            "a value may be replaced by an empty one": (r"\(!\(k in variables\.old\d+\) && \(", "((", 0),
            "the empty string counts for every field": (r'k in \[[^\]]*\] && \((variables\.new\d+)\[k\] == "" \|\|',
                                                       r'(\1[k] == "" ||', 0),
            "the empty object does not count": (r"\[k\] == \{\}", "[k] == 0", 0),
        }
        for label, (pattern, repl, count) in mutants.items():
            mutant, n = re.subn(pattern, repl, expression, count=count)
            check(f"wrong expression '{label}' is built", n > 0, "its pattern matches nothing: update the mutant")
            check(f"wrong expression '{label}' is noticed", bool(failures(Policy(policy["variables"], mutant), all_cases)))
    return report()


def report() -> int:
    if bad:
        print(f"\nFAIL: {len(bad)}\n  " + "\n  ".join(b[:800] for b in bad))
        return 1
    print("ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
