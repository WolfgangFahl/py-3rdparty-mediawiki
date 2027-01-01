"""
Created on 2024-08-14

@author: wf
"""

import unittest

from lodstorage.action_stats import ActionStats
from mwclient import Site

from tests.base_wiki_test import BaseWikiTest
from wikibot3rd.wikiclient import WikiClient
from wikibot3rd.wikipush import WikiPush
from wikibot3rd.wikiuser import WikiUser


class TestNonSMW(BaseWikiTest):
    """
    Test functionality for non SemanticMediaWiki sites
    according to https://github.com/WolfgangFahl/py-3rdparty-mediawiki/issues/104

    Add basic support for non SMW wikis
    """

    def check_category_queries(self, host: str, path: str, category_query: str) -> str:
        """
        check the category queries with the given public non SMW wiki

        Args:
            host: the host of the wiki
            path: the script path of the wiki
            category_query: a query for a category with more than 600 pages

        Returns:
            str: the problem found, empty if the queries work
        """
        problem = ""
        client = WikiClient(WikiUser())
        client.is_smw_enabled = False
        client.site = Site(
            host,
            path=path,
            clients_useragent="smw-client-test/1.0",
            max_retries=1,
            retry_timeout=1,
            connection_options={"timeout": 10},
        )
        wikipush = WikiPush(None, None, debug=self.debug)
        wikipush.fromWiki = client
        # the API delivers at most 500 results per request
        for ask_query, limit in [(category_query, 600), ("[[Category:+]]", 1500)]:
            pages = wikipush.query(ask_query, limit=limit)
            if self.debug:
                print(f"{host} {ask_query}: {list(pages)[:10]}")
            if len(pages) != limit:
                problem += f"{ask_query}: {len(pages)} of {limit} pages "
        return problem

    def test_extract_category(self):
        """
        test extracting the category from a query
        """
        wikipush = WikiPush(None, None, debug=self.debug)
        name = "Adressbuch_in_der_Online-Erfassung/fertig"
        for ask_query, expected in [
            (f"[[Kategorie:{name}]]", name),
            ("[[Category:+]]", "+"),
        ]:
            with self.subTest(ask_query=ask_query):
                category, _mainlabel = wikipush.extract_category_and_mainlabel(
                    ask_query
                )
                self.assertEqual(expected, category)

    def test_category_query(self):
        """
        test querying categories of public non SMW wikis, more than half of them
        need to work so that a single inactive server does no harm
        """
        stats = ActionStats()
        for host, path, category_query in [
            ("wiki.genealogy.net", "/", "[[Kategorie:Adressbuch]]"),
            ("www.mediawiki.org", "/w/", "[[Category:Archived extensions]]"),
            ("wiki.archlinux.org", "/", "[[Category:Archive]]"),
            (
                "wiki.openstreetmap.org",
                "/w/",
                "[[Category:Pages unavailable in Dutch]]",
            ),
            ("de.wikivoyage.org", "/w/", "[[Kategorie:Artikel mit Geo-Vorlage]]"),
        ]:
            try:
                problem = self.check_category_queries(host, path, category_query)
            except Exception as ex:
                problem = f"{type(ex).__name__} {ex}"
            stats.add(not problem)
            print(stats.state(f"{host} category query ok", f"{host} {problem}"))
        self.assertGreater(stats.ratio, 0.5, str(stats))


if __name__ == "__main__":
    unittest.main()
