# Wikipush Toolkit (py-3rdparty-mediawiki)

Command line tools, an MCP server and a Python library to read, query, edit, copy and back up the pages of your MediaWiki wikis.

It is for everybody who maintains wikis outside of Wikipedia: company, research and community wikis, with or without [Semantic MediaWiki](https://www.semantic-mediawiki.org).

* **On the command line**: copy pages between wikis, edit hundreds of pages in one go, back up and restore.
* **With an AI assistant**: let it search, read and edit your wikis via the Model Context Protocol (MCP).
* **In Python**: query and edit wikis on top of [mwclient](https://github.com/mwclient/mwclient).

See it in action: [video of the Wikipush Toolkit talk](https://www.youtube.com/watch?v=WcqMQC9minI).

[![PyPI](https://img.shields.io/pypi/v/py-3rdparty-mediawiki.svg)](https://pypi.org/project/py-3rdparty-mediawiki/)
[![Python versions](https://img.shields.io/pypi/pyversions/py-3rdparty-mediawiki)](https://pypi.org/project/py-3rdparty-mediawiki/)
[![Build](https://github.com/WolfgangFahl/py-3rdparty-mediawiki/actions/workflows/build.yml/badge.svg)](https://github.com/WolfgangFahl/py-3rdparty-mediawiki/actions/workflows/build.yml)
[![License](https://img.shields.io/github/license/WolfgangFahl/py-3rdparty-mediawiki.svg)](https://www.apache.org/licenses/LICENSE-2.0)
[![Discussions](https://img.shields.io/badge/Discussion-github-brightgreen)](https://github.com/WolfgangFahl/py-3rdparty-mediawiki/discussions)

## Quick start

```bash
pip install py-3rdparty-mediawiki
```

Tell the toolkit about a wiki. This public one needs no account:

```bash
wikiuser --wikiId smw --url https://www.semantic-mediawiki.org --scriptPath /w --lenient --yes
```

Query it and back up two pages:

```bash
wikiquery -s smw -q "[[Category:City]][[Population::+]]|?Population|limit=3" --format github
wikibackup -s smw -q "[[Category:City]][[Population::+]]|limit=2" --backupPath backup
```

For a wiki with an account use `wikiuser -i`, which asks for the details. The settings are stored in `$HOME/.mediawiki-japi`, the password is encrypted.

## Tools

| Command | What it does |
|---|---|
| [wikipush](#wikipush) | copies pages from one wiki to another, with `-wi` also the images on them |
| [wikiedit](#wikiedit) | edits many pages: search and replace, or template values from a YAML, JSON or CSV file |
| [wikiquery](#wikiquery) | runs a query and shows the result as table, CSV or JSON |
| [wikibackup](#wikibackup-and-wikirestore) | saves pages as local files, with `-wi` also the images on them |
| [wikirestore](#wikibackup-and-wikirestore) | writes saved pages back to a wiki |
| [wikiupload](#wikiupload) | uploads files |
| [wikinuke](#wikinuke) | deletes many pages |
| [wikiuser](#quick-start) | stores the address and account of a wiki |
| [wikibot-mcp](#mcp-server) | MCP server for AI assistants |

`wikiedit` and `wikinuke` only show what they would do until you add `-f`. `wikipush` does not overwrite existing pages without `-f`.

Pages are selected by name with `-p` or by query with `-q`. The queries have the syntax of Semantic MediaWiki. Wikis without it support queries for categories such as `[[Category:City]]`.

## MCP server

The MCP server gives an AI assistant access to the wikis that you have configured with `wikiuser`:

```bash
pip install "py-3rdparty-mediawiki[mcp]"
```

Add it to the configuration of your MCP client, e.g. Claude Desktop or Cursor:

```json
{
  "mcpServers": {
    "wikibot": {
      "command": "wikibot-mcp"
    }
  }
}
```

Use the full path of `wikibot-mcp` if your client does not find it. Then ask for example:

* Which wikis can you access?
* Which cities in the smw wiki have a population of more than a million?
* Add today's meeting notes to the section Notes of the project page.

There are tools to

* search pages and read them as wiki markup or HTML, by section or revision
* run Semantic MediaWiki queries
* create, edit, append to, delete and undelete pages and sections
* preview an edit and commit it afterwards
* upload files and call the MediaWiki API directly

An update is refused if somebody else has changed the page since the assistant read it. The assistant has the rights of the configured account, so give it an account that may only do what you want it to do.

## Examples

### wikipush

Copy pages between wikis:

```bash
wikipush -s smw -t test2 -q "[[Category:City]]|limit=5"
copying 4 pages from smw to test2
copying Demo:Tokyo ...✅
copying image File:SMW-Info-button.png ...✅
copying image File:Tokyo-Tsukishima-0011.jpg ...✅
copying Vienna ...✅
copying Warsaw ...✅
copying image File:6140285934 02e81b845f z.jpg ...✅
copying Demo:Würzburg ...✅
```

### wikiedit

Search and replace content in wiki pages:

```bash
wikiedit -t test -q "[[isA::CFP]]" --search "CALL FOR PAPER" --replace "CFP"
editing 1 pages in test (dry run)
1/1 ( 100%): editing CALL FOR PAPER Journal: Advances in Multimedia ... 👍
```

Set template values from a YAML, JSON or CSV file, `-` reads stdin. Without `-f`
only the differences are shown. Empty values are skipped.

```yaml
# scholars.yaml - page title, isA is the template
Robert David:
  isA: Scholar
  orcid: "0000-0002-3244-5341"
  dblp: 173/3493-1
```

```bash
wikiedit -t test -r scholars.yaml
wikiedit -t test -r scholars.yaml -f
```

CSV has the columns `pageTitle` and `isA`, or use `--template` for the template.

### wikiquery

```bash
wikiquery -s smw -q "[[Category:City]][[Population::+]]|?Population|limit=3" --format csv
```

`--format` takes `csv`, `json` or any table format of [tabulate](https://pypi.org/project/tabulate/).

### wikibackup and wikirestore

Save pages as local files and write them back:

```bash
wikibackup -s test -q "[[isA::CFP]]" --backupPath backup
wikirestore -t test --backupPath backup
```

With `--git` each backup is a commit in the backup directory.

### wikiupload

Upload files to a wiki:

```bash
wikiupload -t test --files car.png
uploading 1 files to test
1/1 ( 100%): uploading car.png ...✅
```

### wikinuke

The default behavior is a dry run, listing whether the pages exist:

```bash
wikinuke -t test -p deleteMe1 deleteMe2 deleteMe3
deleting 3 pages in test (dry run)
1/3 (  33%): deleting deleteMe1 ...👍
2/3 (  67%): deleting deleteMe2 ...👍
3/3 ( 100%): deleting deleteMe3 ...👍
```

Use `-f` to force actual deletion:

```bash
wikinuke -t test -p deleteMe1 deleteMe2 deleteMe3 -f
deleting 3 pages in test (forced)
1/3 (  33%): deleting deleteMe1 ...✅
2/3 (  67%): deleting deleteMe2 ...✅
3/3 ( 100%): deleting deleteMe3 ...✅
```

### Python

```python
from wikibot3rd.smw import SMWClient
from wikibot3rd.wikiclient import WikiClient

wiki = WikiClient.ofWikiId("smw")
smw = SMWClient(wiki.get_site())
for title, record in smw.query("[[Category:City]][[Population::+]]|?Population|limit=3").items():
    print(title, record["Population"])
```

## Talks and videos

* [Wikipush Toolkit Application in the ConfIDent Project](https://www.youtube.com/watch?v=WcqMQC9minI), video, 26 minutes, [EMWCon Spring 2021](https://www.mediawiki.org/wiki/EMWCon_Spring_2021)
* [Wiki AI Playgrounds](https://www.youtube.com/watch?v=wcgvg2rLgPM), video, 7 minutes, and [talk page](https://www.semantic-mediawiki.org/wiki/MediaWiki_Users_and_Developers_Conference_Fall_2025/Wiki_AI_Playgrounds), MUDCon Fall 2025: editing wikis with an AI assistant and the MCP server
* [Wikipush Toolkit](https://www.semantic-mediawiki.org/wiki/Wikipush_Toolkit), tutorial, [SMWCon Fall 2020](https://www.semantic-mediawiki.org/wiki/SMWCon_Fall_2020)

## Links

* [Documentation](https://wiki.bitplan.com/index.php/Py-3rdparty-mediawiki) and [API documentation](https://WolfgangFahl.github.io/py-3rdparty-mediawiki/)
* [Questions and ideas](https://github.com/WolfgangFahl/py-3rdparty-mediawiki/discussions), [issues](https://github.com/WolfgangFahl/py-3rdparty-mediawiki/issues)
* Built on [mwclient](https://github.com/mwclient/mwclient), [pywikibot](https://github.com/wikimedia/pywikibot) and [pyLoDStorage](https://github.com/WolfgangFahl/pyLoDStorage)

[![BITPlan](https://wiki.bitplan.com/images/wiki/thumb/3/38/BITPlanLogoFontLessTransparent.png/198px-BITPlanLogoFontLessTransparent.png)](https://www.bitplan.com)
