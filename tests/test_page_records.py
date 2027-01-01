"""
Created on 2027-01-01

@author: wf
"""

import io
import os
from contextlib import redirect_stdout
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

from basemkit.basetest import Basetest

from wikibot3rd.page_records import PageRecord, PageRecords
from wikibot3rd.wikipush import WikiPush, mainEdit


class TestPageRecords(Basetest):
    """
    test editing pages with records from a file, see
    https://github.com/WolfgangFahl/py-3rdparty-mediawiki/issues/80
    """

    def setUp(self, debug=False, profile=True):
        Basetest.setUp(self, debug=debug, profile=profile)
        self.expected = [
            PageRecord("Jane Doe", "Scholar", {"gnd": "0123", "since": "2024-01-02"}),
            PageRecord("John Doe", "Scholar", {"orcid": "0000-0002-3244-5341"}),
        ]

    def test_formats(self):
        """
        test that all formats give the same records
        """
        texts = {
            "yaml": """Jane Doe:
  isA: Scholar
  gnd: 0123
  since: 2024-01-02
  homepage:
  dblp: null
John Doe:
  isA: Scholar
  orcid: 0000-0002-3244-5341
""",
            "json": """{"Jane Doe": {"isA": "Scholar", "gnd": "0123",
"since": "2024-01-02", "homepage": "", "dblp": null},
"John Doe": {"isA": "Scholar", "orcid": "0000-0002-3244-5341"}}""",
            "json list": """{"data": [
{"pageTitle": "Jane Doe", "isA": "Scholar", "gnd": "0123", "since": "2024-01-02"},
{"pageTitle": "John Doe", "isA": "Scholar", "orcid": "0000-0002-3244-5341"}]}""",
            "csv": """\ufeffpageTitle,isA,gnd,since,orcid
Jane Doe,Scholar,0123,2024-01-02,
John Doe,Scholar,,,0000-0002-3244-5341
""",
            "csv without isA": """pageTitle,gnd,since,orcid
Jane Doe,0123,2024-01-02,
John Doe,,,0000-0002-3244-5341
""",
        }
        for name, text in texts.items():
            with self.subTest(name=name):
                records = PageRecords.of_text(text, template="Scholar")
                self.assertEqual(self.expected, records)
        with patch("sys.stdin", io.StringIO(texts["yaml"])):
            self.assertEqual(self.expected, PageRecords.of_path("-"))

    def test_invalid(self):
        """
        test that invalid records are refused
        """
        for text, msg in [
            ("", "no page records"),
            ("just text", "no page records"),
            ("Jane Doe: Scholar", "record with fields expected"),
            ("Jane Doe:\n  gnd: 1", "isA or --template"),
            ("Jane Doe:\n  isA: Scholar\n  gnd: [1, 2]", "single value"),
            ("pageTitle,isA\n,Scholar\n", "pageTitle missing"),
            ("pageTitle,isA\nA,S,too many\n", "single value"),
            ("pageTitle,isA\nA,S\nA,S\n", "more than one record for A"),
        ]:
            with self.subTest(text=text):
                with self.assertRaisesRegex(ValueError, msg):
                    PageRecords.of_text(text)

    def get_page(self, title: str) -> MagicMock:
        """
        get a page mock with the given title
        """
        markups = {
            "Jane Doe": "{{Scholar\n|name=Doe\n|gnd=1\n|homepage=x\n}}\n",
            "John Doe": "{{Scholar\n|orcid=0000-0002-3244-5341\n}}\n",
            "Plain": "no template",
        }
        if title not in self.pages:
            page = MagicMock(exists=title in markups)
            page.text.return_value = markups.get(title, "")
            self.pages[title] = page
        return self.pages[title]

    def test_edit_records(self):
        """
        test that only changed pages are edited, once and with force only
        """
        records = self.expected + [
            PageRecord("Plain", "Scholar", {"gnd": "1"}),
            PageRecord("Missing", "Scholar", {"gnd": "1"}),
        ]
        for force in [False, True]:
            with self.subTest(force=force):
                self.pages = {}
                wikipush = WikiPush(None, None)
                wikipush.toWiki = MagicMock()
                wikipush.toWiki.getPage.side_effect = self.get_page
                stdout = io.StringIO()
                with redirect_stdout(stdout):
                    failed = wikipush.edit_records(records, force=force)
                self.assertEqual(["Plain", "Missing"], failed)
                for title in ["John Doe", "Plain", "Missing"]:
                    self.pages[title].edit.assert_not_called()
                edit = self.pages["Jane Doe"].edit
                if force:
                    edit.assert_called_once()
                    markup, comment = edit.call_args.args
                    for line in ["|name=Doe", "|homepage=x", "|gnd=0123"]:
                        self.assertIn(line, markup)
                    self.assertIn("|since=2024-01-02", markup)
                    self.assertNotIn("|gnd=1\n", markup)
                    self.assertEqual("edited by wikiedit: gnd, since", comment)
                else:
                    edit.assert_not_called()
                    self.assertIn("0123", stdout.getvalue())

    def test_command_line(self):
        """
        test the --record option of wikiedit
        """
        with TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "records.yaml")
            with open(path, "w") as record_file:
                record_file.write("John Doe:\n  orcid: 0000-0002-3244-5341\n")
            args = ["-t", "test", "-r", path, "--template", "Scholar"]
            with patch("wikibot3rd.wikipush.WikiPush") as wikipush_class:
                edit_records = wikipush_class.return_value.edit_records
                for failed, exit_code in [([], 0), (["John Doe"], 1)]:
                    edit_records.return_value = failed
                    self.assertEqual(exit_code, mainEdit(args) or 0)
                    edit_records.assert_called_with(self.expected[1:], force=False)
                edit_records.reset_mock()
                self.assertEqual(2, mainEdit(args + ["--property", "gnd"]))
                edit_records.assert_not_called()
