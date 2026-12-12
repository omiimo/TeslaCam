import base64
import hashlib
import io
import json
import os
import re
import sqlite3
import ssl
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlencode, urlsplit

from teslacam import youtube_auth as auth
from teslacam.outputs import Store, open_verified
from teslacam.youtube import CHANNELS, START, VIDEOS, YouTube, _native_trash
from teslacam.youtube_auth import InterruptedRequest, Reply, UploadError


BLOCK = 256 * 1024
DATA = (bytes(range(251)) * 2201)[:2 * BLOCK + 17]
OWNER = 'UC' + 'a' * 22
VIDEO = 'Ab3_-456789'
CLIENT = 'desktop-test.apps.googleusercontent.com'
SECRET, REFRESH, ACCESS = 'fixture-client-secret', 'fixture-refresh-secret', 'fixture-access-secret'


def reply(code, obj):
    return Reply(code, {}, json.dumps(obj).encode('utf-8'))


class Vault:
    def __init__(self):
        self.data = {'client': json.dumps([CLIENT, SECRET]), 'refresh': REFRESH}

    def get(self, key):
        return self.data.get(key)

    def put(self, key, value):
        self.data[key] = value

    def forget(self, key):
        self.data.pop(key, None)


class Google:
    """A synthetic server, not a mock of the resumable client/state machine."""
    def __init__(self):
        self.calls, self.sessions, self.ranges, self.probes, self.tokens = [], [], [], [], []
        self.channel, self.video, self.processing = OWNER, VIDEO, 'processing'
        self.location_override = self.next_accepted = self.on_chunk = self.on_probe = None
        self.tags, self.server_size = [], len(DATA)
        self.upload_status = 'uploaded'
        self.scopes = ' '.join(auth.SCOPES)
        self.finished = 0

    @property
    def uri(self):
        return 'https://www.googleapis.com/upload/youtube/v3/videos?upload_id=session-secret-' + str(len(self.sessions))

    def request(self, method, url, headers, body=None):
        self.calls.append((method, url, threading.get_ident()))
        if url == auth.TOKEN_URL:
            assert method == 'POST'
            self.tokens.append(parse_qs(body.decode()))
            return reply(200, dict(access_token=ACCESS, refresh_token=REFRESH, token_type='Bearer',
                                   expires_in=3600, scope=self.scopes))
        assert headers['Authorization'] == 'Bearer ' + ACCESS
        if url == CHANNELS:
            assert method == 'GET'
            return reply(200, {'items': [{'id': self.channel}]})
        if url == START:
            assert method == 'POST' and headers['X-Upload-Content-Type'] == 'video/mp4'
            assert int(headers['X-Upload-Content-Length']) == len(DATA)
            self.sessions.append(json.loads(body))
            self.tags = self.sessions[-1]['snippet']['tags']
            self.accepted = bytearray()
            return Reply(200, {'Location': self.location_override or self.uri})
        if url.startswith(VIDEOS + '?'):
            assert method == 'GET'
            return reply(200, {'items': [{'id': self.video, 'snippet': {'channelId': OWNER, 'tags': self.tags},
                                'processingDetails': {'processingStatus': self.processing},
                                'status': {'uploadStatus': self.upload_status},
                                'fileDetails': {'fileSize': str(self.server_size)}}]})
        assert method == 'PUT' and url == self.uri, (method, url)
        assert headers['Content-Length'] == str(len(body))
        byte_range = headers['Content-Range']
        if byte_range == f'bytes */{len(DATA)}':
            assert body == b''
            self.probes.append(len(self.accepted))
            return self.on_probe() if self.on_probe else self.status()
        match = re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)', byte_range)
        start, end, size = map(int, match.groups())
        assert start == len(self.accepted) and size == len(DATA) and start <= end < size
        assert body == DATA[start:end+1]
        assert len(body) % BLOCK == 0 or end == size - 1
        self.ranges.append((start, end))
        self.accepted.extend(body[:self.next_accepted])
        self.next_accepted = None
        if len(self.accepted) == len(DATA):
            self.finished += 1
        return self.on_chunk(self.status()) if self.on_chunk else self.status()

    def status(self):
        if len(self.accepted) == len(DATA):
            return reply(201, {'id': VIDEO})
        return Reply(308, {'Range': 'bytes=0-' + str(len(self.accepted)-1)} if self.accepted else {})


class FastStop(threading.Event):
    def wait(self, timeout=None):
        return self.is_set()


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name).resolve()
        self.store = Store(self.folder / 'private' / 'desktop.db')
        self.source = self.folder / 'detached-source-drive'
        self.timeline = SimpleNamespace(selection=SimpleNamespace(root=self.source), tracks=[])
        self.out = self.record('upload')
        self.vault, self.http, self.trashed = Vault(), Google(), []
        self.service = self.reopen()

    def record(self, profile):
        path = self.folder / (profile + ('.master.mp4' if profile == 'master' else '.mp4'))
        path.write_bytes(DATA)
        return self.store.record(path, profile, hashlib.sha256(DATA).hexdigest(), self.timeline, {})

    def fake_trash(self, path):
        self.assertEqual(path.parent, self.folder)
        target = self.folder / 'disposable-fake-trash'
        target.mkdir(exist_ok=True)
        path.rename(target / path.name)
        self.trashed.append(path)

    def reopen(self, **overrides):
        args = dict(vault=self.vault, http=self.http, trash=self.fake_trash, chunk_size=BLOCK)
        return YouTube(self.store, **(args | overrides))

    def transfer(self, **kwargs):
        return self.service.transfer(self.out.id, **kwargs)

    def ready_to_trash(self):
        self.transfer()
        self.http.processing = 'succeeded'
        self.service.check_processing(self.out.id)
        return self.service.confirm_playback(self.out.id, VIDEO, confirmed=True)

    def assert_no_cleanup(self, path=None):
        with self.assertRaises(UploadError):
            self.service.trash_copy(self.out.id, confirmed_path=str(path or self.out.path))
        self.assertFalse(self.trashed)


class UploadTests(Fixture):
    def test_native_trash_refuses_a_nonexistent_file_without_fallback(self):
        absent = self.folder / 'never-created.mp4'
        with self.assertRaises(UploadError):
            _native_trash(absent)
        self.assertFalse(absent.exists())

    def test_partial_chunk_restart_uses_server_offset_and_keeps_secrets_out_of_receipts(self):
        stop = FastStop()
        self.http.next_accepted = 17003
        self.http.on_chunk = lambda result: (stop.set(), result)[1]
        with self.assertRaisesRegex(UploadError, 'paused'):
            self.transfer(stop=stop)
        r = self.service.receipt(self.out.id)
        self.assertEqual((r.acknowledged, r.sent_through, r.privacy), (17003, BLOCK, 'private'))
        self.assertIsNone(r.transferred_at)
        self.assertEqual(self.vault.get('session.' + r.attempt), self.http.uri)
        with closing(sqlite3.connect(self.store.path)) as db:
            dump = '\n'.join(db.iterdump())
        for secret in (ACCESS, REFRESH, SECRET, self.http.uri, 'session-secret-'):
            self.assertNotIn(secret, dump)
            self.assertNotIn(secret.encode(), self.store.path.read_bytes())
        self.http.on_chunk = None
        self.service = self.reopen()
        progress = []
        r = self.transfer(privacy='public', progress=lambda *args: progress.append(args))
        self.assertEqual(self.http.sessions[0]['status'], {'privacyStatus': 'private'})
        self.assertEqual(self.http.probes, [17003])
        self.assertEqual(self.http.ranges[1][0], 17003)
        self.assertEqual(bytes(self.http.accepted), DATA)
        self.assertEqual((r.acknowledged, progress[-1][:2]), (len(DATA), (len(DATA), len(DATA))))
        self.assertEqual(r.watch_url, 'https://www.youtube.com/watch?v=' + VIDEO)
        self.assertTrue(r.transferred_at)
        self.assertIsNone(r.processed_at)
        self.assertIsNone(r.owner_checked_at)
        self.assertIsNone(self.vault.get('session.' + r.attempt))
        calls = list(self.http.calls)
        self.assertEqual(self.reopen().transfer(self.out.id), r)
        self.assertEqual(self.http.calls, calls)

    def test_interrupted_chunk_reconciles_partial_server_state_before_sending_more(self):
        self.http.next_accepted = 200
        def drop(_):
            self.http.on_chunk = None
            raise InterruptedRequest('Synthetic interrupted response.')
        self.http.on_chunk = drop
        r = self.transfer(stop=FastStop())
        self.assertEqual(self.http.probes, [200])
        self.assertEqual(self.http.ranges[1][0], 200)
        self.assertEqual((len(self.http.sessions), self.http.finished, r.video_id), (1, 1, VIDEO))

    def test_lost_final_response_can_recover_after_restart_without_any_local_video(self):
        stop = FastStop()
        def lose_final(result):
            if result.status == 201:
                stop.set()
                raise InterruptedRequest('Synthetic lost final response.')
            return result
        self.http.on_chunk = lose_final
        with self.assertRaises(UploadError):
            self.transfer(stop=stop)
        r = self.service.receipt(self.out.id)
        self.assertTrue(r.can_recover)
        self.assertFalse(r.can_restart)
        self.assertIsNone(r.video_id)
        self.out.path.rename(self.folder / 'offline-copy.mp4')
        self.service = self.reopen()
        with self.assertRaises(UploadError):
            self.transfer(restart=True)
        r = self.transfer()
        self.assertEqual((self.http.probes, r.video_id, self.http.finished), ([len(DATA)], VIDEO, 1))
        self.assertEqual(len(self.http.sessions), 1)

    def test_malformed_final_then_expiry_needs_independent_owner_marker_and_size_to_recover(self):
        self.http.on_chunk = lambda result: reply(201, {'id': 'https://untrusted.invalid/?secret'}) \
            if result.status == 201 else result
        with self.assertRaisesRegex(UploadError, 'verifiable completion'):
            self.transfer()
        self.assertEqual(self.service.receipt(self.out.id).phase, 'uncertain')
        self.http.on_probe = lambda: Reply(410, {}, b'fixture-sensitive-body')
        with self.assertRaisesRegex(UploadError, 'expired'):
            self.transfer()
        with self.assertRaises(UploadError):
            self.transfer(restart=True)
        r = self.service.receipt(self.out.id)
        self.assertFalse(r.can_restart)
        self.assertTrue(r.can_recover)
        self.http.channel = 'UC' + 'b' * 22
        with self.assertRaisesRegex(UploadError, 'same YouTube channel'):
            self.service.recover(self.out.id, VIDEO)
        self.http.channel = OWNER
        for tags, size, video_id in (([], len(DATA), VIDEO), (['teslacam-' + r.attempt], 12, VIDEO),
                                    (['teslacam-' + r.attempt], len(DATA), 'otherid_001')):
            self.http.tags, self.http.server_size = tags, size
            with self.assertRaises(UploadError):
                self.service.recover(self.out.id, video_id)
            self.assertIsNone(self.service.receipt(self.out.id).video_id)
        self.assertEqual(self.service.recover(self.out.id, VIDEO).video_id, VIDEO)
        self.assertEqual((len(self.http.sessions), self.http.finished), (1, 1))

    def test_pre_final_expiry_can_only_restart_with_explicit_action_and_original_visibility(self):
        stop = FastStop()
        self.http.on_chunk = lambda result: (stop.set(), result)[1]
        with self.assertRaises(UploadError):
            self.transfer(stop=stop, privacy='unlisted')
        self.http.on_probe = lambda: Reply(404, {})
        with self.assertRaisesRegex(UploadError, 'expired'):
            self.transfer()
        self.assertTrue(self.service.receipt(self.out.id).can_restart)
        with self.assertRaisesRegex(UploadError, 'not be started automatically'):
            self.reopen().transfer(self.out.id)
        self.assertEqual(len(self.http.sessions), 1)
        self.http.on_chunk = self.http.on_probe = None
        r = self.transfer(restart=True)
        self.assertEqual([s['status']['privacyStatus'] for s in self.http.sessions], ['unlisted', 'unlisted'])
        self.assertEqual((r.video_id, self.http.finished), (VIDEO, 1))

    def test_incomplete_308_for_all_bytes_never_replays_the_final_chunk(self):
        self.http.on_chunk = lambda result: Reply(308, {'Range': f'bytes=0-{len(DATA)-1}'}) \
            if result.status == 201 else result
        r = self.transfer(stop=FastStop())
        self.assertEqual((self.http.probes, self.http.finished, r.video_id), ([len(DATA)], 1, VIDEO))

    def test_missing_vault_session_after_final_attempt_is_not_recreated(self):
        self.http.on_chunk = lambda result: reply(200, {}) if result.status == 201 else result
        with self.assertRaises(UploadError):
            self.transfer()
        r = self.service.receipt(self.out.id)
        self.vault.forget('session.' + r.attempt)
        self.service = self.reopen()
        with self.assertRaisesRegex(UploadError, 'credential is missing'):
            self.transfer()
        with self.assertRaises(UploadError):
            self.transfer(restart=True)
        self.assertTrue(self.service.receipt(self.out.id).can_recover)
        self.assertEqual((len(self.http.sessions), self.http.finished), (1, 1))

    def test_unexpected_early_completion_stays_ambiguous_even_after_session_expires(self):
        self.http.on_chunk = lambda _: reply(201, {'id': VIDEO})
        with self.assertRaisesRegex(UploadError, 'verifiable completion'):
            self.transfer()
        self.http.on_probe = lambda: Reply(404, {})
        with self.assertRaisesRegex(UploadError, 'expired'):
            self.transfer()
        r = self.service.receipt(self.out.id)
        self.assertLess(r.sent_through, r.size)
        self.assertFalse(r.can_restart)
        self.assertTrue(r.can_recover)
        with self.assertRaises(UploadError):
            self.transfer(restart=True)
        self.assertEqual(len(self.http.sessions), 1)

    def test_pause_checks_identity_again_even_after_partial_server_acknowledgement(self):
        stop = FastStop()
        def changed(result):
            self.out.path.touch()
            future = self.out.identity[3] + 10_000_000_000
            os.utime(self.out.path, ns=(future, future))
            stop.set()
            return result
        self.http.on_chunk = changed
        with self.assertRaisesRegex(UploadError, 'no longer matches'):
            self.transfer(stop=stop)
        self.assertEqual(self.service.receipt(self.out.id).integrity_issue, 1)
        self.assertEqual(len(self.http.ranges), 1)

    def test_untrusted_session_and_impossible_range_fail_closed_without_secret_diagnostics(self):
        unsafe = 'https://www.googleapis.com@other.invalid/upload/youtube/v3/videos?upload_id=do-not-log'
        self.http.location_override = unsafe
        with self.assertRaises(UploadError) as caught:
            self.transfer()
        self.assertNotIn('do-not-log', str(caught.exception))
        self.assertFalse(self.http.ranges)
        self.assertNotIn(unsafe, self.vault.data.values())
        self.http.location_override = None
        self.http.on_chunk = lambda _: Reply(308, {'Range': f'bytes=0-{len(DATA)+100}'})
        with self.assertRaisesRegex(UploadError, 'inconsistent byte range'):
            self.transfer(restart=True)
        self.assertEqual(self.http.ranges, [(0, BLOCK-1)])
        self.assertEqual(self.service.receipt(self.out.id).acknowledged, 0)
        self.http.on_probe = lambda: Reply(308, {'Location': unsafe, 'Range': f'bytes=0-{BLOCK-1}'})
        with self.assertRaises(UploadError):
            self.transfer()
        self.assertFalse(any(url == unsafe for _, url, _ in self.http.calls))

    def test_processing_failure_or_absence_never_substitutes_for_owner_verification(self):
        self.transfer()
        self.assert_no_cleanup()
        for status in ('processing', 'failed', 'terminated', None, 'someone said yes'):
            self.http.processing = status
            r = self.service.check_processing(self.out.id)
            self.assertIsNone(r.processed_at)
            self.assertIsNone(r.owner_checked_at)
            with self.assertRaises(UploadError):
                self.service.confirm_playback(self.out.id, VIDEO, confirmed=True)
            self.assert_no_cleanup()
        self.http.processing = 'succeeded'
        self.http.upload_status = 'rejected'
        self.assertEqual(self.service.check_processing(self.out.id).processing, 'failed')
        self.http.upload_status = 'processed'
        self.assertTrue(self.service.check_processing(self.out.id).processed_at)
        for video, yes in ((VIDEO, False), ('otherid_001', True)):
            with self.assertRaises(UploadError):
                self.service.confirm_playback(self.out.id, video, confirmed=yes)
        self.assert_no_cleanup()
        self.service.confirm_playback(self.out.id, VIDEO, confirmed=True)
        self.http.video = 'otherid_001'
        with self.assertRaises(UploadError):
            self.service.check_processing(self.out.id)
        self.assert_no_cleanup()

    def test_separate_exact_path_confirmation_and_receipt_survive_cleanup_without_source_drive(self):
        movie, master = self.record('mp4'), self.record('master')
        self.assertEqual([key for key, _, _ in self.service.library()], [self.out.id])
        for out in (movie, master):
            with self.assertRaises(UploadError):
                self.service.transfer(out.id)
        self.assertFalse(self.http.calls)
        self.ready_to_trash()
        self.assertFalse(self.source.exists())
        for wrong in (movie.path, master.path, self.source, self.out.path.name, str(self.out.path).upper()):
            self.assert_no_cleanup(wrong)
        calls = list(self.http.calls)
        self.service = self.reopen()
        r = self.service.trash_copy(self.out.id, confirmed_path=str(self.out.path))
        self.assertTrue(all((r.transferred_at, r.processed_at, r.owner_checked_at, r.trashed_at)))
        self.assertFalse(self.out.path.exists())
        self.assertEqual((self.folder / 'disposable-fake-trash' / self.out.path.name).read_bytes(), DATA)
        self.assertEqual(self.trashed, [self.out.path])
        self.assertEqual(self.http.calls, calls)
        self.assertTrue(movie.path.exists() and master.path.exists())
        with patch.object(self.store, 'uploads', return_value=[]), patch.object(self.store, 'get', side_effect=ValueError):
            self.assertEqual(self.reopen().library(), [(self.out.id, str(self.out.path), r)])
        with self.assertRaises(UploadError):
            self.service.trash_copy(self.out.id, confirmed_path=str(self.out.path))

    def test_changed_hash_identical_path_replacement_hardlink_and_changed_provenance_are_refused(self):
        self.ready_to_trash()
        path = self.out.path
        before = path.stat()
        path.write_bytes(b'X' * len(DATA))
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.assert_no_cleanup()
        path.write_bytes(DATA)
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        other = self.folder / 'another-name.mp4'
        os.link(path, other)
        self.assert_no_cleanup()
        other.unlink()
        with patch.object(self.store, 'get', return_value=replace(self.out, profile='mp4')):
            self.assert_no_cleanup()
        with patch.object(self.store, 'get', return_value=replace(self.out, source_root=self.folder)):
            self.assert_no_cleanup()
        path.rename(other)
        path.write_bytes(DATA)
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.assert_no_cleanup()
        self.assertEqual(path.read_bytes(), DATA)

    def test_symlink_to_even_the_original_inode_is_refused(self):
        self.ready_to_trash()
        other = self.folder / 'moved.mp4'
        self.out.path.rename(other)
        try:
            self.out.path.symlink_to(other)
        except OSError:
            self.skipTest('Creating symlinks is not permitted on this host.')
        self.assert_no_cleanup()
        self.assertTrue(other.is_file())

    def test_cleanup_rechecks_after_verifier_closes_and_never_falls_back_on_trash_failure(self):
        self.ready_to_trash()
        def refused(_):
            raise OSError('synthetic unavailable trash')
        self.service = self.reopen(trash=refused)
        self.assert_no_cleanup()
        self.assertTrue(self.out.path.exists())
        self.assertIsNone(self.service.receipt(self.out.id).trashed_at)
        self.service = self.reopen(trash=lambda _: None)
        self.assert_no_cleanup()
        self.assertIsNone(self.service.receipt(self.out.id).trashed_at)

        @contextmanager
        def swapped_after_check(out):
            with open_verified(out) as fp:
                yield fp
            out.path.rename(self.folder / 'held-original.mp4')
            out.path.write_bytes(DATA)
        self.service = self.reopen(verifier=swapped_after_check)
        self.assert_no_cleanup()
        self.assertTrue(self.out.path.exists())

    def test_concurrent_instances_cannot_open_another_session(self):
        another = self.reopen()
        with self.service._lock(), self.assertRaisesRegex(UploadError, 'Another YouTube action'):
            another.transfer(self.out.id)
        self.assertFalse(self.http.calls)


class AuthTests(Fixture):
    def test_import_only_google_desktop_json_and_request_minimal_scopes_in_native_vault(self):
        path = self.folder / 'selected-client.json'
        cfg = {'client_id': CLIENT, 'client_secret': SECRET, 'auth_uri': auth.AUTH_URL,
               'token_uri': auth.TOKEN_URL, 'redirect_uris': ['http://localhost']}
        for bad in ({'web': cfg}, {'installed': dict(cfg, token_uri='https://untrusted.invalid/token')},
                    {'installed': dict(cfg, redirect_uris=['http://other.invalid'])}):
            path.write_text(json.dumps(bad))
            with self.assertRaises(UploadError):
                self.service.import_client(path)
        path.write_text(json.dumps({'installed': cfg}))
        self.service.import_client(path)
        self.assertIsNone(self.vault.get('refresh'))
        self.assertTrue(path.exists())
        self.assertFalse(self.http.calls)
        self.service.account.grant = lambda *_: ('one-time-code', 'verifier', 'http://localhost:42555/')
        self.http.scopes = auth.SCOPES[0]
        with self.assertRaisesRegex(UploadError, 'both upload and read-only'):
            self.service.sign_in()
        self.assertIsNone(self.vault.get('refresh'))
        self.http.scopes = ' '.join(auth.SCOPES)
        self.assertEqual(self.service.sign_in(), OWNER)
        self.assertEqual(self.http.tokens[-1]['code_verifier'], ['verifier'])
        self.assertEqual(self.http.tokens[-1]['client_secret'], [SECRET])
        self.assertNotIn(ACCESS, self.vault.data.values())
        self.assertEqual(self.reopen().account.token(), ACCESS)
        self.assertEqual(self.http.tokens[-1]['grant_type'], ['refresh_token'])
        self.service.sign_out()
        self.assertIsNone(self.vault.get('refresh'))

    def test_browser_loopback_pkce_and_state_without_opening_a_browser_or_listener(self):
        opened, handler_codes = {}, []
        def setup(server, address, handler):
            self.assertEqual(address, ('127.0.0.1', 0))
            server.server_port, server.handler = 49211, handler
        def browser(url, new):
            self.assertEqual(new, 1)
            self.assertEqual(url.split('?')[0], auth.AUTH_URL)
            opened.update(parse_qs(urlsplit(url).query))
            return True
        def handle(server):
            req = object.__new__(server.handler)
            req.server, req.wfile = server, io.BytesIO()
            req.send_response, req.send_header, req.end_headers = handler_codes.append, Mock(), Mock()
            trial = len(handler_codes)
            req.headers = {'Host': 'other.invalid' if trial == 1 else 'localhost:49211'}
            req.path = '/?' + urlencode({'code': 'stub-code', 'state': 'wrong' if trial == 0 else opened['state'][0]})
            req.do_GET()
        with patch.object(auth.HTTPServer, '__init__', setup), patch.object(auth.HTTPServer, 'server_close'), \
                patch.object(auth.HTTPServer, 'handle_request', handle), patch.object(auth.webbrowser, 'open', browser):
            code, verifier, redirect = auth.browser_grant(CLIENT, lambda: False)
        self.assertEqual(handler_codes, [400, 400, 200])
        self.assertEqual((code, redirect), ('stub-code', 'http://localhost:49211/'))
        self.assertEqual(set(opened['scope'][0].split()), set(auth.SCOPES))
        self.assertEqual(opened['code_challenge_method'], ['S256'])
        self.assertEqual(opened['code_challenge'][0], base64.urlsafe_b64encode(
                         hashlib.sha256(verifier.encode()).digest()).decode().rstrip('='))

    def test_vault_policy_and_http_diagnostics_fail_closed(self):
        with patch.object(auth.sys, 'platform', 'linux'), patch('keyring.get_keyring') as fallback:
            with self.assertRaisesRegex(UploadError, 'native credential vault'):
                auth.NativeVault().put('client', SECRET)
            fallback.assert_not_called()
        with patch.object(auth.NativeVault, '_backend', side_effect=ValueError(SECRET)):
            with self.assertRaises(UploadError) as caught:
                auth.NativeVault().get('client')
        self.assertNotIn(SECRET, str(caught.exception))
        with patch.object(auth.http.client, 'HTTPSConnection') as conn:
            conn.return_value.request.side_effect = OSError(SECRET)
            with self.assertRaises(InterruptedRequest) as caught:
                auth.GoogleHTTPS().request('POST', auth.TOKEN_URL, {'Authorization': ACCESS}, b'')
            self.assertNotIn(SECRET, str(caught.exception))
            conn.return_value.set_debuglevel.assert_called_once_with(0)

    def test_platform_keyring_is_selected_directly_without_touching_a_real_vault(self):
        for platform, module, name in (('win32', 'keyring.backends.Windows', 'WinVaultKeyring'),
                                       ('darwin', 'keyring.backends.macOS', 'Keyring')):
            fake = Mock()
            fake.priority = 5
            backend = SimpleNamespace(**{name: lambda: fake})
            with self.subTest(platform=platform), patch.object(auth.sys, 'platform', platform), \
                    patch.dict(sys.modules, {module: backend}):
                vault = auth.NativeVault()
                vault.put('session.test', 'fixture-uri')
                fake.set_password.assert_called_once_with('TeslaCam.Desktop.YouTube.session.test',
                                                           'TeslaCam', 'fixture-uri')
                if platform == 'win32':
                    self.assertEqual(fake.persist, 'local machine')
                vault.forget('session.test')
                fake.delete_password.assert_called_once()

    def test_frozen_tls_uses_packaged_roots_checks_host_and_rejects_truncated_responses(self):
        log_path = self.folder / 'must-not-write-keys.log'
        http = auth.GoogleHTTPS()
        with patch.dict(os.environ, {'SSLKEYLOGFILE': str(log_path)}), \
                patch.object(auth.certifi, 'where', wraps=auth.certifi.where) as packaged_bundle, \
                patch.object(auth.http.client, 'HTTPSConnection') as conn:
            response = conn.return_value.getresponse.return_value
            response.length, response.status = 2, 200
            response.read.return_value = b'{}'
            response.getheaders.return_value = []
            self.assertEqual(http.request('POST', auth.TOKEN_URL, {}, b'').status, 200)
            ctx = conn.call_args.kwargs['context']
            self.assertTrue(ctx.check_hostname)
            self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
            self.assertGreater(len(ctx.get_ca_certs()), 0)
            self.assertIsNone(ctx.keylog_filename)
            packaged_bundle.assert_called_once_with()
            self.assertFalse(log_path.exists())
            response.length = 5
            with self.assertRaises(InterruptedRequest):
                http.request('PUT', self.http.uri, {}, b'')
        with patch.object(auth.certifi, 'where', return_value=str(self.folder / 'missing-ca.pem')), \
                patch.object(auth.http.client, 'HTTPSConnection') as conn:
            with self.assertRaisesRegex(UploadError, 'bundled TLS trust store'):
                auth.GoogleHTTPS().request('POST', auth.TOKEN_URL, {}, b'')
            conn.assert_not_called()


class DialogTests(Fixture):
    def setUp(self):
        super().setUp()
        from PySide6.QtWidgets import QApplication
        from teslacam.theme import install
        self.app = QApplication.instance() or QApplication([])
        if not self.app.property('teslacamThemeInstalled'):
            install(self.app)

    def until(self, condition):
        end = time.monotonic() + 8
        while time.monotonic() < end and not condition():
            self.app.processEvents()
            time.sleep(.005)
        self.assertTrue(condition())
        self.app.processEvents()

    def dialog(self, **kwargs):
        from teslacam.upload_ui import UploadDialog
        with patch('teslacam.upload_ui.YouTube', return_value=self.service):
            dialog = UploadDialog(self.store, **kwargs)
        self.addCleanup(dialog.close)
        dialog.resize(640, 490)
        dialog.show()
        self.until(lambda: not dialog.busy)
        return dialog

    def assert_primary(self, dialog, button):
        from PySide6.QtWidgets import QPushButton
        self.assertIs(dialog.primary_action, button)
        self.assertTrue(button.isVisible() and button.isEnabled())
        self.assertEqual([b for b in dialog.findChildren(QPushButton) if b.property('primary')], [button])

    def test_empty_hands_off_to_export_or_library_without_checking_account(self):
        with patch.object(self.service, 'library', return_value=[]), \
                patch.object(self.vault, 'get', side_effect=AssertionError('No credential reads')) as credentials:
            for can_prepare, route in ((False, 'library'), (True, 'prepare')):
                with self.subTest(route=route):
                    d = self.dialog(can_prepare=can_prepare)
                    self.assertIsNone(d.next_step)
                    self.assertEqual(d.headline.text(), 'Prepare your first upload')
                    self.assert_primary(d, d.prepare)
                    self.assertIs(d.focusWidget(), d.prepare)
                    self.assertTrue(d.prepare.isVisible())
                    self.assertTrue(d.account_toggle.isVisible())
                    self.assertFalse(any(w.isVisible() for w in (d.files, d.title, d.privacy, d.bar,
                                     d.setup, d.sign, d.check, d.watch, d.played, d.clean, d.recover, d.details_toggle)))
                    d.account_toggle.click()
                    self.assertTrue(d.import_json.isVisible() and d.sign.isVisible())
                    d.account_toggle.click()
                    d.prepare.click()
                    self.assertEqual((d.result(), d.next_step), (d.DialogCode.Accepted, route))
            credentials.assert_not_called()
        self.assertFalse(self.http.calls)

    def test_unreadable_registry_does_not_offer_an_empty_state_handoff(self):
        with patch.object(self.service, 'library', side_effect=sqlite3.OperationalError('private diagnostics')):
            d = self.dialog(can_prepare=True)
            self.assert_primary(d, d.retry)
            self.assertFalse(d.prepare.isVisible())
            self.assertNotIn('private diagnostics', d.status.text())
            d.handoff()
            self.assertIsNone(d.next_step)
        d.retry.click()
        self.until(lambda: not d.busy)
        self.assert_primary(d, d.upload)
        self.assertFalse(self.http.calls)

    def test_only_the_current_transfer_processing_review_or_cleanup_step_is_presented(self):
        dialog = self.dialog()
        def idle():
            self.until(lambda: not dialog.busy)
        self.assertFalse(self.http.calls)
        self.assertEqual(dialog.privacy.currentData(), 'private')
        self.assertEqual(dialog.files.currentData(), self.out.id)
        self.assertTrue(dialog.title.isVisible() and dialog.privacy.isVisible())
        self.assert_primary(dialog, dialog.upload)
        self.assertFalse(any(w.isVisible() for w in (dialog.bar, dialog.clean, dialog.check, dialog.recover)))
        dialog.privacy.setCurrentIndex(2)
        with patch.object(dialog, '_yes', return_value=False) as confirm:
            dialog.upload.click()
            confirm.assert_called_once()
        self.assertFalse(self.http.calls)
        waiting, release = threading.Event(), threading.Event()
        def hold_response(response):
            waiting.set()
            release.wait(5)
            return response
        self.http.on_chunk = hold_response
        try:
            with patch.object(dialog, '_yes', return_value=True):
                dialog.upload.click()
            self.until(waiting.is_set)
            self.assert_primary(dialog, dialog.pause)
            self.assertTrue(dialog.bar.isVisible())
            self.assertEqual(dialog.bar.value(), 0, 'Unacknowledged bytes must not count as progress.')
            self.assertFalse(dialog.title.isVisible() or dialog.privacy.isVisible() or dialog.clean.isVisible())
            dialog.pause.click()
        finally:
            release.set()
            idle()
        self.assertEqual(dialog.headline.text(), 'Transfer paused')
        self.assertTrue(dialog.bar.isVisible())
        self.assertEqual(dialog.bar.value(), round(1000 * BLOCK / len(DATA)))
        self.assertIn(f'{BLOCK:,} of {len(DATA):,} bytes acknowledged', dialog.acknowledgement.text())
        self.assert_primary(dialog, dialog.upload)
        self.http.on_chunk = None
        with patch.object(dialog, '_yes', side_effect=AssertionError('Resuming is not a new public upload')):
            dialog.upload.click()
            idle()
        self.assertEqual(self.http.sessions[0]['status']['privacyStatus'], 'public')
        self.assertTrue(all(thread != threading.get_ident() for _, _, thread in self.http.calls))
        self.assert_primary(dialog, dialog.check)
        self.assertFalse(any(w.isVisible() for w in (dialog.bar, dialog.privacy, dialog.watch, dialog.played, dialog.clean)))
        dialog.check.click()
        idle()
        self.assertIn('processing', dialog.headline.text())
        self.assert_primary(dialog, dialog.check)
        self.http.processing = 'succeeded'
        dialog.check.click()
        idle()
        self.assert_primary(dialog, dialog.watch)
        self.assertTrue(dialog.played.isVisible())
        self.assertFalse(dialog.clean.isVisible())
        with patch('teslacam.upload_ui.webbrowser.open', return_value=True):
            dialog.watch.click()
            idle()
        self.assert_primary(dialog, dialog.played)
        self.assertIsNone(self.service.receipt(self.out.id).owner_checked_at)
        with patch.object(dialog, '_yes', return_value=True) as confirm:
            dialog.played.click()
            idle()
            self.assertIn('quality', confirm.call_args.args[1])
        self.assertTrue(dialog.clean.isVisible())
        self.assert_primary(dialog, dialog.done_button)
        self.assertTrue(self.out.path.exists())
        with patch.object(dialog, '_yes', return_value=False) as confirm:
            dialog.clean.click()
            self.assertIn(str(self.out.path), confirm.call_args.args[1])
        self.assertTrue(self.out.path.exists())
        with patch.object(dialog, '_yes', return_value=True):
            dialog.clean.click()
            idle()
        self.assertEqual(self.trashed, [self.out.path])
        self.assertIn('receipt retained', dialog.files.currentText())
        self.assertFalse(dialog.clean.isVisible() or dialog.played.isVisible() or dialog.bar.isVisible())

    def test_uncertainty_offers_only_existing_session_or_verified_studio_recovery(self):
        from PySide6.QtWidgets import QInputDialog
        self.http.on_chunk = lambda result: reply(201, {}) if result.status == 201 else result
        d = self.dialog()
        d.upload.click()
        self.until(lambda: not d.busy)
        self.assertIn('unconfirmed', d.headline.text())
        self.assert_primary(d, d.upload)
        self.assertEqual(d.upload.text(), 'Check and resume session')
        self.assertTrue(d.studio.isVisible() and d.recover.isVisible())
        self.assertFalse(any(w.isVisible() for w in (d.clean, d.check, d.played, d.bar, d.privacy)))
        self.http.on_probe = lambda: Reply(410, {})
        d.upload.click()
        self.until(lambda: not d.busy)
        self.assert_primary(d, d.recover)
        self.assertFalse(d.upload.isVisible())
        with patch.object(QInputDialog, 'getText', return_value=(VIDEO, True)):
            d.recover.click()
            self.until(lambda: not d.busy)
        self.assert_primary(d, d.check)
        self.assertFalse(d.recover.isVisible() or d.studio.isVisible())
        self.assertEqual(len(self.http.sessions), 1)

    def test_long_paths_and_disclosures_fit_a_small_window_and_choices_stay_with_their_file(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QAbstractButton
        path = str(self.folder / ('very-long-camera-recording-' * 8 + '.mp4'))
        rows = [('long', path, None)]
        with patch.object(self.service, 'library', side_effect=lambda: list(rows)):
            d = self.dialog()
            self.assertIn('…', d.path.text())
            self.assertEqual(d.path.accessibleDescription(), path)
            self.assertEqual(d.path.toolTip(), path)
            d.title.setFocus()
            QTest.keyClick(d, Qt.Key.Key_Tab)
            self.assertIs(d.focusWidget(), d.privacy)
            QTest.keyClick(d, Qt.Key.Key_Tab)
            self.assertIs(d.focusWidget(), d.upload)
            d.title.setText('My chosen title')
            d.privacy.setCurrentIndex(1)
            d.account_toggle.click()
            d.details_toggle.click()
            self.app.processEvents()
            self.assertEqual(d.scroll.horizontalScrollBar().maximum(), 0)
            for button in d.scroll.widget().findChildren(QAbstractButton):
                if button.isVisible() and button in (*d.action_buttons, d.setup, d.sign, d.import_json, d.forget):
                    start = button.mapTo(d.scroll.widget(), QPoint()).x()
                    self.assertGreaterEqual(start, 0)
                    self.assertLessEqual(start + button.width(), d.scroll.viewport().width())
            d.resize(530, 320)
            self.until(lambda: d.scroll.verticalScrollBar().maximum() > 0)
            self.assertEqual(d.scroll.horizontalScrollBar().maximum(), 0)
            rows.append(('other', str(self.out.path), None))
            d.refresh.click()
            self.until(lambda: not d.busy)
            self.assertTrue(d.files.isVisible())
            self.assertEqual(d.files.accessibleDescription(), path)
            self.assertEqual((d.title.text(), d.privacy.currentData()), ('My chosen title', 'unlisted'))
            d.files.setCurrentIndex(1)
            self.assertEqual((d.title.text(), d.privacy.currentData()), ('TeslaCam recording', 'private'))
        self.assertFalse(self.http.calls)
