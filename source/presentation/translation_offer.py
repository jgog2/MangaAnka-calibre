"""The one language message beside a manga: switch to the reader's language, or translate."""
from qt.core import QWidget, QVBoxLayout, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy

from calibre_plugins.manganana.app.settings.reader_language import language_name, reader_language, supported
from calibre_plugins.manganana.common.i18n import tr

from calibre_plugins.manganana.discovery.canonical_identity import normalize_identity_text
from calibre_plugins.manganana.discovery.localized_titles import is_same_title


def _creator(record):
    return tuple(sorted(normalize_identity_text(record.get('author')).split()))


def in_reader_language(record):
    return reader_language() in {supported(code) for code in record.get('available_languages') or ()}


class TranslationOffer(QWidget):
    def __init__(self, dialog):
        super().__init__(dialog)
        self.d = dialog
        self.listing = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 8, 18, 0)
        card = QFrame()
        card.setObjectName('translationOffer')
        outer.addWidget(card)
        card.setStyleSheet('QFrame#translationOffer{background:#15282c;border:1px solid #3E7C72;border-radius:10px;}'
                           'QFrame#translationOffer QLabel{background:transparent;border:0;color:#edf0f5;font-size:13px;}'
                           'QFrame#translationOffer QPushButton{background:#66B7A8;color:#08131D;border:0;border-radius:8px;'
                           'padding:7px 14px;font-size:13px;font-weight:600;}'
                           'QFrame#translationOffer QPushButton:hover,QFrame#translationOffer QPushButton:focus{background:#8fd3c6;}')
        row = QHBoxLayout(card)
        row.setContentsMargins(14, 8, 10, 8)
        row.setSpacing(12)
        self.text = QLabel()
        self.text.setWordWrap(True)
        self.text.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        row.addWidget(self.text, 1)
        self.button = QPushButton()
        self.button.setAutoDefault(False)
        self.button.clicked.connect(self._clicked)
        row.addWidget(self.button)
        dialog.translation_controls.updated.connect(self.refresh)
        self.hide()

    def _native_listing(self):
        """The same manga on another source, already in the reader's language."""
        chosen = self.d.workflow_state.selected_provider_record or {}
        title = chosen.get('title') or ''
        author = _creator(chosen)
        for root in self.d.discovery_view.model().roots:
            records = root.group.records if root.group else [root.record]
            together = any(row.get('source_id') == chosen.get('source_id') and row.get('url') == chosen.get('url') for row in records)
            for row in records:
                if in_reader_language(row) and (together or title and is_same_title(row, title)
                                                and author and author == _creator(row)):
                    return row
        return None

    def refresh(self):
        d = self.d
        controls = d.translation_controls
        show = controls.offered and bool(d.loaded_metadata) and d.workflow_mode in ('volume', 'chapter')
        if show:
            self.listing = None if controls.on() else self._native_listing()
            name = language_name(reader_language())
            if self.listing:
                self.text.setText(tr('This manga is available in {} on {}.').format(
                    name, self.listing.get('source_name') or self.listing.get('source_id')))
                self.button.setText(tr('Read it in {}').format(name))
            else:
                self.text.setText(controls.caption())
                self.button.setText(tr('Undo') if controls.on() else controls.action())
        self.setVisible(show)

    def _clicked(self):
        controls = self.d.translation_controls
        if self.listing and not controls.on():
            self.d.open_listing(self.listing)
        else:
            controls.set_on(not controls.on())
