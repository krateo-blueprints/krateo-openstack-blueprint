{{/*
mod_auth_openidc's two secrets come from Kubernetes Secrets, never from values.

Values reach the Composition CR, which anyone who can read that CR can read. A secret written into
the free-form Apache config (conf.wsgi_keystone, conf.security, conf.mpm_event) would sit there in
plaintext, so these helpers make that impossible rather than discouraged. The two secrets:

  OIDCClientSecret      oidc.clientSecretRef      env OIDC_CLIENT_SECRET
    The client's credential at the identity provider's token endpoint.
  OIDCCryptoPassphrase  oidc.cryptoPassphraseRef  env OIDC_CRYPTO_PASSPHRASE
    The key mod_auth_openidc encrypts its state and session cookies with. mod_auth_openidc 2.4.11
    refuses to start without it whenever OIDC is configured ("mandatory parameter
    'OIDCCryptoPassphrase' is not set"), and `apache2 -t` does not catch that, so a missing
    passphrase would crash-loop keystone-api instead of failing the render.

  keystone.oidc.refEnabled (dict "ref" <ref> "field" <values path>)
    "true" when the reference names a Secret and a key, "" when both are empty, and a render
    failure when only one is set: half a reference would silently configure nothing.

  keystone.oidc.refuseLiteralSecret
    Fails the render when
      - any free-form Apache config carries its own OIDCClientSecret or OIDCCryptoPassphrase,
        whatever the value: the only allowed directives are the ones the chart renders itself;
      - OIDC is configured (a clientSecretRef, or any OIDC* directive or `AuthType openid-connect`
        in the free-form config) but oidc.cryptoPassphraseRef is not set;
      - OIDC is configured, conf.keystone.auth.methods names a federated method or a
        remote_id_attribute is set, and keystone-api runs under uWSGI (conf.wsgi_keystone not set);
      - auth.methods names openid and the Apache config has no OIDC directive;
      - OIDC is configured and the Apache config serves Keystone through anything but the chart's own
        script, see keystone.wsgiScript.

  keystone.oidc.caBundleEnabled / keystone.oidc.ownedConfEnabled
    oidc.caBundleRef (kind ConfigMap|Secret, name, key) names the identity provider's CA
    certificate, for an IdP whose TLS is signed by a private CA. The chart mounts that object
    read-only at /etc/keystone/oidc-ca (a whole-volume mount, not subPath, so a rotated
    certificate reaches the pod) and renders `OIDCCABundlePath /etc/keystone/oidc-ca/<key>` in
    its own file, so mod_auth_openidc validates the IdP against it; TLS validation stays on.
    OIDCCABundlePath written into the free-form config is refused: the path and the mount must
    come from one place. ownedConfEnabled is true when the chart-owned file has any directive.

  keystone.apache
    "true" when keystone-api runs under Apache: conf.wsgi_keystone, the virtual host, is set. Without it Keystone
    runs under uWSGI, as upstream does since 2026.2, and the other Apache settings (conf.security, conf.software,
    conf.mpm_event, conf.wsgi_script) are not used. mod_auth_openidc is an Apache module, so OIDC needs it.

  keystone.oidc.configured
    "true" when OIDC is configured: a clientSecretRef, or any OIDC* directive or
    `AuthType openid-connect` in the free-form Apache config.

  keystone.oidc.requireRemoteIdAttribute
    Fails the render when OIDC is configured but conf.keystone.openid.remote_id_attribute is
    empty, or that of another federated method named in conf.keystone.auth.methods. Without it
    Keystone's validate_idp returns before comparing the token's issuer with the identity provider's
    remote_ids (keystone 2026.1, keystone/federation/utils.py; unchanged since 2025.1), so the
    IdP's remote_ids constrain nothing. Also fails when conf.keystone.federation.remote_id_attribute
    is set: Keystone falls back to it when the protocol group has none, and one setting must
    decide. Also fails when any group's value names a request header (HTTP_...) instead of the
    module's variable. The group is `openid` because the protocol id is `openid`, fixed by the websso paths
    (/v3/auth/OS-FEDERATION/identity_providers/keycloak/protocols/openid/websso); the
    FederationProtocol CR that registers it (openstack-keystone-operator-kog) has no
    remote_id_attribute field, so the keystone conf is its single source.

  keystone.oidc.secretsConf
    The chart-owned Apache file: one server-level directive per configured reference, each
    resolved by Apache from the process environment at startup. keystone-api.sh sources
    /etc/apache2/envvars, which only unsets HOME, then execs apache2, so env vars set from the
    Secrets reach the parser. Server-level mod_auth_openidc settings are inherited by every
    VirtualHost that does not set its own, and keystone.oidc.refuseLiteralSecret guarantees none
    does.

  keystone.oidc.reservedNames
    The start of every request variable that is reserved for the sign-in module, as a JSON list: HTTP_OIDC_, and the
    OIDCClaimPrefix of the Apache config as WSGI writes a header of that name. Fails the render when a prefix cannot be
    read, or would take a header that Keystone itself needs.

  keystone.wsgiScript
    wsgi.py, the one way into Keystone under Apache: conf.wsgi_script, then the chart's own lines, which wrap its
    `application`. The chart protects every federated sign-in address itself: at every address and for every method,
    Keystone receives the reserved names from the module only, in the module's own variables (OIDC-iss). The lines
    come after conf.wsgi_script, so a script from the order is wrapped too, and one that defines no `application` does
    not start.
*/}}

{{- define "keystone.apache" -}}
{{- if .Values.conf.wsgi_keystone -}}
true
{{- end -}}
{{- end -}}

{{- define "keystone.oidc.refEnabled" -}}
{{- $ref := .ref | default dict -}}
{{- $name := $ref.name | default "" | toString -}}
{{- $key := $ref.key | default "" | toString -}}
{{- if and $name $key -}}
true
{{- else if or $name $key -}}
{{- fail (printf "%s needs both name and key: one without the other configures nothing. See docs/configuration.md, keystone, oidc.clientSecretRef and oidc.cryptoPassphraseRef." .field) -}}
{{- end -}}
{{- end -}}

{{- define "keystone.oidc.clientSecretEnabled" -}}
{{- include "keystone.oidc.refEnabled" (dict "ref" ((.Values.oidc).clientSecretRef) "field" "oidc.clientSecretRef") -}}
{{- end -}}

{{- define "keystone.oidc.cryptoPassphraseEnabled" -}}
{{- include "keystone.oidc.refEnabled" (dict "ref" ((.Values.oidc).cryptoPassphraseRef) "field" "oidc.cryptoPassphraseRef") -}}
{{- end -}}

{{- define "keystone.oidc.caBundleEnabled" -}}
{{- $ref := (.Values.oidc).caBundleRef | default dict -}}
{{- if include "keystone.oidc.refEnabled" (dict "ref" $ref "field" "oidc.caBundleRef") -}}
{{- if not (has ($ref.kind | default "ConfigMap") (list "ConfigMap" "Secret")) -}}
{{- fail (printf "oidc.caBundleRef.kind is %q: it must be ConfigMap or Secret." ($ref.kind | toString)) -}}
{{- end -}}
true
{{- end -}}
{{- end -}}

{{- define "keystone.oidc.ownedConfEnabled" -}}
{{- if or (include "keystone.oidc.secretsEnabled" .) (include "keystone.oidc.caBundleEnabled" .) -}}
true
{{- end -}}
{{- end -}}

{{- define "keystone.oidc.secretsEnabled" -}}
{{- if or (include "keystone.oidc.clientSecretEnabled" .) (include "keystone.oidc.cryptoPassphraseEnabled" .) -}}
true
{{- end -}}
{{- end -}}

{{- define "keystone.oidc.configured" -}}
{{- $envAll := . -}}
{{- $configured := include "keystone.oidc.clientSecretEnabled" $envAll -}}
{{- range $field := list "wsgi_keystone" "security" "mpm_event" -}}
{{- $template := index $envAll.Values.conf $field -}}
{{- if and $template (regexMatch "(?im)^[ \\t]*(OIDC[A-Za-z]+|AuthType[ \\t]+\"?openid-connect\"?)([ \\t]|$)" (tpl (toString $template) $envAll)) -}}
{{- $configured = "true" -}}
{{- end -}}
{{- end -}}
{{- $configured -}}
{{- end -}}

{{- define "keystone.oidc.refuseLiteralSecret" -}}
{{- $envAll := . -}}
{{- range $field := list "wsgi_keystone" "security" "mpm_event" -}}
{{- $template := index $envAll.Values.conf $field -}}
{{- if $template -}}
{{- $rendered := tpl (toString $template) $envAll -}}
{{- range $directive := list "OIDCClientSecret" "OIDCCryptoPassphrase" -}}
{{- if regexMatch (printf "(?im)^[ \\t]*%s([ \\t]|$)" $directive) $rendered -}}
{{- fail (printf "conf.%s carries an %s directive: a secret in values is readable by anyone who can read the Composition CR. Remove it and set oidc.clientSecretRef / oidc.cryptoPassphraseRef (name, key) to a Secret instead; the chart then renders the directive itself. See docs/configuration.md, section \"Upgrading an install that already uses OIDC\"." $field $directive) -}}
{{- end -}}
{{- end -}}
{{- if regexMatch "(?im)^[ \\t]*OIDCCABundlePath([ \\t]|$)" $rendered -}}
{{- fail (printf "conf.%s carries an OIDCCABundlePath directive: set oidc.caBundleRef (kind, name, key) to the ConfigMap or Secret holding the identity provider's CA certificate instead; the chart mounts it and renders the directive itself, so the path and the mount cannot disagree." $field) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- /* The opposite half: a reference set while OIDC is not configured. ownedConfEnabled renders
       oidc-secrets.conf for any reference, and its directives are mod_auth_openidc's; Apache
       refuses an unknown directive at start-up, so keystone-api would crash-loop on an image
       without the module, the umbrella's default included (measured, #237). clientSecretRef alone
       counts as configured, so the passphrase refusal below already covers it. */ -}}
{{- if not (include "keystone.oidc.configured" $envAll) -}}
{{- range $ref := list (list "oidc.cryptoPassphraseRef" "keystone.oidc.cryptoPassphraseEnabled" "OIDCCryptoPassphrase") (list "oidc.caBundleRef" "keystone.oidc.caBundleEnabled" "OIDCCABundlePath") -}}
{{- if include (index $ref 1) $envAll -}}
{{- fail (printf "%s is set but OIDC is not configured (no oidc.clientSecretRef and no OIDC directive in the Apache config): the chart would render %s, a mod_auth_openidc directive, and Apache refuses it unless that module is loaded, so keystone-api would crash-loop. Configure OIDC (the Apache OIDC block, auth.methods and an image that ships mod_auth_openidc), or remove %s." (index $ref 0) (index $ref 2) (index $ref 0)) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- if and (include "keystone.oidc.configured" $envAll) (not (include "keystone.apache" $envAll)) -}}
{{- fail "OIDC is configured (oidc.clientSecretRef, or OIDC directives in conf.security or conf.mpm_event) but conf.wsgi_keystone is not set: keystone-api then runs under uWSGI, which has no mod_auth_openidc, and every sign-in through the identity provider would fail. Set conf.wsgi_keystone to the Apache virtual host with the OIDC directives. See docs/configuration.md, keystone, \"Federation\"." -}}
{{- end -}}
{{- /* The same for the settings in Keystone's own configuration. A federated sign-in takes the user's claims from the
       request's variables, so it is only right behind the module that sets them. Unset auth.methods pass: nobody asked. */ -}}
{{- $ks := $envAll.Values.conf.keystone | default dict -}}
{{- $federated := list -}}
{{- range $m := splitList "," (($ks.auth | default dict).methods | default "" | toString) -}}
{{- if has (toString $m | trim) (list "openid" "mapped" "saml2" "x509") -}}{{- $federated = append $federated (toString $m | trim) -}}{{- end -}}
{{- end -}}
{{- if not (include "keystone.apache" $envAll) -}}
{{- if $federated -}}
{{- fail (printf "conf.keystone.auth.methods names %s, a sign-in through an identity provider, but conf.wsgi_keystone is not set: it needs Keystone under Apache with the provider's module. Set conf.wsgi_keystone to the Apache virtual host with the OIDC directives, or remove %s from the list. See docs/configuration.md, keystone." (join ", " $federated) (join ", " $federated)) -}}
{{- end -}}
{{- range $group, $options := $ks -}}
{{- if kindIs "map" $options -}}
{{- if $options.remote_id_attribute -}}
{{- fail (printf "conf.keystone.%s.remote_id_attribute is set, but conf.wsgi_keystone is not set: a sign-in through an identity provider needs Keystone under Apache with the provider's module. Set conf.wsgi_keystone to the Apache virtual host with the OIDC directives, or remove remote_id_attribute. See docs/configuration.md, keystone." $group) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- else if and (has "openid" $federated) (not (include "keystone.oidc.configured" $envAll)) -}}
{{- fail "conf.keystone.auth.methods names openid, but conf.wsgi_keystone holds no OIDC directive: nothing would check a sign-in through the identity provider. Add the OIDC directives to conf.wsgi_keystone, or remove openid from the list. See docs/configuration.md, keystone." -}}
{{- end -}}
{{- if and (include "keystone.apache" $envAll) (or $federated (include "keystone.oidc.configured" $envAll)) -}}
{{- $script := "/var/www/cgi-bin/keystone/wsgi.py" -}}
{{- range $line := splitList "\n" (include "keystone.oidc.apacheText" $envAll) -}}
{{- $line = trim $line -}}
{{- $own := regexMatch (printf "(?i)^WSGIScriptAlias(Match)?[ \\t]+(\"[^\"]*\"|[^ \\t\"]+)[ \\t]+(%s|\"%s\")([ \\t]+(process|application)-group=[^ \\t]+)*$" (regexQuoteMeta $script) (regexQuoteMeta $script)) $line -}}
{{- if and (not $own) (regexMatch "(?i)^\"?(WSGIScriptAlias(Match)?|WSGICallableObject|WSGIDispatchScript|WSGIHandlerScript|Include(Optional)?|(Set|Add)Handler\"?[ \\t].*wsgi-script.*)\"?([ \\t]|$)" $line) -}}
{{- fail (printf "The Apache config (conf.wsgi_keystone, conf.security, conf.mpm_event) has the line %q. With sign-in through an identity provider Keystone is served by the chart's own script only, and the whole config stands in these fields: write `WSGIScriptAlias / %s`, change what it loads in conf.wsgi_script, and leave out WSGICallableObject, WSGIDispatchScript, WSGIHandlerScript and Include. See docs/configuration.md, keystone." $line $script) -}}
{{- end -}}
{{- if and (regexMatch "(?i)^\"?OIDCPassClaimsAs\"?([ \\t]|$)" $line) (not (regexMatch "(?i)^\"?OIDCPassClaimsAs\"?[ \\t]+[\"']?(both|environment)[\"']?([ \\t]|$)" $line)) -}}
{{- fail (printf "The Apache config (conf.wsgi_keystone, conf.security, conf.mpm_event) has the line %q: Keystone reads what the sign-in module has checked from the module's variables, so without them every sign-in fails. Write OIDCPassClaimsAs both (the module's default) or environment, or leave the line out. See docs/configuration.md, keystone." $line) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- if and (include "keystone.oidc.configured" $envAll) (not (include "keystone.oidc.cryptoPassphraseEnabled" $envAll)) -}}
{{- fail "OIDC is configured (oidc.clientSecretRef, or OIDC directives in the Apache config) but oidc.cryptoPassphraseRef is not set: mod_auth_openidc refuses to start without OIDCCryptoPassphrase, so keystone-api would crash-loop. Set oidc.cryptoPassphraseRef (name, key) to a Secret. See docs/configuration.md, section \"Upgrading an install that already uses OIDC\"." -}}
{{- end -}}
{{- end -}}

{{- define "keystone.oidc.requireRemoteIdAttribute" -}}
{{- $envAll := . -}}
{{- $ks := $envAll.Values.conf.keystone | default dict -}}
{{- if (($ks.federation | default dict).remote_id_attribute) -}}
{{- fail "conf.keystone.federation.remote_id_attribute is set: Keystone reads it only when the protocol's own group has none, so two places would decide which identity provider a token came from. Set conf.keystone.openid.remote_id_attribute instead and remove this one. See docs/configuration.md, section \"Upgrading an install that already uses OIDC\"." -}}
{{- end -}}
{{- range $group, $options := $ks -}}
{{- if kindIs "map" $options -}}
{{- if regexMatch "(?i)^[\\s\\[\"']*HTTP_" ($options.remote_id_attribute | default "" | toString) -}}
{{- fail (printf "conf.keystone.%s.remote_id_attribute is %v: names that begin with HTTP_ are request headers. Set it to the variable in which the sign-in module itself gives the issuer, OIDC-iss with OIDCClaimPrefix \"OIDC-\", and write the remote types of the mapping the same way. See docs/configuration.md, section \"Upgrading an install that already uses OIDC\"." $group $options.remote_id_attribute) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- if and (include "keystone.oidc.configured" $envAll) (not (($ks.openid | default dict).remote_id_attribute)) -}}
{{- fail "OIDC is configured (oidc.clientSecretRef, or OIDC directives in the Apache config) but conf.keystone.openid.remote_id_attribute is not set: Keystone then skips checking the token's issuer against the identity provider's remote_ids (keystone.federation.utils.validate_idp returns early), so remote_ids bind nothing. Set it to the request variable that carries the issuer, OIDC-iss with OIDCClaimPrefix \"OIDC-\". See docs/configuration.md, section \"Upgrading an install that already uses OIDC\"." -}}
{{- end -}}
{{- if include "keystone.oidc.configured" $envAll -}}
{{- range $m := splitList "," (($ks.auth | default dict).methods | default "" | toString) -}}
{{- $m = trim $m -}}
{{- if and (has $m (list "mapped" "saml2" "x509")) (not ((index $ks $m | default dict).remote_id_attribute)) -}}
{{- fail (printf "conf.keystone.auth.methods names %s, but conf.keystone.%s.remote_id_attribute is not set: Keystone compares the issuer for that method only when it is. Set it to the variable in which the sign-in module gives the issuer, or remove %s from the list. See docs/configuration.md, section \"Upgrading an install that already uses OIDC\"." $m $m $m) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{- define "keystone.oidc.reservedNames" -}}
{{- $names := list "HTTP_OIDC_" -}}
{{- $needed := list "HTTP_HOST" "HTTP_X_AUTH_TOKEN" "HTTP_X_SUBJECT_TOKEN" "HTTP_X_FORWARDED_PROTO" "HTTP_X_FORWARDED_FOR" "HTTP_FORWARDED" "HTTP_OPENSTACK_IDENTITY_ACCESS_RULES" "HTTP_AUTHORIZATION" "HTTP_ACCEPT" "HTTP_CONTENT_TYPE" "HTTP_COOKIE" "HTTP_ORIGIN" "HTTP_REFERER" "HTTP_USER_AGENT" -}}
{{- range $line := splitList "\n" (include "keystone.oidc.apacheText" .) -}}
{{- if regexMatch "(?i)OIDCClaimPrefix" $line -}}
{{- $prefix := regexReplaceAll "(?i)^[ \\t]*OIDCClaimPrefix([ \\t]+|$)" $line "" | trim -}}
{{- if not (regexMatch "^([A-Za-z0-9_-]+|\"[A-Za-z0-9_-]+\")$" $prefix) -}}
{{- fail (printf "The Apache config has the line %q: write OIDCClaimPrefix with a prefix of letters, digits, - and _, in double quotes or none, such as OIDCClaimPrefix \"OIDC-\". The chart reserves the names that begin with it for the sign-in module. See docs/configuration.md, keystone." (trim $line)) -}}
{{- end -}}
{{- $name := printf "HTTP_%s" (trimAll "\"" $prefix | upper | replace "-" "_") -}}
{{- range $n := $needed -}}
{{- if or (hasPrefix $name $n) (hasPrefix "HTTP_HTTP_" $name) -}}
{{- fail (printf "OIDCClaimPrefix %s in the Apache config: the chart reserves the names that begin with it for the sign-in module, and Keystone needs a header among them. Use OIDCClaimPrefix \"OIDC-\". See docs/configuration.md, keystone." $prefix) -}}
{{- end -}}
{{- end -}}
{{- $names = append $names $name -}}
{{- end -}}
{{- end -}}
{{- uniq $names | toJson -}}
{{- end -}}

{{- define "keystone.wsgiScript" -}}
# conf.wsgi_script, and after it the keystone chart's own lines.
{{ tpl (.Values.conf.wsgi_script | default "" | toString) . }}

# Rendered by the keystone chart. These names are reserved for the sign-in module, which gives Keystone what it has
# checked in variables of its own. Every request passes here, whatever its address or method.
class ReservedNames(object):

    def __init__(self, app, names):
        self.app = app
        self.names = tuple(names)

    def __call__(self, environ, start_response):
        for name in list(environ):
            if name.upper().replace('-', '_').startswith(self.names):
                del environ[name]
        return self.app(environ, start_response)


application = ReservedNames(application, {{ include "keystone.oidc.reservedNames" . }})
{{ end -}}

{{- /* The Apache config from values, rendered, as Apache reads it: continued lines joined, then without comments. */ -}}
{{- define "keystone.oidc.apacheText" -}}
{{- $envAll := . -}}
{{- range $field := list "wsgi_keystone" "security" "mpm_event" -}}
{{- with index $envAll.Values.conf $field }}
{{ regexReplaceAll "(?m)^[ \\t]*#.*$" (regexReplaceAll "\\\\\\r?\\n" (tpl (toString .) $envAll) "") "" }}
{{ end -}}
{{- end -}}
{{- end -}}

{{- define "keystone.oidc.secretsConf" -}}
# Rendered by the keystone chart from oidc.clientSecretRef and oidc.cryptoPassphraseRef. Each value
# is an env var that keystone-api reads from a Secret; no secret is ever written here.
{{- if include "keystone.oidc.clientSecretEnabled" . }}
OIDCClientSecret ${OIDC_CLIENT_SECRET}
{{- end }}
{{- if include "keystone.oidc.cryptoPassphraseEnabled" . }}
OIDCCryptoPassphrase ${OIDC_CRYPTO_PASSPHRASE}
{{- end }}
{{- if include "keystone.oidc.caBundleEnabled" . }}
# The identity provider's CA certificate, from oidc.caBundleRef, mounted read-only by the chart.
OIDCCABundlePath /etc/keystone/oidc-ca/{{ .Values.oidc.caBundleRef.key }}
{{- end }}
{{ end -}}
