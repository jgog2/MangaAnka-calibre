"""Mailbox button, new-chapter inbox and its background bookmark check."""
import time
from qt.core import (QCheckBox, QColor, QDateTime, QFrame, QHBoxLayout, QLabel, QLocale, QObject,
    QPainter, QPainterPath, QPen, QPoint, QPointF, QPushButton, QRectF, QScrollArea, QSize, QSizePolicy, Qt,
    QThread, QTimer, QToolButton, QVBoxLayout, QWidget, pyqtSignal)
from calibre.constants import config_dir
from calibre_plugins.manganana.app.settings.config import prefs
from calibre_plugins.manganana.common import i18n
from calibre_plugins.manganana.common.i18n import tr
from calibre_plugins.manganana.discovery.chapter_tracking import shared_tracker, summary

UNREAD_BLUE = '#3B9DFF'
START_DELAY = 4000
POLL_INTERVAL = 15 * 60 * 1000
# Workers outlive closed dialogs until cooperative interruption completes.
_JOBS = set()


class ChapterCheckWorker(QThread):
    """Check one bookmark at a time, pausing between requests to each source."""
    checked = pyqtSignal(object, object)
    unavailable = pyqtSignal(object, str)
    pause = 1.0

    def __init__(self, jobs):
        super().__init__()
        self.jobs = jobs

    def _cancelled(self):
        if self.isInterruptionRequested():
            raise InterruptedError('Window closed')

    def run(self):
        failures, last = {}, {}
        try:
            for job in self.jobs:
                self._cancelled()
                source = job['source']
                # A source that is down or refusing requests is left alone.
                if failures.get(source.source_id, 0) >= 2:
                    self.unavailable.emit(job, 'Skipped after repeated errors from this source')
                    continue
                while time.monotonic() - last.get(source.source_id, -self.pause) < self.pause:
                    self._cancelled()
                    self.msleep(50)
                try:
                    local = source.with_cancel_check(self._cancelled) if hasattr(source, 'with_cancel_check') else source
                    with local.operation_context():
                        rows = local.get_chapters(job['row']['url'], job['language'])
                    self._cancelled()
                    failures[source.source_id] = 0
                    self.checked.emit(job, rows or [])
                except InterruptedError:
                    raise
                except Exception as exc:
                    failures[source.source_id] = failures.get(source.source_id, 0) + 1
                    self.unavailable.emit(job, str(exc)[:300])
                last[source.source_id] = time.monotonic()
        except InterruptedError:
            pass


class MailboxButton(QToolButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.unread = 0
        self.setFixedSize(36, 32)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setStyleSheet('QToolButton {background:transparent;border:1px solid transparent;border-radius:7px;padding:0;}'
            'QToolButton:hover {background:#1b2830;} QToolButton:focus {border-color:#66B7A8;}')

    def sizeHint(self):
        return QSize(36, 32)

    def set_unread(self, count):
        self.unread = count
        text = tr('New chapters: {} unread').format(count) if count else tr('New chapters')
        self.setToolTip(text)
        self.setAccessibleName(text)
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate((self.width() - 24) / 2, (self.height() - 24) / 2)
        pen = QPen(QColor('#EEF3F1'), 1.7)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin); pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen); painter.setBrush(Qt.BrushStyle.NoBrush)
        # A rounded front door, the body behind it, a raised flag and a post.
        body = QPainterPath()
        body.moveTo(7, 7); body.lineTo(17, 7)
        body.arcTo(QRectF(12, 7, 10, 10), 90, -90)
        body.lineTo(22, 18); body.lineTo(2, 18); body.lineTo(2, 12)
        body.arcTo(QRectF(2, 7, 10, 10), 180, -180)
        body.lineTo(12, 18)
        painter.drawPath(body)
        painter.drawLine(QPointF(5.2, 12.5), QPointF(8.8, 12.5))
        painter.drawLine(QPointF(12, 18), QPointF(12, 22.5))
        painter.drawLine(QPointF(17.5, 7), QPointF(17.5, 1.8))
        painter.fillRect(QRectF(17.5, 1.2, 4.5, 3.2), QColor('#EEF3F1'))
        if self.unread:
            painter.setPen(QPen(QColor('#151b1e'), 1.5))
            painter.setBrush(QColor(UNREAD_BLUE))
            painter.drawEllipse(QPointF(3, 6), 4.6, 4.6)


class NoticeRow(QFrame):
    opened = pyqtSignal(str)
    dismissed = pyqtSignal(str)

    def __init__(self, identity, notice, language):
        super().__init__()
        self.identity = identity
        self.setObjectName('chapterNotice')
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        row = QHBoxLayout(self); row.setContentsMargins(10, 9, 6, 9); row.setSpacing(9)
        self.dot = QLabel(); self.dot.setFixedSize(9, 9)
        self.dot.setStyleSheet(f'background:{UNREAD_BLUE if notice["unread"] else "transparent"};border-radius:4px;')
        row.addWidget(self.dot, 0, Qt.AlignmentFlag.AlignVCenter)
        text = QVBoxLayout(); text.setSpacing(2)
        title = QLabel(notice['title']); title.setObjectName('noticeTitle')
        numbers = summary(notice['chapters'])
        packaged = all(c['kind'] == 'volume' for c in notice['chapters'])
        if packaged:
            message = tr('1 new volume') if notice['count'] == 1 else tr('{} new volumes').format(notice['count'])
        else:
            message = tr('1 new chapter') if notice['count'] == 1 else tr('{} new chapters').format(notice['count'])
        detail = QLabel(message + (': ' + numbers if numbers else '')); detail.setObjectName('noticeDetail')
        locale = QLocale(i18n._active)
        when = locale.toString(QDateTime.fromSecsSinceEpoch(int(notice['found'])), QLocale.FormatType.ShortFormat)
        origin = QLabel(' · '.join((notice['source'], language, when))); origin.setObjectName('noticeOrigin')
        for label in (title, detail, origin):
            label.setTextFormat(Qt.TextFormat.PlainText); label.setWordWrap(True)
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            text.addWidget(label)
        row.addLayout(text, 1)
        remove = QToolButton(); remove.setText('×'); remove.setToolTip(tr('Remove'))
        remove.setAccessibleName(tr('Remove')); remove.setFixedSize(26, 26)
        remove.clicked.connect(lambda: self.dismissed.emit(self.identity))
        row.addWidget(remove, 0, Qt.AlignmentFlag.AlignTop)
        self.setAccessibleName(f'{notice["title"]}. {detail.text()}')

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.opened.emit(self.identity)
        else:
            super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.opened.emit(self.identity)
        elif event.key() == Qt.Key.Key_Delete:
            self.dismissed.emit(self.identity)
        else:
            super().keyPressEvent(event)


class InboxPanel(QFrame):
    def __init__(self, inbox):
        super().__init__(inbox.d, Qt.WindowType.Popup)
        self.inbox = inbox
        self.setObjectName('chapterInbox')
        self.setStyleSheet('''
            QFrame#chapterInbox {background:#131c22;border:1px solid #34443f;}
            QLabel {background:transparent;color:#b9c6c2;font-size:12px;}
            QLabel#inboxHeading {color:#EEF3F1;font-size:16px;font-weight:600;}
            QLabel#noticeTitle {color:#EEF3F1;font-size:13px;font-weight:600;}
            QLabel#noticeDetail {color:#8fd0c3;}
            QLabel#noticeOrigin {color:#8d9a9f;font-size:11px;}
            QFrame#chapterNotice {background:#1a262d;border:1px solid transparent;border-radius:7px;}
            QFrame#chapterNotice:hover, QFrame#chapterNotice:focus {border-color:#66B7A8;}
            QToolButton {background:transparent;border:0;color:#b9c6c2;font-size:15px;}
            QToolButton:hover {color:#EEF3F1;}
            QScrollArea, QWidget#noticeList {background:transparent;border:0;}
            QPushButton {background:#1c2930;color:#EEF3F1;border:1px solid #34443f;border-radius:7px;padding:6px 11px;}
            QPushButton:hover {border-color:#66B7A8;} QPushButton:disabled {color:#7F878B;}
            QCheckBox {color:#b9c6c2;font-size:12px;}''')
        self.setFixedWidth(410)
        box = QVBoxLayout(self); box.setContentsMargins(14, 12, 14, 12); box.setSpacing(9)
        heading = QLabel(tr('New chapters')); heading.setObjectName('inboxHeading')
        box.addWidget(heading)
        self.status = QLabel(); self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        box.addWidget(self.status)
        self.scroll = QScrollArea(); self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        box.addWidget(self.scroll)
        self.automatic = QCheckBox(tr('Check bookmarks automatically'))
        self.automatic.setChecked(bool(prefs['bookmark_auto_check']))
        self.automatic.setToolTip(tr('Checks about every 6 hours while MangaAnkā is open.'))
        self.automatic.toggled.connect(inbox.set_automatic)
        box.addWidget(self.automatic)
        actions = QHBoxLayout(); actions.setSpacing(8)
        self.check = QPushButton(tr('Check now')); self.check.clicked.connect(lambda: inbox.start(force=True))
        self.read = QPushButton(tr('Mark all as read')); self.read.clicked.connect(lambda: inbox.mark_read())
        for button in (self.check, self.read):
            button.setAutoDefault(False); actions.addWidget(button)
        actions.addStretch(1); box.addLayout(actions)
        self.rows = []
        self.shown = None

    def contents(self):
        return [(identity, notice['count'], notice['found'], notice['unread'])
                for identity, notice in self.inbox.tracker.inbox()]

    def populate(self):
        self.shown = self.contents()
        offset = self.scroll.verticalScrollBar().value()
        content = QWidget(); content.setObjectName('noticeList')
        box = QVBoxLayout(content); box.setContentsMargins(0, 0, 0, 0); box.setSpacing(6)
        self.rows = []
        for identity, notice in self.inbox.tracker.inbox():
            row = NoticeRow(identity, notice, self.inbox.language_name(notice['language']))
            row.opened.connect(self.inbox.open); row.dismissed.connect(self.inbox.dismiss)
            box.addWidget(row); self.rows.append(row)
        box.addStretch(1)
        self.scroll.setWidget(content)
        self.scroll.setVisible(bool(self.rows))
        width = self.width() - 28
        needed = box.heightForWidth(width) if box.hasHeightForWidth() else content.sizeHint().height()
        self.scroll.setFixedHeight(min(380, max(1, needed)))
        self.scroll.verticalScrollBar().setValue(offset)
        self.read.setEnabled(bool(self.inbox.tracker.unread()))
        self.refresh_status()

    def refresh_status(self):
        self.status.setText(self.inbox.status_text())
        self.check.setEnabled(self.inbox.worker is None and bool(self.inbox.bookmarks()))
        self.check.setText(tr('Checking…') if self.inbox.worker is not None else tr('Check now'))
        self.adjustSize()


class ChapterInbox(QObject):
    """Dialog-owned; closing the window interrupts any running check."""
    def __init__(self, dialog):
        super().__init__(dialog)
        self.d = dialog
        self.active = True
        self.worker = None
        self.progress = (0, 0)
        self.problems = 0
        self.rerun = False
        self.tracker = shared_tracker(config_dir)
        self.button = MailboxButton()
        self.button.clicked.connect(self.toggle_panel)
        # Share the right-hand header cell without changing the centered steps.
        grid = dialog.header.grid
        grid.removeWidget(dialog.settings_button)
        self.actions = QWidget()
        row = QHBoxLayout(self.actions); row.setContentsMargins(0, 0, 0, 0); row.setSpacing(8)
        from qt.core import QIcon, QDesktopServices, QUrl
        from calibre_plugins.manganana.presentation.choose_manga_resources import asset_root
        self.kofi = QToolButton()
        self.kofi.setIcon(QIcon(str(asset_root() / 'assets/ui/icons/kofi.png')))
        self.kofi.setIconSize(QSize(130, 26))
        self.kofi.setFixedSize(134, 30)
        self.kofi.setCursor(Qt.CursorShape.PointingHandCursor)
        self.kofi.setAccessibleName(tr('Support me on Ko-fi'))
        self.kofi.setToolTip(tr('Support me on Ko-fi'))
        self.kofi.setStyleSheet('QToolButton {background:transparent; border:1px solid transparent; padding:0; border-radius:8px;}'
                                'QToolButton:hover, QToolButton:focus {border-color:#ff9868;}')
        self.kofi.clicked.connect(lambda: QDesktopServices.openUrl(QUrl('https://ko-fi.com/jgog2')))
        row.addWidget(self.button)
        row.addWidget(self.kofi)
        row.addWidget(dialog.settings_button)
        dialog.header.header_actions = self.actions
        grid.addWidget(self.actions, 0, 2, Qt.AlignmentFlag.AlignRight)
        self.panel = None
        self.timer = QTimer(self); self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.start)
        dialog.finished.connect(self.detach)
        self.refresh()
        if self.tracker.warning:
            dialog.add_log(self.tracker.warning)
        self.timer.start(START_DELAY)

    def bookmarks(self):
        return self.d.saved_manga.store.records

    def language_name(self, code):
        from calibre_plugins.manganana.app.main import language_label
        return tr(language_label(code))

    def language_for(self, key, row, source):
        from calibre_plugins.manganana.app.main import reading_language
        fixed = getattr(source, 'content_languages', ())
        from calibre_plugins.manganana.app.settings.reader_language import supported
        chosen = supported(self.tracker.language(key, reading_language())) or reading_language()
        return fixed[0] if fixed and chosen not in fixed else chosen

    def jobs(self, force):
        from calibre_plugins.manganana.app.main import SOURCE_REGISTRY
        from calibre_plugins.manganana.providers.source_policy import is_source_enabled
        found, now = [], time.time()
        for key, row in list(self.bookmarks().items()):
            source = SOURCE_REGISTRY.get(row['source_id'])
            if source is None or not is_source_enabled(prefs, source) or source.parse_manga_ref(row['url']) is None:
                continue
            if getattr(source, 'requires_adult_preference', False) and not prefs['show_adult_search_results']:
                continue
            language = self.language_for(key, row, source)
            if self.tracker.due(key, language, now, force):
                found.append(dict(key=key, row=dict(row), source=source, language=language))
        return found

    def start(self, force=False):
        if not self.active or self.d._closing:
            return
        if self.worker is not None:
            self.rerun = True
            return
        self.timer.start(POLL_INTERVAL)
        if not force and not prefs['bookmark_auto_check']:
            return
        # An unreadable bookmarks file looks empty; do not discard its history.
        if not self.d.saved_manga.store.read_only:
            self.tracker.keep_only(set(self.bookmarks()))
        jobs = self.jobs(force)
        if not jobs:
            self.finish()
            return
        self.problems = 0
        self.progress = (0, len(jobs))
        worker = self.worker = ChapterCheckWorker(jobs)
        _JOBS.add(worker)
        worker.checked.connect(self.checked)
        worker.unavailable.connect(self.unavailable)
        worker.finished.connect(self.settled)
        worker.finished.connect(lambda w=worker: _JOBS.discard(w))
        self.d._retain_async_worker(worker)
        worker.start()
        self.refresh()

    def language_chosen(self, row):
        """Follow the language picked for a bookmark when it is not the usual one."""
        from calibre_plugins.manganana.app.main import reading_language
        from calibre_plugins.manganana.discovery.saved_manga import favorite_key
        code = self.d.language.currentData()
        key = favorite_key(row) if row else None
        if self.active and code and key in self.bookmarks():
            self.tracker.set_language(key, '' if code == reading_language() else code)
            self.soon()

    def soon(self):
        """A bookmark changed; record its starting point shortly afterwards."""
        if self.active and prefs['bookmark_auto_check']:
            self.timer.start(START_DELAY)

    def checked(self, job, rows):
        if not self.active:
            return
        self.progress = (self.progress[0] + 1, self.progress[1])
        if job['key'] in self.bookmarks():
            found = self.tracker.record(job['key'], job['language'], job['row'], rows, time.time())
            if found:
                self.d.add_log(f'[{job["row"].get("source_name") or job["row"]["source_id"]}] '
                               f'{job["row"]["title"]}: {found} new chapter(s).')
        self.refresh()

    def unavailable(self, job, error):
        if not self.active:
            return
        self.progress = (self.progress[0] + 1, self.progress[1])
        self.problems += 1
        self.tracker.attempted(job['key'], job['language'], time.time())
        self.d.add_log(f'Bookmark check · {job["row"]["title"]}: {error}')
        self.refresh()

    def settled(self):
        self.tracker.save()
        if not self.active:
            return
        self.worker = None
        if self.rerun:
            self.rerun = False
            self.timer.start(START_DELAY)
        self.finish()

    def finish(self):
        self.tracker.save()
        self.refresh()

    def refresh(self):
        self.button.set_unread(self.tracker.unread())
        if self.panel is not None and self.panel.isVisible():
            if self.panel.shown == self.panel.contents():
                self.panel.refresh_status()
            else:
                self.panel.populate()

    def status_text(self):
        if not self.bookmarks():
            return tr('Bookmark a manga with the heart beside its title. New chapters will appear here.')
        if self.worker is not None:
            return tr('Checking bookmarks: {} of {}').format(*self.progress)
        parts = []
        if not self.tracker.notices:
            parts.append(tr('No new chapters.'))
        moment = self.tracker.last_checked()
        if moment:
            when = QLocale(i18n._active).toString(QDateTime.fromSecsSinceEpoch(int(moment)), QLocale.FormatType.ShortFormat)
            parts.append(tr('Last checked: {}').format(when))
        if self.problems:
            parts.append(tr('Bookmarks that could not be checked: {}').format(self.problems))
        return ' '.join(parts) if parts else tr('Not checked yet.')

    def toggle_panel(self):
        if self.panel is None:
            self.panel = InboxPanel(self)
        self.panel.populate()
        corner = self.button.mapToGlobal(QPoint(self.button.width(), self.button.height() + 6))
        left = corner.x() - self.panel.width()
        area = self.d.screen().availableGeometry()
        left = max(area.left() + 4, min(left, area.right() - self.panel.width() - 4))
        self.panel.move(left, corner.y())
        self.panel.show()

    def set_automatic(self, enabled):
        prefs['bookmark_auto_check'] = bool(enabled)
        if enabled:
            self.timer.start(START_DELAY)

    def mark_read(self, identity=None):
        self.tracker.mark_read(identity)
        self.changed()

    def dismiss(self, identity):
        self.tracker.dismiss(identity)
        self.changed()

    def changed(self):
        self.tracker.save()
        self.button.set_unread(self.tracker.unread())
        if self.panel is not None and self.panel.isVisible():
            # Rows can request this from their own event handlers.
            QTimer.singleShot(0, self.repopulate)

    def repopulate(self):
        if self.active and self.panel is not None and self.panel.isVisible():
            self.panel.populate()

    def open(self, identity):
        notice = self.tracker.notices.get(identity)
        row = self.bookmarks().get(notice['key']) if notice else None
        if self.panel is not None:
            self.panel.hide()
        if row is None or self.d._closing:
            return
        d = self.d
        if d._download_in_progress:
            d.add_log('Finish or cancel the current download before opening a bookmark.')
            d.activity_status.setText(tr('Finish the current download before opening a bookmark.'))
            return
        if d.workflow_state.stage != 'choose_manga':
            d._set_stage('choose_manga')
        if d.workflow_mode not in ('volume', 'chapter') or (
                d.workflow_mode == 'volume' and not all(c['kind'] == 'volume' for c in notice['chapters'])):
            d._set_workflow_mode('chapter')
        d.saved_manga.show_saved()
        d._title_language = (row['url'], notice['language'])
        d.saved_manga.open(row)
        self.mark_read(identity)

    def detach(self, *_):
        if not self.active:
            return
        self.active = False
        from PyQt6 import sip
        if not sip.isdeleted(self.timer):
            self.timer.stop()
        if self.panel is not None and not sip.isdeleted(self.panel):
            self.panel.hide()
        if self.worker is not None and not sip.isdeleted(self.worker):
            self.worker.requestInterruption()
        self.tracker.save()
