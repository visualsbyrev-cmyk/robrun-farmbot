"""Opening web pages (GitHub for updates, the report box) on PCs where Windows still keeps an expired certificate.

2026-12-27: GitHub changed to a certificate by Let's Encrypt. Windows had an old copy of one in its chain ("ISRG Root X2",
expired 2025-09-15), Python took that one and refused GitHub: no Update button. Without the expired copies the same check
passes. Nothing is checked less: a site still needs a valid certificate, for its own name, from an authority Windows trusts.
"""
import ssl
import time
import urllib.error
import urllib.request

SERVER = "1.3.6.1.5.5.7.3.1"  # "may vouch for websites"


def fresh_context():
    """What Python normally checks with, minus the certificates that have expired."""
    ctx = ssl.create_default_context()
    if not hasattr(ssl, "enum_certificates"):
        return ctx  # (not Windows)
    good = []
    for store in ("CA", "ROOT"):
        for der, kind, trust in ssl.enum_certificates(store):
            if kind != "x509_asn" or not (trust is True or SERVER in trust):
                continue
            try:
                one = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                one.load_verify_locations(cadata=der)
                if any(ssl.cert_time_to_seconds(c["notAfter"]) > time.time() for c in one.get_ca_certs()):
                    good.append(der)
            except (ssl.SSLError, ValueError, KeyError):
                pass
    if not good:
        return ctx
    clean = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)  # (checks the certificate and the site's name)
    clean.minimum_version = ssl.TLSVersion.TLSv1_2
    clean.load_verify_locations(cadata=b"".join(good))
    return clean


def urlopen(req, timeout):
    """urllib's urlopen. When it refuses the certificate: once more without the expired ones Windows keeps."""
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.URLError as e:
        if not isinstance(e.reason, ssl.SSLCertVerificationError):
            raise
    return urllib.request.urlopen(req, timeout=timeout, context=fresh_context())
