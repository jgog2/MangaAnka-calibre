import unittest
from types import SimpleNamespace

from calibre_plugins.manganana.discovery.page_format import hide_webtoons
from calibre_plugins.manganana.providers.mangadex_source import page_format


def row(title, **extra):
    return dict(title=title, **extra)


class PageFormatTests(unittest.TestCase):
    def kept(self, rows, candidates=(), known=None):
        return [item['title'] + item.get('source', '') for item in hide_webtoons(rows, candidates, known)[0]]

    def test_mangadex_tag(self):
        strip = dict(originalLanguage='ko', tags=[dict(attributes=dict(name=dict(en='Long Strip')))])
        self.assertEqual('webtoon', page_format(strip))
        self.assertEqual('pages', page_format(dict(originalLanguage='ja', tags=[])))
        self.assertEqual('', page_format(dict(originalLanguage='ko')))

    def test_sources_with_only_a_title_follow_the_same_manga_elsewhere(self):
        rows = [row('Solo Leveling', page_format='webtoon', alternate_titles=['Only I Level Up']),
                row('Solo leveling', source=' pill'), row('Only I Level Up', source=' weeb'),
                row('Solo Leveling: Ragnarok', source=' pill'), row('Berserk', page_format='pages'), row('Berserk', source=' pill')]
        self.assertEqual(['Solo Leveling: Ragnarok pill', 'Berserk', 'Berserk pill'], self.kept(rows))

    def test_older_manhwa_and_unclear_listings_stay(self):
        rows = [row('The Breaker', type='Manhwa', year=2007), row('Unknown', type='Manhwa'), row('New One', type='Manhua', year=2020)]
        self.assertEqual(['The Breaker', 'Unknown'], self.kept(rows))
        # The same title is a Japanese manga somewhere, so nothing is assumed.
        self.assertEqual(['Gate'], self.kept([row('Gate')], [
            SimpleNamespace(country='KR', start_year=2020, titles=('Gate',)), SimpleNamespace(country='JP', start_year=2011, titles=('Gate',))]))

    def test_anilist_country_and_later_result_pages(self):
        known = {}
        tower = SimpleNamespace(country='KR', start_year=2018, titles=('Omniscient Reader',))
        self.assertEqual([], self.kept([row('Omniscient Reader')], [tower], known))
        self.assertEqual([], self.kept([row('Omniscient Reader', source=' late')], (), known))


if __name__ == '__main__':
    unittest.main()
