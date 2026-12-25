"""What the plugins that talk HTTP have in common"""
import logging
import threading
import time
from typing import Any, Dict, List, Optional
import requests
from base import REJECTED_STATUS, WriteError


def requests_tls(tls_ca_cert: Optional[str] = None, tls_cert: Optional[str] = None,
                 tls_key: Optional[str] = None, tls_insecure: bool = False) -> Dict[str, Any]:
    """The settings of plugins/tls.py as arguments for requests. The URL decides whether the
    connection is encrypted; tls_ca_cert replaces the usual certificate authorities."""
    options: Dict[str, Any] = {}
    if tls_insecure or tls_ca_cert:
        options["verify"] = False if tls_insecure else tls_ca_cert
    if tls_cert:
        options["cert"] = (tls_cert, tls_key) if tls_key else tls_cert
    return options


class OAuth2(requests.auth.AuthBase):
    """Logs in with a client id and secret (OAuth2 "client credentials") and renews the token"""

    def __init__(self, token_url: str, client_id: str, client_secret: str, scopes: Optional[List[str]] = None,
                 timeout: float = 10, **options):
        if not (token_url and client_id and client_secret):
            raise ValueError("OAuth2 needs token_url, client_id and client_secret")
        self.token_url, self.timeout, self.options = token_url, timeout, options
        self.form = {"grant_type": "client_credentials", "client_id": client_id, "client_secret": client_secret}
        if scopes:
            self.form["scope"] = " ".join(scopes)
        self._token, self._renew_at = "", 0.0
        self._lock = threading.Lock()

    def _login(self):
        return requests.post(self.token_url, data=self.form, timeout=self.timeout, **self.options)

    def token(self) -> str:
        with self._lock:
            if time.monotonic() >= self._renew_at:
                response = self._login()
                if response.status_code != 200:
                    # Not raise_for_status(): a 400 here must not look like refused metrics
                    raise ConnectionError(f"OAuth2 login at {self.token_url} failed: "
                                          f"{response.status_code} {response.text[:200]}")
                answer = response.json()
                self._token = answer["access_token"]
                lifetime = float(answer.get("expires_in", 300))
                self._renew_at = time.monotonic() + lifetime - min(60, lifetime / 2)
            return self._token

    def __call__(self, request):
        request.headers["Authorization"] = f"Bearer {self.token()}"
        request.register_hook("response", self._check)
        return request

    def _check(self, response, **_):
        if response.status_code == 401:
            self._renew_at = 0.0  # revoked: the next attempt logs in again


class AzureManagedIdentity(OAuth2):
    """The identity Azure gives a virtual machine or an AKS node, which needs no secret"""

    def __init__(self, resource: str, client_id: Optional[str] = None, timeout: float = 10,
                 token_url: str = "http://169.254.169.254/metadata/identity/oauth2/token"):
        super().__init__(token_url, client_id or "system-assigned", "none", timeout=timeout)
        self.query = {"api-version": "2018-02-01", "resource": resource}
        if client_id:
            self.query["client_id"] = client_id

    def _login(self):
        # The address is on this machine's own network: never through a proxy
        with requests.Session() as session:
            session.trust_env = False
            return session.get(self.token_url, params=self.query, headers={"Metadata": "true"}, timeout=self.timeout)


def http_auth(username: Optional[str] = None, password: Optional[str] = None, token_url: Optional[str] = None,
              client_id: Optional[str] = None, client_secret: Optional[str] = None,
              scopes: Optional[List[str]] = None, **tls):
    """The login for requests that these settings describe, or None"""
    if token_url or client_id or client_secret:
        return OAuth2(token_url or "", client_id or "", client_secret or "", scopes, **tls)
    return (username, password or "") if username else None


def delivered(response, target: str, count: int) -> int:
    """For outputs: `count` if the server took the metrics, 0 if it refuses this data for
    good, which is logged. Raises if they should be sent again."""
    if response.status_code < 300:
        return count
    error = f"{target} answered {response.status_code}: {response.text[:300]}"
    if response.status_code in REJECTED_STATUS:
        logging.error(f"{error}; {count} metrics skipped")
        return 0
    raise WriteError(error)


def send_without_refused(metrics: List[Any], post, target: str) -> int:
    """For servers that refuse a whole request because of one bad value: halve what post(metrics)
    sent until the bad ones are found, so that only those are skipped"""
    response = post(metrics)
    if response.status_code == 400 and len(metrics) > 1:
        half = len(metrics) // 2
        return (send_without_refused(metrics[:half], post, target)
                + send_without_refused(metrics[half:], post, target))
    return delivered(response, target, len(metrics))
