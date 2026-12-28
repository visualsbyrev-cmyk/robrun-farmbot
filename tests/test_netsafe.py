"""A site is still checked in full when Windows keeps an expired certificate that gets in the way (netsafe.py)."""
import base64
import os
import ssl
import sys
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import netsafe  # noqa: E402

# two made-up authorities, "Test old" (until 2030) and "Test new" (until 2125)
OLD = ("MIIBezCCASGgAwIBAgIUAJ4alg27L47cDQR7rfyvHLHKQR0wCgYIKoZIzj0EAwIwEzERMA8GA1UEAwwIVGVzdCBvbGQwHhcNMjYxMjI4MDExMj"
       "U0WhcNMzAwNDExMDExMjU0WjATMREwDwYDVQQDDAhUZXN0IG9sZDBZMBMGByqGSM49AgEGCCqGSM49AwEHA0IABJXXfxPpuDmEL1KgQcAqcxi5"
       "mX9jZeomTC3jElZc3wS9/db9eYEooYHzlUxGDw0aFNtTYs3egWdHX09nyY8vU7qjUzBRMB0GA1UdDgQWBBTOHudcUOgLe6KBL4n39gxUx0GFBD"
       "AfBgNVHSMEGDAWgBTOHudcUOgLe6KBL4n39gxUx0GFBDAPBgNVHRMBAf8EBTADAQH/MAoGCCqGSM49BAMCA0gAMEUCIQDkW5tbT3FzgiFrGSzO"
       "/s4nM6melofO96nboMrzccOdmwIgIojFhQHAAarK6aOTeYsTPbZ1aVt0H+v+L6ZEnL0tq1Q=")
NEW = ("MIIBfTCCASOgAwIBAgIUV1DmidsRUW9QQ7zYQaw/cpANnhcwCgYIKoZIzj0EAwIwEzERMA8GA1UEAwwIVGVzdCBuZXcwIBcNMjYxMjI4MDExMj"
       "U1WhgPMjEyNTA3MjIwMTEyNTVaMBMxETAPBgNVBAMMCFRlc3QgbmV3MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAEP/vRXZMmzzK87v1NgBvw"
       "AZMb88vh2G+7h8fenXx2ptFV4f+x281i/w2rn5UDPxXz9VDQSlFmkV7gHZwVFwQO46NTMFEwHQYDVR0OBBYEFM/LcJ1DSlJCRqX0KYwtBSWO1j"
       "r1MB8GA1UdIwQYMBaAFM/LcJ1DSlJCRqX0KYwtBSWO1jr1MA8GA1UdEwEB/wQFMAMBAf8wCgYIKoZIzj0EAwIDSAAwRQIgcbGFVyq2nOTBwJPU"
       "kxwZ0gSlUSVM6csjjyV16aYxCqECIQD9hpIOPfkk3CEeN1qPzyKIUKqvBoEa6cuzx/I0xr+SiQ==")
IN_2040 = 2208988800


class TestNetsafe(unittest.TestCase):
    def names(self, now, trust=True):
        certs = [(base64.b64decode(c), "x509_asn", trust) for c in (OLD, NEW)]
        with mock.patch.object(ssl, "enum_certificates", lambda store: certs if store == "CA" else [], create=True), \
                mock.patch.object(netsafe.time, "time", lambda: now):
            ctx = netsafe.fresh_context()
        self.assertTrue(ctx.check_hostname)
        self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
        return {c["subject"][0][0][1] for c in ctx.get_ca_certs()} & {"Test old", "Test new"}

    def test_expired_ones_are_left_out(self):
        self.assertEqual(self.names(1798424000), {"Test old", "Test new"})
        self.assertEqual(self.names(IN_2040), {"Test new"})

    def test_only_what_windows_trusts_for_websites(self):
        self.assertEqual(self.names(IN_2040, {netsafe.SERVER}), {"Test new"})
        self.assertEqual(self.names(IN_2040, {"1.3.6.1.5.5.7.3.3"}), set())  # (trusted for programs only)

    def tries(self, *results):
        with mock.patch.object(netsafe, "fresh_context", lambda: "fresh"), \
                mock.patch("urllib.request.urlopen", side_effect=results) as real:
            try:
                got = netsafe.urlopen("page", timeout=5)
            except OSError as e:
                got = e
        return got, [c.kwargs for c in real.call_args_list]

    def test_a_second_try_only_for_a_refused_certificate(self):
        bad = urllib.error.URLError(ssl.SSLCertVerificationError("certificate has expired"))
        self.assertEqual(self.tries("ok"), ("ok", [{"timeout": 5}]))
        self.assertEqual(self.tries(bad, "ok"), ("ok", [{"timeout": 5}, {"timeout": 5, "context": "fresh"}]))
        got, calls = self.tries(bad, bad)  # a site that really has a bad one stays refused
        self.assertIs(got, bad)
        self.assertEqual(len(calls), 2)
        for e in (urllib.error.URLError("offline"), urllib.error.HTTPError("u", 404, "no", {}, None), TimeoutError()):
            got, calls = self.tries(e)
            self.assertIs(got, e)
            self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
