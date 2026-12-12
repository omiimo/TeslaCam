"""Desktop-only Google authorization. Secrets never enter the receipt database."""

import base64
import hashlib
import http.client
import json
import secrets
import ssl
import stat
import sys
import time
import webbrowser
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import certifi
from keyring.errors import KeyringError

VAULT_ERRORS = (ImportError, AttributeError, OSError, RuntimeError, ValueError, OverflowError, KeyringError)
if sys.platform == 'win32':
    from win32ctypes.pywin32.pywintypes import error as CredentialError
    VAULT_ERRORS += (CredentialError,)


SCOPES = ('https://www.googleapis.com/auth/youtube.upload',
          'https://www.googleapis.com/auth/youtube.readonly')
AUTH_URL = 'https://accounts.google.com/o/oauth2/v2/auth'
TOKEN_URL = 'https://oauth2.googleapis.com/token'
API_HOSTS = {'www.googleapis.com', 'youtube.googleapis.com'}


class UploadError(RuntimeError):
    """Only application-authored, display-safe messages belong in this exception."""


class InterruptedRequest(UploadError):
    pass


class NativeVault:
    def __init__(self):
        self._ring = None

    def _backend(self):
        if self._ring is None:
            if sys.platform == 'win32':
                from keyring.backends.Windows import WinVaultKeyring
                ring = WinVaultKeyring()
                ring.persist = 'local machine'
            elif sys.platform == 'darwin':
                from keyring.backends.macOS import Keyring
                ring = Keyring()
            else:
                raise RuntimeError
            # Do not use keyring.get_keyring(), plugin discovery or a fallback.
            if ring.priority <= 0:
                raise RuntimeError
            self._ring = ring
        return self._ring

    def _call(self, operation, key, *args):
        try:
            backend = self._backend()
            service = 'TeslaCam.Desktop.YouTube.' + key
            if operation == 'delete_password' and backend.get_password(service, 'TeslaCam') is None:
                return
            return getattr(backend, operation)(service, 'TeslaCam', *args)
        except VAULT_ERRORS:
            raise UploadError('The native credential vault is unavailable. Unlock Windows Credential '
                              'Manager or macOS Keychain; no other storage is used.') from None

    def get(self, key):
        return self._call('get_password', key)

    def put(self, key, value):
        self._call('set_password', key, value)

    def forget(self, key):
        self._call('delete_password', key)


@dataclass(repr=False)
class Reply:
    status: int
    headers: dict
    body: bytes = b''

    def header(self, name):
        return next((v for k, v in self.headers.items() if k.lower() == name.lower()), None)

    def object(self):
        try:
            obj = json.loads(self.body)
            if isinstance(obj, dict):
                return obj
        except (ValueError, RecursionError):
            pass
        return {}


class GoogleHTTPS:
    """TLS-verified, no redirects, no ambient credentials, no URL/header/body diagnostics."""

    def __init__(self):
        self._context = None

    def request(self, method, url, headers, body=None):
        parts = urlsplit(url)
        if parts.scheme != 'https' or parts.netloc not in API_HOSTS | {'oauth2.googleapis.com'}:
            raise UploadError('Refused a non-Google API destination.')
        if self._context is None:
            # PROTOCOL_TLS_CLIENT requires a valid chain and verifies the hostname.
            # Use the packaged CA bundle, not build-machine paths or SSLKEYLOGFILE.
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            try:
                ctx.load_verify_locations(cafile=certifi.where())
            except OSError:
                raise UploadError('The bundled TLS trust store is unavailable. Reinstall the app.') from None
            ctx.set_alpn_protocols(['http/1.1'])
            self._context = ctx
        conn = http.client.HTTPSConnection(parts.netloc, timeout=40, context=self._context)
        conn.set_debuglevel(0)
        try:
            target = parts.path + ('?' + parts.query if parts.query else '')
            conn.request(method, target, body, headers)
            resp = conn.getresponse()
            length = resp.length
            data = resp.read(1_048_577)
            if len(data) > 1_048_576 or (length is not None and len(data) != length):
                raise InterruptedRequest('The server response could not be verified.')
            return Reply(resp.status, dict(resp.getheaders()), data)
        except (http.client.HTTPException, OSError, ValueError):
            raise InterruptedRequest('The connection was interrupted; the response is unknown.') from None
        finally:
            conn.close()


def _client(json_text):
    try:
        cfg = json.loads(json_text)['installed']
        client_id, secret = cfg['client_id'], cfg['client_secret']
        if (isinstance(client_id, str) and client_id.endswith('.apps.googleusercontent.com')
                and isinstance(secret, str) and secret.strip()
                and cfg['auth_uri'] in (AUTH_URL, 'https://accounts.google.com/o/oauth2/auth')
                and cfg['token_uri'] == TOKEN_URL
                and isinstance(cfg['redirect_uris'], list)
                and any(uri in ('http://localhost', 'http://localhost/') for uri in cfg['redirect_uris'])):
            return client_id, secret
    except (ValueError, TypeError, KeyError, RecursionError):
        pass
    raise UploadError('Choose a Google Desktop app client JSON with an authorized localhost redirect.')


def _callback(target, host, port, state):
    parts = urlsplit(target)
    if host != f'localhost:{port}' or parts.netloc or parts.path != '/':
        return None
    params = parse_qs(parts.query, max_num_fields=20)
    if len(params.get('state', [])) != 1 or not secrets.compare_digest(params['state'][0], state):
        return None
    if 'error' in params:
        return ''
    codes = params.get('code', [])
    return codes[0] if len(codes) == 1 else None


def browser_grant(client_id, stopped):
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
    code = None

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass  # The request line contains the one-time authorization code and state.

        def do_GET(self):
            nonlocal code
            try:
                value = _callback(self.path, self.headers.get('Host'), self.server.server_port, state)
            except (TypeError, ValueError):
                value = None
            if value is not None:
                code = value
            self.send_response(200 if value is not None else 400)
            self.send_header('Content-Type', 'text/plain; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.end_headers()
            self.wfile.write(b'Return to TeslaCam. You may close this tab.')

    class Loopback(HTTPServer):
        allow_reuse_address = False

        def get_request(self):
            sock, address = super().get_request()
            sock.settimeout(3)
            return sock, address

        def handle_error(self, *_):
            pass

    try:
        with Loopback(('127.0.0.1', 0), Callback) as server:
            redirect = f'http://localhost:{server.server_port}/'
            url = AUTH_URL + '?' + urlencode(dict(
                client_id=client_id, redirect_uri=redirect, response_type='code', scope=' '.join(SCOPES),
                state=state, code_challenge=challenge, code_challenge_method='S256',
                access_type='offline', prompt='select_account consent'))
            if not webbrowser.open(url, new=1):
                raise UploadError('The system browser could not be opened.')
            server.timeout = .3
            deadline = time.monotonic() + 180
            while code is None and not stopped() and time.monotonic() < deadline:
                server.handle_request()
    except OSError:
        raise UploadError('Could not complete authorization on the local loopback port.') from None
    if not code or stopped():
        raise UploadError('Sign-in was cancelled or timed out.')
    return code, verifier, redirect


class DesktopAccount:
    def __init__(self, vault, http, grant=browser_grant):
        self.vault, self.http, self.grant = vault, http, grant
        self.invalidate()

    def invalidate(self):
        self._access, self._expires, self._grant_tag = None, 0, None

    def import_file(self, path):
        try:
            path = Path(path)
            if not stat.S_ISREG(path.stat().st_mode):
                raise ValueError
            with path.open('rb') as src:
                raw = src.read(65537)
            if len(raw) > 65536:
                raise ValueError
            client_id, secret = _client(raw.decode('utf-8-sig'))
        except (OSError, ValueError):
            raise UploadError('Could not read the selected Desktop client JSON.') from None
        self.sign_out()
        self.vault.put('client', json.dumps([client_id, secret]))

    def _config(self):
        try:
            client_id, secret = json.loads(self.vault.get('client') or 'null')
            if not all(isinstance(s, str) and s for s in (client_id, secret)):
                raise ValueError
            return client_id, secret
        except (TypeError, ValueError):
            raise UploadError('Import your personal Desktop client JSON first.') from None

    def _exchange(self, fields, require_refresh):
        resp = self.http.request('POST', TOKEN_URL, {'Content-Type': 'application/x-www-form-urlencoded'},
                                 urlencode(fields).encode('ascii'))
        obj = resp.object()
        scopes = obj.get('scope')
        # RFC 6749 allows omission when the scopes are identical to the requested grant.
        if scopes is not None and (not isinstance(scopes, str) or not set(SCOPES) <= set(scopes.split())):
            raise UploadError('Grant both upload and read-only YouTube permissions to continue.')
        token, refresh, expiry = obj.get('access_token'), obj.get('refresh_token'), obj.get('expires_in')
        if (resp.status != 200 or not isinstance(token, str) or not token.isascii() or not token
                or not isinstance(expiry, int) or expiry <= 0
                or str(obj.get('token_type', '')).lower() != 'bearer'
                or ((require_refresh or refresh is not None) and not (isinstance(refresh, str) and refresh))):
            raise UploadError('Google could not authorize access. Sign in again and grant both permissions.')
        if refresh:
            self.vault.put('refresh', refresh)
        self._grant_tag = hashlib.sha256((refresh or fields['refresh_token']).encode()).digest()
        self._access, self._expires = token, time.monotonic() + max(0, expiry - 60)
        return token

    def sign_in(self, stopped=lambda: False):
        client_id, secret = self._config()
        code, verifier, redirect = self.grant(client_id, stopped)
        self._exchange(dict(client_id=client_id, client_secret=secret, grant_type='authorization_code',
                            code=code, code_verifier=verifier, redirect_uri=redirect), True)

    def sign_out(self):
        self.invalidate()
        self.vault.forget('refresh')

    def token(self):
        if self._access and time.monotonic() < self._expires:
            return self._access
        client_id, secret = self._config()
        refresh = self.vault.get('refresh')
        if not refresh:
            raise UploadError('Sign in to your YouTube channel first.')
        if self._grant_tag and self._grant_tag != hashlib.sha256(refresh.encode()).digest():
            self.invalidate()
            raise UploadError('The selected account changed. Resume to verify the original channel.')
        return self._exchange(dict(client_id=client_id, client_secret=secret, grant_type='refresh_token',
                                   refresh_token=refresh), False)
