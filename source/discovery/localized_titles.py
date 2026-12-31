"""Search and show manga by its title in the reader's own language. No network."""
import re

from calibre_plugins.manganana.discovery.canonical_identity import fold_accents, normalize_identity_text

ENGLISH = ('en', '')
# Scripts written in Latin letters are what the English-only sources index.
ROMANIZED = ('ja-ro', 'ko-ro', 'zh-ro')


def _key(value):
    return fold_accents(normalize_identity_text(value))


def base_language(code):
    code = str(code or '').casefold()
    return code if code in ROMANIZED else code.split('-')[0]


def _titles(row):
    return [title for title in (row or {}).get('structured_titles') or () if isinstance(title, dict) and title.get('title')]


def foreign_title_match(query, rows):
    """(row, title) for the first result whose title in another language is what was typed."""
    wanted = _key(query)
    if not wanted:
        return None
    leading = None
    for row in rows or ():
        titles = _titles(row)
        known = {_key(title['title']) for title in titles if title.get('language') in ENGLISH + ROMANIZED}
        for title in titles:
            if title.get('language') in ENGLISH + ROMANIZED:
                continue
            key = _key(title['title'])
            if key == wanted and key not in known:
                return row, title
            if leading is None and ' ' in wanted and key.startswith(wanted + ' ') and not any(
                    name.startswith(wanted) for name in known):
                leading = row, title
    return leading


def english_title(row, candidates=()):
    """The title English-only sources most likely use."""
    ids = set(dict((row or {}).get('external_ids') or {}).items())
    for candidate in candidates or ():
        cross = getattr(candidate, 'cross_ids', None) or {}
        title = str(getattr(candidate, 'english_title', '') or '').strip()
        if title and ids & set(cross.items()):
            return title
    titles = _titles(row)
    for language in ('en', *ROMANIZED):
        found = [title['title'] for title in titles if title.get('language') == language]
        # Listings also hold abbreviations such as AoT.
        whole = [title for title in found if ' ' in title.strip()]
        if found:
            return (whole or found)[0]
    return ''


def search_alias(query, rows, candidates=()):
    """(English title, matched foreign title) for sources that only know English titles, or None."""
    match = foreign_title_match(query, rows)
    if match is None:
        return None
    alias = english_title(match[0], candidates)
    return (alias, dict(match[1])) if alias and _key(alias) != _key(query) else None


def is_same_title(row, alias):
    values = [(row or {}).get('title'), (row or {}).get('full_title'), *((row or {}).get('alternate_titles') or ())]
    return _key(alias) in {_key(value) for value in values if value}


def add_title(row, title):
    """Let a result from an English-only source answer to the title that was typed."""
    row = dict(row)
    if _key(title['title']) not in {_key(value) for value in row.get('alternate_titles') or ()}:
        row['alternate_titles'] = [*(row.get('alternate_titles') or ()), title['title']]
        row['structured_titles'] = [*(row.get('structured_titles') or ()),
                                    dict(title=title['title'], language=title.get('language') or '', primary=False)]
    return row


def title_in(row, language):
    """The title in one language, or an empty string."""
    exact = [title['title'] for title in _titles(row) if title.get('language') == language]
    near = [title['title'] for title in _titles(row) if base_language(title.get('language')) == base_language(language)]
    return (exact or near or [''])[0]


def card_titles(rows, language):
    """Titles to show on search cards for a non-English interface, by (source, id)."""
    if base_language(language) == 'en':
        return {}
    shown, works = {}, {}
    for row in rows:
        title = title_in(row, language)
        if title:
            shown[(row.get('source_id'), row.get('id') or row.get('url'))] = title
            if row.get('canonical_work_id') and row.get('_canonical_identity_confidence') == 'high':
                works.setdefault(row['canonical_work_id'], title)
    for row in rows:
        if row.get('canonical_work_id') in works and row.get('_canonical_identity_confidence') == 'high':
            shown.setdefault((row.get('source_id'), row.get('id') or row.get('url')), works[row['canonical_work_id']])
    return shown
