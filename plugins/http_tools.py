"""What the plugins that talk HTTP have in common"""
import base64
import json
import logging
import os
import threading
import time
import uuid
from typing import Any, Dict, List, Optional
from urllib.parse import quote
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


def _signed(client_id: str, audience: str, key_file: str) -> str:
    """A JSON web token that proves who we are with an RSA key instead of a secret (RFC 7523)"""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    def encode(data) -> bytes:
        data = data if isinstance(data, bytes) else json.dumps(data).encode()
        return base64.urlsafe_b64encode(data).rstrip(b"=")
    with open(key_file, "rb") as f:
        key = serialization.load_pem_private_key(f.read(), None)
    now = int(time.time())
    content = encode({"alg": "RS256", "typ": "JWT"}) + b"." + encode(
        {"iss": client_id, "sub": client_id, "aud": audience, "iat": now, "exp": now + 300, "jti": uuid.uuid4().hex})
    return (content + b"." + encode(key.sign(content, padding.PKCS1v15(), hashes.SHA256()))).decode()


class OAuth2(requests.auth.AuthBase):
    """Logs in as an application (OAuth2 "client credentials") and renews the token.
    One of these proves who we are:
    client_secret   basic = true sends it as a header, which some servers expect
    client_key      file with an RSA key (PEM), to sign a token
    assertion_file  file with a token from elsewhere, such as Kubernetes; read again for every login
    params: more fields for the login, such as audience"""

    def __init__(self, token_url: str, client_id: str, client_secret: Optional[str] = None,
                 scopes: Optional[List[str]] = None, timeout: float = 10, basic: bool = False,
                 client_key: Optional[str] = None, assertion_file: Optional[str] = None,
                 params: Optional[Dict[str, str]] = None, **options):
        if not (token_url and client_id) or sum(map(bool, (client_secret, client_key, assertion_file))) != 1:
            raise ValueError("OAuth2 needs token_url, client_id and one of client_secret, client_key, assertion_file")
        if set(options) - {"verify", "cert"}:
            raise ValueError(f"OAuth2: unknown settings {', '.join(set(options) - {'verify', 'cert'})}")
        self.token_url, self.timeout, self.options = token_url, timeout, options
        self.client_id, self.client_secret, self.basic = client_id, client_secret, basic
        self.client_key, self.assertion_file = client_key, assertion_file
        self.form = {"grant_type": "client_credentials", **(params or {})}
        if scopes:
            self.form["scope"] = " ".join(scopes)
        self._token, self._renew_at = "", 0.0
        self._lock = threading.Lock()

    def _login(self):
        form, auth = dict(self.form), None
        if self.client_secret and self.basic:
            auth = (quote(self.client_id, safe=""), quote(self.client_secret, safe=""))  # RFC 6749, 2.3.1
        else:
            form["client_id"] = self.client_id
            if self.client_secret:
                form["client_secret"] = self.client_secret
        if self.client_key or self.assertion_file:
            form["client_assertion_type"] = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
            if self.client_key:
                form["client_assertion"] = _signed(self.client_id, self.token_url, self.client_key)
            else:
                with open(self.assertion_file, encoding="utf-8") as f:
                    form["client_assertion"] = f.read().strip()
        return requests.post(self.token_url, data=form, auth=auth, timeout=self.timeout, **self.options)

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
                # App Service only says when it ends
                lifetime = float(answer.get("expires_in") or float(answer.get("expires_on", 0)) - time.time())
                lifetime = lifetime if lifetime > 0 else 300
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
    """The identity that Azure gives a virtual machine, an AKS node or an App Service, without a secret"""

    def __init__(self, resource: str, client_id: Optional[str] = None, timeout: float = 10,
                 token_url: Optional[str] = None):
        app_service = os.environ.get("IDENTITY_ENDPOINT") if not token_url else None
        super().__init__(token_url or app_service or "http://169.254.169.254/metadata/identity/oauth2/token",
                         client_id or "system-assigned", "none", timeout=timeout)
        self.query = {"api-version": "2019-08-01" if app_service else "2018-02-01", "resource": resource}
        self.headers = ({"X-IDENTITY-HEADER": os.environ.get("IDENTITY_HEADER", "")} if app_service
                        else {"Metadata": "true"})
        if client_id:
            self.query["client_id"] = client_id

    def _login(self):
        # The address is on this machine's own network: never through a proxy
        with requests.Session() as session:
            session.trust_env = False
            return session.get(self.token_url, params=self.query, headers=self.headers, timeout=self.timeout)


def azure_auth(resource: str, tenant_id: Optional[str] = None, client_id: Optional[str] = None,
               client_secret: Optional[str] = None, timeout: float = 10, token_url: Optional[str] = None) -> OAuth2:
    """An app registration if there is a secret, else AKS workload identity if the pod has one,
    else the managed identity"""
    token_file = os.environ.get("AZURE_FEDERATED_TOKEN_FILE")
    if not client_secret and not token_file:
        return AzureManagedIdentity(resource, client_id, timeout, token_url)
    login = {"client_secret": client_secret} if client_secret else {"assertion_file": token_file}
    if not client_secret:
        tenant_id, client_id = os.environ.get("AZURE_TENANT_ID"), client_id or os.environ.get("AZURE_CLIENT_ID")
    host = os.environ.get("AZURE_AUTHORITY_HOST", "https://login.microsoftonline.com").rstrip("/")
    return OAuth2(token_url or f"{host}/{tenant_id}/oauth2/v2.0/token", client_id or "",
                  scopes=[f"{resource.rstrip('/')}/.default"], timeout=timeout, **login)


def http_auth(username: Optional[str] = None, password: Optional[str] = None, token_url: Optional[str] = None,
              client_id: Optional[str] = None, client_secret: Optional[str] = None,
              scopes: Optional[List[str]] = None, oauth2: Optional[Dict[str, Any]] = None, **tls):
    """The login for requests that these settings describe, or None. oauth2: a table with the
    settings of OAuth2; the four before it are a short form"""
    if oauth2:
        return OAuth2(**{"token_url": "", "client_id": "", **tls, **oauth2})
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
