"""
Created on 2020-05-25

@author: wf
"""

from datetime import datetime
from unittest.mock import MagicMock, patch

from lodstorage.action_stats import ActionStats
from mwclient import Site

from tests.base_wiki_test import BaseWikiTest
from wikibot3rd.smw import (
    SMW,
    QueryResultSizeExceedException,
    SMWBot,
    SMWClient,
    SplitClause,
)
from wikibot3rd.wikibot import WikiBot
from wikibot3rd.wikiclient import WikiClient


class TestSMW(BaseWikiTest):
    """test access to SemanticMediaWiki API see https://www.semantic-mediawiki.org/wiki/Help:API:ask"""

    def setUp(self, debug=False, profile=True):
        BaseWikiTest.setUp(self, debug=debug, profile=profile)
        self.getWikiUser("cr")

    # sample queries
    testask1 = """{{#ask:  [[Concept:Semantic MediaWiki Cons 2012]]
        |?Has_Wikidata_item_ID = WikiDataId
        |?Has planned finish = finish
        |?Has planned start =    start
        |?Has_location  =        location
        |  format=table  }}"""

    def testFixAsk(self):
        """
        test fixing an ask query to be made fit for API use

        related to https://github.com/WolfgangFahl/py-3rdparty-mediawiki/issues/82
        """
        smw = SMW()
        fixedAsk = smw.fixAsk(TestSMW.testask1)
        expected = """[[Concept:Semantic MediaWiki Cons 2012]]|?Has_Wikidata_item_ID=WikiDataId|?Has planned finish=finish|?Has planned start=start|?Has_location=location|format=table"""
        if self.debug:
            print(fixedAsk)
        self.assertEqual(expected, fixedAsk)

    def testGetConcept(self):
        """test extracting a concept from an ask query"""
        smw = SMW()
        fixedAsk = smw.fixAsk(TestSMW.testask1)
        concept = smw.getConcept(fixedAsk)
        if self.debug:
            print(concept)
        self.assertEqual(concept, "Semantic MediaWiki Cons 2012")

    def getSMWs(self, wikiId="smwcopy", debug: bool = False):
        """get the alternative SMW access instances for the given wiki id"""
        wikiuser = self.getSMW_WikiUser(wikiId)
        wikibot = WikiBot.ofWikiUser(wikiuser, debug=debug)
        smwbot = SMWBot(wikibot.site)
        wikiclient = WikiClient.ofWikiUser(wikiuser, debug=debug)
        # https://github.com/wikimedia/pywikibot/blob/master/pywikibot/config.py#L719
        smwclient = SMWClient(wikiclient.getSite())
        return [smwclient, smwbot]

    def testGetEvents(self):
        """text for issue #6 https://github.com/WolfgangFahl/py-3rdparty-mediawiki/issues/6"""
        limit = 20
        ask = (
            """{{#ask: [[Event acronym::+]][[Event ordinal::>5]]
    |mainlabel=Event
    | ?Event acronym = acronym
    | ?Event city = city
    | ?Event ordinal=ordinal
    | ?Creation date=creation date
    | ?Modification date=modification date
    | limit=%d
    |format=table
    }}
    """
            % limit
        )
        # self.debug=True
        for smw in self.getSMWs("cr"):
            result = smw.query(ask, limit=limit)
            if self.debug:
                print(len(result))
                print(result)
            self.assertTrue(len(result) <= limit)
            fields = [
                "Event",
                "acronym",
                "city",
                "ordinal",
                "creation date",
                "modification date",
            ]
            for record in result.values():
                for field in fields:
                    self.assertIn(field, record)

    def testSMWInfo(self):
        """test the SMW Info call"""
        for smw in self.getSMWs():
            result = smw.info()
            if self.debug:
                print(result)
            self.assertTrue("info" in result)
            info = result["info"]
            expectedlist = ["propcount", "usedpropcount", "declaredpropcount"]
            for expected in expectedlist:
                self.assertTrue(expected in info)

    def testSMWAskRaw(self):
        """test getting the raw result of an ask query"""
        for smw in self.getSMWs():
            result = smw.rawquery(TestSMW.testask1)
            if self.debug:
                print(result)
            self.assertTrue("query" in result)
            query = result["query"]
            self.assertTrue("printrequests" in query)
            self.assertTrue("results" in query)

    # Helpers for parsing the result of isoformat()
    # https://github.com/python/cpython/blob/master/Lib/datetime.py
    def dateFromIso(self, dtstr):
        # It is assumed that this function will only be called with a
        # string of length exactly 10, and (though this is not used) ASCII-only
        year = int(dtstr[0:4])
        if dtstr[4] != "-":
            raise ValueError("Invalid date separator: %s" % dtstr[4])

        month = int(dtstr[5:7])

        if dtstr[7] != "-":
            raise ValueError("Invalid date separator")

        day = int(dtstr[8:10])

        return datetime(year, month, day)

    def getAskResult(self, smw, ask, limit=20):
        """get the query result for the given ask query"""
        # PrintRequest.debug=self.debug
        result = smw.query(ask, limit=limit)
        if self.debug:
            print(result)
        return result

    def checkExpected(self, ask, expectedRecords, debug=False):
        """check that the given ask query returns the content of the expectedRecords"""
        for smw in self.getSMWs("smwcopy"):
            result = self.getAskResult(smw, ask)
            if debug:
                print(result)
            self.assertEqual(len(expectedRecords), len(result))
            resultlist = list(result.items())
            for i in range(len(expectedRecords)):
                expectedRecord = expectedRecords[i]
                recordkey, record = resultlist[i]
                for key in expectedRecord.keys():
                    self.assertEqual(expectedRecord[key], record[key])

    def testSMWAsk(self):
        """
        test getting the unserialized json result of an ask query
        """
        expectedRecords = [
            {
                "WikiDataId": "Q42407116",
                "location": "Cologne, Germany",
                "start": self.dateFromIso("2012-10-24"),
                "finish": self.dateFromIso("2012-10-26"),
            },
            {
                "WikiDataId": "Q42407127",
                "location": "Carlsbad, CA, USA",
                "start": self.dateFromIso("2012-04-25"),
                "finish": self.dateFromIso("2012-04-27"),
            },
        ]
        self.checkExpected(TestSMW.testask1, expectedRecords)

    # test the SMWBaseURL
    def testSMWBaseUrl(self):
        wikibot = self.getSMW_Wiki()
        if TestSMW.debug:
            print(wikibot.scriptPath)
        self.assertEqual("/w", wikibot.scriptPath)

    # issue https://github.com/WolfgangFahl/py-3rdparty-mediawiki/issues/3
    # see https://www.semantic-mediawiki.org/wiki/User:WolfgangFahl/Workdocumentation_2020-06-01
    def testSMWAskwWithEmptyLink(self):
        ask = """{{#ask: [[Concept:Event]]
|?Has_local_chair
|format=table
}}
        """
        for smw in self.getSMWs("cr"):
            result = self.getAskResult(smw, ask)
            self.assertTrue(len(result) > 7)

    def testSMWAskWithMainLabel(self):
        ask = """{{#ask:
 [[Category:City]]
 [[Located in::Germany]]
 |mainlabel=City
 |?Population
 |?Area#km² = Size in km²
}}"""
        expectedRecords = [
            {
                "City": "Demo:Berlin",
                "Population": 3520061,
            },
            {
                "City": "Demo:Cologne",
                "Population": 1080394,
            },
            {
                "City": "Demo:Frankfurt",
                "Population": 679664,
            },
            {
                "City": "Demo:Munich",
                "Population": 1353186,
            },
            {
                "City": "Demo:Stuttgart",
                "Population": 606588,
            },
            {
                "City": "Demo:Würzburg",
                "Population": 126635,
            },
        ]
        self.checkExpected(ask, expectedRecords)

    def testIssue5(self):
        """
        https://github.com/WolfgangFahl/py-3rdparty-mediawiki/issues/5
        Support more datatypes
        """
        debug = self.debug
        # debug = True
        # https://www.semantic-mediawiki.org/wiki/Help:List_of_datatypes
        properties = [
            "Has annotation uri",
            "Has boolean",
            "Has code",
            "Has date",
            "Has SMW issue ID",
            "Has email address",
            "Has coordinates",
            "Has keyword",
            "Has number",
            "Has mlt",
            "Has example",
            "Has area",
            "Has Wikidata reference",
            "Has conservation status",
            "Telephone number",
            "Has temperatureExample",
            "SomeProperty",
            "Has URL",
        ]
        # PrintRequest.debug=True
        for prop in properties:
            ask = """{{#ask:[[%s::+]]
 |?%s
 |format=json
 |limit=1
}}
""" % (
                prop,
                prop,
            )
            for smw in self.getSMWs("smwcopy", debug=debug):
                result = self.getAskResult(smw, ask)
                if debug:
                    print(f"{prop}: {result}")
                self.assertTrue(len(result) >= 1)
                record = list(result.values())[0]
                # print(record.keys())
                self.assertTrue(prop in record.keys())

    def testArgumentValueExtraction(self):
        """test if the argument value is correctly extracted from a given query"""
        # Test extraction
        expected = 12
        self.assertEqual(
            SMW.getOuterMostArgumentValueOfQuery(
                "limit", "[[Category:Person]]|limit=12"
            ),
            expected,
            "Unable to extract the argument",
        )
        self.assertEqual(
            SMW.getOuterMostArgumentValueOfQuery(
                "limit", "[[Category:Person]]|LIMIT=12"
            ),
            expected,
            "Unable to extract the argument written as 'LIMIT' (Extraction should not be case sensitive)",
        )
        self.assertEqual(
            SMW.getOuterMostArgumentValueOfQuery(
                "limit", "[[Category:Person]]|LiMiT=12"
            ),
            expected,
            "Unable to extract the argument written as 'LiMiT' (Extraction should not be case sensitive)",
        )
        self.assertEqual(
            SMW.getOuterMostArgumentValueOfQuery(
                "limit", "[[Category:Person]] | limit = 12"
            ),
            expected,
            "Unable to extract the argument",
        )
        self.assertEqual(
            SMW.getOuterMostArgumentValueOfQuery(
                "limit", "[[Category:Person]]|  limit=  12"
            ),
            expected,
            "Unable to extract the argument",
        )
        self.assertEqual(
            SMW.getOuterMostArgumentValueOfQuery(
                "limit", "[[Category:Person]]|limit   =12"
            ),
            expected,
            "Unable to extract the argument",
        )
        self.assertEqual(
            SMW.getOuterMostArgumentValueOfQuery("arg", "[[arg = 1]]|arg=12"),
            expected,
            "Incorrect extraction of arg",
        )
        expected = 7
        self.assertEqual(
            SMW.getOuterMostArgumentValueOfQuery(
                "arg", "[[Category:Person]]|offset=12 | arg=7 | limit=5"
            ),
            expected,
            "Unable to detect arg if other arguments are present",
        )
        self.assertEqual(
            SMW.getOuterMostArgumentValueOfQuery(
                "arg", "[[Category:Person]]|arg=12 | arg=7 | limit=5"
            ),
            expected,
            "Unable to detect last occurring argument arg correctly",
        )
        # Test handling of invalid input
        self.assertEqual(
            SMW.getOuterMostArgumentValueOfQuery("arg", "[[Category:Person]]"),
            None,
            "Incorrect response to query without the argument. None should be returned",
        )
        self.assertEqual(
            SMW.getOuterMostArgumentValueOfQuery(None, "[[Category:Person]]"),
            None,
            "Incorrect response to None as argument. None should be returned",
        )
        self.assertEqual(
            SMW.getOuterMostArgumentValueOfQuery("", "[[Category:Person]]"),
            None,
            "Incorrect response to argument being an empty string. None should be returned",
        )
        self.assertEqual(
            SMW.getOuterMostArgumentValueOfQuery("args", "[[args=1]]"),
            None,
            "Argument should not be detected inside the page selection condition.",
        )
        self.assertEqual(
            SMW.getOuterMostArgumentValueOfQuery("arg", ""),
            None,
            "Incorrect response for empty query",
        )
        self.assertEqual(
            SMW.getOuterMostArgumentValueOfQuery("arg", None),
            None,
            "Missing error handling for None as query input",
        )
        # Test if decimal numbers as value lead to None (Only integers should be extracted)
        self.assertEqual(
            SMW.getOuterMostArgumentValueOfQuery("arg", "[[Category:Person]]|arg=12.5"),
            None,
            "Decimal number was extracted as correct value. Only integers should be extracted.",
        )

    def testQueryDivision(self):
        """
        Tests if the queries are correctly divided into equidistant subintervals.
        Checks if the query is divided correctly by returning returning specific results for each expected query
        and comparing it to finally returned unified results.
        """
        DIVISION_STEPS = 10
        QUERY = "[[Modification date::+]]"
        RESULT_N = lambda n: {
            "query-continue-offset": 1,
            "query": {
                "printrequests": [{}],
                "results": {"id": 10 ** (n - 1)},
                "serializer": "SMW\\Serializers\\QueryResultSerializer",
                "version": 2,
                "meta": {
                    "hash": "7dac6c9084397e1a6a35db7a323c7259",
                    "count": 1,
                    "offset": 0,
                    "source": "",
                    "time": "0.001692",
                },
            },
        }

        def _askForAllResults_mock_sideEffect(query, limit):
            for i in range(1, DIVISION_STEPS + 1):
                day = lambda n: n if n >= 10 else f"0{n}"
                expectedQuery = (
                    QUERY
                    + f"|[[Modification date:: >=2020-01-{day(i)}T00:00:00]]|[[Modification date:: "
                    f"<=2020-01-{day(i+1)}T00:00:00]]"
                )
                if query == expectedQuery:
                    return [RESULT_N(i)]

        with (
            patch("wikibot3rd.smw.SMWClient.askForAllResults") as askForAllResults_mock,
            patch(
                "wikibot3rd.smw.SMWClient.getBoundariesOfQuery"
            ) as getBoundariesOfQuery,
        ):
            getBoundariesOfQuery.return_value = (
                datetime.strptime("01/01/2020 00:00:00", "%d/%m/%Y %H:%M:%S"),
                datetime.strptime("11/01/2020 00:00:00", "%d/%m/%Y %H:%M:%S"),
            )
            askForAllResults_mock.side_effect = _askForAllResults_mock_sideEffect
            for smw in self.getSMWs():
                if isinstance(smw, SMWClient):
                    smw.queryDivision = DIVISION_STEPS
                    results = smw.askPartitionQuery(QUERY)
                    match = 0
                    for res in results:
                        id = res.get("query").get("results").get("id")
                        match += id
                    self.assertEqual(str(match), "1" * DIVISION_STEPS)

    def testContinuousResultExtraction(self):
        """
        Tests if the large results that exceed either the $smwgQUpperbound or $smwgQDefaultLimit result in the
        QueryResultSizeExceedException Exception.
        Furthermore, it is tested if large results that are below the wiki limit are all queried over the
        continue-offset indication for more results and if the querying stops if the continue-offset attribute is not
        set.
        """
        QUERY = "[[Modification date::+]]"
        MAX = 100
        RESULTS_PER_RESPONSE = 5  # must correspond to the defined mockup response

        def _raw_api_side_effect_with_oversized_result(
            action, http_method, *args, **kwargs
        ):
            query = kwargs["query"]
            offset = SMW.getOuterMostArgumentValueOfQuery("offset", query)
            n = int(int(offset) / RESULTS_PER_RESPONSE) + 1
            res = self.result_of(n)
            res["query-continue-offset"] = (
                RESULTS_PER_RESPONSE * n if n < MAX / RESULTS_PER_RESPONSE else 0
            )
            return res

        def _raw_api_side_effect_without_oversized_result(
            action, http_method, *args, **kwargs
        ):
            query = kwargs["query"]
            offset = SMW.getOuterMostArgumentValueOfQuery("offset", query)
            n = int(int(offset) / RESULTS_PER_RESPONSE) + 1
            res = self.result_of(n)
            if n < MAX / RESULTS_PER_RESPONSE:
                res["query-continue-offset"] = RESULTS_PER_RESPONSE * n
            return res

        for smw in self.getSMWs():
            if isinstance(smw, SMWClient):
                with patch("mwclient.client.Site.raw_api") as raw_api_mock:
                    # Test if the limit is detected and the partial result returned correctly
                    raw_api_mock.side_effect = (
                        _raw_api_side_effect_with_oversized_result
                    )
                    self.assertRaises(
                        QueryResultSizeExceedException, smw.askForAllResults, QUERY
                    )
                    with self.assertRaises(QueryResultSizeExceedException) as e:
                        smw.askForAllResults(QUERY)
                    num_res = 0
                    for res in e.exception.getResults():
                        r = res.get("query").get("results")
                        num_res += len(r)
                    self.assertEqual(MAX, num_res)
                    # Test handling of normal query (result within the limit)
                    raw_api_mock.side_effect = (
                        _raw_api_side_effect_without_oversized_result
                    )
                    results = smw.askForAllResults(QUERY)
                    num_res = 0
                    for res in results:
                        r = res.get("query").get("results")
                        num_res += len(r)
                    self.assertEqual(MAX, num_res)

    def get_paging_client(
        self, total: int, max_limit: int, max_offset: int
    ) -> SMWClient:
        """
        get a client for a simulated wiki that answers like SMW 7.2

        Args:
            total: number of pages matching any query
            max_limit: larger limits are silently reduced to this value
            max_offset: larger offsets are silently reset to 0

        Returns:
            SMWClient: the client, its site records the calls
        """

        def raw_api(action, http_method, **kwargs):
            query = kwargs["query"]
            offset = SMW.getOuterMostArgumentValueOfQuery("offset", query)
            limit = SMW.getOuterMostArgumentValueOfQuery("limit", query) or 50
            limit = min(limit, max_limit)
            if offset > max_offset:
                offset = 0
            end = min(offset + limit, total)
            response = {
                "query": {
                    "printrequests": [],
                    "results": {f"Page {i}": {} for i in range(offset, end)},
                    "meta": {"count": end - offset, "offset": offset},
                }
            }
            if end < total:
                response["query-continue-offset"] = end
            return response

        site = MagicMock()
        site.raw_api.side_effect = raw_api
        client = SMWClient(site)
        return client

    def get_pages(self, results: list) -> list:
        """
        get the page titles of the given raw results

        Args:
            results: the list of raw results

        Returns:
            list: the page titles in order of retrieval
        """
        pages = [page for res in results for page in res["query"]["results"]]
        return pages

    def test_upper_bound_ends(self):
        """
        test that a query beyond the server side limits ends without
        duplicates - see #143
        """
        for limit, max_offset in [(300, 50), (300, 150), (None, 120)]:
            with self.subTest(limit=limit, max_offset=max_offset):
                client = self.get_paging_client(500, 100, max_offset)
                with self.assertRaises(QueryResultSizeExceedException) as context:
                    client.askForAllResults("[[A::+]]", limit)
                pages = self.get_pages(context.exception.getResults())
                self.assertGreaterEqual(len(pages), 100)
                self.assertEqual([f"Page {i}" for i in range(len(pages))], pages)

    def test_offset_and_limit(self):
        """
        test that the offset in the query is the start and that the limit is
        exact across several responses - see #143
        """
        for query, limit, first, count in [
            ("[[A::+]]|offset=45", 20, 45, 20),
            ("[[A::+]]|offset=45", 150, 45, 150),
            ("[[A::+]]", 250, 0, 250),
            ("[[A::+]]|offset=480", 50, 480, 20),
            ("[[A::+]]|offset=45", None, 45, 455),
        ]:
            with self.subTest(query=query, limit=limit):
                client = self.get_paging_client(500, 100, 1000)
                pages = self.get_pages(client.askForAllResults(query, limit))
                expected = [f"Page {i}" for i in range(first, first + count)]
                self.assertEqual(expected, pages)

    def check_public_paging(self, host: str, path: str) -> str:
        """
        check the paging of SMWClient with the given public wiki

        Args:
            host: the host of the wiki
            path: the script path of the wiki

        Returns:
            str: the problem found, empty if the paging works
        """
        problem = ""
        limit = 5
        site = Site(
            host,
            path=path,
            clients_useragent="smw-client-test/1.0",
            max_retries=1,
            retry_timeout=1,
            connection_options={"timeout": 10},
        )
        client = SMWClient(site)
        first_pages = set()
        for offset in [0, 4000, 6000]:
            ask = f"{{{{#ask: [[Modification date::+]]|offset={offset}}}}}"
            pages = set(client.query(ask, limit=limit))
            if client.size_exceeded:
                # the default of the SMW upper bound for offsets is 5000
                is_ok = offset > 5000 and not pages
            else:
                is_ok = len(pages) == limit and not pages & first_pages
            if offset == 0:
                first_pages = pages
            if not is_ok:
                problem += f"offset {offset}: {len(pages)} pages, size_exceeded={client.size_exceeded} "
        return problem

    def test_public_wikis_paging(self):
        """
        test the paging with public wikis, more than half of them need to
        work so that a single inactive server does no harm - see #143
        """
        stats = ActionStats()
        for host, path in [
            ("www.semantic-mediawiki.org", "/w/"),
            ("www.openresearch.org", "/mediawiki/"),
            ("wiki.guildwars2.com", "/"),
            ("ffxiv.consolegameswiki.com", "/mediawiki/"),
            ("confident-conference.org", "/"),
        ]:
            try:
                problem = self.check_public_paging(host, path)
            except Exception as ex:
                problem = f"{type(ex).__name__} {ex}"
            stats.add(not problem)
            print(stats.state(f"{host} paging ok", f"{host} {problem}"))
        self.assertGreater(stats.ratio, 0.5, str(stats))

    def testSwitchToQueryDivision(self):
        """
        Test if the query strategy switches to query division if the attribute 'queryDivision' is greater one
        """
        QUERY = "[[Modification date::+]]"
        RESULT = TestSMW.result_of(1)

        def askForAllResults_mock_side_effect(query, limit=None, kwargs={}):
            raise QueryResultSizeExceedException

        for smw in self.getSMWs():
            if isinstance(smw, SMWClient):
                # Test default case
                with (
                    patch(
                        "wikibot3rd.smw.SMWClient.askForAllResults"
                    ) as askForAllResults_mock,
                    patch(
                        "wikibot3rd.smw.SMWClient.askPartitionQuery"
                    ) as askPartitionQuery_mock,
                ):
                    askForAllResults_mock.return_value = [RESULT]
                    askPartitionQuery_mock.return_value = None
                    result = smw.ask(QUERY)
                    self.assertEqual(next(result), RESULT)
                    self.assertEqual(askForAllResults_mock.call_count, 1)
                    self.assertEqual(askPartitionQuery_mock.call_count, 0)
                # Test if query division is used if 'queryDivision' attribute is set above 1
                smw.queryDivision = 10
                with (
                    patch(
                        "wikibot3rd.smw.SMWClient.askForAllResults"
                    ) as askForAllResults_mock,
                    patch(
                        "wikibot3rd.smw.SMWClient.askPartitionQuery"
                    ) as askPartitionQuery_mock,
                ):
                    askForAllResults_mock.return_value = None
                    askPartitionQuery_mock.return_value = [RESULT]
                    result = smw.ask(QUERY)
                    self.assertEqual(next(result), RESULT)
                    self.assertEqual(askForAllResults_mock.call_count, 0)
                    self.assertEqual(askPartitionQuery_mock.call_count, 1)

    @staticmethod
    def result_of(n):
        """
        Generates the test results for a potential smw query. The result consists of 5 page results and does not contain
        the continue-offset attribute. The given n indicates the ns result by assigning unique but identifyable ids to
        each page and by setting the offset of the result depending on n.
        Args:
            n(int): Number of the result (MUST be >0)
        Returns:
            Returns a valid smw query result.
        Examples:
            result_of(1) -> First five test pages with the ids (1,2,3,4,5) with offset=0
            result_of(2) -> next five results with the ids (11,22,33,44,55) with offset=5
            result_of(3) -> next five results (111,222,333,444,555) with offset=10
            ...
        """
        return {
            "query": {
                "printrequests": [
                    {"label": "", "key": "", "redi": "", "typeid": "_wpg", "mode": 2}
                ],
                "results": {
                    f"Test {n}": {"id": 1},
                    f"Test {'2' * n}": {"id": {"2" * n}},
                    f"Test {'3' * n}": {"id": {"3" * n}},
                    f"Test {'4' * n}": {"id": {"4" * n}},
                    f"Test {'5' * n}": {"id": {"5" * n}},
                },
                "serializer": "SMW\\Serializers\\QueryResultSerializer",
                "version": 2,
                "meta": {
                    "hash": "48dd3f31329c3947e407d16f7dd227c3",
                    "count": 5,
                    "offset": 5 * (n - 1) if n > 1 else 0,
                    "source": "",
                    "time": "0.007783",
                },
            }
        }

    def test_query_bounds(self):
        start_date = "2021-01-01T01:50:00"
        end_date = "2021-02-01T01:50:00"
        start = datetime.strptime(start_date, "%Y-%m-%dT%H:%M:%S")
        end = datetime.strptime(end_date, "%Y-%m-%dT%H:%M:%S")
        exp_askClause = f"[[Modification date:: >={start_date}]]|[[Modification date:: <={end_date}]]"
        askClause = SplitClause().queryBounds(start, end)
        self.assertEqual(askClause, exp_askClause)

    def test_SplitClause_getFirst(self):
        name = "Modification date"
        label = "_mdate"
        exp_askClause = "?Modification date=_mdate|sort=Modification date|limit=1"
        askClause = SplitClause(name=name, label=label).getFirst()
        self.assertEqual(askClause, exp_askClause)

    def test_SplitClause_deserialize(self):
        name = "Modification date"
        label = "_mdate"
        exp_res = datetime(2020, 11, 28, 17, 40, 36)
        values = [{"": "Property:Foaf:knows", label: exp_res}]
        res = SplitClause(name, label).deserialize(values)
        self.assertEqual(res, exp_res)

    def testIssue82(self):
        """
        tests queries with blanks in selectors
        see https://github.com/WolfgangFahl/py-3rdparty-mediawiki/issues/82
        """
        # Identifiers with Blanks are evil
        return
        queries = {
            "askWithBlankInStr": """{{#ask: [[IsA::EventSeries]]
                |mainlabel=Event series
                |format=table
                }}
                """,
            "askWithBlankInPageTitle": """{{#ask: [[Concept:Event series]]
                |mainlabel=Event series
                |format=table
                }}
                """,
        }
        debug = True
        self.debug = True
        smw = self.getSMWs("cr")[1]
        for name, ask in queries.items():
            result = self.getAskResult(smw, ask, limit=5)
            if debug:
                print(result)
            self.assertTrue(len(result) == 5, name + smw.site.host + smw.site.path)

    def testIssue86(self):
        """
        test allowing count queries
        """
        smw = self.getSMWs("smwcopy")[0]
        askQuery = """{{#ask: [[Modification date::+]]
|format=count
}}"""
        result = smw.query(askQuery)
        if self.debug:
            print(result)
        self.assertEqual(["count"], list(result))
        self.assertGreater(result["count"], 100)

    def test_smwbot_submit(self):
        """
        test that SMWBot queries via the pywikibot site or the url of the
        wiki with the limit as part of the query - see #144
        """
        answer = {"query": {"printrequests": [], "results": {"Page 0": {}}}}
        expected = {"action": "ask", "query": "[[A::+]]|limit=9|limit=3"}
        site = MagicMock()
        site.simple_request.return_value.submit.return_value = answer
        result = SMWBot(site).query("[[A::+]]|limit=9", limit=3)
        self.assertEqual({"Page 0": {}}, result)
        site.simple_request.assert_called_once_with(**expected)
        with patch("wikibot3rd.smw.requests.post") as post:
            post.return_value.json.return_value = answer
            result = SMWBot("https://wiki.example.org/w").query(
                "[[A::+]]|limit=9", limit=3
            )
        self.assertEqual({"Page 0": {}}, result)
        self.assertEqual("https://wiki.example.org/w/api.php", post.call_args.args[0])
        self.assertEqual({**expected, "format": "json"}, post.call_args.kwargs["data"])

    def test_is_count_query(self):
        """
        test detecting count queries - see #86
        """
        for ask, expected in [
            ("[[A::+]]|format=count", True),
            ("{{#ask: [[A::+]]\n| format = Count\n}}", True),
            ("[[A::+]]|format=table|format=count", True),
            ("[[A::+]]|format=count|format=table", False),
            ("[[A::+]]|?format=count", False),
            ("[[A::+]]|format=countdown", False),
            ("[[A::+]]", False),
        ]:
            with self.subTest(ask=ask):
                self.assertEqual(expected, SMW.is_count_query(ask))

    def test_count_query(self):
        """
        test the answers to a count query of wikis with and without
        https://github.com/SemanticMediaWiki/SemanticMediaWiki/issues/4857 - see #86
        """
        ask = "[[A::+]]|format=count"
        counted = {"query": {"count": 42, "meta": {"type": "count"}}}
        uncounted = {
            "query": {
                "printrequests": [],
                "results": [],
                "meta": {"count": 0, "offset": 0},
            }
        }
        for query_division in [1, 4]:
            site = MagicMock()
            smwclient = SMWClient(site, queryDivision=query_division)
            smwbot = SMWBot("https://wiki.example.org")
            with patch.object(smwbot, "submit") as submit:
                for smw, answer in [(smwclient, site.raw_api), (smwbot, submit)]:
                    with self.subTest(smw=type(smw), query_division=query_division):
                        answer.return_value = counted
                        self.assertEqual({"count": 42}, smw.query(ask, limit=20))
                        answer.return_value = uncounted
                        with self.assertRaises(ValueError):
                            smw.query(ask)
