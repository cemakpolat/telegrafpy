"""The tls_* settings, which mean the same in every plugin that has them:

tls           encrypt, trusting the system's certificate authorities
tls_ca_cert   also trust this CA file (turns tls on)
tls_cert, tls_key   client certificate and key (turn tls on)
tls_insecure  do not check the server's certificate; for tests only
"""
import ssl
from typing import Any, Dict, Optional


def tls_context(tls: bool = False, tls_ca_cert: Optional[str] = None, tls_cert: Optional[str] = None,
                tls_key: Optional[str] = None, tls_insecure: bool = False) -> Optional[ssl.SSLContext]:
    """The SSL context for these settings, or None without TLS"""
    if not (tls or tls_ca_cert or tls_cert or tls_key):
        return None
    context = ssl.create_default_context()
    if tls_ca_cert:
        context.load_verify_locations(cafile=tls_ca_cert)
    if tls_cert:
        context.load_cert_chain(certfile=tls_cert, keyfile=tls_key)
    if tls_insecure:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    return context


def redis_tls(tls: bool = False, tls_ca_cert: Optional[str] = None, tls_cert: Optional[str] = None,
              tls_key: Optional[str] = None, tls_insecure: bool = False) -> Dict[str, Any]:
    """The same settings as arguments for redis.Redis(), which takes no context"""
    if not (tls or tls_ca_cert or tls_cert or tls_key):
        return {}
    return {"ssl": True, "ssl_ca_certs": tls_ca_cert, "ssl_certfile": tls_cert, "ssl_keyfile": tls_key,
            "ssl_cert_reqs": "none" if tls_insecure else "required", "ssl_check_hostname": not tls_insecure}
