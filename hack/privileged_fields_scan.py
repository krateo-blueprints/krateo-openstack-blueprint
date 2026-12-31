"""Where the charts insert a value into a script or a manifest as it is: the scan behind the generated lists of
"fields that only the platform may set" (hack/gen-privileged-fields.py writes them, hack/validate-privileged-fields.py
checks them).

AN INSERTION is a template action `{{ ... }}` whose output reads the chart's values: `.Values...`, `$envAll.Values...`,
`$.Values...`, `index <one of those> "key" ...`, a variable bound to such a value earlier in the same file (`:=`, `=`,
`range`), or `.` inside a `range`/`with` over such a value. Its path is dotted under the chart's values; a key that a
`range` or a variable chooses is "*". Actions that only decide (`if`, `range`, `with`, `define`, `end`, ...) output
nothing and are not insertions.

Each insertion falls in one class, by the last function of its pipeline (after any `indent`/`nindent`/`trim`):
  safe      the output cannot leave its place: a number (`int`, `int64`, `float64`, `atoi`, `len`, ...), `b64enc`,
            `sha256sum`; in a manifest also `quote` and `toYaml`/`toJson`; in a Python script also `quote` and
            `toJson`. Or the value's type in the chart's values.schema.json is integer, number or boolean, or an enum
            of plain words.
  helper    the value goes to `include`/`template`: the helper decides how it is written. A helper of the chart
            whose every action only decides (`if`, `else`, `range`, ...), assigns a variable or `fail`s writes only
            the words of its own text: in a script it is safe when those words are (in Python: only True and False;
            elsewhere words of letters, digits, _ . -).
  template  `tpl`: the value is rendered as a template; such fields are listed by hand (componentFields).
  text      anything else: the value is written as it is.

In a shell script `quote` and `squote` are not taken as safe, and no shell context is taken as quoted. A text
insertion in a script is therefore listed as a field only the platform may set (files/generated-fields.json of the
capabilities chart). A text insertion in a manifest is listed as a field that must stay one line (the render check
refuses a line break, a YAML sign first, ": " and " #" in it).
`fail` outputs nothing: its arguments are not insertions.

The scan reads files only; it renders nothing.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

ACTION = re.compile(r"\{\{(?!-?\s*/\*)-?(.*?)-?\}\}", re.S)
VALUES = re.compile(r"(?:\$[A-Za-z_]\w*|\$)?\.Values((?:\.[A-Za-z0-9_]+)+)")
INDEX = re.compile(r'\bindex\s+((?:\$[A-Za-z_]\w*|\$)?\.Values(?:\.[A-Za-z0-9_]+)+|\$[A-Za-z_]\w*(?:\.[A-Za-z0-9_]+)*)'
                   r'((?:\s+(?:"[^"]*"|\$[A-Za-z_][\w.]*|[A-Za-z0-9_.]+))+)')
ASSIGN = re.compile(r"^\s*(\$[A-Za-z_]\w*)\s*:?=\s*(.*)$", re.S)
RANGE = re.compile(r"^\s*range\s+(?:(\$[A-Za-z_]\w*)\s*(?:,\s*(\$[A-Za-z_]\w*))?\s*:=\s*)?(.*)$", re.S)
WITH = re.compile(r"^\s*with\s+(.*)$", re.S)
VARUSE = re.compile(r"(\$[A-Za-z_]\w*)((?:\.[A-Za-z0-9_]+)*)")
DOTUSE = re.compile(r"(?:(?<=^)|(?<=[\s(]))\.((?:[A-Za-z_]\w*)(?:\.[A-Za-z_]\w*)*)?(?![\w.])")
OPENERS = ("if", "range", "with", "define", "block")
CONTROL = re.compile(r"^\s*(if|else|end|with|range|define|block|template|break|continue)\b")
NUMBER = {"int", "int64", "float64", "atoi", "len", "add", "add1", "sub", "mul", "div", "mod", "max", "min", "b64enc",
          "sha256sum", "ceil", "floor", "round"}
SAFE = {"conf": NUMBER, "sh": NUMBER, "py": NUMBER | {"quote", "toJson"}, "yaml": NUMBER | {"quote", "toYaml", "toJson", "toPrettyJson",
                                                                         "toRawJson"}}
FORMAT = {"indent", "nindent", "trim"}
TOP = {"Values", "Release", "Chart", "Capabilities", "Template", "Files"}


def stages(expr):
    """Top-level pipeline stages of a template expression."""
    out, depth, cur, quote = [], 0, "", None
    for ch in expr:
        if quote:
            cur += ch
            if ch == quote:
                quote = None
            continue
        if ch in "\"`":
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "|" and depth == 0:
            out.append(cur.strip())
            cur = ""
            continue
        cur += ch
    out.append(cur.strip())
    return [s for s in out if s]


def last_function(expr):
    parts = stages(expr)
    while len(parts) > 1 and parts[-1].split()[0] in FORMAT:
        parts.pop()
    words = parts[-1].split() if parts else []
    if not words:
        return ""
    w = words[0].lstrip("(")
    return w if re.fullmatch(r"[A-Za-z_]\w*", w) else ""


def classify(expr, kind):
    fn = last_function(expr)
    if fn in SAFE[kind]:
        return "safe"
    if fn in ("include", "template"):
        return "helper"
    if fn == "tpl":
        return "template"
    return "text"


class Scope:
    def __init__(self):
        self.env = {}      # $var -> (paths, safe)
        self.stack = []    # dot paths per open block (None: not a values path)

    @property
    def dot(self):
        for d in reversed(self.stack):
            if d is not False:
                return d
        return None

    def paths(self, expr):
        out = []
        for m in INDEX.finditer(expr):
            base = m.group(1)
            if base.startswith("$") and ".Values" not in base:
                var, _, rest = base.partition(".")
                bases = [p + ("." + rest if rest else "") for p in self.env.get(var, ([], False))[0]]
            else:
                bases = [VALUES.search(base).group(1).lstrip(".")]
            keys = []
            for k in re.findall(r'"[^"]*"|\$[A-Za-z_][\w.]*|[A-Za-z0-9_.]+', m.group(2)):
                if k.startswith('"'):
                    keys.append(k.strip('"'))
                else:
                    keys.append("*")
                    break
            out += [".".join([b, *keys]) for b in bases]
        rest = INDEX.sub(" ", expr)
        for m in VALUES.finditer(rest):
            out.append(m.group(1).lstrip("."))
        rest = VALUES.sub(" ", rest)
        for m in VARUSE.finditer(rest):
            for p in self.env.get(m.group(1), ([], False))[0]:
                out.append(p + m.group(2))
        dot = self.dot
        if dot:
            for m in DOTUSE.finditer(VARUSE.sub(" ", rest)):
                chain = m.group(1)
                if chain and chain.split(".")[0] in TOP:
                    continue
                out += [d + ("." + chain if chain else "") for d in dot]
        return out

    def var_safe(self, expr, kind):
        names = set(VARUSE.findall(expr))
        return bool(names) and all(self.env.get(v, ([], False))[1] for v, _ in names) and not VALUES.search(expr)


BLOCK = re.compile(r"^(\s*)(?:-\s+|([^\s:#{}][^:#{}]*?):\s+)?[|>][-+0-9]*\s*$")
KEYLINE = re.compile(r"^(\s*)(?:-\s+)?([^\s:#{}][^:#{}]*?):\s*(\S.*)?$")
ACTION_ONLY = re.compile(r"^\s*\{\{.*\}\}\s*$")
SCRIPT_KEYS = {"command", "args"}
KEY = "<key>"


def control_only(line):
    """Whether a line is one template action that only decides (if, else, end, range, with): it writes nothing."""
    m = ACTION_ONLY.match(line)
    return bool(m) and bool(CONTROL.match(line.strip().lstrip("{").lstrip("-").strip()))


def script_lines(text):
    """{line: "sh" | "py"}: the lines of a manifest that a shell or Python runs. A block text (`|` or `>`) that is an
    item of, or the value of, `command` or `args`; a block text of a key ending in .sh or .py, or whose first line
    starts with "#!"; and the items of a `command` or `args` list written on one line. Python where the key ends in .py,
    the first line names python, or an earlier item of the same list does; else sh."""
    lines = text.split("\n")
    out = {}
    owners = []  # (indent, key) of the keys above the current line

    def owner(indent):
        while owners and owners[-1][0] >= indent:
            owners.pop()
        return owners[-1][1] if owners else None

    i = 0
    list_kind = {}  # indent of a command/args key -> "py" once an item names python
    while i < len(lines):
        line = lines[i]
        if not line.strip() or ACTION_ONLY.match(line) or line.lstrip().startswith("#"):
            i += 1
            continue
        indent = len(line) - len(line.lstrip())
        b = BLOCK.match(line)
        if b:
            key = (b.group(2) or "").strip().strip("\"'")
            parent = owner(indent + (0 if key else 1))
            body, j = [], i + 1
            while j < len(lines) and (not lines[j].strip() or len(lines[j]) - len(lines[j].lstrip()) > indent
                                      or control_only(lines[j])):
                body.append(j)
                j += 1
            first = next((lines[x].strip() for x in body if lines[x].strip() and not ACTION_ONLY.match(lines[x])), "")
            own = key or parent or ""
            script = own in SCRIPT_KEYS or own.endswith((".sh", ".py")) or first.startswith("#!")
            if script:
                py = own.endswith(".py") or "python" in first or list_kind.get(own) == "py"
                for x in body:
                    out[x + 1] = "py" if py else "sh"
            if key:
                owners.append((indent, key))
            i = j
            continue
        item = line.lstrip().startswith("- ")
        k = KEYLINE.match(line)
        if item and owner(indent + 1) in SCRIPT_KEYS:
            parent = owner(indent + 1)
            if "python" in line:
                list_kind[parent] = "py"
            if "{{" in line:
                out[i + 1] = list_kind.get(parent) or "sh"
        elif k:
            key = k.group(2).strip().strip("\"'")
            at = indent + (2 if item else 0)
            owner(at)
            owners.append((at, key))
            if key in SCRIPT_KEYS:
                list_kind[key] = None
                if k.group(3) and "{{" in k.group(3):
                    out[i + 1] = "sh"
        i += 1
    return out


COMMENT = re.compile(r"\{\{-?\s*/\*.*?\*/\s*-?\}\}", re.S)
DEFINE = re.compile(r'^\s*(?:define|block)\s+"([^"]+)"')
HELPER = re.compile(r'^\(?\s*(?:include|template)\s+"([^"]+)"')


def literal_helpers(texts):
    """{name: words} of the helpers defined in `texts` that write only their own text: every action inside the define
    only decides, assigns a variable or fails. `words` are the words of that text; a helper that writes anything else
    (a value, another helper) is not in the map. Nor is a name defined more than once in `texts`: Helm uses the
    definition it loads last, whichever that is."""
    out, count = {}, {}
    for text in texts:
        text = COMMENT.sub("", text)
        stack = []  # [name, words, literal, depth] of the open defines
        last = 0
        for m in ACTION.finditer(text):
            if stack:
                stack[-1][1].update(text[last:m.start()].split())
            last = m.end()
            body = m.group(1).strip()
            head = body.split()[0] if body.split() else ""
            d = DEFINE.match(body)
            if d:
                count[d.group(1)] = count.get(d.group(1), 0) + 1
                if stack:
                    stack[-1][2] = False  # a block inside a define writes its own text there: not followed
                stack.append([d.group(1), set(), True, 0])
                continue
            if not stack:
                continue
            top = stack[-1]
            if head == "end":
                if top[3]:
                    top[3] -= 1
                    continue
                stack.pop()
                if top[2]:
                    out.setdefault(top[0], top[1])
                continue
            if head in OPENERS:
                top[3] += 1
                continue
            if head == "fail" or ASSIGN.match(body) or (CONTROL.match(body) and head != "template"):
                continue
            top[2] = False
    return {k: v for k, v in out.items() if count.get(k) == 1}


def helper_safe(expr, kind, helpers):
    """Whether `expr` ends in a helper of `helpers` (literal_helpers) whose words cannot leave their place in `kind`."""
    parts = stages(expr)
    while len(parts) > 1 and parts[-1].split()[0] in FORMAT:
        parts.pop()
    m = HELPER.match(parts[-1].strip()) if parts else None
    if not m or m.group(1) not in (helpers or {}):
        return False
    words = r"True|False" if kind == "py" else r"[A-Za-z0-9_.-]+"
    return all(re.fullmatch(words, w) for w in helpers[m.group(1)])


def scan_text(text, kind, schema, line_kind=None, helpers=None):
    """[{line, path, cls, text, kind}] for one file. `kind` is sh, py or yaml; `line_kind` ({line: kind}) overrides it
    for the lines it names (script_lines of a manifest). In a script a value given to a helper counts as written as it
    is, unless the helper is one of `helpers` (literal_helpers) that writes only words that cannot leave their place."""
    sc, found = Scope(), []
    for m in ACTION.finditer(text):
        body = m.group(1).strip()
        if not body:
            continue
        line = text.count("\n", 0, m.start()) + 1
        head = body.split()[0] if body.split() else ""
        if head == "end":
            if sc.stack:
                sc.stack.pop()
            continue
        if head == "range":
            r = RANGE.match(body)
            paths = [p + ".*" for p in sc.paths(r.group(3))]
            if r.group(1):
                target = r.group(2) or r.group(1)
                sc.env[target] = (paths, False)
                if r.group(2):
                    # The key of a map: KEY after the map's path, so a key rule (keyPatterns) can name it.
                    sc.env[r.group(1)] = ([p[:-2] + "." + KEY for p in paths], False)
            sc.stack.append(paths or None)
            continue
        if head == "with":
            paths = sc.paths(WITH.match(body).group(1))
            sc.stack.append(paths or None)
            continue
        if head in ("define", "block"):
            sc.stack.append(None)
            continue
        if head == "if":
            sc.stack.append(False)
            continue
        if CONTROL.match(body) or head == "fail":
            continue
        here = (line_kind or {}).get(line, kind)
        a = ASSIGN.match(body)
        if a:
            paths = sc.paths(a.group(2))
            safe = classify(a.group(2), here) == "safe" or sc.var_safe(a.group(2), here)
            if paths:
                sc.env[a.group(1)] = (paths, safe)
            else:
                sc.env.pop(a.group(1), None)
            continue
        paths = sc.paths(body)
        if not paths:
            continue
        cls = classify(body, here)
        if cls == "text" and sc.var_safe(body, here):
            cls = "safe"
        if cls == "helper" and here != "yaml":
            cls = "safe" if helper_safe(body, here, helpers) else "text"
        for p in dict.fromkeys(paths):
            c = cls
            if c == "text" and (schema_type(schema, p) in ("integer", "number", "boolean")
                                or schema_bounded(schema, p, here)):
                c = "safe"
            found.append({"line": line, "path": p, "cls": c, "text": " ".join(body.split())[:160], "kind": here})
    return found


def schema_node(schema, path):
    node = schema
    for part in path.split("."):
        if not isinstance(node, dict):
            return None
        props = node.get("properties") or {}
        if part in props:
            node = props[part]
        elif isinstance(node.get("additionalProperties"), dict):
            node = node["additionalProperties"]
        else:
            return None
    return node if isinstance(node, dict) else None


# A pattern of one class of plain characters, anchored at both ends: ^[A-Za-z0-9_.:-]{1,15}$ and the like.
PLAIN_PATTERN = re.compile(r"\^\[(?:[A-Za-z0-9_.:]|[A-Za-z0-9]-[A-Za-z0-9]|-(?=\]))+\](?:[+*]|\{[0-9]+(?:,[0-9]+)?\})\$")


def schema_bounded(schema, path, kind):
    """Whether the schema holds the value at `path`, typed a string (or a string or null), to plain words (letters,
    digits, _ . : -), which cannot leave their place: an enum of such words in any kind (in Python: only True and False, the words that are not a name), or, in
    a shell script or a configuration file, a PLAIN_PATTERN."""
    node = schema_node(schema, path)
    if not node:
        return False
    if node.get("type") not in ("string", ["string", "null"], ["null", "string"]):
        return False  # without a string type, a list or a map would pass an enum or a pattern unchecked
    enum = node.get("enum")
    if enum:
        words = r"True|False" if kind == "py" else r"[A-Za-z0-9_.-]+"
        return all(isinstance(x, str) and re.fullmatch(words, x) for x in enum)
    return kind in ("sh", "conf") and bool(PLAIN_PATTERN.fullmatch(str(node.get("pattern") or "")))


def schema_type(schema, path):
    node = schema
    for part in path.split("."):
        if not isinstance(node, dict):
            return None
        props = node.get("properties") or {}
        if part in props:
            node = props[part]
        elif isinstance(node.get("additionalProperties"), dict):
            node = node["additionalProperties"]
        else:
            return None
    t = node.get("type") if isinstance(node, dict) else None
    return t if isinstance(t, str) else None


def umbrella_chart(root):
    return Path(root) / "blueprints/openstack/chart"


def component_charts(root):
    root = Path(root)
    return sorted(p.parent for p in root.glob("blueprints/*/chart/Chart.yaml")
                  if p.parent.parent.name != "openstack" and (p.parent / "templates").is_dir())


def chart_helpers(chart, toolkit=None):
    """literal_helpers of everything that can define a helper in a chart: its templates (*.tpl and *.yaml), the
    templates of its charts/ directory and of `toolkit` (helm-toolkit's templates directory), and the templates held
    in its default values. A name defined twice anywhere there is not literal."""
    chart = Path(chart)
    files = sorted(f for f in (chart / "templates").rglob("*") if f.is_file() and f.suffix in (".tpl", ".yaml"))
    if (chart / "charts").is_dir():
        files += sorted(f for f in (chart / "charts").rglob("*") if f.is_file() and f.suffix in (".tpl", ".yaml")
                        and "templates" in f.relative_to(chart / "charts").parts)
    if toolkit and Path(toolkit).is_dir():
        files += sorted(f for f in Path(toolkit).rglob("*") if f.is_file() and f.suffix in (".tpl", ".yaml"))
    texts = [f.read_text(errors="replace") for f in files]
    if (chart / "values.yaml").is_file():
        texts += [t for _, t in value_templates(load_yaml(chart / "values.yaml") or {})]
    return literal_helpers(texts)


def kind_of(path):
    if path.suffix == ".yaml":
        return "yaml"
    return "py" if ".py" in path.name else "sh"


def scan(root):
    """{"scripts": [...], "manifests": [...], "unscanned": [...]}: entries {chart, file, line, path, cls, text, kind}.
    scripts: templates/bin/*.tpl, any *.sh.tpl or *.py.tpl, helm-toolkit's templates/scripts, and the lines of a
    manifest that script_lines names; manifests: the rest of templates/*.yaml; unscanned: the insertions of the other
    templates (helpers: _*.tpl, helm-toolkit outside templates/scripts), whose output this scan does not follow. They
    are counted, not judged. The templates held in the charts' default values (rendered with tpl) go to scripts
    (shell, Python, configuration files) or manifests (YAML), by value_template_kind. umbrellaScripts and
    umbrellaManifests: the same for the umbrella (blueprints/openstack/chart), whose paths are under an Openstack
    object's spec."""
    root = Path(root)
    out = {"scripts": [], "manifests": [], "unscanned": [], "umbrellaScripts": [], "umbrellaManifests": []}
    toolkit = root / "charts/helm-toolkit/templates"
    for f in sorted(toolkit.rglob("*.tpl")):
        group = "scripts" if (toolkit / "scripts") in f.parents else "unscanned"
        for e in scan_text(f.read_text(errors="replace"), kind_of(f), {}):
            out[group].append({"chart": "helm-toolkit", "file": str(f.relative_to(root)), **e})
    for c in component_charts(root):
        sf = c / "values.schema.json"
        schema = json.loads(sf.read_text()) if sf.is_file() else {}
        helpers = chart_helpers(c, toolkit)
        for f in sorted((c / "templates").rglob("*")):
            if not f.is_file():
                continue
            rel = f.relative_to(c / "templates")
            text = f.read_text(errors="replace")
            if f.suffix == ".tpl" and (rel.parts[0] == "bin" or f.name.endswith((".sh.tpl", ".py.tpl"))):
                group, ctx = "scripts", None
            elif f.suffix == ".tpl":
                group, ctx = "unscanned", None
            elif f.suffix == ".yaml":
                group, ctx = "manifests", script_lines(text)
            else:
                continue
            for e in scan_text(text, kind_of(f), schema, ctx, helpers):
                g = "scripts" if group == "manifests" and e["kind"] != "yaml" else group
                out[g].append({"chart": c.parent.name, "file": str(f.relative_to(root)), **e})
    # Templates held in the component charts' default values (rendered with tpl): a script or Python by their first
    # line, else a configuration file. Their file is "<chart>/values.yaml:<path>".
    for c in component_charts(root):
        sf = c / "values.schema.json"
        schema = json.loads(sf.read_text()) if sf.is_file() else {}
        helpers = chart_helpers(c, toolkit)
        for where, text in value_templates(load_yaml(c / "values.yaml") or {}):
            kind = value_template_kind(where, text)
            for e in scan_text(text, kind, schema, None, helpers):
                g = "manifests" if kind == "yaml" else "scripts"
                out[g].append({"chart": c.parent.name, "file": f"{(c / 'values.yaml').relative_to(root)}:{where}",
                               "template": where, **e})
    # The umbrella: its own values (an order's spec), in groups of their own; its helpers count as unscanned.
    u = umbrella_chart(root)
    sf = u / "values.schema.json"
    schema = json.loads(sf.read_text()) if sf.is_file() else {}
    for f in sorted((u / "templates").rglob("*")):
        if not f.is_file():
            continue
        rel = f.relative_to(u / "templates")
        text = f.read_text(errors="replace")
        if f.suffix == ".tpl" and (rel.parts[0] == "bin" or f.name.endswith((".sh.tpl", ".py.tpl"))):
            group, ctx = "umbrellaScripts", None
        elif f.suffix == ".tpl":
            if f.name.startswith("_platform-limits"):
                continue
            group, ctx = "unscanned", None
        elif f.suffix == ".yaml":
            group, ctx = "umbrellaManifests", script_lines(text)
        else:
            continue
        for e in scan_text(text, kind_of(f), schema, ctx):
            g = "umbrellaScripts" if group == "umbrellaManifests" and e["kind"] != "yaml" else group
            out[g].append({"chart": "openstack", "file": str(f.relative_to(root)), **e})
    return out


def covers(pattern, path):
    """Whether the dotted `pattern` ("*" any one key) covers `path`: equal or an ancestor."""
    a, b = pattern.split("."), path.split(".")
    return len(a) <= len(b) and all(x == "*" or x == y for x, y in zip(a, b))


def script_fields(entries, listed, key_ok=()):
    """The fields a text insertion into a script writes, cut at the first "*" or KEY (the map is the field), less those
    an entry of `listed` or a shorter field already covers. A key of a map in `key_ok` (keyPatterns: the render check
    holds its keys to a pattern) is not a field."""
    cut = set()
    for e in entries:
        if e["cls"] != "text":
            continue
        parts = e["path"].split(".")
        if KEY in parts and ".".join(parts[:parts.index(KEY)]) in key_ok and parts.index(KEY) == len(parts) - 1:
            continue
        for stop in ("*", KEY):
            if stop in parts:
                parts = parts[:parts.index(stop)]
        if parts:
            cut.add(".".join(parts))
    out = []
    for p in sorted(cut, key=lambda s: (s.count("."), s)):
        if any(covers(q, p) for q in listed) or any(covers(q, p) for q in out):
            continue
        out.append(p)
    return sorted(out)


def single_line_fields(entries):
    """The fields a manifest writes as it is; a map's key (KEY) is left out: keys are held to one line by the render
    check's rule for keys."""
    return sorted({e["path"] for e in entries if e["cls"] == "text" and KEY not in e["path"].split(".")})


def value_template_kind(path, text):
    """How a template held in a default value is read: "py" (a first line "#!" naming python, or a first statement
    `import` or `from ... import`), "sh" (another first line "#!"), "yaml" (a YAML file, one line of plain text: its
    first line that is not a comment, a blank or a template action is "- ..." or "key: ..."), else "conf" (a
    configuration file, or a text of an unknown kind: the safe side). A value written as it is into Python, a script
    or a configuration file is a script field."""
    lines = [x.strip() for x in text.split("\n")]
    first = lines[0] if lines else ""
    if first.startswith("#!"):
        return "py" if "python" in first else "sh"
    body = [x for x in lines if x and not x.startswith(("#", ";", "{{"))]
    if body and re.match(r"(import\s+\w|from\s+[\w.]+\s+import\s)", body[0]):
        return "py"
    if body and re.fullmatch(r"-(\s.*)?|[\w.\-\"']+\s*:(\s.*)?", body[0]):
        return "yaml"
    return "conf"


def value_templates(values):
    """[(path, text)] of every default string that holds a template ("{{"): the charts render such values with tpl.
    A list's item is "*"."""
    out = []

    def walk(n, p):
        if isinstance(n, dict):
            for k, v in n.items():
                walk(v, f"{p}.{k}" if p else str(k))
        elif isinstance(n, list):
            for v in n:
                walk(v, f"{p}.*" if p else "*")
        elif isinstance(n, str) and "{{" in n:
            out.append((p, n))
    walk(values, "")
    return out


def load_yaml(path):
    try:
        import yaml  # noqa: PLC0415
        return yaml.safe_load(Path(path).read_text())
    except ImportError:
        yq = shutil.which("yq")
        if not yq:
            raise
        return json.loads(subprocess.run([yq, "-o=json", ".", str(path)], check=True, capture_output=True,
                                         text=True).stdout)


def repository(ref):
    ref = str(ref).split("@")[0]
    parts = ref.split("/")
    parts[-1] = parts[-1].split(":")[0]
    return "/".join(parts)


DOC_IMAGE = re.compile(r"\b((?:ghcr\.io|quay\.io|docker\.io)/[a-z0-9._/-]+):[0-9]{4}\.[12]-ubuntu_[a-z]+")


def default_repositories(root):
    """{repository: [where]} for every image of images.tags in a component chart's values.yaml, and every image the
    docs name as the one a feature needs (docs/configuration.md, `<repository>:<series>-ubuntu_<distro>`)."""
    root = Path(root)
    out = {}
    for c in component_charts(root):
        values = load_yaml(c / "values.yaml") or {}
        tags = ((values.get("images") or {}).get("tags") or {}) if isinstance(values, dict) else {}
        for key, ref in sorted(tags.items()):
            if isinstance(ref, str) and ref:
                out.setdefault(repository(ref), []).append(f"{c.parent.name}: images.tags.{key}")
    doc = root / "docs/configuration.md"
    for i, line in enumerate(doc.read_text().splitlines(), 1):
        for m in DOC_IMAGE.finditer(line):
            out.setdefault(m.group(1), []).append(f"docs/configuration.md:{i}")
    return out


BAD_START = tuple("{[]},#&*!|>%@`'\"")


# A character a one-line value may not hold: every control character (C0, DEL and C1, U+0085 among them), U+2028 and
# U+2029, which YAML also reads as line breaks, and U+FEFF, U+FFFE and U+FFFF. In a field of many lines of text, the
# same except tab, line feed and a carriage return followed by a line feed. The two expressions are written as
# helm-toolkit.platform_limits.badChars writes them (RE2); hack/validate-privileged-fields.py checks that they are its.
BAD_CHARS_RE2 = r"[\x00-\x1f\x{7f}-\x{9f}\x{2028}\x{2029}\x{feff}\x{fffe}\x{ffff}]"
BAD_TEXT_CHARS_RE2 = r"[\x00-\x08\x0b\x0c\x0e-\x1f\x{7f}-\x{9f}\x{2028}\x{2029}\x{feff}\x{fffe}\x{ffff}]|\x0d([^\x0a]|$)"


def re2_to_python(expr):
    """An RE2 expression of the forms above as a Python one: \\x{HHHH} as \\uHHHH, and $ (end of text in RE2) as \\Z
    (Python's $ also matches before a final line feed)."""
    out = re.sub(r"\\x\{([0-9a-f]{2})\}", r"\\x\1", expr)
    out = re.sub(r"\\x\{([0-9a-f]{4})\}", r"\\u\1", out)
    return out.replace("$", r"\Z")


BAD_CHARS = re.compile(re2_to_python(BAD_CHARS_RE2))
BAD_TEXT_CHARS = re.compile(re2_to_python(BAD_TEXT_CHARS_RE2))
# A line break, as YAML reads one.
LINE_BREAK = re.compile("[\n\r\x85\u2028\u2029]")


def single_line_ok(value):
    """Whether a string may be written into a manifest as it is: no character of BAD_CHARS, no YAML sign first, not
    "-" or "?" alone, no ":" last, no ": ", ":<tab>", " #" or "<tab>#" (helm-toolkit.platform_limits.oneLine)."""
    if not isinstance(value, str):
        return True
    return not (BAD_CHARS.search(value) or value.startswith(BAD_START) or value.startswith(("- ", "? "))
                or value in ("-", "?") or value.endswith(":")
                or any(t in value for t in (": ", ":\t", " #", "\t#")))


def values_at(node, parts, prefix=""):
    """[(path, value)] for a pattern's parts in a values tree ("*" any key, or any item of a list)."""
    if not parts:
        return [(prefix, node)]
    head, rest = parts[0], parts[1:]
    if isinstance(node, list) and head == "*":
        out = []
        for i, v in enumerate(node):
            out += values_at(v, rest, f"{prefix}[{i}]")
        return out
    if not isinstance(node, dict):
        return []
    keys = sorted(node) if head == "*" else [head] if head in node else []
    out = []
    for k in keys:
        out += values_at(node[k], rest, f"{prefix}.{k}" if prefix else str(k))
    return out


def multi_line_defaults(values, prefix=""):
    """(paths, bad_keys): the dotted paths of the strings of more than one line in a values tree, a list's item written
    "*" as any key is, and the paths of the map keys that hold a line break."""
    paths, bad_keys = set(), []

    def walk(node, path):
        if isinstance(node, dict):
            for k, v in node.items():
                k = str(k)
                if BAD_CHARS.search(k):
                    bad_keys.append(f"{path}.{k!r}" if path else repr(k))
                walk(v, f"{path}.{k}" if path else k)
        elif isinstance(node, list):
            for v in node:
                walk(v, f"{path}.*" if path else "*")
        elif isinstance(node, str) and LINE_BREAK.search(node):
            paths.add(path)

    walk(values, prefix)
    return paths, bad_keys


def multi_line_fields(trees):
    """The fields that may hold text of many lines, from the default values of every chart: each such default's path;
    "<map>.*.<rest>" where every entry of a map of two or more holds such a text at <rest> (the files of a map of
    files, the content of every rootwrap filter)."""
    def is_multi(v):
        return isinstance(v, str) and bool(LINE_BREAK.search(v))

    def at(node, parts):
        for part in parts:
            if not isinstance(node, dict) or part not in node:
                return None
            node = node[part]
        return node

    paths = set()
    for values in trees:
        found = multi_line_defaults(values)[0]
        for p in found:
            parts = p.split(".")
            done = False
            for i in range(len(parts) - 1, 0, -1):
                if "*" in parts[:i + 1]:
                    continue
                parent = at(values, parts[:i])
                rest = parts[i + 1:]
                if (isinstance(parent, dict) and len(parent) >= 2 and "*" not in rest
                        and all(is_multi(at(v, rest) if rest else v) for v in parent.values())):
                    paths.add(".".join(parts[:i] + ["*"] + rest))
                    done = True
                    break
            if not done:
                paths.add(p)
    out = []
    for p in sorted(paths, key=lambda s: (s.count("."), s)):
        if not any(covers(q, p) for q in out):
            out.append(p)
    return sorted(out)
