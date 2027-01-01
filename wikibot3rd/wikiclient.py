import logging
from typing import Any, Dict, Optional
from urllib.parse import urlparse

from mwclient import Site
from mwclient.errors import APIError

from wikibot3rd.version import Version
from wikibot3rd.wiki import Wiki
from wikibot3rd.wikiuser import WikiUser

log = logging.getLogger(__name__)


class WikiClient(Wiki):
    """
    Access MediaWiki via mwclient library.
    """

    # a failing request is given up after 0+10+20+30+40 seconds of waiting,
    # the defaults of mwclient need more than two hours - see #138
    DEFAULT_MAX_RETRIES = 5
    DEFAULT_RETRY_TIMEOUT = 10

    def __init__(
        self, wiki_user: WikiUser, debug: bool = False, smw_enabled: bool = True
    ):
        """
        Initialize the WikiClient with a WikiUser and an optional debug mode.

        Args:
            wiki_user: A WikiUser instance containing login credentials.
            debug: A flag to enable debug mode.
        """
        super(WikiClient, self).__init__(
            wiki_user, debug=debug, smw_enabled=smw_enabled
        )
        self.wiki_user: WikiUser = wiki_user
        # compatibility
        self.wikiUser = self.wiki_user
        self.site: Optional[Site] = None
        self._is_logged_in: bool = False
        # need to be changed before the first access to the site
        self.max_retries: int = self.DEFAULT_MAX_RETRIES
        self.retry_timeout: int = self.DEFAULT_RETRY_TIMEOUT

    def on_retry(self, sleeper: Any, retry: int, _args: Any) -> None:
        """
        Show that a failed request is going to be repeated.

        Args:
            sleeper: the mwclient sleeper that waits before the retry
            retry: the number of the retry
            _args: the arguments of the request - not shown since these may
                contain credentials
        """
        wait = sleeper.retry_timeout * (retry - 1)
        log.warning(
            "%s: retry %d of %d in %d s",
            self.wiki_user.wikiId,
            retry,
            sleeper.max_retries,
            wait,
        )

    @classmethod
    def get_api_path(cls, url: str, script_path: str) -> str:
        """
        Get the path mwclient appends api.php to.

        Args:
            url: the url of the wiki e.g. https://wiki.genealogy.net
            script_path: the script path of the wiki e.g. /mediawiki

        Returns:
            the path with a single leading and trailing slash
        """
        o = urlparse(url)
        parts = [
            part for part in (o.path + "/" + (script_path or "")).split("/") if part
        ]
        api_path = "/" + "/".join(parts) + "/" if parts else "/"
        return api_path

    def get_site(self) -> Site:
        """
        Get the Site object for the MediaWiki site.

        Returns:
            The Site object representing the MediaWiki site.
        """
        if self.site is None:
            o = urlparse(self.wiki_user.url)
            scheme = o.scheme
            host = o.netloc
            path = self.get_api_path(self.wiki_user.url, self.wiki_user.scriptPath)
            user_agent = f"{Version.name}/{Version.version}"
            self.site = Site(
                host=host,
                path=path,
                scheme=scheme,
                clients_useragent=user_agent,
                max_retries=self.max_retries,
                retry_timeout=self.retry_timeout,
                wait_callback=self.on_retry,
            )
        return self.site

    def getSite(self) -> Site:
        """Deprecated: Use get_site instead."""
        return self.get_site()

    def needs_login(self) -> bool:
        """
        Check if login is required for the wiki.

        Returns:
            True if login is required, False otherwise.
        """
        login_needed: bool = False
        site = self.get_site()
        if not site.initialized:
            try:
                self.site.site_init()
                if hasattr("site", "writeapi"):
                    login_needed = not site.writeapi
                else:
                    login_needed = not "writeapi" in site.site
            except Exception as ex:
                if hasattr(ex, "args") and "readapidenied" in ex.args:
                    login_needed = True
                pass

        return login_needed

    def needsLogin(self) -> bool:
        """Deprecated: Use needs_login instead."""
        return self.needs_login()

    def needs_relogin(self) -> bool:
        """
        Check if the session of a logged in client is gone, e.g. because the wiki
        invalidated it when the bot password was saved.

        Returns:
            True if the client has logged in and the wiki now answers as anonymous
            or denies reading, False otherwise; a client that never logged in asks the wiki nothing.
        """
        relogin_needed: bool = False
        if self._is_logged_in:
            try:
                result = self.get_site().api("query", meta="userinfo")
                userinfo = result.get("query", {}).get("userinfo", {})
                relogin_needed = "anon" in userinfo
            except APIError as ex:
                # a wiki with restricted reading denies even userinfo
                if ex.code != "readapidenied":
                    raise
                relogin_needed = True
        return relogin_needed

    def try_login(self) -> Exception:
        """
        Attempt to log in to the MediaWiki site.

        Returns:
            Exception: None if login is successful, Exception otherwise.
        """
        wu = self.wiki_user
        try:
            self.get_site().login(username=wu.user, password=wu.get_password())
            self._is_logged_in = True
            return None
        except Exception as ex:
            self._is_logged_in = False
            return ex

    def login(self) -> bool:
        """
        Attempt to log in to the MediaWiki site.

        Returns:
            True if login is successful, False otherwise.
        """
        ex = self.try_login()
        if ex and self.debug:
            print(f"❌ Login failed: {ex}")
        success = ex is None
        return success

    @property
    def is_logged_in(self) -> bool:
        """
        Check whether the current session is authenticated.

        Returns:
            True if logged in, False otherwise.
        """
        return self._is_logged_in

    def get_wiki_markup(self, page_title: str) -> str:
        """
        Get the wiki markup for a given page title.

        Args:
            page_title: The title of the page to retrieve the markup for.

        Returns:
            The wiki markup of the specified page.
        """
        page = self.get_page(page_title)
        markup = page.text()
        return markup

    def getWikiMarkup(self, pageTitle: str) -> str:
        """Deprecated: Use get_wiki_markup instead."""
        return self.get_wiki_markup(pageTitle)

    def get_html(self, page_title: str) -> str:
        """
        Get the HTML content for a given page title.

        Args:
            page_title: The title of the page to retrieve the HTML for.

        Returns:
            The HTML content of the specified page.
        """
        api = self.get_site().api("parse", page=page_title)
        if "parse" not in api:
            raise Exception(f"Could not retrieve HTML for page {page_title}")
        html: str = api["parse"]["text"]["*"]
        return html

    def getHtml(self, pageTitle: str) -> str:
        """Deprecated: Use get_html instead."""
        return self.get_html(pageTitle)

    def get_page(self, page_title: str) -> Any:
        """
        Get the page object for a given title.

        Args:
            page_title: The title of the page to retrieve.

        Returns:
            The page object for the specified title.
        """
        page = self.get_site().pages[page_title]
        return page

    def getPage(self, pageTitle: str) -> Any:
        """Deprecated: Use get_page instead."""
        return self.get_page(pageTitle)

    def save_page(
        self,
        page_title: str,
        page_content: str,
        page_summary: str,
        section: Optional[str] = None,
        **kwargs: Any,
    ) -> Any:
        """
        Save a page with given title and content.

        Args:
            page_title: The title of the page.
            page_content: The new content of the page.
            page_summary: A summary of the changes made.
            section: MediaWiki section number to edit. None for the full page;
                "0" = page lead (before the first heading); "1" = first heading;
                "2" = second heading; ... Use "new" to create a new section.
            **kwargs: extra parameters passed through to the MediaWiki edit API,
                e.g. basetimestamp for compare-and-swap edit-conflict detection.

        Returns:
            The page object after the edit (its last_rev_time reflects the new revision).
        """
        page = self.get_page(page_title)
        page.edit(page_content, page_summary, section=section, **kwargs)
        return page

    def savePage(self, pageTitle: str, pageContent: str, pageSummary: str) -> None:
        """Deprecated: Use save_page instead."""
        self.save_page(pageTitle, pageContent, pageSummary)

    def get_page_url(self, page_title: str) -> str:
        """
        Get the url of a page the way the wiki itself presents it to its users.

        Args:
            page_title: The title of the page; the page does not need to exist.

        Returns:
            The url including the protocol.

        Raises:
            ValueError: If the title is not valid for a page of this wiki.
        """
        result = self.get_site().api(
            "query", prop="info", inprop="url", titles=page_title
        )
        pages = result.get("query", {}).get("pages", {})
        urls = [
            page["canonicalurl"] for page in pages.values() if "canonicalurl" in page
        ]
        if len(urls) != 1:
            raise ValueError(f"'{page_title}' is not a valid page title")
        url = urls[0]
        return url

    def get_user_info(self, props: str = "groups|rights") -> Dict[str, Any]:
        """
        Fetch information on the user of the current session.

        Args:
            props: The properties to fetch separated by "|", see
                https://www.mediawiki.org/wiki/API:Userinfo

        Returns:
            A dictionary with id, name and the properties; it has the key "anon"
            if the session is not logged in.
        """
        result = self.get_site().api("query", meta="userinfo", uiprop=props)
        user_info = result["query"]["userinfo"]
        return user_info

    def get_site_info(self, props: str = "general") -> Dict[str, Any]:
        """
        Fetch site information using the MediaWiki API.

        Args:
            props: The properties to fetch (default: "general").
                  Common values: "general", "statistics", "namespaces", etc.

        Returns:
            A dictionary containing the requested site information.
        """
        params = {
            "action": "query",
            "meta": "siteinfo",
            "siprop": props,
            "format": "json",
        }
        site = self.get_site()
        data = site.api(**params)
        if props in ["general", "statistics"]:
            site_info = data["query"][props]
        else:
            site_info = data["query"]
        return site_info

    def get_site_statistics(self) -> Dict[str, Any]:
        """
        Fetch site statistics using the MediaWiki API.

        Returns:
            A dictionary containing the site statistics.
        """
        stats = self.get_site_info(props="statistics")
        return stats

    def getSiteStatistics(self) -> Dict[str, Any]:
        """Deprecated: Use get_site_statistics instead."""
        return self.get_site_statistics()

    @staticmethod
    def get_clients() -> Dict[str, "WikiClient"]:
        """
        Get a dictionary of WikiClient instances for all WikiUsers.

        Returns:
            Dict[str, WikiClient]: A dictionary with wiki user IDs as keys and WikiClient instances as values.
        """
        clients: Dict[str, WikiClient] = {}
        for wiki_user in WikiUser.getWikiUsers().values():
            wiki_client = WikiClient(wiki_user)
            clients[wiki_user.wikiId] = wiki_client
        return clients

    @staticmethod
    def getClients() -> Dict[str, "WikiClient"]:
        """Deprecated: Use get_clients instead."""
        return WikiClient.get_clients()

    @staticmethod
    def of_wiki_id(
        wiki_id: str, lenient: bool = True, debug: bool = False
    ) -> "WikiClient":
        """
        Create a WikiClient instance for a specific wiki ID.

        Args:
            wiki_id: The ID of the wiki to create a client for.
            lenient: Whether to be lenient in case of errors.
            debug: Whether to enable debug output.

        Returns:
            WikiClient: A WikiClient instance for the given wiki ID.
        """
        wiki_user = WikiUser.ofWikiId(wiki_id, lenient=lenient)
        wikibot = WikiClient(wiki_user, debug=debug)
        wikibot.is_smw_enabled = wiki_user.is_smw
        return wikibot

    @staticmethod
    def ofWikiId(
        wiki_id: str, lenient: bool = True, debug: bool = False
    ) -> "WikiClient":
        """Deprecated: Use of_wiki_id instead."""
        return WikiClient.of_wiki_id(wiki_id, lenient=lenient, debug=debug)

    @staticmethod
    def of_wiki_user(wiki_user: WikiUser, debug: bool = False) -> "WikiClient":
        """
        Create a WikiClient instance from a WikiUser object.

        Args:
            wiki_user: A WikiUser instance to create a WikiClient for.

        Returns:
            WikiClient: A WikiClient instance for the given WikiUser.
        """
        wikibot = WikiClient(wiki_user, debug=debug)
        wikibot.is_smw_enabled = wiki_user.is_smw
        return wikibot

    @staticmethod
    def ofWikiUser(wiki_user: WikiUser, debug: bool = False) -> "WikiClient":
        """Deprecated: Use of_wiki_user instead."""
        return WikiClient.of_wiki_user(wiki_user, debug=debug)
