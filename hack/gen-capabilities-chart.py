#!/usr/bin/env python3
"""Generate what the two capability charts share, from ONE source (#232).

    python3 hack/gen-capabilities-chart.py [root]           write the generated files
    python3 hack/gen-capabilities-chart.py [root] --check   exit 1 if any differs; write nothing

The capability SET (blueprintContract.capabilities) lives in exactly one place, hand-edited:
blueprints/openstack/capabilities/values.yaml (the per-cluster chart). Everything else here is
generated from it or from the umbrella:

  capabilities/templates/_capabilities.tpl   byte-for-byte copy of the umbrella's
  capabilities/values.schema.json            the per-cluster chart's schema. The umbrella's
                                             capability and policyRule definitions type the set;
                                             the set itself is pinned as a `const` equal to
                                             values.yaml's, so a `-f` override of it is refused
                                             (no second source). Other blueprintContract keys
                                             are accepted and ignored, so the umbrella's values
                                             file still passes unchanged.
  chart/files/capabilities.yaml              the umbrella's copy of the set, which its descriptor
                                             publishes. The umbrella refuses a render whose values
                                             set the key (templates/_capabilities.tpl).
  capabilities/portal-visibility.schema.json hand-written, merged into the schema.
  capabilities/order-limits.schema.json      hand-written, merged into the schema.
  capabilities/privileged-fields.schema.json hand-written, merged into the schema.
  capabilities/files/order-defaults.json     every `default` of the umbrella's spec schema, which
                                             templates/order-limits.yaml compares an order with.
  capabilities/files/order-fields.json       every field of the umbrella's spec schema: an object with declared properties
                                             as a map, any other as true where `""` or `[]` counts as not set (the
                                             umbrella's default is empty or missing: the schema's, else values.yaml's).

The per-cluster values.yaml is checked against the umbrella's capability schema here, so a hand
edit that breaks the shape fails before it renders. hack/validate-capability-roles.py runs this
with --check, so a hand edit to a generated file, or an edit to the source without
regenerating, fails CI.

Requires: pyyaml, jsonschema.
"""
import difflib
import json
import re
import sys
from pathlib import Path

import jsonschema
import yaml

TPL = "templates/_capabilities.tpl"
COPY = "files/capabilities.yaml"
BEGIN = "  # BEGIN GENERATED capabilities (hack/gen-capabilities-chart.py; do not edit)\n"
END = "  # END GENERATED capabilities\n"


def capabilities_block(values_text: str) -> str:
    """The `  capabilities:` block of the per-cluster values.yaml, de-indented by two, as text.

    It ends at the first later line that is not blank and not indented deeper than two spaces
    (a sibling key or a column-0 line), with trailing blank lines dropped; comments inside the
    block keep their place.
    """
    lines = values_text.splitlines()
    try:
        start = next(i for i, l in enumerate(lines) if l == "  capabilities:")
    except StopIteration:
        sys.exit("per-cluster values.yaml has no `  capabilities:` line under blueprintContract")
    end = len(lines)
    for i in range(start + 1, len(lines)):
        if lines[i].strip() and not lines[i].startswith("   "):
            end = i
            break
    block = lines[start:end]
    while block and not block[-1].strip():
        block.pop()
    return "\n".join(l[2:] if l.startswith("  ") else l for l in block) + "\n"


def umbrella_values(text: str, block: str) -> str:
    """The umbrella's values.yaml with the set between its two markers. Without comments: they stay at the source."""
    if text.count(BEGIN) != 1 or text.count(END) != 1 or text.index(BEGIN) > text.index(END):
        sys.exit("the umbrella's values.yaml must hold the BEGIN/END GENERATED capabilities markers once each, in order")
    body = "".join(f"  {l}\n" for l in block.splitlines() if l.strip() and not l.lstrip().startswith("#"))
    out = text[:text.index(BEGIN)] + BEGIN + body + text[text.index(END):]
    if yaml.safe_load(out)["blueprintContract"]["capabilities"] != yaml.safe_load(block)["capabilities"]:
        sys.exit("the set written into the umbrella's values.yaml does not parse to the source's")
    return out


def referenced_definitions(node, definitions, out):
    for ref in re.findall(r'"#/definitions/([A-Za-z0-9_]+)"', json.dumps(node)):
        if ref not in out:
            if ref not in definitions:
                sys.exit(f"umbrella schema references #/definitions/{ref}, which it does not define")
            out[ref] = definitions[ref]
            referenced_definitions(definitions[ref], definitions, out)
    return out


def schema_defaults(node, path="spec") -> dict:
    """The `default`s of the umbrella's spec schema, nested as the fields are. componentValues is passed through open and
    declares none; a default inside a list item is never in an order that left the list out, so lists are not entered."""
    out = {}
    for name, prop in (node.get("properties") or {}).items():
        if "properties" in prop:
            if "default" in prop:
                sys.exit(f"{path}.{name}: a default on an object with properties is not handled; extend schema_defaults")
            below = schema_defaults(prop, f"{path}.{name}")
            if below:
                out[name] = below
        elif "default" in prop:
            out[name] = prop["default"]
    return out


# Passed through open: what is below belongs to the components, and only `{}` as a whole counts as not set.
OPEN = "spec.componentValues"


def schema_fields(node, values, path="spec") -> dict:
    out = {}
    for name, prop in (node.get("properties") or {}).items():
        value = values.get(name) if isinstance(values, dict) else None
        if f"{path}.{name}" == OPEN:
            out[name] = False
        elif "properties" in prop:
            out[name] = schema_fields(prop, value, f"{path}.{name}")
        else:
            default = prop["default"] if "default" in prop else value
            out[name] = default in (None, "", [], {})
    return out


def generate(root: Path) -> dict:
    """{path relative to the repo root: content}."""
    umbrella = root / "blueprints" / "openstack" / "chart"
    target = root / "blueprints" / "openstack" / "capabilities"
    values_text = (target / "values.yaml").read_text()
    values = yaml.safe_load(values_text)
    caps = values["blueprintContract"]["capabilities"]
    block = capabilities_block(values_text)

    # The text slice must mean exactly what the parsed source means.
    if yaml.safe_load(block) != {"capabilities": caps}:
        sys.exit("the extracted capabilities block does not parse to the source's "
                 "blueprintContract.capabilities; the end rule cut it in the wrong place")

    schema_in = json.loads((umbrella / "values.schema.json").read_text())
    bc = schema_in["properties"]["blueprintContract"]
    cap_array = {
        "type": "array",
        "minItems": 1,
        "items": {"$ref": "#/definitions/capability"},
    }
    defs = referenced_definitions(cap_array, schema_in.get("definitions", {}), {})

    # The source is typed by the umbrella's capability definition.
    try:
        jsonschema.Draft7Validator(
            {**cap_array, "definitions": schema_in.get("definitions", {})}).validate(caps)
    except jsonschema.ValidationError as e:
        sys.exit(f"blueprintContract.capabilities in the per-cluster values.yaml violates the "
                 f"capability schema: {'/'.join(map(str, e.absolute_path))}: {e.message}")

    blueprint = {k: v for k, v in bc["properties"]["blueprint"].items()
                 if k not in ("required", "additionalProperties")}
    pv_schema = json.loads((target / "portal-visibility.schema.json").read_text())
    ol_schema = json.loads((target / "order-limits.schema.json").read_text())
    pf_schema = json.loads((target / "privileged-fields.schema.json").read_text())
    schema = {
        "$schema": schema_in.get("$schema", "http://json-schema.org/draft-07/schema"),
        "type": "object",
        "title": "OpenStack capabilities (per cluster)",
        "description": (
            "GENERATED by hack/gen-capabilities-chart.py. The capability ClusterRoles and "
            "admission guards of the OpenStack blueprint. The capability set is the one in this "
            "chart's values.yaml and is pinned: it cannot be overridden (a second set would "
            "diverge from the Openstack descriptor). Other top-level keys, and other "
            "blueprintContract keys, are accepted and ignored."
        ),
        "properties": {
            "blueprintContract": {
                "type": "object",
                "properties": {
                    "version": {"const": "v2"},
                    "blueprint": blueprint,
                    "capabilities": {
                        "description": (
                            "Pinned to the set in this chart's values.yaml (#232): it cannot be "
                            "overridden. Edit blueprints/openstack/capabilities/values.yaml and "
                            "run hack/gen-capabilities-chart.py instead."
                        ),
                        "allOf": [cap_array, {"const": caps}],
                    },
                },
            },
            "portalVisibility": pv_schema,
            "orderLimits": ol_schema,
            "privilegedFields": pf_schema,
        },
        "definitions": defs,
    }

    copy = (
        "# GENERATED by hack/gen-capabilities-chart.py from blueprints/openstack/capabilities/values.yaml.\n"
        "# Do not edit: that chart's values.yaml is the one source of the capability set (#232).\n"
        "# The descriptor (templates/blueprint-descriptor.yaml) publishes this copy.\n"
        + block
    )
    return {
        "blueprints/openstack/capabilities/" + TPL: (umbrella / TPL).read_text(),
        "blueprints/openstack/capabilities/values.schema.json": json.dumps(schema, indent=2) + "\n",
        "blueprints/openstack/chart/" + COPY: copy,
        "blueprints/openstack/capabilities/files/order-defaults.json":
            json.dumps(schema_defaults(schema_in), indent=2, sort_keys=True) + "\n",
        "blueprints/openstack/capabilities/files/order-fields.json":
            json.dumps(schema_fields(schema_in, yaml.safe_load((umbrella / "values.yaml").read_text())),
                       indent=2, sort_keys=True) + "\n",
        "blueprints/openstack/chart/values.yaml": umbrella_values((umbrella / "values.yaml").read_text(), block),
    }


def main() -> int:
    args = [a for a in sys.argv[1:] if a != "--check"]
    check = "--check" in sys.argv[1:]
    root = Path(args[0] if args else ".")
    if not (root / "blueprints" / "openstack" / "capabilities" / "Chart.yaml").is_file():
        sys.exit(f"no per-cluster chart under {root}")

    stale = []
    for rel, want in generate(root).items():
        path = root / rel
        have = path.read_text() if path.is_file() else None
        if have == want:
            continue
        stale.append(rel)
        if check:
            print(f"--- {path} differs from what the generator produces:")
            sys.stdout.writelines(difflib.unified_diff(
                (have or "").splitlines(keepends=True), want.splitlines(keepends=True),
                fromfile=f"{rel} (committed)", tofile=f"{rel} (generated)", n=2))
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(want)
            print(f"wrote {path}")

    if check and stale:
        print(f"\n{len(stale)} generated file(s) out of date: {', '.join(stale)}")
        print("Run: python3 hack/gen-capabilities-chart.py")
        return 1
    if check:
        print("generated capability files match their sources")
    return 0


if __name__ == "__main__":
    sys.exit(main())
