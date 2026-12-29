"""signin.LoggingKeystoneBackend, with openstack_auth faked: a failed sign-in logs one WARNING with the
flow and the chain of causes and re-raises the same exception; a successful one logs nothing; secrets
never reach the log. The fake raises the way openstack_auth does (plugin.base.list_domains raises its
own exception from inside `except`), so the cause arrives only as __context__."""
import logging
import sys
import types
import unittest


def _fake_openstack_auth():
    if "openstack_auth.backend" in sys.modules and hasattr(sys.modules["openstack_auth.backend"], "FAKE"):
        return sys.modules["openstack_auth.backend"], sys.modules["openstack_auth.exceptions"]
    pkg = types.ModuleType("openstack_auth")
    exc = types.ModuleType("openstack_auth.exceptions")
    be = types.ModuleType("openstack_auth.backend")

    class KeystoneAuthException(Exception):
        pass

    class KeystoneRetrieveDomainsException(KeystoneAuthException):
        pass

    class KeystoneNoProjectsException(KeystoneAuthException):
        pass

    exc.KeystoneAuthException = KeystoneAuthException
    exc.KeystoneRetrieveDomainsException = KeystoneRetrieveDomainsException
    exc.KeystoneNoProjectsException = KeystoneNoProjectsException

    class KeystoneBackend(object):
        behaviour = None   # set by each test: a callable(request, **kwargs)

        def authenticate(self, request, auth_url=None, **kwargs):
            return type(self).behaviour(request, auth_url=auth_url, **kwargs)

    be.KeystoneBackend = KeystoneBackend
    be.FAKE = True
    pkg.backend, pkg.exceptions = be, exc
    sys.modules.update({"openstack_auth": pkg, "openstack_auth.exceptions": exc, "openstack_auth.backend": be})
    return be, exc


BE, EXC = _fake_openstack_auth()
from krateo_home import signin  # noqa: E402

TOKEN = "gAAAAABnZ" + "x" * 150   # Fernet-shaped
PASSWORD = "not-a-real-password-7f"
USER = "member-person"


class ConnectFailure(Exception):
    """keystoneauth1.exceptions.ConnectFailure, as its message reads for a reused connection the other side closed."""


def drops_domains_request(request, **kwargs):
    try:
        raise ConnectFailure("Unable to establish connection to http://keystone-api.openstack.svc.cluster.local:5000"
                             "/v3/auth/domains: ('Connection aborted.', RemoteDisconnected('Remote end closed "
                             "connection without response'))")
    except ConnectFailure:
        raise EXC.KeystoneRetrieveDomainsException("Unable to retrieve authorized domains.")


class Signin(unittest.TestCase):
    def setUp(self):
        self.backend = signin.LoggingKeystoneBackend()

    def run_auth(self, behaviour, **kwargs):
        BE.KeystoneBackend.behaviour = staticmethod(behaviour)
        with self.assertLogs(signin.LOG.name, level="DEBUG") as cm:
            signin.LOG.debug("start")   # assertLogs needs one record; this one is ignored below
            try:
                result, raised = self.backend.authenticate(object(), auth_url="http://k/v3", **kwargs), None
            except Exception as e:   # noqa: BLE001
                result, raised = None, e
        return result, raised, [r for r in cm.records if r.getMessage() != "start"]

    def test_success_logs_nothing_and_returns_the_user(self):
        user = object()
        result, raised, records = self.run_auth(lambda request, **kw: user, token=TOKEN)
        self.assertIs(result, user)
        self.assertIsNone(raised)
        self.assertEqual(records, [])

    def test_a_dropped_domains_request_is_logged_with_its_cause_and_reraised(self):
        result, raised, records = self.run_auth(drops_domains_request, token=TOKEN)
        self.assertIsInstance(raised, EXC.KeystoneRetrieveDomainsException)
        self.assertEqual(len(records), 1)
        r = records[0]
        self.assertEqual(r.levelno, logging.WARNING)
        line = r.getMessage()
        self.assertIn("sign-in failed (websso)", line)
        self.assertIn("KeystoneRetrieveDomainsException: Unable to retrieve authorized domains.", line)
        self.assertIn("<- ConnectFailure: Unable to establish connection to http://keystone-api", line)
        self.assertIn("RemoteDisconnected('Remote end closed connection without response')", line)

    def test_the_same_exception_object_is_raised(self):
        seen = []

        def fails(request, **kw):
            e = EXC.KeystoneNoProjectsException("You are not authorized for any projects or domains.")
            seen.append(e)
            raise e
        _, raised, records = self.run_auth(fails, token=TOKEN)
        self.assertIs(raised, seen[0])
        self.assertEqual(len(records), 1)
        self.assertIn("KeystoneNoProjectsException: You are not authorized for any projects or domains.",
                      records[0].getMessage())

    def test_no_token_password_or_user_name_reaches_the_log(self):
        def fails_naming_them(request, **kw):
            raise EXC.KeystoneAuthException("refused token %s" % TOKEN)
        _, raised, records = self.run_auth(fails_naming_them, username=USER, password=PASSWORD)
        self.assertIsNotNone(raised)
        line = records[0].getMessage()
        self.assertIn("sign-in failed (password)", line)
        self.assertNotIn(TOKEN, line)
        self.assertNotIn(TOKEN[:32], line)
        self.assertIn("<redacted>", line)
        # The backend logs the exception, never its own arguments.
        self.assertNotIn(USER, line)
        self.assertNotIn(PASSWORD, line)

    def test_other_exceptions_pass_without_a_log(self):
        def breaks(request, **kw):
            raise ValueError("not a sign-in failure")
        _, raised, records = self.run_auth(breaks, token=TOKEN)
        self.assertIsInstance(raised, ValueError)
        self.assertEqual(records, [])

    def test_a_cyclic_or_long_chain_ends(self):
        a, b = EXC.KeystoneAuthException("a"), Exception("b")
        a.__context__, b.__context__ = b, a
        self.assertEqual(signin.describe(a), "KeystoneAuthException: a <- Exception: b")
        head = e = EXC.KeystoneAuthException("0")
        for i in range(1, 20):
            nxt = Exception(str(i))
            e.__context__ = nxt
            e = nxt
        self.assertEqual(signin.describe(head).count(" <- "), signin._MAX_CHAIN - 1)

    def test_request_ids_and_host_names_are_kept_tokens_are_not(self):
        rid = "req-0b6f2c1e-4a3d-4f5e-9c8b-7a6d5e4f3c2b"
        jws = "eyJhbGciOiJSUzI1NiJ9" + "a" * 20 + "." + "b" * 40 + "." + "c" * 40
        text = signin._scrub("401 (Request-ID: %s) from http://keystone-api.openstack.svc.cluster.local:5000/v3 "
                             "token %s jws %s digest %s" % (rid, TOKEN, jws, "0123456789abcdef" * 4))
        self.assertIn(rid, text)
        self.assertIn("http://keystone-api.openstack.svc.cluster.local:5000/v3", text)
        for secret in (TOKEN, jws, "0123456789abcdef" * 4):
            for piece in secret.split("."):
                self.assertNotIn(piece, text)

    def test_an_explicit_cause_wins_over_the_context(self):
        e = EXC.KeystoneAuthException("outer")
        e.__context__, e.__cause__ = Exception("context"), Exception("cause")
        self.assertEqual(signin.describe(e), "KeystoneAuthException: outer <- Exception: cause")


if __name__ == "__main__":
    unittest.main()
