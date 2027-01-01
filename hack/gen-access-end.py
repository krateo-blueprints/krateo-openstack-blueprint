#!/usr/bin/env python3
"""Generate what the umbrella's access-end check (accessEndLimitSeconds) needs to know about the component charts.

    python3 hack/gen-access-end.py [root]           write blueprints/openstack/chart/files/access-end.json
    python3 hack/gen-access-end.py [root] --check   exit 1 if it differs; write nothing

templates/_access-end.tpl calculates how long access can last after a sign-in is ended from the values an order sets and,
where it sets none, the component charts' own defaults; its check of heat reads keystone's the same way. The umbrella does
not hold those defaults, so this copies them:

  charts     keystone's and nova's default values at the paths below, as the charts have them. A path a chart does not
             set is left out.
  programs   what the programs use when neither sets a value: PROGRAMS below, with the source of each.
  memberRules  the rules of keystone's oidc.memberLastingCredentials false: MEMBER_RULES below.
  leaves     per component of the umbrella, what access it hands out that does not end with a sign-in and that the
             limit does not count ("" for none): LEAVES below. A component of the umbrella that LEAVES does not name
             fails the run, so a new component is looked at first.

hack/validate-access-end-limit.py runs --check, so a changed chart default is red until this has run again, and with it the
calculation follows.
"""
import json
import sys
from pathlib import Path

import yaml

OUT = "blueprints/openstack/chart/files/access-end.json"

PATHS = {
    "keystone": [
        "conf.keystone.token.expiration",
        "conf.keystone.auth.methods",
        "conf.keystone.oslo_policy.policy_file",
        "conf.keystone.oslo_policy.policy_dirs",
        "conf.policy",
        "conf.wsgi_keystone",
        "conf.security",
        "conf.mpm_event",
        "oidc.clientSecretRef.name",
        "oidc.cryptoPassphraseRef.name",
        "oidc.memberLastingCredentials",
    ],
    "nova": [
        "conf.nova.consoleauth.enforce_session_timeout",
        "conf.nova.consoleauth.token_ttl",
        "conf.nova.DEFAULT.console_token_ttl",
    ],
}

PROGRAMS = {
    # mod_auth_openidc, src/config.c: OIDC_DEFAULT_SESSION_MAX_DURATION 3600 * 8.
    "oidcSessionMaxDuration": 28800,
    # nova/conf/consoleauth.py: token_ttl default 600, enforce_session_timeout default False.
    "consoleTokenTtl": 600,
    "consoleEnforceSessionTimeout": False,
    # keystone/conf/constants.py: _DEFAULT_AUTH_METHODS.
    "authMethods": ["external", "password", "token", "oauth1", "mapped", "application_credential", "ec2credential"],
}

# The rules keystone's oidc.memberLastingCredentials false adds (blueprints/keystone/chart/templates/_policy.tpl), with which
# only administrators make such credentials. hack/validate-access-end-limit.py compares them with the chart's own render.
MEMBER_RULES = {
    "identity:create_application_credential": "rule:admin_required and user_id:%(user_id)s",
    "identity:ec2_create_credential": "rule:admin_required",
    "identity:create_credential": "rule:admin_required",
    "identity:update_credential": "rule:admin_required",
}

LEAVES = {
    "mariadb": "",
    "memcached": "",
    "keystone": "the password of a local Keystone user, with which the user signs in again",
    "glance": "",
    "horizon": "",
    "rabbitmq": "",
    "openvswitch": "",
    "placement": "",
    "libvirt": "",
    "neutron": "",
    "nova": "SSH keys and passwords inside servers",
    "ironic": "SSH keys and passwords inside machines, and an open console of a bare-metal node",
    "cinder": "",
    "heat": "web addresses of a stack that need no sign-in (webhooks, signals)",
    "barbican": "",
    "powerdns": "",
    "designate": "",
    "octavia": "",
    "magnum": "the certificates of a container cluster",
    "manila": "access rules and keys of a share",
    "mistral": "workflows already started or scheduled",
    "ceilometer": "",
    "aodh": "actions of alarms already set",
    "cloudkitty": "",
    "masakari": "",
    "trove": "users and passwords inside databases",
    "watcher": "",
    "tacker": "SSH keys and passwords inside servers it creates",
    "cyborg": "",
    "blazar": "reservations already made",
    "redis": "",
    "zaqar": "queue addresses signed in advance",
    "freezer": "backup jobs already scheduled",
    "skyline": "",
    "gnocchi": "",
    "swift": "containers made public, and object addresses signed in advance where that is configured",
    "openstack-monitoring": "",
}


def pick(values, path):
    """(found, value) at a dotted path."""
    node = values
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return False, None
        node = node[part]
    return True, node


def put(tree, path, value):
    parts = path.split(".")
    for part in parts[:-1]:
        tree = tree.setdefault(part, {})
    tree[parts[-1]] = value


def build(root):
    root = Path(root)
    charts = {}
    for name, paths in PATHS.items():
        values = yaml.safe_load((root / f"blueprints/{name}/chart/values.yaml").read_text()) or {}
        tree = {}
        for path in paths:
            found, value = pick(values, path)
            if found and value is not None:
                put(tree, path, value)
        # nova may set none of its paths; the section they are in has to be there, or the paths are out of date.
        if not pick(values, f"conf.{name}")[0]:
            sys.exit(f"{name}: no conf.{name} in its values.yaml; the paths in hack/gen-access-end.py are out of date")
        charts[name] = tree
    umbrella = yaml.safe_load((root / "blueprints/openstack/chart/values.yaml").read_text())
    names = [c["name"] for c in umbrella["components"]]
    missing, unknown = sorted(set(names) - set(LEAVES)), sorted(set(LEAVES) - set(names))
    if missing:
        sys.exit(f"LEAVES in hack/gen-access-end.py does not name {', '.join(missing)}: say what access each hands out that "
                 f"does not end with a sign-in, or \"\" for none")
    if unknown:
        sys.exit(f"LEAVES in hack/gen-access-end.py names {', '.join(unknown)}, which the umbrella does not have")
    return json.dumps({"generatedBy": "hack/gen-access-end.py", "charts": charts, "programs": PROGRAMS,
                       "memberRules": MEMBER_RULES,
                       "leaves": {n: LEAVES[n] for n in names if LEAVES[n]}}, indent=2) + "\n"


def main():
    args = [a for a in sys.argv[1:] if a != "--check"]
    root = Path(args[0] if args else ".")
    want = build(root)
    path = root / OUT
    if "--check" in sys.argv[1:]:
        if not path.is_file() or path.read_text() != want:
            print(f"FAIL {OUT} differs from what hack/gen-access-end.py makes of the charts: run it and commit")
            return 1
        print(f"{OUT} matches the charts")
        return 0
    path.write_text(want)
    print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
