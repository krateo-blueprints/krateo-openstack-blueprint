#!/usr/bin/env python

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

import argparse
import base64
import errno
import grp
import json
import logging
import os
import pwd
import re
import subprocess  #nosec
import sys
import time

import requests

FERNET_DIR = os.environ['KEYSTONE_KEYS_REPOSITORY']
KEYSTONE_USER = os.environ['KEYSTONE_USER']
KEYSTONE_GROUP = os.environ['KEYSTONE_GROUP']
NAMESPACE = os.environ['KUBERNETES_NAMESPACE']

# k8s connection data
KUBE_HOST = None
KUBE_CERT = '/var/run/secrets/kubernetes.io/serviceaccount/ca.crt'
KUBE_TOKEN = None

# On the credential keys' Secret from the moment it holds new keys until every stored credential is encrypted with them.
MIGRATE_PENDING = 'openstack.krateo.io/credential-migrate-pending'
# When the last rotation of the credential keys was finished, in seconds since 1970.
ROTATED_AT = 'openstack.krateo.io/credential-rotated-at'

LOG_DATEFMT = "%Y-%m-%d %H:%M:%S"
LOG_FORMAT = "%(asctime)s.%(msecs)03d - %(levelname)s - %(message)s"
logging.basicConfig(format=LOG_FORMAT, datefmt=LOG_DATEFMT)
LOG = logging.getLogger(__name__)
LOG.setLevel(logging.INFO)


def read_kube_config():
    global KUBE_HOST, KUBE_TOKEN
    KUBE_HOST = "https://%s:%s" % ('kubernetes.default',
                                   os.environ['KUBERNETES_SERVICE_PORT'])
    with open('/var/run/secrets/kubernetes.io/serviceaccount/token', 'r') as f:
        KUBE_TOKEN = f.read()

def create_secret(name, annotations=None):
    """Create an empty Secret for setup to fill.

    Krateo blueprint change (#61, #74): the chart renders the Secret only once it holds keys, so that no
    reconcile can empty it. Setup creates it, and Helm keeps it.
    """
    url = '%s/api/v1/namespaces/%s/secrets' % (KUBE_HOST, NAMESPACE)
    metadata = {
        "name": name,
        "namespace": NAMESPACE,
        "annotations": {"helm.sh/resource-policy": "keep"}
    }
    if annotations and isinstance(annotations, dict):
        metadata["annotations"].update(annotations)

    payload = {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": metadata,
        "type": "Opaque",
        "data": {}
    }
    resp = requests.post(url,
                         json=payload,
                         headers={'Authorization': 'Bearer %s' % KUBE_TOKEN},
                         verify=KUBE_CERT)
    if resp.status_code == 409:
        # Another setup Job, or a render, created it meanwhile. It exists, which is all this needs.
        LOG.info('Secret %s already exists.', name)
        return True
    if resp.status_code not in (200, 201):
        LOG.error('Cannot create secret %s. Status: %s', name, resp.status_code)
        LOG.error(resp.text)
        return False
    LOG.info('Secret %s successfully created.', name)
    return True

def ensure_secret_exist(name, annotations=None):
    if not get_secret_definition(name):
        return create_secret(name, annotations)
    return True

def get_secret_definition(name):
    url = '%s/api/v1/namespaces/%s/secrets/%s' % (KUBE_HOST, NAMESPACE, name)
    resp = requests.get(url,
                        headers={'Authorization': 'Bearer %s' % KUBE_TOKEN},
                        verify=KUBE_CERT)
    if resp.status_code != 200:
        LOG.error('Cannot get secret %s.', name)
        LOG.error(resp.text)
        return None
    return resp.json()


def update_secret(name, secret):
    url = '%s/api/v1/namespaces/%s/secrets/%s' % (KUBE_HOST, NAMESPACE, name)
    resp = requests.put(url,
                        json=secret,
                        headers={'Authorization': 'Bearer %s' % KUBE_TOKEN},
                        verify=KUBE_CERT)
    if resp.status_code != 200:
        LOG.error('Cannot update secret %s.', name)
        LOG.error(resp.text)
        return False
    return True


def read_from_files():
    keys = [name for name in os.listdir(FERNET_DIR) if os.path.isfile(FERNET_DIR + name)
            and re.match(r"^\d+$", name)]
    data = {}
    for key in keys:
        with open(FERNET_DIR + key, 'r') as f:
            data[key] = f.read()
    if len(list(keys)):
        LOG.debug("Keys read from files: %s", keys)
    else:
        LOG.warning("No keys were read from files.")
    return data


def get_keys_data():
    keys = read_from_files()
    return dict([(key, base64.b64encode(value.encode()).decode())
                for (key, value) in keys.items()])


def write_to_files(data):
    if not os.path.exists(os.path.dirname(FERNET_DIR)):
        try:
            os.makedirs(os.path.dirname(FERNET_DIR))
        except OSError as exc: # Guard against race condition
            if exc.errno != errno.EEXIST:
                raise
        uid = pwd.getpwnam(KEYSTONE_USER).pw_uid
        gid = grp.getgrnam(KEYSTONE_GROUP).gr_gid
        os.chown(FERNET_DIR, uid, gid)

    # The directory outlives a container restart: keys left by a failed attempt must not count.
    for name in os.listdir(FERNET_DIR):
        if re.match(r"^\d+$", name):
            os.remove(FERNET_DIR + name)

    for (key, value) in data.items():
        with open(FERNET_DIR + key, 'w') as f:
            decoded_value = base64.b64decode(value).decode()
            f.write(decoded_value)
            LOG.debug("Key %s: %s", key, decoded_value)
    LOG.info("%s keys were written", len(data))


def execute_command(cmd):
    LOG.info("Executing 'keystone-manage %s --keystone-user=%s "
             "--keystone-group=%s' command.",
             cmd, KEYSTONE_USER, KEYSTONE_GROUP)
    code = subprocess.call(['keystone-manage', cmd,  #nosec
                            '--keystone-user=%s' % KEYSTONE_USER,
                            '--keystone-group=%s' % KEYSTONE_GROUP])
    if code != 0:
        LOG.error("'keystone-manage %s' failed with exit code %s.", cmd, code)
        sys.exit(1)


def primary_key(data):
    """The number of the key that encrypts: the highest one. -1 without any."""
    return max((int(key) for key in data if re.match(r"^\d+$", key)), default=-1)


def rotate_keys(command, secret):
    """Rotate a copy of the Secret's keys and return the new set. The Secret itself is not touched."""
    write_to_files(secret['data'])
    execute_command(command)
    data = get_keys_data()
    # keystone-manage exits 0 without rotating when it cannot write to the key directory.
    if primary_key(data) <= primary_key(secret['data']):
        LOG.error("'keystone-manage %s' made no new primary key.", command)
        sys.exit(1)
    return data


def rotate_credential_keys(name, secret):
    """Rotate the keys that encrypt stored credentials, and re-encrypt the credentials with the new one.

    Krateo blueprint change. Keystone keeps three keys, so a rotation drops the oldest. A credential still encrypted
    with that one can never be read again. Hence the order: bring every credential to the current key, rotate, hand
    the keys to the API pods, wait until they have them, bring every credential to the new key. A round that stopped
    after the keys were handed out is finished by the next attempt, which does not rotate again: the API pods may still
    be writing with the key that a second rotation would drop. For the same reason a new round is refused soon after
    a finished one.
    """
    expected = None
    annotations = secret['metadata'].get('annotations') or {}
    secret['metadata']['annotations'] = annotations
    if MIGRATE_PENDING in annotations:
        LOG.info('The last rotation was not finished. Finishing it, without a new one.')
    else:
        interval = int(os.getenv('KEYSTONE_CREDENTIAL_MIN_INTERVAL', "3600"))
        rotated_at = annotations.get(ROTATED_AT, '')
        if rotated_at.isdigit() and 0 <= time.time() - int(rotated_at) < interval:
            LOG.error('A rotation was completed %d seconds ago, so the keys are in order and nothing was changed. Another '
                      'one is refused for %d seconds (jobs.credential_rotate.min_interval).',
                      time.time() - int(rotated_at), interval)
            sys.exit(1)
        write_to_files(secret['data'])
        execute_command('credential_migrate')
        secret['data'] = rotate_keys('credential_rotate', secret)
        expected = secret['data']
        annotations[MIGRATE_PENDING] = 'true'
        if not update_secret(name, secret):
            sys.exit(1)
        LOG.info("%s keys have been placed to secret '%s'", len(expected), name)

    migrate_wait = int(os.getenv('KEYSTONE_CREDENTIAL_MIGRATE_WAIT', "60"))
    LOG.info("Waiting %d seconds for the API pods to have the keys.", migrate_wait)
    time.sleep(migrate_wait)

    # Read the Secret again: the credentials must be encrypted with what the API pods have.
    secret = get_secret_definition(name)
    if not secret or not secret.get('data'):
        LOG.error("Secret '%s' has no keys any more.", name)
        sys.exit(1)
    write_to_files(secret['data'])
    execute_command('credential_migrate')
    annotations = secret['metadata'].get('annotations') or {}
    secret['metadata']['annotations'] = annotations
    annotations.pop(MIGRATE_PENDING, None)
    if expected is None or secret['data'] == expected:
        annotations[ROTATED_AT] = str(int(time.time()))
    if not update_secret(name, secret):
        # A second run may have finished this round meanwhile. Failing here would make the next attempt rotate again.
        now = get_secret_definition(name)
        if not now or MIGRATE_PENDING in (now['metadata'].get('annotations') or {}):
            sys.exit(1)
        LOG.info('Another run has finished this rotation.')
    if expected is not None and secret['data'] != expected:
        LOG.error("Something else changed secret '%s' meanwhile. No credential is lost, but the keys have to be "
                  "rotated again.", name)
        sys.exit(1)
    LOG.info('Credential keys rotation has been completed')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('command', choices=['fernet_setup', 'fernet_rotate',
                                            'credential_setup',
                                            'credential_rotate'])
    args = parser.parse_args()

    is_credential = args.command.startswith('credential')

    SECRET_NAME = ('keystone-credential-keys' if is_credential else
                   'keystone-fernet-keys')

    read_kube_config()

    if args.command.endswith('setup'):
        annotations_raw = os.getenv("CUSTOM_SECRET_ANNOTATIONS")
        annotations = json.loads(annotations_raw) if annotations_raw else {}
        if not ensure_secret_exist(SECRET_NAME, annotations=annotations):
            LOG.error("Wasn't able to create secret %s", SECRET_NAME)
            sys.exit(1)

    secret = get_secret_definition(SECRET_NAME)
    if not secret:
        # A rotate has nothing to rotate if setup never ran. Creating an empty
        # Secret here would silently turn that into a no-op.
        LOG.error("Secret '%s' does not exist.", SECRET_NAME)
        sys.exit(1)

    if args.command in ('fernet_rotate', 'credential_rotate'):
        if not secret.get('data'):
            LOG.error("Secret '%s' has no keys to rotate.", SECRET_NAME)
            sys.exit(1)
        LOG.info("Copying existing %s keys from secret '%s' to %s.",
                 'credential' if is_credential else 'fernet', SECRET_NAME,
                 FERNET_DIR)

    if args.command == 'credential_rotate':
        rotate_credential_keys(SECRET_NAME, secret)
        return

    if args.command in ('credential_setup', 'fernet_setup'):
        if secret.get('data', False):
            LOG.info('Keys already exist, skipping setup...')
            sys.exit(0)

    if args.command == 'fernet_rotate':
        updated_keys = rotate_keys(args.command, secret)
    else:
        execute_command(args.command)
        updated_keys = get_keys_data()
        if not updated_keys:
            LOG.error("'keystone-manage %s' made no keys.", args.command)
            sys.exit(1)

    LOG.info("Updating data for '%s' secret.", SECRET_NAME)
    secret['data'] = updated_keys
    if not update_secret(SECRET_NAME, secret):
        sys.exit(1)
    LOG.info("%s fernet keys have been placed to secret '%s'",
             len(updated_keys), SECRET_NAME)
    LOG.debug("Placed keys: %s", updated_keys)
    LOG.info("%s keys %s has been completed",
             "Credential" if is_credential else 'Fernet',
             "rotation" if args.command.endswith('_rotate') else "generation")

if __name__ == "__main__":
    main()
