"""
Created on 2026-02-16

@author: wf

MCP (Model Context Protocol) Server for py-3rdparty-mediawiki.
Allows AI assistants (Claude, Cursor, ChatGPT) to interact with wikis.
"""

import time
import uuid
from itertools import islice
from typing import Any, Dict, List, Optional

import mwclient.errors
import wikitextparser as wtp

try:
    from fastmcp import FastMCP
except ImportError:
    raise ImportError(
        "fastmcp is required for MCP server. Install with: pip install py-3rdparty-mediawiki[mcp]"
    )

from wikibot3rd.smw import SMWClient
from wikibot3rd.version import Version
from wikibot3rd.wikiclient import WikiClient
from wikibot3rd.wikiuser import WikiUser

mcp = FastMCP("py-3rdparty-mediawiki")

PREVIEW_STORE: Dict[str, Dict[str, Any]] = {}


_client_cache: Dict[str, WikiClient] = {}

# Compare-and-swap (CAS) base-revision tracking - issue #134.
# Maps "<wiki_id>:<page_title>" to the MediaWiki basetimestamp (YYYYMMDDHHMMSS)
# of the page revision that was current when this session last READ the page.
# Updates pass this as basetimestamp so the MediaWiki API rejects writes
# against a stale base with an editconflict instead of silently losing
# concurrent edits (lost-update problem).
_page_base: Dict[str, str] = {}


def _base_keys(wiki_id: str, page_title: str, page: Any = None) -> List[str]:
    """
    CAS map keys for a page: the title as passed and (if resolvable) the
    normalized page name, so reads and writes match regardless of the
    space/underscore/capitalization variant used.
    """
    keys = [f"{wiki_id}:{page_title}"]
    name = getattr(page, "name", None)
    if name and name != page_title:
        keys.append(f"{wiki_id}:{name}")
    return keys


def _record_base(wiki_id: str, page_title: str, page: Any) -> None:
    """
    Record the page's current revision timestamp as the CAS base for
    subsequent updates in this session. Call on every page READ.
    """
    last_rev_time = getattr(page, "last_rev_time", None)
    # mwclient delivers last_rev_time as time.struct_time; anything else
    # (e.g. a mock or None for a missing page) cannot be a CAS base
    if isinstance(last_rev_time, (time.struct_time, tuple)):
        base = time.strftime("%Y%m%d%H%M%S", last_rev_time)
        for key in _base_keys(wiki_id, page_title, page):
            _page_base[key] = base


def _get_base(wiki_id: str, page_title: str, page: Any = None) -> Optional[str]:
    """Get the recorded CAS base timestamp for a page, or None if never read."""
    for key in _base_keys(wiki_id, page_title, page):
        base = _page_base.get(key)
        if base:
            return base
    return None


def _current_rev_timestamp(page: Any) -> Optional[str]:
    """
    Fetch the page's current head-revision timestamp (YYYYMMDDHHMMSS),
    or None if it cannot be determined (missing page, mock, API oddity).
    """
    try:
        rev = next(page.revisions(prop="timestamp", api_chunk_size=1))
        ts = rev.get("timestamp")
        if isinstance(ts, (time.struct_time, tuple)):
            return time.strftime("%Y%m%d%H%M%S", ts)
    except (StopIteration, TypeError):
        pass
    return None


def _cas_save(
    client: WikiClient,
    wiki_id: str,
    page_title: str,
    content: str,
    summary: str,
    section: Optional[str] = None,
) -> None:
    """
    Save a page with compare-and-swap semantics (issue #134):
    require a prior read in this session and refuse the write when the page
    has changed since that read, instead of silently losing the concurrent
    edit (lost-update).

    The conflict check is done CLIENT-SIDE by comparing the current head
    revision against the base recorded at read time. This is essential:
    MediaWiki suppresses basetimestamp edit conflicts when the intervening
    revision is by the SAME user, and human + agent typically share one bot
    account - so the server-side check alone can never catch exactly the
    case that matters. basetimestamp is still passed as defense in depth
    for different-user races between our check and the write.

    Raises:
        ValueError: if the page was never read in this session, or on an
            edit conflict (with instructions to re-read and reconcile).
    """
    page = client.get_page(page_title)
    base = _get_base(wiki_id, page_title, page)
    if base is None:
        raise ValueError(
            f"CAS: '{page_title}' was not read in this session - "
            f"read it (get_page/get_page_markup) immediately before updating, "
            f"then base your edit on that content"
        )
    current = _current_rev_timestamp(page)
    if current is not None and current > base:
        raise ValueError(
            f"edit conflict: '{page_title}' was changed since this session "
            f"read it (base {base}, current {current}) - re-read the page, "
            f"reconcile your change with the current content, then update again"
        )
    try:
        saved_page = client.save_page(
            page_title, content, summary, section=section, basetimestamp=base
        )
    except (mwclient.errors.EditError, mwclient.errors.APIError) as e:
        if "editconflict" in str(e).lower():
            raise ValueError(
                f"edit conflict: '{page_title}' was changed since this session "
                f"read it (base {base}) - re-read the page, reconcile your "
                f"change with the current content, then update again"
            )
        raise
    _record_base(wiki_id, page_title, saved_page)


def create_wiki_client(wiki_id: str) -> WikiClient:
    """
    Create a WikiClient for the given wiki ID and login if credentials are available.

    Args:
        wiki_id: The wiki identifier.

    Returns:
        WikiClient instance.

    Raises:
        ValueError: If the wiki is not found.
    """
    wiki_user = WikiUser.ofWikiId(wiki_id, lenient=False)
    if wiki_user is None:
        raise ValueError(f"Wiki '{wiki_id}' not found in configuration")
    client = WikiClient.of_wiki_user(wiki_user)

    # Auto-login if credentials are available
    if wiki_user.user and wiki_user.getPassword():
        try:
            client.login()
        except Exception:
            # Login failed, but continue anyway (some wikis allow read without login)
            pass
    return client


def get_wiki_client(wiki_id: str) -> WikiClient:
    """
    Get the WikiClient for the given wiki ID.
    Clients are cached per wiki_id so that login state is preserved across calls.
    If the wiki has dropped the session of a logged in client a new login is done.

    Args:
        wiki_id: The wiki identifier.

    Returns:
        WikiClient instance.

    Raises:
        ValueError: If the wiki is not found.
        PermissionError: If the session is lost and the new login fails.
    """
    client = _client_cache.get(wiki_id)
    session_lost = client is not None and client.needs_relogin()
    if client is None or session_lost:
        client = create_wiki_client(wiki_id)
        if session_lost and not client.is_logged_in:
            # keep the old client so that the next call tries again
            raise PermissionError(
                f"the session of wiki '{wiki_id}' is lost and the new login failed"
            )
        _client_cache[wiki_id] = client
    return client


def format_page(page: Any) -> Dict[str, Any]:
    """
    Format a page object for MCP response.

    Args:
        page: The page object from mwclient.

    Returns:
        Dictionary with page data.
    """
    return {
        "title": page.name,
        "pageid": getattr(page, "pageid", None),
        "content": page.text() if hasattr(page, "text") else None,
    }


def format_search_result(result: Any) -> Dict[str, str]:
    """
    Format a search result for MCP response.

    Args:
        result: The search result from MediaWiki API.

    Returns:
        Dictionary with title and snippet.
    """
    if hasattr(result, "name"):
        title = result.name
    elif isinstance(result, dict):
        title = result.get("title", "")
    else:
        title = str(result)

    if hasattr(result, "pageid"):
        pageid = result.pageid
    elif isinstance(result, dict):
        pageid = result.get("pageid", 0)
    else:
        pageid = 0

    if hasattr(result, "get"):
        snippet = result.get("snippet", "")
    elif isinstance(result, dict):
        snippet = result.get("snippet", "")
    else:
        snippet = ""

    return {
        "title": str(title),
        "pageid": str(pageid),
        "snippet": str(snippet) if snippet else "",
    }


def format_revision(revision: Dict[str, Any]) -> Dict[str, Any]:
    """
    Format a revision for MCP response.

    Args:
        revision: The revision from MediaWiki API.

    Returns:
        Dictionary with revision data.
    """
    return {
        "revid": revision.get("revid", 0),
        "parentid": revision.get("parentid", 0),
        "timestamp": revision.get("timestamp", ""),
        "user": revision.get("user", ""),
        "comment": revision.get("comment", ""),
        "content": revision.get("*", ""),
    }


def list_wikis_impl() -> List[Dict[str, str]]:
    """
    List all configured wikis the bot can access.

    Returns:
        List of dicts with:
        - wikiId: unique identifier for the wiki
        - url: base URL of the wiki
        - user: bot username
        - filePath: path to the .ini config file (e.g. $USER_<wikiId>.ini)
          Contains encrypted credentials; edit with wikiuser command line tool
    """
    wikis = []
    for wiki_user in WikiUser.getWikiUsers().values():
        wikis.append(
            {
                "wikiId": wiki_user.wikiId,
                "url": wiki_user.url,
                "user": wiki_user.user or "",
                "filePath": wiki_user.filePath or "",
            }
        )
    return wikis


def set_wiki_impl(wiki_id: str) -> Dict[str, Any]:
    """
    Set the default wiki for the current session.

    Args:
        wiki_id: The wiki identifier to set as default.

    Returns:
        Success message.
    """
    wiki_user = WikiUser.ofWikiId(wiki_id, lenient=False)
    if wiki_user is None:
        raise ValueError(f"Wiki '{wiki_id}' not found")
    return {"success": True, "message": f"Default wiki set to {wiki_id}"}


def get_page_impl(wiki_id: str, page_title: str) -> Dict[str, Any]:
    """
    Get a wiki page.

    Args:
        wiki_id: The wiki identifier.
        page_title: Title of the page to retrieve.

    Returns:
        Dict with page data (title, pageid, content).
    """
    client = get_wiki_client(wiki_id)
    page = client.get_page(page_title)
    page_data = format_page(page)
    # page.text() (inside format_page) populates last_rev_time - record after
    _record_base(wiki_id, page_title, page)
    return page_data


def get_page_markup_impl(wiki_id: str, page_title: str) -> str:
    """
    Get the raw wikitext markup for a Page.

    Args:
        wiki_id: The wiki identifier.
        page_title: Title of the page.

    Returns:
        Raw wikitext content.
    """
    client = get_wiki_client(wiki_id)
    page = client.get_page(page_title)
    markup: str = page.text()
    # page.text() populates last_rev_time - record after
    _record_base(wiki_id, page_title, page)
    return markup


def search_page_impl(wiki_id: str, query: str, limit: int = 10) -> List[Dict[str, str]]:
    """
    Search wiki page titles and contents.

    Args:
        wiki_id: The wiki identifier.
        query: Search query.
        limit: Maximum results (default 10).

    Returns:
        List of at most limit matching pages with title and snippet.
    """
    client = get_wiki_client(wiki_id)
    site = client.get_site()
    # without what the MySQL search backend matches titles only - see #140
    # mwclient continues beyond limit (batch size) so cap the generator
    results = islice(site.search(query, what="text", limit=limit), limit)
    found = [format_search_result(r) for r in results]
    return found


def search_page_by_prefix_impl(wiki_id: str, prefix: str, limit: int = 10) -> List[str]:
    """
    Perform a prefix search for page titles.

    Args:
        wiki_id: The wiki identifier.
        prefix: Prefix to search for.
        limit: Maximum results (default 10).

    Returns:
        List of page titles matching the prefix.
    """
    client = get_wiki_client(wiki_id)
    site = client.get_site()
    # list=search has no srwhat=prefix - prefix search is its own module - see #137
    result = site.api("query", list="prefixsearch", pssearch=prefix, pslimit=limit)
    titles = [entry["title"] for entry in result["query"]["prefixsearch"]]
    return titles


def get_page_history_impl(
    wiki_id: str, page_title: str, limit: int = 10
) -> List[Dict[str, Any]]:
    """
    Get page revision history.

    Args:
        wiki_id: The wiki identifier.
        page_title: Title of the page.
        limit: Maximum number of revisions (default 10).

    Returns:
        List of revision data.
    """
    client = get_wiki_client(wiki_id)
    page = client.get_page(page_title)
    # the limit of mwclient is only the chunk size of the requests
    revisions = islice(
        page.revisions(api_chunk_size=limit, prop="ids|content|timestamp|user|comment"),
        limit,
    )
    result = []
    for rev in revisions:
        if isinstance(rev, dict):
            rev_data = {
                "revid": rev.get("revid", 0),
                "parentid": rev.get("parentid", 0),
                "timestamp": str(rev.get("timestamp", "")),
                "user": rev.get("user", ""),
                "comment": rev.get("comment", ""),
                "*": rev.get("*", ""),
            }
        else:
            rev_data = {
                "revid": rev.revid,
                "parentid": rev.parentid,
                "timestamp": str(rev.timestamp),
                "user": rev.user,
                "comment": getattr(rev, "comment", ""),
                "*": rev.text if hasattr(rev, "text") else "",
            }
        result.append(format_revision(rev_data))
    return result


def get_category_members_impl(
    wiki_id: str, category: str, limit: int = 10
) -> List[str]:
    """
    Get all members in a category.

    Args:
        wiki_id: The wiki identifier.
        category: Category name (with or without "Category:" prefix).
        limit: Maximum results (default 10).

    Returns:
        List of member page titles.
    """
    client = get_wiki_client(wiki_id)
    site = client.get_site()
    cat = site.categories[category]
    members = list(cat.members())[:limit]
    return [m.name for m in members]


def get_page_sections_impl(wiki_id: str, page_title: str) -> List[Dict[str, Any]]:
    """
    Get all sections in a wiki page, using MediaWiki's authoritative section
    numbering (the very numbering the edit API expects).

    The returned ``index`` is exactly what you pass as ``section_number`` to
    get_section_content / update_section / preview_edit, so reads and writes
    can never disagree. Section 0 (the page lead, before the first heading) is
    implicit and not listed; listed sections start at index 1 (first heading).
    Every heading level counts (``=``, ``==``, ``===`` ...), unlike the old
    hand-rolled scan which skipped single-``=`` headings and corrupted edits.

    Args:
        wiki_id: The wiki identifier.
        page_title: Title of the page.

    Returns:
        List of sections, each with: index (MediaWiki section number, int when
        numeric), title, level, and line (1-based source line of the heading).
    """
    client = get_wiki_client(wiki_id)
    page = client.get_page(page_title)
    text = page.text() if hasattr(page, "text") else ""
    # page.text() populates last_rev_time - record after
    _record_base(wiki_id, page_title, page)

    parsed = wtp.parse(text)
    sections = []
    for index, section in enumerate(parsed.sections):
        if section.title is None:
            # index 0 is the page lead (no heading) - implicit, not listed
            continue
        line_no = text[: section.span[0]].count("\n") + 1
        sections.append(
            {
                "index": index,
                "title": section.title.strip(),
                "level": section.level,
                "line": line_no,
            }
        )

    return sections


def get_section_content_impl(
    wiki_id: str, page_title: str, section_number: str
) -> Dict[str, Any]:
    """
    Get the raw wikitext of a specific section, using MediaWiki's authoritative
    section numbering.

    Args:
        wiki_id: The wiki identifier.
        page_title: Title of the page.
        section_number: MediaWiki section number as returned by
            get_page_sections. 0 = page lead (before the first heading);
            1 = first heading; 2 = second heading; ... A heading *name*
            (e.g. "Introduction") is also accepted and resolved to its number.

    Returns:
        Dict with section_number, title (None for the lead), and content (the
        section's raw wikitext including its heading - exactly what the edit
        API replaces when you write the same section_number back).
    """
    client = get_wiki_client(wiki_id)
    page = client.get_page(page_title)
    text = page.text() if hasattr(page, "text") else ""
    # page.text() populates last_rev_time - record after
    _record_base(wiki_id, page_title, page)

    parsed = wtp.parse(text)
    sections = parsed.sections

    sec = str(section_number)
    if sec.isdigit():
        idx = int(sec)
        if idx < 0 or idx >= len(sections):
            raise ValueError(f"Section {section_number} not found in page {page_title}")
        section = sections[idx]
    else:
        # resolve a header name to its MediaWiki section number
        idx, section = next(
            (
                (i, s)
                for i, s in enumerate(sections)
                if s.title is not None and s.title.strip() == section_number
            ),
            (None, None),
        )
        if section is None:
            raise ValueError(
                f"Section '{section_number}' not found in page {page_title}"
            )

    return {
        "section_number": str(idx),
        "title": section.title.strip() if section.title is not None else None,
        "content": section.string,
    }


def update_section_impl(
    wiki_id: str,
    page_title: str,
    section_number: str,
    content: str,
    summary: str = "",
) -> Dict[str, Any]:
    """
    Update a specific section of a wiki page.

    Args:
        wiki_id: The wiki identifier.
        page_title: Title of the page.
        section_number: MediaWiki section number as returned by
            get_page_sections. 0 = page lead (before the first heading);
            1 = first heading; 2 = second heading; ...
        content: New section content.
        summary: Edit summary/commit message.

    Returns:
        Dict with success status.
    """
    client = get_wiki_client(wiki_id)
    _cas_save(client, wiki_id, page_title, content, summary, section=section_number)
    return {
        "success": True,
        "title": page_title,
        "section_number": section_number,
        "message": (f"Section {section_number} of '{page_title}' updated successfully"),
    }


def create_section_impl(
    wiki_id: str,
    page_title: str,
    title: str,
    content: str,
    summary: str = "",
) -> Dict[str, Any]:
    """
    Create a new section on a wiki page.

    Args:
        wiki_id: The wiki identifier.
        page_title: Title of the page.
        title: Title of the new section.
        content: Content of the new section.
        summary: Edit summary/commit message.

    Returns:
        Dict with success status.
    """
    client = get_wiki_client(wiki_id)
    # without sectiontitle MediaWiki uses the summary as the heading - issue #135
    client.save_page(page_title, content, summary, section="new", sectiontitle=title)
    return {
        "success": True,
        "title": page_title,
        "section_title": title,
        "message": f"New section '{title}' added to '{page_title}' successfully",
    }


def append_to_section_impl(
    wiki_id: str,
    page_title: str,
    section: str,
    text: str,
    summary: str = "",
) -> Dict[str, Any]:
    """
    Append text to a section of a wiki page - issue #146.

    The current section is read right before the write, so no prior read is
    necessary. The compare-and-swap base of the session is not touched: an
    update based on a read before the append is still refused.

    Args:
        wiki_id: The wiki identifier.
        page_title: Title of the page.
        section: MediaWiki section number as returned by get_page_sections
            or the heading of the section. 0 = page lead.
        text: The text to add on a new line at the end of the section's own
            text, before its first subsection.
        summary: Edit summary/commit message.

    Returns:
        Dict with success status.

    Raises:
        ValueError: if the text is empty, the section does not exist, the
            heading is ambiguous or the page was changed during the append.
    """
    if not text.strip():
        raise ValueError("there is no text to append")
    client = get_wiki_client(wiki_id)
    page = client.get_page(page_title)
    page_text = page.text()
    base = time.strftime("%Y%m%d%H%M%S", page.last_rev_time) if page_text else None
    sections = wtp.parse(page_text).sections
    sec = str(section).strip()
    if sec.isdigit():
        indices = [int(sec)] if int(sec) < len(sections) else []
    else:
        indices = [
            i
            for i, s in enumerate(sections)
            if s.title is not None and s.title.strip() == sec
        ]
    if not page_text or not indices:
        raise ValueError(f"Section '{section}' not found in page {page_title}")
    if len(indices) > 1:
        raise ValueError(
            f"heading '{section}' is ambiguous in page {page_title} - "
            f"use one of the section numbers {indices}"
        )
    index = indices[0]
    start, end = sections[index].span
    own_end = end
    if index + 1 < len(sections):
        own_end = min(end, sections[index + 1].span[0])
    own_text = page_text[start:own_end]
    body = own_text.rstrip()
    separator = "\n" if body else ""
    # keep the blank lines between the section and what follows
    tail = own_text[len(body) :] or "\n"
    new_text = text.strip("\n")
    content = f"{body}{separator}{new_text}{tail}{page_text[own_end:end]}"
    try:
        client.save_page(
            page_title, content, summary, section=str(index), basetimestamp=base
        )
    except (mwclient.errors.EditError, mwclient.errors.APIError) as e:
        if "editconflict" in str(e).lower():
            raise ValueError(
                f"edit conflict: '{page_title}' was changed during the append - "
                f"nothing was written, append again"
            )
        raise
    title = sections[index].title
    result = {
        "success": True,
        "title": page_title,
        "section_number": str(index),
        "section_title": title.strip() if title is not None else None,
        "message": f"Text appended to section {index} of '{page_title}' successfully",
    }
    return result


def get_revision_impl(
    wiki_id: str, page_title: str, revision_id: int
) -> Dict[str, Any]:
    """
    Get a specific revision of a page.

    Args:
        wiki_id: The wiki identifier.
        page_title: Title of the page.
        revision_id: The revision ID.

    Returns:
        Revision data.

    Raises:
        ValueError: if the revision does not exist or belongs to another page.
    """
    client = get_wiki_client(wiki_id)
    site = client.get_site()
    # A revision ID already selects its page. MediaWiki rejects a second selector.
    result = site.api(
        "query",
        prop="revisions",
        revids=revision_id,
        rvprop="content|timestamp|user|ids|comment",
    )
    pages = result.get("query", {}).get("pages", {})
    for page_data in pages.values():
        revisions = page_data.get("revisions", [])
        if revisions:
            # the revision must belong to the requested page; MediaWiki
            # normalizes the title only when the variant as passed differs
            title = page_data.get("title", "")
            if title != page_title and title != site.pages[page_title].name:
                raise ValueError(
                    f"Revision {revision_id} belongs to page {title}, "
                    f"not to page {page_title}"
                )
            rev = revisions[0]
            return format_revision(
                {
                    "revid": rev.get("revid", 0),
                    "parentid": rev.get("parentid", 0),
                    "timestamp": rev.get("timestamp", ""),
                    "user": rev.get("user", ""),
                    "comment": rev.get("comment", ""),
                    "*": rev.get("*", ""),
                }
            )
    raise ValueError(f"Revision {revision_id} not found for page {page_title}")


def create_page_impl(
    wiki_id: str, page_title: str, content: str, summary: str = ""
) -> Dict[str, Any]:
    """
    Create a new wiki page.

    Args:
        wiki_id: The wiki identifier.
        page_title: Title of the new page.
        content: Page content (wikitext).
        summary: Edit summary/commit message.

    Returns:
        Dict with success status and page info.

    Raises:
        ValueError: if the page already exists (no overwrite-via-create) - issue #134.
    """
    client = get_wiki_client(wiki_id)
    page = client.get_page(page_title)
    if getattr(page, "exists", False):
        raise ValueError(
            f"CAS: page '{page_title}' already exists - "
            f"read it (get_page/get_page_markup) and use update_page to change it; "
            f"create_page never overwrites existing content"
        )
    saved_page = client.save_page(page_title, content, summary)
    _record_base(wiki_id, page_title, saved_page)
    return {
        "success": True,
        "title": page_title,
        "message": f"Page '{page_title}' created successfully",
    }


def update_page_impl(
    wiki_id: str, page_title: str, content: str, summary: str = ""
) -> Dict[str, Any]:
    """
    Update an existing wiki page.

    Args:
        wiki_id: The wiki identifier.
        page_title: Title of the page to update.
        content: New page content (wikitext).
        summary: Edit summary/commit message.

    Returns:
        Dict with success status.

    Raises:
        ValueError: if the page was not read in this session or on an
            edit conflict with a concurrent change (CAS - issue #134).
    """
    client = get_wiki_client(wiki_id)
    _cas_save(client, wiki_id, page_title, content, summary)
    return {
        "success": True,
        "title": page_title,
        "message": f"Page '{page_title}' updated successfully",
    }


def delete_page_impl(wiki_id: str, page_title: str, reason: str = "") -> Dict[str, Any]:
    """
    Delete a wiki page.

    Args:
        wiki_id: The wiki identifier.
        page_title: Title of the page to delete.
        reason: Reason for deletion.

    Returns:
        Dict with success status.
    """
    client = get_wiki_client(wiki_id)
    page = client.get_page(page_title)
    page.delete(reason)
    return {
        "success": True,
        "title": page_title,
        "message": f"Page '{page_title}' deleted successfully",
    }


def undelete_page_impl(
    wiki_id: str, page_title: str, reason: str = ""
) -> Dict[str, Any]:
    """
    Undelete a wiki page.

    Args:
        wiki_id: The wiki identifier.
        page_title: Title of the page to undelete.
        reason: Reason for undeletion.

    Returns:
        Dict with success status.
    """
    client = get_wiki_client(wiki_id)
    site = client.get_site()
    # mwclient has no undelete - use the MediaWiki API directly
    site.post("undelete", title=page_title, reason=reason, token=site.get_token("csrf"))
    return {
        "success": True,
        "title": page_title,
        "message": f"Page '{page_title}' restored successfully",
    }


def preview_edit_impl(
    wiki_id: str,
    page_title: str,
    content: str,
    summary: str = "",
    section_number: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Preview an edit without committing. Returns a token for commit.

    Args:
        wiki_id: The wiki identifier.
        page_title: Title of the page.
        content: Proposed page content.
        summary: Edit summary.
        section_number: MediaWiki section number as returned by
            get_page_sections. None for the full page; 0 = page lead (before
            the first heading); 1 = first heading; ... Use "new" to create a
            new section.

    Returns:
        Dict with preview info and commit token.
    """
    client = get_wiki_client(wiki_id)
    page = client.get_page(page_title)
    old_content = page.text() if hasattr(page, "text") else ""
    # page.text() populates last_rev_time - record after
    _record_base(wiki_id, page_title, page)

    if section_number is not None and section_number != "new":
        section_data = get_section_content_impl(wiki_id, page_title, section_number)
        old_content = section_data.get("content", "")

    token = str(uuid.uuid4())
    PREVIEW_STORE[token] = {
        "wiki_id": wiki_id,
        "page_title": page_title,
        "content": content,
        "summary": summary,
        "old_content": old_content,
        "section": section_number,
    }

    diff = generate_diff(old_content, content)

    return {
        "success": True,
        "token": token,
        "old_content": old_content,
        "new_content": content,
        "diff": diff,
        "summary": summary,
        "section_number": section_number,
        "message": "Use commit_edit with the token to apply this edit",
    }


def commit_edit_impl(wiki_id: str, page_title: str, token: str) -> Dict[str, Any]:
    """
    Commit a previously previewed edit.

    Args:
        wiki_id: The wiki identifier.
        page_title: Title of the page.
        token: Token from preview_edit.

    Returns:
        Dict with success status.
    """
    if token not in PREVIEW_STORE:
        raise ValueError("Invalid or expired token. Run preview_edit first.")

    preview = PREVIEW_STORE[token]
    if preview["wiki_id"] != wiki_id or preview["page_title"] != page_title:
        raise ValueError("Token does not match wiki_id or page_title")

    client = get_wiki_client(wiki_id)
    section = preview.get("section")
    if section == "new":
        # appending a new section cannot destroy existing content - no CAS needed
        client.save_page(
            page_title, preview["content"], preview["summary"], section=section
        )
    else:
        _cas_save(
            client,
            wiki_id,
            page_title,
            preview["content"],
            preview["summary"],
            section=section,
        )

    del PREVIEW_STORE[token]

    return {
        "success": True,
        "title": page_title,
        "section": section,
        "message": f"Edit committed to '{page_title}'",
    }


def generate_diff(old: str, new: str) -> str:
    """
    Generate a simple unified diff-like output.

    Args:
        old: Old content.
        new: New content.

    Returns:
        String showing the difference.
    """
    old_lines = old.splitlines()
    new_lines = new.splitlines()

    diff_lines = []
    old_len = len(old_lines)
    new_len = len(new_lines)

    diff_lines.append(f"--- {old_len} lines")
    diff_lines.append(f"+++ {new_len} lines")

    if old == new:
        diff_lines.append("No changes")
    else:
        diff_lines.append(f"Old content:\n{old}")
        diff_lines.append(f"New content:\n{new}")
        diff_lines.append(f"Content changed ({old_len} -> {new_len} lines)")

    return "\n".join(diff_lines)


def upload_file_impl(
    wiki_id: str, file_path: str, description: str = ""
) -> Dict[str, Any]:
    """
    Upload a file to the wiki from local disk.

    Args:
        wiki_id: The wiki identifier.
        file_path: Path to the local file.
        description: File description.

    Returns:
        Dict with success status.
    """
    import os

    client = get_wiki_client(wiki_id)
    site = client.get_site()

    filename = os.path.basename(file_path)
    with open(file_path, "rb") as f:
        site.upload(f, filename, description)

    return {
        "success": True,
        "filename": filename,
        "message": f"File '{filename}' uploaded successfully",
    }


def get_wiki_info_impl(wiki_id: str) -> Dict[str, Any]:
    """
    Get wiki configuration information.

    Args:
        wiki_id: The wiki identifier.

    Returns:
        Dict with wiki info.
    """
    client = get_wiki_client(wiki_id)
    site_info = client.get_site_info(props="general")
    return {
        "sitename": site_info.get("sitename", ""),
        "server": site_info.get("server", ""),
        "articlepath": site_info.get("articlepath", ""),
        "scriptpath": site_info.get("scriptpath", ""),
    }


@mcp.tool()
def list_wikis() -> List[Dict[str, str]]:
    """
    List all configured wikis.

    Returns:
        List of dicts with:
        - wikiId: unique identifier for the wiki
        - url: base URL of the wiki
        - user: bot username
        - filePath: path to the .ini config file (e.g. $USER_<wikiId>.ini)
          Contains encrypted credentials; edit with wikiuser command line tool
    """
    return list_wikis_impl()


@mcp.tool()
def set_wiki(wiki_id: str) -> Dict[str, Any]:
    """Set the default wiki for the current session."""
    return set_wiki_impl(wiki_id)


@mcp.tool()
def get_page(wiki_id: str, page_title: str) -> Dict[str, Any]:
    """Get a wiki page."""
    return get_page_impl(wiki_id, page_title)


@mcp.tool()
def get_page_markup(wiki_id: str, page_title: str) -> str:
    """Get the raw wikitext markup for a page."""
    return get_page_markup_impl(wiki_id, page_title)


@mcp.tool()
def search_page(wiki_id: str, query: str, limit: int = 10) -> List[Dict[str, Any]]:
    """Search wiki page titles and contents."""
    return search_page_impl(wiki_id, query, limit)


@mcp.tool()
def search_page_by_prefix(wiki_id: str, prefix: str, limit: int = 10) -> List[str]:
    """Perform a prefix search for page titles."""
    return search_page_by_prefix_impl(wiki_id, prefix, limit)


@mcp.tool()
def get_page_history(
    wiki_id: str, page_title: str, limit: int = 10
) -> List[Dict[str, Any]]:
    """Get page revision history."""
    return get_page_history_impl(wiki_id, page_title, limit)


@mcp.tool()
def get_category_members(wiki_id: str, category: str, limit: int = 10) -> List[str]:
    """Get all members in a category."""
    return get_category_members_impl(wiki_id, category, limit)


@mcp.tool()
def get_page_sections(wiki_id: str, page_title: str) -> List[Dict[str, Any]]:
    """Get all sections in a wiki page."""
    return get_page_sections_impl(wiki_id, page_title)


@mcp.tool()
def get_section_content(
    wiki_id: str, page_title: str, section_number: str
) -> Dict[str, Any]:
    """Get the raw wikitext of a specific section.

    section_number is the MediaWiki section number from get_page_sections:
    0 = page lead (before the first heading); 1 = first heading; 2 = second;
    ... A heading name is also accepted and resolved to its number.
    """
    return get_section_content_impl(wiki_id, page_title, section_number)


@mcp.tool()
def get_revision(wiki_id: str, page_title: str, revision_id: int) -> Dict[str, Any]:
    """Get a specific revision of a page."""
    return get_revision_impl(wiki_id, page_title, revision_id)


@mcp.tool()
def create_page(
    wiki_id: str, page_title: str, content: str, summary: str = ""
) -> Dict[str, Any]:
    """Create a new wiki page."""
    return create_page_impl(wiki_id, page_title, content, summary)


@mcp.tool()
def update_page(
    wiki_id: str, page_title: str, content: str, summary: str = ""
) -> Dict[str, Any]:
    """Update an existing wiki page."""
    return update_page_impl(wiki_id, page_title, content, summary)


@mcp.tool()
def update_section(
    wiki_id: str,
    page_title: str,
    section_number: str,
    content: str,
    summary: str = "",
) -> Dict[str, Any]:
    """Update a specific section of a wiki page.

    section_number is the MediaWiki section number from get_page_sections:
    0 = page lead (before the first heading); 1 = first heading; 2 = second;
    ... Reads and writes use the same numbering, so the index you read back
    from get_page_sections is the index you write here.
    """
    return update_section_impl(wiki_id, page_title, section_number, content, summary)


@mcp.tool()
def create_section(
    wiki_id: str,
    page_title: str,
    title: str,
    content: str,
    summary: str = "",
) -> Dict[str, Any]:
    """Create a new section on a wiki page.

    title becomes the heading of level 2 (== title ==) at the end of the page,
    summary only appears in the page history.
    """
    return create_section_impl(wiki_id, page_title, title, content, summary)


@mcp.tool()
def append_to_section(
    wiki_id: str,
    page_title: str,
    section: str,
    text: str,
    summary: str = "",
) -> Dict[str, Any]:
    """Append text, e.g. a single line, to a section without rewriting it.

    section is the section number from get_page_sections or the heading. The
    text goes on a new line at the end of the section's own text, before its
    first subsection. No read before is necessary.
    """
    return append_to_section_impl(wiki_id, page_title, section, text, summary)


@mcp.tool()
def delete_page(wiki_id: str, page_title: str, reason: str = "") -> Dict[str, Any]:
    """Delete a wiki page."""
    return delete_page_impl(wiki_id, page_title, reason)


@mcp.tool()
def undelete_page(wiki_id: str, page_title: str, reason: str = "") -> Dict[str, Any]:
    """Undelete a wiki page."""
    return undelete_page_impl(wiki_id, page_title, reason)


@mcp.tool()
def preview_edit(
    wiki_id: str,
    page_title: str,
    content: str,
    summary: str = "",
    section_number: Optional[str] = None,
) -> Dict[str, Any]:
    """Preview an edit without committing.

    section_number (optional) is the MediaWiki section number from
    get_page_sections: None = full page; 0 = page lead; 1 = first heading;
    ... Use "new" to create a new section.
    """
    return preview_edit_impl(wiki_id, page_title, content, summary, section_number)


@mcp.tool()
def commit_edit(wiki_id: str, page_title: str, token: str) -> Dict[str, Any]:
    """Commit a previously previewed edit."""
    return commit_edit_impl(wiki_id, page_title, token)


@mcp.tool()
def upload_file(wiki_id: str, file_path: str, description: str = "") -> Dict[str, Any]:
    """Upload a file to the wiki from local disk."""
    return upload_file_impl(wiki_id, file_path, description)


@mcp.tool()
def get_wiki_info(wiki_id: str) -> Dict[str, Any]:
    """Get wiki configuration information."""
    return get_wiki_info_impl(wiki_id)


def get_page_html_impl(wiki_id: str, page_title: str) -> str:
    """
    Get the HTML content for a wiki page.

    Args:
        wiki_id: The wiki identifier.
        page_title: Title of the page to retrieve HTML for.

    Returns:
        The HTML content of the specified page.
    """
    client = get_wiki_client(wiki_id)
    page = client.get_page(page_title)
    # page.text() populates last_rev_time so the html read records a CAS base
    if getattr(page, "exists", False):
        page.text()
    _record_base(wiki_id, page_title, page)
    return client.get_html(page_title)


@mcp.tool()
def get_page_html(wiki_id: str, page_title: str) -> str:
    """Get the HTML content for a wiki page."""
    return get_page_html_impl(wiki_id, page_title)


@mcp.tool()
def smw_query(wiki_id: str, query: str, limit: Optional[int] = None) -> Dict[str, Any]:
    """
    Execute a Semantic MediaWiki (SMW) ask query.

    Args:
        wiki_id: The wiki identifier.
        query: The SMW ask query (e.g., "[[Category:MyCategory]]").
            A limit and an offset in the query are honored,
            e.g. "[[Category:MyCategory]]|limit=50|offset=50".
            With format=count only the number of results is returned,
            e.g. "[[Category:MyCategory]]|format=count".
        limit: Maximum number of results. Takes precedence over a limit in
            the query. Default: the limit in the query or else 20.
            If as many results as the limit are returned there may be more:
            continue with an offset in the query.

    Returns:
        Dict mapping page titles to their property values.
        Example: {"Page Name": {"Has property": "value", ...}, ...}
        For a query with format=count: {"count": 42}

    Raises:
        ValueError: If the server side result limits cut off the result or if
            the wiki does not return a count for format=count.
    """
    if limit is None:
        limit = SMWClient.getOuterMostArgumentValueOfQuery("limit", query)
    if limit is None:
        limit = 20
    client = get_wiki_client(wiki_id)
    site = client.get_site()
    smw_client = SMWClient(site)
    query_result = smw_client.query(query, limit=limit)
    if smw_client.size_exceeded:
        raise ValueError(
            f"incomplete result: the server side limits of {wiki_id} cut off the "
            f"query after {len(query_result)} results - use a smaller limit or offset or "
            "narrow the query conditions"
        )
    return query_result


def is_logged_in_impl(wiki_id: str) -> bool:
    """
    Check whether the current session for a given wiki is authenticated.

    Args:
        wiki_id: The wiki identifier.

    Returns:
        True if logged in, False otherwise.
    """
    client = get_wiki_client(wiki_id)
    return client.is_logged_in


def login_impl(wiki_id: str) -> Dict[str, Any]:
    """
    Explicitly log in to a wiki.

    Args:
        wiki_id: The wiki identifier.

    Returns:
        Dict with success status and message.

    Raises:
        ValueError: If the wiki is not found or has no credentials configured.
    """
    wiki_user = WikiUser.ofWikiId(wiki_id, lenient=False)
    if wiki_user is None:
        raise ValueError(f"Wiki '{wiki_id}' not found in configuration")
    if not wiki_user.user or not wiki_user.getPassword():
        raise ValueError(
            f"Wiki '{wiki_id}' has no credentials configured. "
            "Use the wikiuser command line tool to set up credentials."
        )
    # Evict cached client so a fresh login attempt is made
    _client_cache.pop(wiki_id, None)
    client = get_wiki_client(wiki_id)
    if client.is_logged_in:
        return {
            "success": True,
            "wiki_id": wiki_id,
            "message": f"Logged in to '{wiki_id}' successfully",
        }
    else:
        return {
            "success": False,
            "wiki_id": wiki_id,
            "message": f"Login to '{wiki_id}' failed. Check credentials.",
        }


def call_mediawiki_api_impl(
    wiki_id: str, params: Dict[str, Any], limit: int = 500
) -> Dict[str, Any]:
    """
    Generic pass-through to the MediaWiki Action API.

    Args:
        wiki_id: The wiki identifier.
        params: Raw MediaWiki API parameters as a dict.
            Must include at least "action". Example::

                {
                    "action": "query",
                    "list": "recentchanges",
                    "rcprop": "title|ids|sizes|user",
                    "rclimit": 10
                }

        limit: Maximum number of items returned in list results (default 500).

    Returns:
        Raw API response dict.

    Raises:
        PermissionError: If the session is not authenticated.
        ValueError: If no "action" key is present in params.
    """
    client = get_wiki_client(wiki_id)
    if not client.is_logged_in:
        raise PermissionError(f"Not logged in to wiki '{wiki_id}'. Call login() first.")
    if "action" not in params:
        raise ValueError("params must contain an 'action' key")

    action = params.pop("action")
    result = client.get_site().api(action, **params)

    # Apply limit to list-style results to avoid oversized responses
    for key, value in result.items():
        if isinstance(value, dict):
            for sub_key, sub_value in value.items():
                if isinstance(sub_value, list) and len(sub_value) > limit:
                    result[key][sub_key] = sub_value[:limit]
        elif isinstance(value, list) and len(value) > limit:
            result[key] = value[:limit]

    return result


@mcp.tool()
def is_logged_in(wiki_id: str) -> bool:
    """Check whether the current session for a given wiki is authenticated."""
    return is_logged_in_impl(wiki_id)


@mcp.tool()
def login(wiki_id: str) -> Dict[str, Any]:
    """
    Explicitly log in to a wiki.

    Returns a dict with success (bool) and message (str).
    Credentials must be configured via the wikiuser command line tool.
    """
    return login_impl(wiki_id)


@mcp.tool()
def call_mediawiki_api(
    wiki_id: str, params: Dict[str, Any], limit: int = 500
) -> Dict[str, Any]:
    """
    Generic pass-through to the MediaWiki Action API.

    Requires an authenticated session (call login() first if needed).

    Args:
        wiki_id: The wiki identifier.
        params: Raw MediaWiki API parameters as a dict, e.g.
            {"action": "query", "list": "recentchanges", "rcprop": "title|ids|sizes|user", "rclimit": 10}
        limit: Cap on the number of items in list results (default 500).

    Returns:
        Raw API response dict.
    """
    return call_mediawiki_api_impl(wiki_id, params, limit)


def main():
    """Run the MCP server."""
    mcp.run()


if __name__ == "__main__":
    main()
