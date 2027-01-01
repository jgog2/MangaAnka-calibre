"""Recognize scrolling comics (webtoons), whose long strips do not fit eReader pages. No network."""
from calibre_plugins.manganana.discovery.canonical_identity import fold_accents, normalize_identity_text

WEBTOON, PAGES = 'webtoon', 'pages'
# Korean and Chinese comics were still drawn as book pages in earlier years.
SCROLLING_SINCE = 2015


def _year(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def own_format(row):
    """What a listing says about itself: a tag first, then its type and year."""
    row = row or {}
    if row.get('page_format') in (WEBTOON, PAGES):
        return row['page_format']
    kind = str(row.get('type') or '').casefold()
    if kind == 'manga':
        return PAGES
    if kind in ('manhwa', 'manwha', 'manhua') and _year(row.get('year')) >= SCROLLING_SINCE:
        return WEBTOON
    return ''


def candidate_format(candidate):
    country = str(getattr(candidate, 'country', '') or '').upper()
    if country == 'JP':
        return PAGES
    if country in ('KR', 'CN', 'TW') and _year(getattr(candidate, 'start_year', None)) >= SCROLLING_SINCE:
        return WEBTOON
    return ''


def _keys(values):
    return {fold_accents(normalize_identity_text(value)) for value in values if value} - {''}


def hide_webtoons(rows, candidates=(), known=None):
    """(rows to keep, number hidden). known carries title evidence across result pages.

    A listing's own evidence decides. Listings without any, such as those from
    sources that report only a title, follow the same title elsewhere. When the
    evidence disagrees or is missing, the listing stays visible.
    """
    known = known if known is not None else {}
    titles = {WEBTOON: known.setdefault(WEBTOON, set()), PAGES: known.setdefault(PAGES, set())}
    for row in rows:
        verdict = own_format(row)
        if verdict:
            titles[verdict] |= _keys((row.get('title'), row.get('full_title'), *(row.get('alternate_titles') or ())))
    for candidate in candidates or ():
        verdict = candidate_format(candidate)
        if verdict:
            titles[verdict] |= _keys(candidate.titles)
    kept = []
    for row in rows:
        verdict = own_format(row)
        if not verdict:
            keys = _keys((row.get('title'), row.get('full_title')))
            if keys & titles[WEBTOON] and not keys & titles[PAGES]:
                verdict = WEBTOON
        if verdict != WEBTOON:
            kept.append(row)
    return kept, len(rows) - len(kept)
