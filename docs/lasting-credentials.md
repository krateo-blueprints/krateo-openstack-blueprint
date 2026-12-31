---
type: Configuration
title: krateo-openstack-blueprint — lasting credentials
description: Which OpenStack credentials a person who signs in through an identity provider can create, what each one opens, and how an administrator withdraws them when the person leaves.
resource: oci://ghcr.io/krateo-blueprints/charts/openstack
tags:
  - openstack
  - keystone
  - oidc
  - security
---

# Lasting credentials

A sign-in through an identity provider gives a person a Keystone token, which ends after `conf.keystone.token.expiration`
seconds (43200, 12 hours, in this chart). With that token the person can create credentials that do not end with it. This
page lists them and says how to withdraw them.

Keystone hears from the identity provider only when somebody signs in. **Disabling a person at the identity provider, or
taking them out of the group, stops new sign-ins and nothing else.** Their Keystone account stays enabled with its last role
assignments, and what they created keeps working until an administrator acts in OpenStack.

## When a person leaves

1. Stop the sign-in at the identity provider: disable the person or take them out of the group.
2. Disable their Keystone account, as an administrator:

   ```sh
   openstack user list --domain <domain of the federated users>
   openstack user set --disable <user id>
   ```

   This refuses their tokens, application credentials, EC2 credentials and trusts at once, and signed Heat addresses stop
   working too.
3. Look after the two things Keystone does not control: the SSH keys on their servers and the secrets they stored in
   Barbican (see the table).

Disable the account rather than only deleting it or removing its role:

- A **deleted** account loses its Keystone credentials for good. If the person can still sign in, Keystone creates the
  account again with the same id, and the Nova key pairs kept under that id are theirs again. A service may accept a token it
  has already checked for a few more minutes.
- A **removed role** comes back at the person's next sign-in, and with it every credential they created.
- A **disabled** account stays disabled when the person signs in again. Enabling it makes the credentials work again, so
  delete them first if they should not come back.

Disabling or deleting the identity provider in Keystone stops sign-ins through it. It does not withdraw EC2 credentials,
application credentials or signed Heat addresses.

## The credentials

"A member" is a person with the role `member` in a project, as sign-in usually gives.

| Credential | Can a member create it? | What it opens | How it is withdrawn |
|---|---|---|---|
| Application credential | Yes | A Keystone token for the project, only while `application_credential` is among `conf.keystone.auth.methods`. Keystone's own default includes it; a list such as `password,token,openid` leaves it out, and then nobody can sign in with one. | Disable the account, or `openstack application credential delete <id>`. |
| EC2 credential (access key and secret) | Yes, with `openstack ec2 credentials create` or `POST /v3/credentials` | Nothing by itself: only an administrator or a service may exchange it for a token (`/v3/ec2tokens`, `/v3/s3tokens`). Heat's CloudFormation API does that, so the key works there. The Swift chart's proxy pipeline has no S3 filter, so it is not an S3 key in this blueprint's defaults. | Disable the account, or `openstack credential delete <id>`; `openstack credential list --user <user id>` finds them. |
| Trust | Yes | The account it was given to can act in the project in the person's name. Heat creates one for each stack. | Disable the account. A trust also stops when the person loses one of the roles it passes on. |
| Signed Heat address (`alarm_url` of a scaling policy) | Yes, through a stack | Whoever has the address can trigger that one action without signing in. It has no end date. | Disable the account, or delete the stack. |
| Nova key pair | Yes | An SSH login on the servers started with it. Nova keeps the public key only; the login is between the SSH client and the server. | Remove the key inside each server (`~/.ssh/authorized_keys`) or replace the server. `openstack keypair delete --user <user id> <name>` only stops it from being used for new servers. |
| Barbican secret | Only with the role `creator` in addition; `member` alone is refused by Barbican's default rules | It is stored data, not a sign-in. Other accounts with access to the project's secrets can still read it. | Delete the secret, and change the password or key it holds if the person knew it. |
| One-time-password seed (credential of type `totp`) | Yes | Nothing while `totp` is not among `conf.keystone.auth.methods`; it is not by default. | `openstack credential delete <id>`. |
| Swift temporary address | No | The Swift chart's proxy pipeline has no `tempurl` filter. | Nothing to withdraw. An added `tempurl` filter brings keys that belong to the Swift account, not to a person. |

An application credential cannot create another application credential, an EC2 credential or a trust. It can create a Nova
key pair.

## Refusing their creation

Rules in the Keystone component's `conf.policy` keep people without the administrator role from creating these credentials:

```yaml
spec:
  componentValues:
    keystone:
      conf:
        policy:
          "identity:create_application_credential": "rule:admin_required and user_id:%(user_id)s"
          "identity:ec2_create_credential": "rule:admin_required"
          "identity:create_credential": "rule:admin_required"
          "identity:update_credential": "rule:admin_required"
```

- They apply to every account without the administrator role, not only to people who sign in through the provider.
- They change creation only. Credentials that exist keep working until they are deleted or their owner is disabled.
- `identity:update_credential` is in the list because an update can turn a credential of another type into an EC2 credential.
- Heat stacks, including scaling policies, still work with these four rules.
- `identity:create_trust` is not in the list: Heat makes a trust in the person's name for every stack. An install without
  Heat, or another service that uses trusts, can set it to `"!"`, which refuses it to everybody.

## Roles that follow the identity provider

Give the Keystone mapping `schema_version: "3.0"`, and name the domain of each project in it. With it, a sign-in also takes
away project roles that the mapping no longer gives. With an older version a sign-in only adds roles. In both cases the
change happens at the next successful sign-in; a person whom the mapping refuses keeps the roles of their last one.

## How this was checked

On 2026-12-31, with blueprint 0.3.88 (Keystone 2026.1) on a kind cluster and Keycloak as the identity provider: each
credential above except the Swift address was created by a member who had signed in through Keycloak, used, and used again
after each kind of removal. The one-time-password seed was created but not tried as a sign-in, and an application credential
was tried with the provider disabled in Keystone, not deleted. The Swift rows, and the advice on `identity:create_trust`, come
from reading the chart and the upstream source.
