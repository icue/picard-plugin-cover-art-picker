# SPDX-License-Identifier: MIT
"""Picard 3 manual cover picker. Uses internal provider and setter interfaces."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import hashlib
import sys
import time
from weakref import WeakKeyDictionary

from PyQt6 import QtCore, QtGui, QtWidgets
from picard.plugin3.api import BaseAction, CoverArtImage, CoverArtProvider, t_
from picard.coverart.providers import cover_art_providers
from picard.coverart.setters import CoverArtSetter, CoverArtSetterMode

_prev_dont_write_bytecode = sys.dont_write_bytecode
sys.dont_write_bytecode = True
try:
    from . import sources
finally:
    sys.dont_write_bytecode = _prev_dont_write_bytecode

_RELEASES = WeakKeyDictionary()
MAX_PER_PROVIDER = 8
MAX_CANDIDATES = 96
MAX_TOTAL_BYTES = 192 * 1024 * 1024
MAX_PIXELS = 40_000_000


def remember_release(api, album, metadata, release_node):
    # Keep only the data needed by providers. Prefer Picard's raw node cache.
    try:
        _RELEASES[album] = {k: v for k, v in release_node.items()
                            if k not in ('media',)}
    except (TypeError, AttributeError):
        pass


def release_for(album):
    try:
        node = album._release_node_cache
        if isinstance(node, dict) and node:
            return node
    except (AttributeError, OSError, ValueError):
        pass
    return _RELEASES.get(album, {})


class AlbumProxy:
    """Read from real album, but isolate provider request bookkeeping/errors."""
    def __init__(self, album, collector):
        self._real = album
        self._collector = collector
        self._requests = 0

    def __getattr__(self, name):
        return getattr(self._real, name)

    def add_task(self, task_id, task_type, description, timeout=None,
                 plugin_id=None, request_factory=None):
        if request_factory is not None and self._collector.active:
            return request_factory()

    def complete_task(self, *args, **kwargs):
        pass

    def try_finalize_loading(self):
        pass

    def error_append(self, msg):
        if self._collector.active:
            self._collector.errors.append(str(msg))


class Collector:
    """One provider, independent of the normal CoverArt processing queue."""
    front_image_found = False

    def __init__(self, album, release, provider, finished):
        self.album = AlbumProxy(album, self)
        self.metadata = album.metadata
        self.release = release
        self.provider = provider
        self.callback = finished
        self.images = []
        self.errors = []
        self.active = True
        self.deadline = time.monotonic() + 40
        self.instance = None

    def start(self):
        try:
            self.instance = self.provider.provider_class(self)
            if not self.instance.enabled():
                self.finish('Provider unavailable for this release')
                return
            state = self.instance.queue_images()
            if state != CoverArtProvider.QueueState.WAIT:
                self.finish()
        except Exception as exc:
            self.finish(f'{type(exc).__name__}: {exc}')

    def queue_put(self, image):
        if not self.active or len(self.images) >= MAX_PER_PROVIDER:
            return
        try:
            if image.is_front_image() and image.can_be_saved_to_metadata:
                self.images.append(image)
        except (AttributeError, TypeError):
            pass

    def next_in_queue(self):
        self.finish()

    def finish(self, error=''):
        if not self.active:
            return
        self.active = False
        if error:
            self.errors.append(error)
        self.callback(self, self.images, '; '.join(self.errors))
        self.callback = None

    def stop(self):
        self.active = False
        self.callback = None


@dataclass
class Candidate:
    source: str
    label: str
    url: str
    data: bytes
    width: int
    height: int
    digest: str
    order: int = 0
    item: object = None

    def sort_key(self):
        return sources.candidate_sort_key(self.width, self.height, len(self.data), self.order)


def read_local(path):
    with open(path, 'rb') as handle:
        data = handle.read(sources.MAX_IMAGE + 1)
    if len(data) > sources.MAX_IMAGE:
        raise ValueError('Local image exceeds 16 MiB')
    return '', data


def inspect_image(data, edge=220):
    # Validate dimensions before decoding. Decode a scaled preview, not full image.
    arr = QtCore.QByteArray(data)
    buf = QtCore.QBuffer(arr)
    buf.open(QtCore.QIODevice.OpenModeFlag.ReadOnly)
    reader = QtGui.QImageReader(buf)
    reader.setDecideFormatFromContent(True)
    size = reader.size()
    w, h = size.width(), size.height()
    if w <= 0 or h <= 0 or w * h > MAX_PIXELS:
        raise ValueError('Unsupported image or image exceeds 40 megapixels')
    if bytes(reader.format()).lower() not in (b'jpeg', b'jpg', b'png', b'webp', b'bmp', b'gif'):
        raise ValueError('Unsupported image format')
    reader.setScaledSize(size.scaled(edge, edge, QtCore.Qt.AspectRatioMode.KeepAspectRatio))
    image = reader.read()
    if image.isNull():
        raise ValueError('Image decode failed')
    return w, h, QtGui.QPixmap.fromImage(image)


class PickerDialog(QtWidgets.QDialog):
    def __init__(self, album, parent=None):
        super().__init__(parent)
        self.album = album
        self.album_id = album.id
        self.alive = True
        self.started = False
        self.pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix='cover-picker')
        self.jobs = {}
        self.collectors = []
        self.candidates = []
        self.by_hash = {}
        self.total_bytes = 0
        self.counts = {}
        self.errors = {}
        self.pending_sources = set()
        self.setWindowTitle('Cover Art Picker / 封面选择')
        screen = (parent.screen() if parent is not None else None) or QtWidgets.QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            win_w = max(1000, int(avail.width() * 0.71))
            win_h = max(720, int(avail.height() * 0.82))
        else:
            win_w, win_h = 1812, 1120
        self.resize(win_w, win_h)
        layout = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        self.artist = QtWidgets.QLineEdit(album.metadata['albumartist'] or album.metadata['artist'] or '')
        self.title = QtWidgets.QLineEdit(album.metadata['album'] or '')
        form.addRow('Artist / 艺术家', self.artist); form.addRow('Album / 专辑', self.title)
        layout.addLayout(form)
        self.search_btn = QtWidgets.QPushButton('Search / 搜索全部来源')
        self.search_btn.clicked.connect(self.start_search); layout.addWidget(self.search_btn)
        self.status = QtWidgets.QLabel(
            'Search queries Apple Music, NetEase, QQ Music, Deezer, Bandcamp and enabled Picard providers. '
            'Covers are sorted by resolution (highest first).'
        )
        self.status.setWordWrap(True); layout.addWidget(self.status)
        split = QtWidgets.QSplitter()
        self.list = QtWidgets.QListWidget(); self.list.setViewMode(QtWidgets.QListView.ViewMode.IconMode)
        self.list.setResizeMode(QtWidgets.QListView.ResizeMode.Adjust)
        self.list.setMovement(QtWidgets.QListView.Movement.Static)
        self.list.setIconSize(QtCore.QSize(150, 150)); self.list.setGridSize(QtCore.QSize(195, 218))
        self.list.setWordWrap(True); self.list.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.list.currentItemChanged.connect(self.selection_changed)
        split.addWidget(self.list)
        panel = QtWidgets.QWidget(); side = QtWidgets.QVBoxLayout(panel)
        self.preview = QtWidgets.QLabel('Select an image / 选择封面'); self.preview.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumSize(360, 360); side.addWidget(self.preview)
        self.details = QtWidgets.QLabel(); self.details.setWordWrap(True); self.details.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        side.addWidget(self.details); side.addStretch(); split.addWidget(panel)
        split.setSizes([int(win_w * 0.67), int(win_w * 0.33)]); layout.addWidget(split, 1)
        self.log = QtWidgets.QPlainTextEdit(); self.log.setReadOnly(True); self.log.setMaximumHeight(125)
        layout.addWidget(self.log)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        self.apply_btn = buttons.addButton('Apply selected cover / 应用封面', QtWidgets.QDialogButtonBox.ButtonRole.AcceptRole)
        self.apply_btn.setEnabled(False); self.apply_btn.clicked.connect(self.apply_cover)
        buttons.rejected.connect(self.reject); layout.addWidget(buttons)
        self.timer = QtCore.QTimer(self); self.timer.timeout.connect(self.poll); self.timer.start(150)
        self.finished.connect(self.cleanup)
        self.load_existing()

    def load_existing(self):
        try:
            for image in self.album.metadata.images:
                if image.is_front_image() and image.data:
                    self.add_candidate('Current / 当前', 'Existing front cover', '', image.data)
                    break
        except Exception as exc:
            self.errors['Current'] = str(exc)

    def submit(self, source, kind, fn, *args, context=None):
        if self.alive:
            f = self.pool.submit(fn, *args)
            self.jobs[f] = (source, kind, context)

    def start_search(self):
        if self.started:
            return
        if not self.title.text().strip():
            QtWidgets.QMessageBox.warning(self, 'Cover Art Picker', 'Enter an album name.')
            return
        self.started = True
        for widget in (self.search_btn, self.artist, self.title):
            widget.setEnabled(False)
        a, t = self.artist.text().strip(), self.title.text().strip()
        web_sources = (
            ('Apple Music', sources.search_apple, (t, a), sources.APPLE_HOSTS),
            ('NetEase / 网易云', sources.search_netease, (t, a), sources.NETEASE_HOSTS),
            ('QQ Music / QQ音乐', sources.search_qq, (t, a), sources.QQ_HOSTS),
            ('Deezer', sources.search_deezer, (t, a), sources.DEEZER_HOSTS),
            ('Bandcamp', sources.search_bandcamp, (t, a), sources.BANDCAMP_HOSTS),
        )
        for name, fn, args, allowed in web_sources:
            self.pending_sources.add(name)
            self.submit(name, 'search', fn, *args, context=allowed)
        release = release_for(self.album)
        # Providers read actual Picard metadata and options, not edited search text.
        for provider in cover_art_providers():
            if not provider.enabled:
                continue
            name = f'{provider.title} [Picard]'
            if name in self.pending_sources:
                name += f' ({provider.name})'
            self.pending_sources.add(name)
            c = Collector(self.album, release, provider, self.provider_finished)
            c.source = name
            self.collectors.append(c)
            # Run provider setup on the Qt main thread, as Picard does.
            c.start()
        self.refresh_status()

    def provider_finished(self, collector, images, error):
        if not self.alive:
            return
        name = collector.source
        self.pending_sources.discard(name)
        if error:
            self.errors[name] = error
        self.counts.setdefault(name, 0)
        for image in images:
            try:
                label = str(image.comment or '') or str(image.source)
                if image.datahash:
                    self.add_candidate(name, label, '', image.data)
                elif image.url and image.url.isLocalFile():
                    if collector.provider.name != 'Local Files':
                        raise ValueError('File URL rejected from non-local provider')
                    self.submit(name, 'image', read_local, image.url.toLocalFile(), context=('', label))
                elif image.url:
                    url = sources.https_image(image.url.toString())
                    sources.checked_url(url)
                    self.submit(name, 'image', sources.fetch_cover, url, (), context=(url, label))
            except Exception as exc:
                self.errors[name] = str(exc)

    def poll(self):
        if not self.alive:
            return
        for c in self.collectors:
            if c.active and time.monotonic() > c.deadline:
                c.finish('Provider timed out')
        for f in list(self.jobs):
            if not f.done():
                continue
            name, kind, context = self.jobs.pop(f)
            try:
                result = f.result()
                if kind == 'search':
                    allowed = context
                    for url, label in result:
                        self.submit(name, 'image', sources.fetch_cover, url, allowed, context=(url, label))
                else:
                    url, label = context
                    if isinstance(result, tuple):
                        resolved_url, data = result
                        url = resolved_url or url
                    else:
                        data = result
                    self.add_candidate(name, label, url, data)
            except Exception as exc:
                self.errors[name] = f'{type(exc).__name__}: {exc}'
            finally:
                if kind == 'search':
                    self.pending_sources.discard(name)
                    self.counts.setdefault(name, 0)
        self.refresh_status()

    def _insert_position(self, candidate):
        key = candidate.sort_key()
        for row in range(self.list.count()):
            existing_idx = self.list.item(row).data(QtCore.Qt.ItemDataRole.UserRole)
            if key < self.candidates[existing_idx].sort_key():
                return row
        return self.list.count()

    def add_candidate(self, name, label, url, data):
        if not data or len(data) > sources.MAX_IMAGE:
            raise ValueError('Image is empty or exceeds 16 MiB')
        digest = hashlib.sha256(data).hexdigest()
        if digest in self.by_hash:
            old = self.by_hash[digest]
            names = old.source.split(' | ')
            if name not in names:
                old.source += ' | ' + name
                old.item.setText(f'{old.source}\n{old.width} × {old.height}')
                self.counts[name] = self.counts.get(name, 0) + 1
            return
        if len(self.candidates) >= MAX_CANDIDATES or self.total_bytes + len(data) > MAX_TOTAL_BYTES:
            self.errors[name] = 'Candidate or memory limit reached'
            return
        w, h, pix = inspect_image(data)
        order = len(self.candidates)
        c = Candidate(name, label, url, data, w, h, digest, order=order)
        item = QtWidgets.QListWidgetItem(QtGui.QIcon(pix), f'{name}\n{w} × {h}')
        item.setData(QtCore.Qt.ItemDataRole.UserRole, order)
        item.setToolTip(f'{name}\n{label}\n{w} × {h} · {len(data)/1024:.0f} KiB')
        c.item = item
        row = self._insert_position(c)
        self.candidates.append(c); self.by_hash[digest] = c; self.total_bytes += len(data)
        self.counts[name] = self.counts.get(name, 0) + 1
        self.list.insertItem(row, item)
        self.list.doItemsLayout()

    def refresh_status(self):
        if not self.started:
            return
        pending = set(self.pending_sources) | {name for name, _, _ in self.jobs.values()}
        self.status.setText(f'{len(self.candidates)} unique covers / 张封面 · {len(pending)} sources running / 个来源处理中' if pending else f'{len(self.candidates)} unique covers / 张封面 · Search finished / 搜索完成')
        lines = []
        for name in sorted(set(self.counts) | set(self.errors) | pending):
            lines.append(f'{name}: {self.counts.get(name, 0)}' + (' · searching' if name in pending else '') + (f' · {self.errors[name]}' if name in self.errors else ''))
        content = '\n'.join(lines)
        if self.log.toPlainText() != content:
            self.log.setPlainText(content)

    def selection_changed(self, item, previous):
        self.apply_btn.setEnabled(item is not None)
        if item is None:
            return
        c = self.candidates[item.data(QtCore.Qt.ItemDataRole.UserRole)]
        try:
            edge = max(360, min(self.preview.width() - 16, 520))
            _, _, pix = inspect_image(c.data, edge)
            self.preview.setPixmap(pix)
        except Exception:
            self.preview.setText('Preview unavailable')
        self.details.setText(f'{c.source}\n{c.label}\n{c.width} × {c.height}\n{len(c.data)/1024:.0f} KiB\n{c.url}')

    def apply_cover(self):
        item = self.list.currentItem()
        if item is None:
            return
        if not self.album.loaded or self.album.id != self.album_id or getattr(self.album, '_pending_tasks', {}):
            QtWidgets.QMessageBox.warning(self, 'Cover Art Picker', 'Album still loading or changed. Wait for Picard tasks to finish, then try again.')
            return
        # Prevent applying to an album removed or replaced while the dialog was open.
        try:
            from picard.workspace import workspace
            if workspace().albums.get(self.album_id) is not self.album:
                raise ValueError('Album is no longer in the workspace')
        except ImportError:
            pass
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, 'Cover Art Picker', str(exc)); return
        c = self.candidates[item.data(QtCore.Qt.ItemDataRole.UserRole)]
        try:
            image = CoverArtImage(url=c.url or None, data=c.data, types=['front'], support_types=True, is_front=True)
            if not CoverArtSetter(CoverArtSetterMode.REPLACE, image, self.album, update_orig=False).set_coverart():
                raise ValueError('Picard rejected cover art')
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self, 'Cover Art Picker', str(exc)); return
        self.accept()

    def cleanup(self, _result):
        self.alive = False
        self.timer.stop()
        for c in self.collectors:
            c.stop()
        for f in self.jobs:
            f.cancel()
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.jobs.clear()


class PickAction(BaseAction):
    TITLE = t_('action.pick', 'Choose cover art from multiple sources…')

    def callback(self, objs):
        albums = list(objs)
        parent = QtWidgets.QApplication.activeWindow()
        if len(albums) != 1 or not getattr(albums[0], 'loaded', False):
            QtWidgets.QMessageBox.information(parent, 'Cover Art Picker', 'Select one fully loaded album in the right pane.')
            return
        dialog = PickerDialog(albums[0], parent)
        dialog.exec()
        dialog.deleteLater()


def enable(api):
    api.register_album_action(PickAction)
    api.register_album_metadata_processor(remember_release)
