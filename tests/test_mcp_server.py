"""
Created on 2025-01-01

@author: wf

Tests for MCP Server
"""

import time
import unittest
from unittest.mock import MagicMock, patch

import mwclient
import mwclient.page

from tests.base_wiki_test import BaseWikiTest


class TestMCPServer(BaseWikiTest):
    """
    Unit tests for MCP Server
    """

    def test_list_wikis_impl(self):
        """Test listing configured wikis."""
        from wikibot3rd.mcp_server import list_wikis_impl

        with patch("wikibot3rd.mcp_server.WikiUser") as mock_wiki_user_class:
            mock_wiki_user_class.getWikiUsers.return_value = {
                "test.wiki.org": MagicMock(
                    wikiId="test.wiki.org",
                    url="https://test.wiki.org",
                    user="testuser",
                ),
                "another.wiki.org": MagicMock(
                    wikiId="another.wiki.org",
                    url="https://another.wiki.org",
                    user=None,
                ),
            }

            result = list_wikis_impl()

            self.assertEqual(len(result), 2)
            self.assertEqual(result[0]["wikiId"], "test.wiki.org")
            self.assertEqual(result[0]["user"], "testuser")
            self.assertEqual(result[1]["wikiId"], "another.wiki.org")
            self.assertEqual(result[1]["user"], "")

    def test_format_page(self):
        """Test page formatting."""
        from wikibot3rd.mcp_server import format_page

        mock_page = MagicMock()
        mock_page.name = "Test Page"
        mock_page.pageid = 12345
        mock_page.text.return_value = "Page content"

        result = format_page(mock_page)

        self.assertEqual(result["title"], "Test Page")
        self.assertEqual(result["pageid"], 12345)
        self.assertEqual(result["content"], "Page content")

    def test_format_search_result(self):
        """Test search result formatting."""
        from wikibot3rd.mcp_server import format_search_result

        mock_result = MagicMock()
        mock_result.name = "Search Result"
        mock_result.pageid = 123

        result = format_search_result(mock_result)

        self.assertEqual(result["title"], "Search Result")
        self.assertEqual(result["pageid"], "123")

    def test_search_page_text_and_limit(self):
        """Test that search_page searches page text and honors limit - see #140."""
        from wikibot3rd.mcp_server import search_page_impl

        mock_client = MagicMock()
        mock_site = MagicMock()
        mock_client.get_site.return_value = mock_site
        mock_site.search.return_value = iter(
            [{"title": f"Page {i}", "pageid": i} for i in range(6)]
        )

        with patch("wikibot3rd.mcp_server.get_wiki_client", return_value=mock_client):
            result = search_page_impl("test.wiki.org", "term", limit=5)

        mock_site.search.assert_called_once_with("term", what="text", limit=5)
        self.assertEqual(len(result), 5)
        self.assertEqual(result[0]["title"], "Page 0")

    def test_smw_query_limit(self):
        """Test limit precedence and the error on a cut off result - see #143."""
        from wikibot3rd.mcp_server import smw_query

        query_func = getattr(smw_query, "fn", smw_query)
        for query, limit, expected in [
            ("[[A::+]]", None, 20),
            ("[[A::+]]|limit=2", None, 2),
            ("[[A::+]]|limit=2", 5, 5),
        ]:
            with (
                self.subTest(query=query, limit=limit),
                patch("wikibot3rd.mcp_server.get_wiki_client"),
                patch(
                    "wikibot3rd.mcp_server.SMWClient.query", return_value={}
                ) as mock_query,
            ):
                query_func("test.wiki.org", query, limit)
                mock_query.assert_called_once_with(query, limit=expected)

        mock_client = MagicMock()
        # the server answers from offset 0 whatever offset is asked for
        mock_client.get_site.return_value.raw_api.return_value = {
            "query-continue-offset": 1,
            "query": {
                "printrequests": [],
                "results": {"Page 0": {}},
                "meta": {"count": 1, "offset": 0},
            },
        }
        with patch("wikibot3rd.mcp_server.get_wiki_client", return_value=mock_client):
            with self.assertRaises(ValueError):
                query_func("test.wiki.org", "[[A::+]]", 5)

    def test_lost_session(self):
        """Test that a lost session leads to a new login - see #145."""
        from wikibot3rd.mcp_server import _client_cache, get_wiki_client

        wiki_id = "test.wiki.org"
        for session_lost, login_ok, creations in [
            (False, True, 0),
            (True, True, 1),
            (True, False, 1),
        ]:
            old_client = MagicMock()
            old_client.needs_relogin.return_value = session_lost
            new_client = MagicMock(is_logged_in=login_ok)
            with (
                self.subTest(session_lost=session_lost, login_ok=login_ok),
                patch.dict(_client_cache, {wiki_id: old_client}),
                patch(
                    "wikibot3rd.mcp_server.create_wiki_client", return_value=new_client
                ) as create,
            ):
                if session_lost and not login_ok:
                    with self.assertRaises(PermissionError):
                        get_wiki_client(wiki_id)
                    self.assertIs(old_client, _client_cache[wiki_id])
                else:
                    expected = new_client if session_lost else old_client
                    self.assertIs(expected, get_wiki_client(wiki_id))
                    self.assertIs(expected, _client_cache[wiki_id])
                self.assertEqual(creations, create.call_count)

    def test_smw_query_count(self):
        """Test that format=count returns the number of results - see #86."""
        from wikibot3rd.mcp_server import smw_query

        query_func = getattr(smw_query, "fn", smw_query)
        mock_client = MagicMock()
        mock_client.get_site.return_value.raw_api.return_value = {
            "query": {"count": 42, "meta": {"type": "count"}}
        }
        with patch("wikibot3rd.mcp_server.get_wiki_client", return_value=mock_client):
            result = query_func("test.wiki.org", "[[A::+]]|format=count")
        self.assertEqual({"count": 42}, result)

    def test_search_page_by_prefix(self):
        """Test that search_page_by_prefix uses list=prefixsearch - see #137."""
        from wikibot3rd.mcp_server import search_page_by_prefix_impl

        mock_client = MagicMock()
        mock_site = MagicMock()
        mock_client.get_site.return_value = mock_site
        mock_site.api.return_value = {
            "query": {
                "prefixsearch": [
                    {"ns": 0, "title": "Prefix/1", "pageid": 1},
                    {"ns": 0, "title": "Prefix/2", "pageid": 2},
                ]
            }
        }

        with patch("wikibot3rd.mcp_server.get_wiki_client", return_value=mock_client):
            result = search_page_by_prefix_impl("test.wiki.org", "Prefix/", limit=5)

        mock_site.api.assert_called_once_with(
            "query", list="prefixsearch", pssearch="Prefix/", pslimit=5
        )
        mock_site.search.assert_not_called()
        self.assertEqual(result, ["Prefix/1", "Prefix/2"])

    def test_get_revision_by_id(self):
        """A revision ID selects the page, and ids requests both revision IDs."""
        from wikibot3rd.mcp_server import get_revision_impl

        revision = {
            "revid": 42,
            "parentid": 37,
            "timestamp": "2026-07-08T12:00:00Z",
            "user": "Editor",
            "*": "Earlier text",
        }
        with patch("wikibot3rd.mcp_server.get_wiki_client") as get_client:
            site = get_client.return_value.get_site.return_value
            site.api.return_value = {
                "query": {"pages": {"7": {"title": "Test", "revisions": [revision]}}}
            }
            result = get_revision_impl("test.wiki.org", "Test", 42)

        site.api.assert_called_once_with(
            "query", prop="revisions", revids=42, rvprop="content|timestamp|user|ids|comment"
        )
        self.assertEqual(result["revid"], 42)
        self.assertEqual(result["parentid"], 37)
        self.assertEqual(result["content"], "Earlier text")

    def test_get_revision_unknown_id(self):
        """An unknown revision still reports the requested title and ID."""
        from wikibot3rd.mcp_server import get_revision_impl

        with patch("wikibot3rd.mcp_server.get_wiki_client") as get_client:
            site = get_client.return_value.get_site.return_value
            site.api.return_value = {"query": {"badrevids": {"42": {"revid": 42}}}}
            with self.assertRaisesRegex(
                ValueError, "Revision 42 not found for page Test"
            ):
                get_revision_impl("test.wiki.org", "Test", 42)

    def test_get_revision_of_other_page(self):
        """A revision of another page is rejected."""
        from wikibot3rd.mcp_server import get_revision_impl

        with patch("wikibot3rd.mcp_server.get_wiki_client") as get_client:
            site = get_client.return_value.get_site.return_value
            site.api.return_value = {
                "query": {"pages": {"7": {"title": "Other", "revisions": [{}]}}}
            }
            site.pages.__getitem__.return_value.name = "Test"
            with self.assertRaisesRegex(
                ValueError, "Revision 42 belongs to page Other, not to page Test"
            ):
                get_revision_impl("test.wiki.org", "Test", 42)

    def test_get_revision_title_variant(self):
        """A title variant that MediaWiki normalizes to the page is accepted."""
        from wikibot3rd.mcp_server import get_revision_impl

        with patch("wikibot3rd.mcp_server.get_wiki_client") as get_client:
            site = get_client.return_value.get_site.return_value
            site.api.return_value = {
                "query": {
                    "pages": {"7": {"title": "Test page", "revisions": [{"revid": 42}]}}
                }
            }
            site.pages.__getitem__.return_value.name = "Test page"
            result = get_revision_impl("test.wiki.org", "test_page", 42)

        site.pages.__getitem__.assert_called_once_with("test_page")
        self.assertEqual(result["revid"], 42)

    def test_get_wiki_client_not_found(self):
        """Test that ValueError is raised for unknown wiki."""
        from wikibot3rd.mcp_server import get_wiki_client

        with patch("wikibot3rd.mcp_server.WikiUser") as mock_wiki_user_class:
            mock_wiki_user_class.ofWikiId.return_value = None

            with self.assertRaises(ValueError) as context:
                get_wiki_client("nonexistent.wiki.org")

            self.assertIn("not found", str(context.exception))

    def test_get_wiki_client_success(self):
        """Test getting wiki client for known wiki."""
        from wikibot3rd.mcp_server import get_wiki_client
        from wikibot3rd.wikiclient import WikiClient
        from wikibot3rd.wikiuser import WikiUser

        with patch("wikibot3rd.mcp_server.WikiUser") as mock_wiki_user_class:
            with patch("wikibot3rd.mcp_server.WikiClient") as mock_client_class:
                mock_wiki_user = MagicMock(spec=WikiUser)
                mock_wiki_user_class.ofWikiId.return_value = mock_wiki_user

                mock_client = MagicMock(spec=WikiClient)
                mock_client_class.of_wiki_user.return_value = mock_client

                result = get_wiki_client("test.wiki.org")

                mock_wiki_user_class.ofWikiId.assert_called_once_with(
                    "test.wiki.org", lenient=False
                )
                mock_client_class.of_wiki_user.assert_called_once_with(mock_wiki_user)
                self.assertEqual(result, mock_client)

    def test_preview_edit_token_generation(self):
        """Test that preview_edit_impl generates a valid token."""
        from wikibot3rd.mcp_server import PREVIEW_STORE, preview_edit_impl

        mock_client = MagicMock()
        mock_page = MagicMock()
        mock_page.text.return_value = "Old content"
        mock_client.get_page.return_value = mock_page

        with patch("wikibot3rd.mcp_server.get_wiki_client", return_value=mock_client):
            result = preview_edit_impl(
                wiki_id="test.wiki.org",
                page_title="Test Page",
                content="New content",
                summary="Test edit",
            )

            self.assertTrue(result["success"])
            self.assertIn("token", result)
            self.assertIn(result["token"], PREVIEW_STORE)
            self.assertEqual(result["old_content"], "Old content")
            self.assertEqual(result["new_content"], "New content")

    def test_commit_edit_success(self):
        """Test committing a previewed edit (CAS: preview records the base)."""
        import time

        from wikibot3rd.mcp_server import (
            PREVIEW_STORE,
            _page_base,
            commit_edit_impl,
            preview_edit_impl,
        )

        _page_base.clear()
        base_time = time.strptime("20260705120000", "%Y%m%d%H%M%S")
        mock_client = MagicMock()
        mock_page = MagicMock()
        mock_page.text.return_value = "Old content"
        mock_page.name = "Test Page"
        mock_page.last_rev_time = base_time
        mock_client.get_page.return_value = mock_page

        with patch("wikibot3rd.mcp_server.get_wiki_client", return_value=mock_client):
            preview_result = preview_edit_impl(
                wiki_id="test.wiki.org",
                page_title="Test Page",
                content="New content",
                summary="Test edit",
            )

            token = preview_result["token"]

            result = commit_edit_impl(
                wiki_id="test.wiki.org",
                page_title="Test Page",
                token=token,
            )

            self.assertTrue(result["success"])
            self.assertEqual(result["title"], "Test Page")
            # CAS (#134): the commit must pass the basetimestamp recorded at preview
            mock_client.save_page.assert_called_once_with(
                "Test Page",
                "New content",
                "Test edit",
                section=None,
                basetimestamp="20260705120000",
            )
            self.assertNotIn(token, PREVIEW_STORE)

    def test_commit_edit_invalid_token(self):
        """Test commit with invalid token fails."""
        from wikibot3rd.mcp_server import commit_edit_impl

        with self.assertRaises(ValueError) as context:
            commit_edit_impl(
                wiki_id="test.wiki.org",
                page_title="Test Page",
                token="invalid-token-123",
            )

        self.assertIn("Invalid or expired token", str(context.exception))

    def test_generate_diff(self):
        """Test diff generation."""
        from wikibot3rd.mcp_server import generate_diff

        result = generate_diff("Line 1\nLine 2", "Line 1\nLine 2")
        self.assertIn("No changes", result)

        result = generate_diff("Old content", "New content")
        self.assertIn("Old content", result)
        self.assertIn("New content", result)

    def test_set_wiki_impl(self):
        """Test setting default wiki."""
        from wikibot3rd.mcp_server import set_wiki_impl

        with patch("wikibot3rd.mcp_server.WikiUser") as mock_wiki_user_class:
            mock_wiki_user_class.ofWikiId.return_value = MagicMock()

            result = set_wiki_impl("test.wiki.org")

            self.assertTrue(result["success"])
            self.assertIn("test.wiki.org", result["message"])

    def test_set_wiki_impl_not_found(self):
        """Test setting wiki that doesn't exist."""
        from wikibot3rd.mcp_server import set_wiki_impl

        with patch("wikibot3rd.mcp_server.WikiUser") as mock_wiki_user_class:
            mock_wiki_user_class.ofWikiId.return_value = None

            with self.assertRaises(ValueError):
                set_wiki_impl("nonexistent.wiki.org")

    def test_is_logged_in_impl(self):
        """Test is_logged_in_impl returns the client's login state."""
        from wikibot3rd.mcp_server import _client_cache, is_logged_in_impl

        mock_client = MagicMock()
        mock_client.is_logged_in = True
        mock_client.needs_relogin.return_value = False
        _client_cache["test.wiki.org"] = mock_client

        result = is_logged_in_impl("test.wiki.org")

        self.assertTrue(result)
        _client_cache.pop("test.wiki.org", None)

    def test_login_impl_success(self):
        """Test login_impl returns success when login works."""
        from wikibot3rd.mcp_server import _client_cache, login_impl

        mock_wiki_user = MagicMock()
        mock_wiki_user.user = "bot"
        mock_wiki_user.getPassword.return_value = "secret"

        mock_client = MagicMock()
        mock_client.is_logged_in = True

        with patch("wikibot3rd.mcp_server.WikiUser") as mock_wu_class:
            mock_wu_class.ofWikiId.return_value = mock_wiki_user
            with patch("wikibot3rd.mcp_server.WikiClient") as mock_client_class:
                mock_client_class.of_wiki_user.return_value = mock_client
                _client_cache.pop("test.wiki.org", None)

                result = login_impl("test.wiki.org")

                self.assertTrue(result["success"])
                self.assertIn("test.wiki.org", result["message"])

    def test_login_impl_no_credentials(self):
        """Test login_impl raises ValueError when no credentials are set."""
        from wikibot3rd.mcp_server import _client_cache, login_impl

        mock_wiki_user = MagicMock()
        mock_wiki_user.user = None
        mock_wiki_user.getPassword.return_value = None

        with patch("wikibot3rd.mcp_server.WikiUser") as mock_wu_class:
            mock_wu_class.ofWikiId.return_value = mock_wiki_user
            _client_cache.pop("test.wiki.org", None)

            with self.assertRaises(ValueError) as ctx:
                login_impl("test.wiki.org")

            self.assertIn("no credentials", str(ctx.exception))

    def test_call_mediawiki_api_requires_login(self):
        """Test call_mediawiki_api raises PermissionError when not logged in."""
        from wikibot3rd.mcp_server import call_mediawiki_api_impl

        mock_client = MagicMock()
        mock_client.is_logged_in = False

        with patch("wikibot3rd.mcp_server.get_wiki_client", return_value=mock_client):
            with self.assertRaises(PermissionError) as ctx:
                call_mediawiki_api_impl(
                    "test.wiki.org", {"action": "query", "list": "recentchanges"}
                )
            self.assertIn("Not logged in", str(ctx.exception))

    def test_call_mediawiki_api_success(self):
        """Test call_mediawiki_api passes params to site.api and returns result."""
        from wikibot3rd.mcp_server import call_mediawiki_api_impl

        mock_client = MagicMock()
        mock_client.is_logged_in = True
        mock_site = MagicMock()
        mock_site.api.return_value = {"query": {"recentchanges": [{"title": "Test"}]}}
        mock_client.get_site.return_value = mock_site

        with patch("wikibot3rd.mcp_server.get_wiki_client", return_value=mock_client):
            result = call_mediawiki_api_impl(
                "test.wiki.org",
                {"action": "query", "list": "recentchanges", "rclimit": 5},
            )

        mock_site.api.assert_called_once_with("query", list="recentchanges", rclimit=5)
        self.assertIn("query", result)

    def test_call_mediawiki_api_limit(self):
        """Test call_mediawiki_api truncates oversized list results."""
        from wikibot3rd.mcp_server import call_mediawiki_api_impl

        mock_client = MagicMock()
        mock_client.is_logged_in = True
        mock_site = MagicMock()
        mock_site.api.return_value = {
            "query": {"recentchanges": [{"title": f"Page{i}"} for i in range(200)]}
        }
        mock_client.get_site.return_value = mock_site

        with patch("wikibot3rd.mcp_server.get_wiki_client", return_value=mock_client):
            result = call_mediawiki_api_impl(
                "test.wiki.org",
                {"action": "query", "list": "recentchanges"},
                limit=10,
            )

        self.assertEqual(len(result["query"]["recentchanges"]), 10)

    def test_update_section_zero_replaces_content(self):
        """Test that update_section with section 0 replaces top content."""
        from wikibot3rd.wikiclient import WikiClient

        mock_client = WikiClient.__new__(WikiClient)
        mock_page = MagicMock()

        def mock_get_page(page_title):
            return mock_page

        mock_client.get_page = mock_get_page
        mock_client.save_page(
            page_title="Test Page",
            page_content="New top content",
            page_summary="Test update",
            section="0",
        )

        mock_page.edit.assert_called_once_with(
            "New top content", "Test update", section="0"
        )

    def test_delete_and_undelete_page(self):
        """
        test delete and undelete with the functions mwclient really has, see #147
        """
        from wikibot3rd.mcp_server import delete_page_impl, undelete_page_impl

        client = MagicMock()
        client.get_site.return_value = MagicMock(spec=mwclient.Site)
        client.get_page.return_value = MagicMock(spec=mwclient.page.Page)
        site = client.get_site.return_value
        site.get_token.return_value = "token"
        args = ("test.wiki.org", "Test Page", "why")
        with patch("wikibot3rd.mcp_server.get_wiki_client", return_value=client):
            self.assertTrue(delete_page_impl(*args)["success"])
            client.get_page.return_value.delete.assert_called_once_with("why")
            self.assertTrue(undelete_page_impl(*args)["success"])
        site.post.assert_called_once_with(
            "undelete", title="Test Page", reason="why", token="token"
        )

    def test_page_history_limit(self):
        """
        test that the history has ids and comments and honors the limit, see #148
        """
        from wikibot3rd.mcp_server import get_page_history_impl

        revs = [
            {"revid": i, "parentid": i - 1, "user": "u", "comment": f"c{i}", "*": "t"}
            for i in range(9, 0, -1)
        ]
        client = MagicMock()
        revisions = client.get_page.return_value.revisions
        revisions.return_value = iter(revs)
        with patch("wikibot3rd.mcp_server.get_wiki_client", return_value=client):
            history = get_page_history_impl("test.wiki.org", "Test Page", limit=2)
        found = [(r["revid"], r["parentid"], r["comment"]) for r in history]
        self.assertEqual([(9, 8, "c9"), (8, 7, "c8")], found)
        props = revisions.call_args.kwargs["prop"].split("|")
        for prop in ["ids", "comment", "user", "timestamp", "content"]:
            self.assertIn(prop, props)

    def test_create_section_title(self):
        """
        test that the title and not the summary becomes the heading, see #135
        """
        from wikibot3rd.mcp_server import create_section_impl

        client = MagicMock()
        with patch("wikibot3rd.mcp_server.get_wiki_client", return_value=client):
            create_section_impl("test.wiki.org", "Test Page", "Effort", "* a", "why")
        client.save_page.assert_called_once_with(
            "Test Page", "* a", "why", section="new", sectiontitle="Effort"
        )

    def test_append_to_section(self):
        """
        test appending text to a section without rewriting it, see #146
        """
        import mwclient.errors

        from wikibot3rd.mcp_server import _page_base, append_to_section_impl

        text = (
            "lead\n= A =\n* a1\n\n== Sub ==\n* s1\n= B =\n= C =\n* c1\n== Sub ==\n* s2"
        )
        cases = [
            ("0", "0", "lead\n* x\n"),
            ("A", "1", "= A =\n* a1\n* x\n\n== Sub ==\n* s1\n"),
            ("2", "2", "== Sub ==\n* s1\n* x\n"),
            ("B", "3", "= B =\n* x\n"),
            ("5", "5", "== Sub ==\n* s2\n* x\n"),
        ]
        page = MagicMock()
        page.text.return_value = text
        page.last_rev_time = time.strptime("20270101120000", "%Y%m%d%H%M%S")
        client = MagicMock()
        client.get_page.return_value = page
        args = ("test.wiki.org", "Test Page")
        _page_base.clear()
        with patch("wikibot3rd.mcp_server.get_wiki_client", return_value=client):
            for section, number, expected in cases:
                with self.subTest(section=section):
                    client.save_page.reset_mock()
                    append_to_section_impl(*args, section, "* x\n", "log")
                    client.save_page.assert_called_once_with(
                        "Test Page",
                        expected,
                        "log",
                        section=number,
                        basetimestamp="20270101120000",
                    )
            # the append is no read for the edit conflict protection of #134
            self.assertEqual({}, _page_base)
            client.save_page.reset_mock()
            for section, line, msg in [
                ("Sub", "* x", "ambiguous"),
                ("Missing", "* x", "not found"),
                ("6", "* x", "not found"),
                ("A", " \n", "no text"),
            ]:
                with self.subTest(section=section, line=line):
                    with self.assertRaisesRegex(ValueError, msg):
                        append_to_section_impl(*args, section, line)
            client.save_page.assert_not_called()
            client.save_page.side_effect = mwclient.errors.APIError(
                "editconflict", "Edit conflict detected", {}
            )
            with self.assertRaisesRegex(ValueError, "append again"):
                append_to_section_impl(*args, "A", "* x")

    def test_section_numbering_matches_mediawiki(self):
        """
        Regression for #133: read-side section numbering must match the
        MediaWiki edit numbering used by update_section, including single-=
        (H1) headings and 0 = page lead. Previously the read side skipped
        single-= headings, so update_section wrote to the wrong section.
        """
        from wikibot3rd.mcp_server import (
            get_page_sections_impl,
            get_section_content_impl,
        )

        wikitext = (
            "lead text\n"
            "= Problems =\n"
            "p\n"
            "== Alpha ==\n"
            "a\n"
            "== Beta ==\n"
            "b\n"
            "= Effort =\n"
            "e\n"
        )
        mock_client = MagicMock()
        mock_page = MagicMock()
        mock_page.text.return_value = wikitext
        mock_client.get_page.return_value = mock_page

        with patch("wikibot3rd.mcp_server.get_wiki_client", return_value=mock_client):
            sections = get_page_sections_impl("test.wiki.org", "Test Page")

            # MediaWiki numbering: 0=lead (implicit), 1=Problems, 2=Alpha,
            # 3=Beta, 4=Effort - single-= headings are counted.
            self.assertEqual(
                [(s["index"], s["title"]) for s in sections],
                [(1, "Problems"), (2, "Alpha"), (3, "Beta"), (4, "Effort")],
            )

            # Every reported index must round-trip: the content fetched for
            # that index is the section whose heading we listed.
            for s in sections:
                got = get_section_content_impl(
                    "test.wiki.org", "Test Page", str(s["index"])
                )
                self.assertEqual(got["section_number"], str(s["index"]))
                self.assertEqual(got["title"], s["title"])
                # content includes the heading (what edit replaces)
                self.assertIn(f"= {s['title']} =", got["content"])

            # 'Beta' (a == heading) must be section 3, not 1 - the old bug.
            beta = next(s for s in sections if s["title"] == "Beta")
            self.assertEqual(beta["index"], 3)

            # section 0 is the lead (before the first heading)
            lead = get_section_content_impl("test.wiki.org", "Test Page", "0")
            self.assertEqual(lead["content"], "lead text\n")
            self.assertIsNone(lead["title"])


class TestMCPServerCAS(BaseWikiTest):
    """
    Compare-and-swap (CAS) tests for issue #134: update_page must never
    silently overwrite a concurrent edit (lost-update), a write requires a
    prior read in the session, and create_page never overwrites an
    existing page.
    """

    def setUp(self, debug=False, profile=True):
        super().setUp(debug=debug, profile=profile)
        import time

        from wikibot3rd.mcp_server import _page_base

        _page_base.clear()
        self.base_time = time.strptime("20260705120000", "%Y%m%d%H%M%S")
        self.mock_client = MagicMock()
        self.mock_page = MagicMock()
        self.mock_page.name = "Test Page"
        self.mock_page.text.return_value = "Old content"
        self.mock_page.last_rev_time = self.base_time
        self.mock_page.exists = True
        self.mock_client.get_page.return_value = self.mock_page

    def test_update_requires_prior_read(self):
        """CAS: an update without a prior read in the session is refused."""
        from wikibot3rd.mcp_server import update_page_impl

        with patch(
            "wikibot3rd.mcp_server.get_wiki_client", return_value=self.mock_client
        ):
            with self.assertRaises(ValueError) as context:
                update_page_impl("test.wiki.org", "Test Page", "New content", "summary")
            self.assertIn("was not read in this session", str(context.exception))
            self.mock_client.save_page.assert_not_called()

    def test_update_passes_read_time_basetimestamp(self):
        """CAS: update passes the basetimestamp recorded at READ time."""
        from wikibot3rd.mcp_server import get_page_impl, update_page_impl

        with patch(
            "wikibot3rd.mcp_server.get_wiki_client", return_value=self.mock_client
        ):
            get_page_impl("test.wiki.org", "Test Page")
            update_page_impl("test.wiki.org", "Test Page", "New content", "summary")
            self.mock_client.save_page.assert_called_once_with(
                "Test Page",
                "New content",
                "summary",
                section=None,
                basetimestamp="20260705120000",
            )

    def test_update_detects_same_user_conflict_client_side(self):
        """
        CAS: a concurrent edit is detected CLIENT-SIDE by comparing the head
        revision to the read-time base. Essential because MediaWiki
        suppresses basetimestamp editconflicts for the SAME user, and human +
        agent typically share one bot account.
        """
        import time

        from wikibot3rd.mcp_server import get_page_impl, update_page_impl

        with patch(
            "wikibot3rd.mcp_server.get_wiki_client", return_value=self.mock_client
        ):
            get_page_impl("test.wiki.org", "Test Page")
            # someone (same user!) edited after our read
            newer = time.strptime("20260705120500", "%Y%m%d%H%M%S")
            self.mock_page.revisions.return_value = iter([{"timestamp": newer}])
            with self.assertRaises(ValueError) as context:
                update_page_impl("test.wiki.org", "Test Page", "New content", "summary")
            self.assertIn("edit conflict", str(context.exception))
            self.mock_client.save_page.assert_not_called()

    def test_update_surfaces_edit_conflict(self):
        """CAS: an editconflict from the API becomes a clear ValueError."""
        import mwclient.errors

        from wikibot3rd.mcp_server import get_page_impl, update_page_impl

        self.mock_client.save_page.side_effect = mwclient.errors.APIError(
            "editconflict", "Edit conflict detected", {}
        )
        with patch(
            "wikibot3rd.mcp_server.get_wiki_client", return_value=self.mock_client
        ):
            get_page_impl("test.wiki.org", "Test Page")
            with self.assertRaises(ValueError) as context:
                update_page_impl("test.wiki.org", "Test Page", "New content", "summary")
            self.assertIn("edit conflict", str(context.exception))
            self.assertIn("re-read", str(context.exception))

    def test_update_section_is_cas_guarded(self):
        """CAS: update_section is guarded the same way as update_page."""
        from wikibot3rd.mcp_server import update_section_impl

        with patch(
            "wikibot3rd.mcp_server.get_wiki_client", return_value=self.mock_client
        ):
            with self.assertRaises(ValueError) as context:
                update_section_impl(
                    "test.wiki.org", "Test Page", "1", "New content", "summary"
                )
            self.assertIn("was not read in this session", str(context.exception))

    def test_create_page_refuses_existing(self):
        """CAS: create_page never overwrites an existing page."""
        from wikibot3rd.mcp_server import create_page_impl

        with patch(
            "wikibot3rd.mcp_server.get_wiki_client", return_value=self.mock_client
        ):
            with self.assertRaises(ValueError) as context:
                create_page_impl("test.wiki.org", "Test Page", "New content", "summary")
            self.assertIn("already exists", str(context.exception))
            self.mock_client.save_page.assert_not_called()

    def test_create_page_new_page_ok(self):
        """CAS: create_page on a missing page works and records the base."""
        from wikibot3rd.mcp_server import create_page_impl

        self.mock_page.exists = False
        saved_page = MagicMock()
        saved_page.name = "Test Page"
        saved_page.last_rev_time = self.base_time
        self.mock_client.save_page.return_value = saved_page

        with patch(
            "wikibot3rd.mcp_server.get_wiki_client", return_value=self.mock_client
        ):
            result = create_page_impl(
                "test.wiki.org", "Test Page", "New content", "summary"
            )
            self.assertTrue(result["success"])
            self.mock_client.save_page.assert_called_once_with(
                "Test Page", "New content", "summary"
            )


if __name__ == "__main__":
    unittest.main()
