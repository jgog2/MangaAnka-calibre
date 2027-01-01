"""Character names for one series from AniList, so offline translation leaves them alone."""
import json
import re

from calibre_plugins.manganana.discovery.enrichment_matching import work_title
from calibre_plugins.manganana.discovery.enrichment_sources import ANILIST_URL, EnrichmentRateLimited, _request_json
from calibre_plugins.manganana.version_info import USER_AGENT

MAX_PAGES = 5           # 25 characters each, most important first.
TITLES = 'id format synonyms title { english romaji native }'
SEARCH = 'query ($search: String!) { Page(perPage: 10) { media(search: $search, type: MANGA, sort: SEARCH_MATCH) { ' + TITLES + ' } } }'
CHARACTERS = '''query ($id: Int!, $page: Int!) {
  Media(id: $id, type: MANGA) { title { english romaji }
    characters(page: $page, perPage: 25, sort: [ROLE, RELEVANCE]) {
      pageInfo { hasNextPage } edges { role node { name { first last full } } } } }
}'''
VOLUME = re.compile(r'[\s,:–(\[-]*\b(?:v|vol|volume|ch|chapter|tome|band|tomo)s?\.?\s*\d.*$|\s*#\s*\d.*$|\s*[(\[].*$', re.I)
GENERIC = {'narrator', 'the narrator', 'narration', 'unknown'}


def series_titles(*values):
    """Possible series titles, most specific first. Volume markers in file names are dropped."""
    found = []
    for value in values:
        value = ' '.join(str(value or '').replace('_', ' ').split())
        plain = VOLUME.sub('', value).strip(' -–,:')
        found += [plain, re.sub(r'\s+\d+$', '', plain)] if plain else []
    return tuple(dict.fromkeys(value for value in found if value))


def _ask(query, variables, request):
    body, _headers = request(ANILIST_URL, method='POST', timeout=8.0,
                             data=json.dumps(dict(query=query, variables=variables)).encode('utf-8'),
                             headers={'User-Agent': USER_AGENT, 'Content-Type': 'application/json', 'Accept': 'application/json'})
    if (body or {}).get('errors'):
        raise RuntimeError('AniList returned an error.')
    return (body or {}).get('data') or {}


def find_series(titles, check, request=_request_json):
    """AniList id of the series whose own title matches exactly, or None."""
    for title in titles[:3]:
        check()
        rows = ((_ask(SEARCH, dict(search=title), request).get('Page') or {}).get('media')) or ()
        # Light novels share a title with their manga and list the same people.
        for row in sorted(rows, key=lambda item: item.get('format') == 'NOVEL'):
            own = [*(row.get('title') or {}).values(), *(row.get('synonyms') or ())]
            if work_title(title) in {work_title(value) for value in own if value}:
                return row['id']
    return None


def usable(name):
    name = ' '.join(str(name or '').replace(',', ' ').split())
    latin = re.fullmatch(r"[A-Za-zÀ-ž0-9 .'’\-]{1,40}", name) and re.search('[A-Za-z]', name)
    # "Conny no Haha" and "Zoku 3" describe unnamed people and never appear in dialogue.
    described = re.search(r'\d|\b(?:no|of|the|to|and)\b', name)
    return name if latin and not described and name.casefold() not in GENERIC and name.casefold() not in ('a', 'i') else ''


def find_names(titles, series_id, check, request=_request_json):
    """(series title, names, background names), or None when the series is not recognized."""
    series_id = series_id or find_series(titles, check, request)
    if not series_id:
        return None
    label, names, minor = titles[0] if titles else '', {}, {}
    for page in range(1, MAX_PAGES + 1):
        check()
        try:
            media = _ask(CHARACTERS, dict(id=int(series_id), page=page), request).get('Media') or {}
        except EnrichmentRateLimited:
            if page == 1:
                raise
            break       # The main characters are already here.
        title = media.get('title') or {}
        label = title.get('english') or title.get('romaji') or label
        people = media.get('characters') or {}
        for person in people.get('edges') or ():
            name = ((person or {}).get('node') or {}).get('name') or {}
            kept = names if (person or {}).get('role') in ('MAIN', 'SUPPORTING') else minor
            # First and last names are used separately in dialogue.
            for part in ((name.get('first'), name.get('last')) if name.get('first') else (name.get('full'),)):
                part = usable(part)
                if part:
                    kept.setdefault(part.casefold(), part)
        if not (people.get('pageInfo') or {}).get('hasNextPage'):
            break
    return label, tuple(names.values()), tuple(name for key, name in minor.items() if key not in names)
