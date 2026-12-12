"""Resumable transfers and independent, durable evidence for optional cleanup."""

import json
import os
import re
import sqlite3
import stat
import sys
import time
import unicodedata
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from threading import Event
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

from .outputs import export_name_matches, inside_source, open_verified
from .youtube_auth import API_HOSTS, DesktopAccount, GoogleHTTPS, InterruptedRequest, NativeVault, UploadError


VIDEOS = 'https://www.googleapis.com/youtube/v3/videos'
CHANNELS = 'https://www.googleapis.com/youtube/v3/channels?part=id&mine=true'
START = 'https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status&notifySubscribers=false'
PRIVACY = ('private', 'unlisted', 'public')
DEFAULT_TITLE = 'TeslaCam recording'
CHUNK = 8 * 1024 * 1024
VIDEO_ID = re.compile(r'[A-Za-z0-9_-]{11}')
CHANNEL_ID = re.compile(r'UC[A-Za-z0-9_-]{22}')


@dataclass(frozen=True)
class Receipt:
    export_id: str
    path: str
    size: int
    digest: str
    identity: str
    channel: str
    privacy: str
    title: str
    attempt: str
    phase: str
    acknowledged: int
    sent_through: int
    video_id: str | None
    processing: str
    transferred_at: str | None
    processed_at: str | None
    owner_checked_at: str | None
    trashed_at: str | None
    integrity_issue: int

    @property
    def watch_url(self):
        if self.video_id and VIDEO_ID.fullmatch(self.video_id):
            return 'https://www.youtube.com/watch?v=' + self.video_id
        return None

    @property
    def can_restart(self):
        # A previous POST may have opened a session. No video can exist unless a
        # PUT carrying its final byte was attempted (journalled BEFORE that PUT).
        return self.phase in ('opening', 'expired', 'lost') and self.sent_through < self.size

    @property
    def can_recover(self):
        return not self.video_id and (self.sent_through == self.size or
                                      self.phase in ('uncertain', 'uncertain-unavailable'))

    @property
    def can_trash(self):
        return bool(self.watch_url and self.transferred_at and self.processing == 'succeeded'
                    and self.processed_at and self.owner_checked_at and not self.trashed_at
                    and not self.integrity_issue)


SCHEMA = '''CREATE TABLE IF NOT EXISTS youtube_receipts (
    export_id TEXT PRIMARY KEY, path TEXT NOT NULL, size INTEGER NOT NULL, digest TEXT NOT NULL,
    identity TEXT NOT NULL, channel TEXT NOT NULL, privacy TEXT NOT NULL, title TEXT NOT NULL,
    attempt TEXT UNIQUE NOT NULL, phase TEXT NOT NULL, acknowledged INTEGER NOT NULL DEFAULT 0,
    sent_through INTEGER NOT NULL DEFAULT 0, video_id TEXT, processing TEXT NOT NULL DEFAULT 'unchecked',
    transferred_at TEXT, processed_at TEXT, owner_checked_at TEXT, trashed_at TEXT,
    integrity_issue INTEGER NOT NULL DEFAULT 0)'''


def _now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _session_uri(value):
    try:
        if isinstance(value, str) and value.isascii() and all(32 < ord(c) < 127 for c in value):
            parts = urlsplit(value)
            if (parts.scheme == 'https' and parts.netloc in API_HOSTS and not parts.fragment
                    and parts.path == '/upload/youtube/v3/videos'
                    and parse_qs(parts.query, max_num_fields=40).get('upload_id')):
                return value
    except ValueError:
        pass
    raise UploadError('YouTube did not supply a trusted resumable address. No video data was sent there.')


def _native_trash(path):
    from PySide6.QtCore import QFile
    # Qt 6.9 uses IFileOperation with RECYCLEONDELETE and a PreDeleteItem veto on
    # Windows; macOS uses the native trash API. Never use remove/unlink on failure.
    if sys.platform not in ('win32', 'darwin') or not QFile.supportsMoveToTrash():
        raise UploadError('Native Recycle Bin or Trash is unavailable. The copy was kept.')
    if not QFile(str(path)).moveToTrash():
        raise UploadError('The system could not move this copy to Trash. No fallback was attempted.')


def _identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _last_path_check(output):
    path = output.path
    if (not path.is_absolute() or '..' in path.parts or not export_name_matches(path, 'upload')
            or output.profile != 'upload' or inside_source(path, output.source_root)
            or any(unicodedata.category(c) in ('Cc', 'Cf') for c in str(path))):
        raise UploadError('Unsafe cleanup target. The copy was kept.')
    if sys.platform == 'win32' and (not re.fullmatch(r'[A-Za-z]:', path.drive)
            or any(p.endswith(('.', ' ')) or ':' in p or Path(p).is_reserved() for p in path.parts[1:])
            or path.resolve(strict=True) != path):
        raise UploadError('Cleanup requires a direct, ordinary local path.')
    for parent in path.parents:
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            raise UploadError('A cleanup folder is linked or unsafe. The copy was kept.')
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not info.st_ino
            or getattr(info, 'st_file_attributes', 0) & 0x400
            or _identity(info) != output.identity):
        raise UploadError('The registered file was replaced, linked or changed. The copy was kept.')


def _delay(value, fallback):
    if not value:
        return fallback
    try:
        return max(0, int(value) if value.isdigit() else parsedate_to_datetime(value).timestamp() - time.time())
    except (ValueError, TypeError, OverflowError):
        return fallback


def _part(obj, key):
    value = obj.get(key)
    return value if isinstance(value, dict) else {}


class YouTube:
    def __init__(self, store, *, vault=None, http=None, verifier=open_verified, trash=_native_trash,
                 chunk_size=CHUNK):
        if chunk_size <= 0 or chunk_size % (256 * 1024):
            raise ValueError('Chunk size must be a positive multiple of 256 KiB.')
        self.store, self._verify, self._trash, self.chunk_size = store, verifier, trash, chunk_size
        self.vault = vault if vault is not None else NativeVault()
        self.http = http if http is not None else GoogleHTTPS()
        self.account = DesktopAccount(self.vault, self.http)

    @contextmanager
    def _db(self):
        with closing(sqlite3.connect(self.store.path, timeout=5)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute(SCHEMA)
            yield db

    @contextmanager
    def _lock(self):
        # OS locks die with their process; the empty sidecar must not be unlinked.
        # Never hold a SQLite write transaction against exports across a network call.
        try:
            lock = open(str(self.store.path) + '.youtube.lock', 'a+b')
        except OSError:
            raise UploadError('The local upload lock is unavailable. Check the app data folder.') from None
        with lock:
            try:
                if os.name == 'nt':
                    import msvcrt
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise UploadError('Another YouTube action is active, or its local lock is unavailable.') from None
            try:
                yield
            finally:
                # Another app instance can change or forget the local account
                # between actions. Never keep using its previous access token.
                self.account.invalidate()

    def receipt(self, export_id):
        with self._db() as db:
            row = db.execute('SELECT * FROM youtube_receipts WHERE export_id=?', (export_id,)).fetchone()
        return Receipt(**row) if row else None

    def library(self):
        """Local only. Include retained receipts even when the file or entire source drive is gone."""
        with self._db() as db:
            receipts = {r['export_id']: Receipt(**r) for r in db.execute(
                'SELECT * FROM youtube_receipts ORDER BY rowid DESC')}
        paths = {out.id: str(out.path) for out in self.store.uploads() if out.profile == 'upload'}
        paths.update((key, r.path) for key, r in receipts.items())
        return [(key, path, receipts.get(key)) for key, path in paths.items()]

    def _update(self, export_id, **changes):
        columns = ', '.join(f'{key}=?' for key in changes)
        with self._db() as db:
            db.execute(f'UPDATE youtube_receipts SET {columns} WHERE export_id=?',
                       (*changes.values(), export_id))
        return self.receipt(export_id)

    def _output(self, export_id, receipt):
        try:
            out = self.store.get(export_id)
        except ValueError:
            raise UploadError('There is no matching app-created upload export.') from None
        if (out.id != export_id or out.profile != 'upload' or not export_name_matches(out.path, 'upload')
                or not out.path.is_absolute() or out.size <= 0 or out.identity[2] != out.size
                or not re.fullmatch(r'[0-9a-f]{64}', out.digest)
                or (receipt and (str(out.path), out.size, out.digest, json.dumps(out.identity)) !=
                    (receipt.path, receipt.size, receipt.digest, receipt.identity))):
            raise UploadError('Only the unchanged, registered upload-profile MP4 is eligible.')
        return out

    @contextmanager
    def _verified(self, out):
        entered = False
        try:
            problem = None
            with self._verify(out) as fp:
                entered = True
                try:
                    yield fp
                except UploadError as exc:
                    problem = exc  # Run the verifier's normal exit check even on pause.
        except (ValueError, OSError):
            if entered:
                self._update(out.id, integrity_issue=1)
            raise UploadError('The registered upload copy is missing, unsafe, or no longer matches '
                              'its verified contents. No cleanup is allowed for changed files.') from None
        if problem:
            raise problem

    def import_client(self, path):
        with self._lock():
            self.account.import_file(path)

    def sign_in(self, stopped=lambda: False):
        with self._lock():
            self.account.sign_in(stopped)
            return self._channel()

    def sign_out(self):
        with self._lock():
            self.account.sign_out()

    def _request(self, method, url, headers=None, body=None):
        headers = dict(headers or {})
        headers['Authorization'] = 'Bearer ' + self.account.token()
        reply = self.http.request(method, url, headers, body)
        if reply.status == 401:
            self.account.invalidate()
            raise UploadError('Authorization expired. Sign in again or retry with the same channel.')
        return reply

    def _channel(self, expected=None):
        reply = self._request('GET', CHANNELS)
        items = reply.object().get('items')
        channel = (items[0].get('id') if isinstance(items, list) and len(items) == 1
                   and isinstance(items[0], dict) else None)
        if reply.status != 200 or not isinstance(channel, str) or not CHANNEL_ID.fullmatch(channel):
            raise UploadError('Could not verify the signed-in YouTube channel. Enable YouTube Data API v3 '
                              'in your project and sign in to a channel you own.')
        if expected and channel != expected:
            raise UploadError('Sign in to the same YouTube channel that started this upload.')
        return channel

    def _begin(self, out, old, channel, privacy, title):
        attempt = uuid4().hex
        if old is None:
            with self._db() as db:
                db.execute('''INSERT INTO youtube_receipts
                           (export_id,path,size,digest,identity,channel,privacy,title,attempt,phase)
                           VALUES (?,?,?,?,?,?,?,?,?,'opening')''',
                           (out.id, str(out.path), out.size, out.digest, json.dumps(out.identity),
                            channel, privacy, title, attempt))
        else:
            self.vault.forget('session.' + old.attempt)
            self._update(out.id, attempt=attempt, phase='opening', acknowledged=0, sent_through=0, integrity_issue=0)
        body = json.dumps({'snippet': {'title': title, 'categoryId': '2', 'tags': ['teslacam-' + attempt]},
                           'status': {'privacyStatus': privacy}}).encode()
        reply = self._request('POST', START, {'Content-Type': 'application/json; charset=UTF-8',
                              'X-Upload-Content-Type': 'video/mp4', 'X-Upload-Content-Length': str(out.size)},
                              body)
        if reply.status not in (200, 201):
            raise UploadError(f'YouTube did not open an upload session (HTTP {reply.status}). '
                              'Check the project, permissions and quota before restarting.')
        uri = _session_uri(reply.header('Location'))
        self.vault.put('session.' + attempt, uri)
        return self._update(out.id, phase='active'), uri

    def _received(self, r, video_id):
        # Never clear the session credential until the returned ID commits.
        r = self._update(r.export_id, phase='transferred', acknowledged=r.size, video_id=video_id,
                         transferred_at=_now())
        self.vault.forget('session.' + r.attempt)
        return r

    def transfer(self, export_id, *, privacy='private', title=DEFAULT_TITLE, restart=False,
                 progress=lambda done, total, text: None, stop=None):
        stop = stop if stop is not None else Event()
        with self._lock(), ExitStack() as stack:
            r = self.receipt(export_id)
            if r and r.video_id:
                return r
            if restart and (not r or not r.can_restart):
                raise UploadError('A new upload could create a duplicate and is not allowed.')
            if r is not None and not restart and r.phase not in ('opening', 'active', 'uncertain'):
                raise UploadError('The previous session is unavailable. Review its receipt; '
                                  'a new upload will not be started automatically.')
            file = None
            if r is None or restart:
                if r:
                    privacy, title = r.privacy, r.title
                if privacy not in PRIVACY or not (1 <= len(title.strip()) <= 100) or re.search('[<>]', title):
                    raise UploadError('Choose a visibility and a title of 1–100 characters without < or >.')
                out = self._output(export_id, r)
                progress(0, out.size, 'Verifying the registered MP4…')
                file = stack.enter_context(self._verified(out))
                if stop.is_set():
                    raise UploadError('Paused before starting the upload.')
                channel = self._channel(r.channel if r else None)
                if stop.is_set():
                    raise UploadError('Paused before starting the upload.')
                r, uri = self._begin(out, r, channel, privacy, title.strip())
                probe = False
            else:
                uri = self.vault.get('session.' + r.attempt)
                if not uri:
                    self._update(export_id, phase='uncertain-unavailable' if r.phase == 'uncertain' else 'lost')
                    raise UploadError('The session credential is missing. Check the receipt and YouTube Studio; '
                                      'no replacement upload was started.')
                uri = _session_uri(uri)
                self._channel(r.channel)
                probe = True

            retries = 0
            while not stop.is_set():
                progress(r.acknowledged, r.size, 'Checking the existing session…' if probe
                         else 'Transferring the verified MP4…')
                if probe:
                    body, byte_range = b'', f'bytes */{r.size}'
                else:
                    if file is None:
                        out = self._output(export_id, r)
                        file = stack.enter_context(self._verified(out))
                    file.seek(r.acknowledged)
                    n = min(self.chunk_size, r.size - r.acknowledged)
                    body = file.read(n)
                    info = os.fstat(file.fileno())
                    if not n or len(body) != n or _identity(info) != out.identity or info.st_nlink != 1:
                        self._update(export_id, integrity_issue=1)
                        raise UploadError('The verified file changed while reading a chunk. Transfer paused.')
                    if stop.is_set():
                        break
                    end = r.acknowledged + n
                    byte_range = f'bytes {r.acknowledged}-{end-1}/{r.size}'
                    if end > r.sent_through:
                        r = self._update(export_id, sent_through=end)
                try:
                    reply = self._request('PUT', uri, {'Content-Type': 'video/mp4', 'Content-Range': byte_range,
                                          'Content-Length': str(len(body))}, body)
                    status = reply.status
                    retry_after = reply.header('Retry-After')
                except InterruptedRequest:
                    status, retry_after = None, None
                if status in (200, 201):
                    obj = reply.object()
                    video_id = obj.get('id')
                    if (r.sent_through != r.size or not isinstance(video_id, str)
                            or not VIDEO_ID.fullmatch(video_id)
                            or _part(obj, 'snippet').get('channelId', r.channel) != r.channel):
                        self._update(export_id, phase='uncertain')
                        raise UploadError('YouTube returned no verifiable completion receipt. Recheck this '
                                          'session or recover the video ID from Studio; do not upload again.')
                    r = self._received(r, video_id)
                    progress(r.size, r.size, 'Transferred; processing has not been checked.')
                    return r
                if status in (404, 410):
                    self._update(export_id, phase='uncertain-unavailable' if r.phase == 'uncertain' else 'expired')
                    raise UploadError('The session expired. No replacement was started. If the last bytes '
                                      'were attempted, check YouTube Studio for the existing video.')
                if status == 308:
                    header = reply.header('Range')
                    match = re.fullmatch(r'bytes=0-([0-9]{1,20})', header or '', re.I)
                    offset = int(match[1]) + 1 if match else 0
                    if ((header is not None and not match) or not r.acknowledged <= offset <= r.sent_through):
                        self._update(export_id, phase='uncertain')
                        raise UploadError('YouTube reported an inconsistent byte range. No more bytes were sent.')
                    if reply.header('Location') is not None:
                        uri = _session_uri(reply.header('Location'))
                        self.vault.put('session.' + r.attempt, uri)
                    advanced = offset > r.acknowledged
                    r = self._update(export_id, acknowledged=offset, phase='active')
                    if advanced:
                        retries = 0
                    # A zero-progress data PUT or a 308 covering the whole file
                    # needs a status probe, not a replay of the last chunk.
                    probe = offset == r.size or (not probe and not advanced)
                elif status is None or status in (408, 429, 500, 502, 503, 504):
                    probe = True
                else:
                    raise UploadError(f'YouTube declined the request (HTTP {status}). The same session '
                                      'is retained; check your account and quota before resuming.')
                if probe:
                    retries += 1
                    if retries > 3:
                        raise UploadError('Transfer paused without a completion receipt. Resume to check '
                                          'the same session; no new upload will be created.')
                wait = _delay(retry_after, 2 ** (retries - 1) if probe else 0)
                if wait > 30:
                    raise UploadError('YouTube asked to wait before retrying. Resume this session later.')
                if wait:
                    stop.wait(wait)
            raise UploadError('Transfer paused. Resume will check the existing server session.')

    def _video(self, r, video_id, parts):
        self._channel(r.channel)
        reply = self._request('GET', VIDEOS + '?' + urlencode({'part': parts, 'id': video_id}))
        items = reply.object().get('items')
        if (reply.status == 200 and isinstance(items, list) and len(items) == 1 and isinstance(items[0], dict)
                and items[0].get('id') == video_id
                and _part(items[0], 'snippet').get('channelId') == r.channel):
            return items[0]
        raise UploadError('The video was not confirmed for its original owner. Check the channel and Studio.')

    def recover(self, export_id, video_id):
        """An ID typed from Studio is only a hint, never a self-attested transfer receipt."""
        with self._lock():
            r = self.receipt(export_id)
            if not r or not r.can_recover or not VIDEO_ID.fullmatch(video_id):
                raise UploadError('Enter the 11-character Studio video ID for an uncertain final transfer.')
            item = self._video(r, video_id, 'snippet,fileDetails')
            tags = _part(item, 'snippet').get('tags')
            if (not isinstance(tags, list) or 'teslacam-' + r.attempt not in tags
                    or _part(item, 'fileDetails').get('fileSize') != str(r.size)):
                raise UploadError('The owner-only file size and unique upload marker did not both match. '
                                  'The video was not linked to this receipt.')
            return self._received(r, item['id'])

    def check_processing(self, export_id):
        with self._lock():
            r = self.receipt(export_id)
            if not r or not r.watch_url:
                raise UploadError('A confirmed YouTube transfer receipt is required first.')
            # A failed/missing owner check must not leave the UI offering cleanup.
            self._update(export_id, processing='unavailable')
            item = self._video(r, r.video_id, 'snippet,status,processingDetails')
            status = _part(item, 'processingDetails').get('processingStatus')
            if _part(item, 'status').get('uploadStatus') in ('failed', 'rejected', 'deleted'):
                status = 'failed'
            if status not in ('processing', 'succeeded', 'failed', 'terminated'):
                status = 'unavailable'
            return self._update(export_id, processing=status,
                                processed_at=(r.processed_at or _now()) if status == 'succeeded' else r.processed_at)

    def confirm_playback(self, export_id, video_id, *, confirmed=False):
        with self._lock():
            r = self.receipt(export_id)
            if (confirmed is not True or not r or not r.watch_url or r.video_id != video_id
                    or r.processing != 'succeeded' or not r.processed_at or r.trashed_at):
                raise UploadError('The owner must explicitly confirm playback quality after processing succeeds.')
            return self._update(export_id, owner_checked_at=r.owner_checked_at or _now())

    def trash_copy(self, export_id, *, confirmed_path):
        with self._lock():
            r = self.receipt(export_id)
            if not r or not r.can_trash or confirmed_path != r.path:
                raise UploadError('Cleanup requires successful processing, owner playback confirmation '
                                  'and separate confirmation of this exact path.')
            out = self._output(export_id, r)
            with self._verified(out):
                pass
            # The verifier checks again on exit. Windows native Trash requires
            # the Python file handle closed, so re-check the name immediately.
            try:
                _last_path_check(out)
                self._trash(out.path)
                try:
                    out.path.lstat()
                except FileNotFoundError:
                    pass
                else:
                    raise UploadError('The original path is still present. Trash was not confirmed; '
                                      'no additional removal was attempted.')
            except OSError:
                raise UploadError('The verified copy could not be moved to system Trash; '
                                  'no fallback was attempted.') from None
            return self._update(export_id, trashed_at=_now())
