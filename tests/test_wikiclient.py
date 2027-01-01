"""
Created on 2020-11-02

@author: wf
"""

from unittest.mock import MagicMock, patch

from basemkit.basetest import Basetest
from mwclient.errors import APIError, MaximumRetriesExceeded
from mwclient.sleep import Sleepers

from wikibot3rd.wikiclient import WikiClient
from wikibot3rd.wikiuser import WikiUser


class TestWikiClient(Basetest):
    """
    test Wiki client handling with mwclient library
    """

    def setUp(self, debug=False, profile=True):
        Basetest.setUp(self, debug=debug, profile=profile)
        self.clients = WikiClient.get_clients().values()

    def test_api_path(self):
        """
        test that the api path has no duplicate slash

        a url without a path and a script path of / produced // and
        wiki.genealogy.net answers //api.php with html instead of json
        """
        cases = [
            ("https://wiki.genealogy.net", "/", "/"),
            ("https://www.openresearch.org", "/mediawiki", "/mediawiki/"),
            ("https://www.openresearch.org/", "/mediawiki/", "/mediawiki/"),
            ("https://smw.bitplan.com", "", "/"),
            ("https://wiki.bitplan.com", "/", "/"),
        ]
        for url, script_path, expected in cases:
            api_path = WikiClient.get_api_path(url, script_path)
            self.assertEqual(expected, api_path, f"{url} + {script_path}")

    def test_needs_relogin(self):
        """
        test that a lost session of a logged in client is detected,
        see https://github.com/WolfgangFahl/py-3rdparty-mediawiki/issues/141
        """

        class SiteStub:
            """
            answers meta=userinfo as the given user or as anonymous
            """

            def __init__(self, anon: bool):
                self.anon = anon
                self.calls = 0

            def api(self, action, **kwargs):
                self.calls += 1
                userinfo = {"id": 0, "name": "127.0.0.1", "anon": ""}
                if not self.anon:
                    userinfo = {"id": 2, "name": "Wf"}
                return {"query": {"userinfo": userinfo}}

        cases = [
            # logged in, anonymous answer, expected, expected calls
            (False, True, False, 0),
            (True, False, False, 1),
            (True, True, True, 1),
        ]
        for logged_in, anon, expected, expected_calls in cases:
            client = WikiClient(WikiUser())
            client.site = SiteStub(anon)
            client._is_logged_in = logged_in
            self.assertEqual(expected, client.needs_relogin(), f"{logged_in} {anon}")
            self.assertEqual(expected_calls, client.site.calls)
        for code in ["readapidenied", "internal_api_error"]:
            client = WikiClient(WikiUser())
            client.site = MagicMock()
            client.site.api.side_effect = APIError(code, "", {})
            client._is_logged_in = True
            if code == "readapidenied":
                # a wiki with restricted reading
                self.assertTrue(client.needs_relogin())
            else:
                with self.assertRaises(APIError):
                    client.needs_relogin()

    def test_get_page_url(self):
        """
        test that the wiki is asked for the url of a page, see #67
        """
        client = WikiClient(WikiUser())
        client.site = MagicMock()
        url = "https://www.openresearch.org/wiki/Main_Page"
        page = {"title": "Main Page", "canonicalurl": url}
        client.site.api.return_value = {"query": {"pages": {"1": page}}}
        self.assertEqual(url, client.get_page_url("Main Page"))
        invalid = {"title": "a|b", "invalid": ""}
        for query in [{"pages": {"-1": invalid}}, {"interwiki": []}]:
            client.site.api.return_value = {"query": query}
            with self.assertRaises(ValueError):
                client.get_page_url("a[b")

    def test_get_user_info(self):
        """
        test getting the groups and rights of the current user, see #76
        """
        client = WikiClient(WikiUser())
        client.site = MagicMock()
        expected = {"id": 2, "name": "Wf", "groups": ["*"], "rights": ["read"]}
        client.site.api.return_value = {"query": {"userinfo": expected}}
        self.assertEqual(expected, client.get_user_info())
        client.site.api.assert_called_once_with(
            "query", meta="userinfo", uiprop="groups|rights"
        )

    def test_retry(self):
        """
        test that retries are limited and shown without the request, see #138
        """
        wiki_user = WikiUser()
        wiki_user.wikiId = "test"
        wiki_user.url = "https://test.example.org"
        wiki_user.scriptPath = ""
        client = WikiClient(wiki_user)
        client.max_retries = 2
        client.retry_timeout = 7
        with patch("wikibot3rd.wikiclient.Site") as site_class:
            client.get_site()
        kwargs = site_class.call_args.kwargs
        sleepers = Sleepers(
            kwargs["max_retries"], kwargs["retry_timeout"], kwargs["wait_callback"]
        )
        sleeper = sleepers.make(("api", {"lgpassword": "secret"}))
        with (
            patch("mwclient.sleep.time.sleep") as sleep,
            self.assertLogs("wikibot3rd", "WARNING") as logs,
        ):
            sleeper.sleep()
            sleeper.sleep()
            with self.assertRaises(MaximumRetriesExceeded):
                sleeper.sleep()
        self.assertEqual([0, 7], [call.args[0] for call in sleep.call_args_list])
        self.assertEqual(
            ["test: retry 1 of 2 in 0 s", "test: retry 2 of 2 in 7 s"],
            [record.getMessage() for record in logs.records],
        )

    def optLogin(self, client):
        """
        optionally login to the given client if necessary
        """
        error = False
        status = ""
        try:
            needsLogin = client.needsLogin()
        except BaseException as _ex:
            status = "↯"
            error = True
            loggedIn = False
        if not error:
            if needsLogin:
                loggedIn = client.login()
            else:
                loggedIn = True
        print("✅" if loggedIn else f"❌{status}", end="")
        return error, loggedIn

    def testStatistics(self):
        """
        Test the get_site_statistics method of MediaWikiAPI
        """
        errors = {}
        for i, client in enumerate(self.clients):
            print(f"{i+1:2}{client} ", end="")
            _error, loggedIn = self.optLogin(client)
            if loggedIn:
                try:
                    statistics = client.get_site_statistics()
                    # Assert that statistics is not None

                    self.assertIsNotNone(statistics, "Statistics should not be None")

                    # List of expected keys in the statistics
                    expected_keys = [
                        "pages",
                        "articles",
                        "edits",
                        "images",
                        "users",
                        "activeusers",
                        "admins",
                        "jobs",
                    ]

                    # Loop through each expected key and assert it is in statistics
                    for key in expected_keys:
                        self.assertIn(
                            key, statistics, f"Statistics should include {key} count"
                        )
                    print(statistics["pages"])
                except Exception as ex:
                    errors[client.wikiUser.wikiId] = ex
                    print(str(ex))
            else:
                print()
        error_count = len(errors)
        print(f"{error_count} errors found")
        for index, (key, value) in enumerate(errors.items()):
            print(f"{index}: {key} - {str(value)}")
        if self.inPublicCI():
            self.assertEqual(0, error_count)

    def testWikiClient(self):
        """
        test clients
        """
        for i, client in enumerate(self.clients):
            print(f"{i+1:2}{client} ", end="")
            _error, loggedIn = self.optLogin(client)
            if loggedIn:
                mainpage = client.site.site["mainpage"]
                page = client.getPage(mainpage)
                print("✅" if page.exists else "❌", end="")
            print()
        pass
