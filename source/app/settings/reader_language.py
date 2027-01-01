"""The one language choice. Menus, titles, search and downloads follow it."""
from calibre_plugins.manganana.app.settings.config import prefs
from calibre_plugins.manganana.common import i18n

LANGUAGES = (('English', 'en'), ('Español', 'es'), ('Français', 'fr'), ('Deutsch', 'de'))
CODES = tuple(code for _name, code in LANGUAGES)
# How each interface language names the others in the middle of a sentence.
NAMES = {
    'en': dict(en='English', es='Spanish', fr='French', de='German'),
    'es': dict(en='inglés', es='español', fr='francés', de='alemán'),
    'fr': dict(en='anglais', es='espagnol', fr='français', de='allemand'),
    'de': dict(en='Englisch', es='Spanisch', fr='Französisch', de='Deutsch'),
}


def supported(code):
    """Regional codes count as their language: es-la is Spanish."""
    code = str(code or '').casefold().split('-')[0]
    return code if code in CODES else ''


def reader_language():
    return supported(prefs['reader_language']) or 'en'


def language_name(code):
    return NAMES[i18n.interface_language()].get(supported(code), str(code or ''))


def interface_choice():
    """Menus follow the reading language unless another one was chosen."""
    return supported(prefs['ui_language']) or reader_language()


def set_reader_language(code):
    code = supported(code) or 'en'
    prefs['reader_language'] = code
    prefs['language'] = code            # Read by title and search code.
    prefs['reading_language'] = ''


def needs_question():
    return not supported(prefs['reader_language'])


def best_guess(locales=None):
    """An earlier choice first, then the computer's language."""
    for key in ('reading_language', 'language'):
        code = supported(prefs.get(key))
        if code and code != 'en':
            return code
    if locales is None:
        from qt.core import QLocale
        locales = QLocale.system().uiLanguages()
    for locale in locales:
        code = supported(str(locale).replace('_', '-'))
        if code:
            return code
    return 'en'


def ask(parent=None):
    """One click on first launch. Closing the window uses the guess and asks again next time."""
    from qt.core import QDialog, QLabel, QPushButton, QVBoxLayout, Qt
    from calibre_plugins.manganana.presentation.mangaanka_theme import BRIGHT_SEAFOAM as accent
    guess = best_guess()
    text = lambda value: i18n.tr(value, guess)
    dialog = QDialog(parent)
    dialog.setWindowTitle('MangaAnkā')
    dialog.setObjectName('readerLanguage')
    dialog.setStyleSheet(
        'QDialog{background:#111922;} QLabel{color:#edf0f5;background:transparent;}'
        'QPushButton{background:#1b2632;color:#edf0f5;border:1px solid #354151;border-radius:9px;'
        'padding:12px 20px;font-size:16px;font-weight:600;}'
        'QPushButton:hover,QPushButton:focus{border:2px solid %s;padding:11px 19px;}' % accent)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(30, 26, 30, 26)
    layout.setSpacing(10)
    title = QLabel(text('What language do you read in?'))
    title.setStyleSheet('font-size:22px;font-weight:700;')
    title.setAlignment(Qt.AlignmentFlag.AlignCenter)
    layout.addWidget(title)
    note = QLabel(text('You can change this later in Settings.'))
    note.setStyleSheet('font-size:13px;color:#aebdbb;')
    note.setAlignment(Qt.AlignmentFlag.AlignCenter)
    layout.addWidget(note)
    layout.addSpacing(8)
    chosen = []

    def pick(code):
        chosen.append(code)
        dialog.accept()
    for name, code in LANGUAGES:
        button = QPushButton(name)
        button.setMinimumWidth(320)
        button.setDefault(code == guess)
        button.setAutoDefault(code == guess)
        button.clicked.connect(lambda _checked=False, value=code: pick(value))
        layout.addWidget(button)
        if code == guess:
            button.setFocus()
    dialog.exec()
    if chosen:
        set_reader_language(chosen[0])
    else:
        prefs['language'] = guess
        prefs['reading_language'] = ''
    return bool(chosen)
