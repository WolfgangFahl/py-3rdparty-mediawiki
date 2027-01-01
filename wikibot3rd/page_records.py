"""
Created on 2027-01-01

@author: wf
"""

import csv
import io
import json
import sys
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import yaml


@dataclass
class PageRecord:
    """
    the values to be set in a template of a wiki page
    """

    page_title: str
    template: str
    values: Dict[str, str] = field(default_factory=dict)


class PageRecords:
    """
    reads records for wiki pages from YAML, JSON or CSV,
    see https://github.com/WolfgangFahl/py-3rdparty-mediawiki/issues/80

    The layout follows the records of ezwd of py_ez_wikidata, the key is the
    page title, isA the name of the template:

        Robert David:
          isA: Scholar
          orcid: "0000-0002-3244-5341"

    A list of records and CSV have the page title in the column pageTitle.
    """

    PAGE_TITLE = "pageTitle"
    IS_A = "isA"

    @classmethod
    def of_path(cls, path: str, template: Optional[str] = None) -> List[PageRecord]:
        """
        Read the records from a file.

        Args:
            path: the path of the file, "-" for stdin
            template: the name of the template for records without isA

        Returns:
            the records
        """
        if path == "-":
            text = sys.stdin.read()
        else:
            with open(path, encoding="utf-8-sig") as record_file:
                text = record_file.read()
        records = cls.of_text(text, template=template)
        return records

    @classmethod
    def of_text(cls, text: str, template: Optional[str] = None) -> List[PageRecord]:
        """
        Get the records from the given text, the format is detected.

        Args:
            text: YAML, JSON or CSV
            template: the name of the template for records without isA

        Returns:
            the records

        Raises:
            ValueError: if the text does not contain valid records
        """
        text = text.lstrip("\ufeff")
        header = next(csv.reader(io.StringIO(text)), [])
        if text.lstrip()[:1] in ("{", "["):
            data = json.loads(text)
        elif cls.PAGE_TITLE in header:
            data = list(csv.DictReader(io.StringIO(text)))
        else:
            # keep the values as written, e.g. leading zeros and dates
            data = yaml.load(text, Loader=yaml.BaseLoader)
        if isinstance(data, dict):
            # a single entry with a list is the output of wikiquery --format json
            entries = list(data.values())
            if len(entries) == 1 and isinstance(entries[0], list):
                data = entries[0]
            else:
                data = [
                    {**cls.as_dict(record, title), cls.PAGE_TITLE: title}
                    for title, record in data.items()
                ]
        if not isinstance(data, list) or not data:
            raise ValueError("no page records found")
        records = [cls.of_dict(cls.as_dict(row, "list"), template) for row in data]
        titles = [record.page_title for record in records]
        duplicates = sorted({title for title in titles if titles.count(title) > 1})
        if duplicates:
            raise ValueError(f"more than one record for {', '.join(duplicates)}")
        return records

    @classmethod
    def as_dict(cls, record: Any, context: str) -> Dict[str, Any]:
        """
        Make sure the given record is a dict.

        Args:
            record: the record to check
            context: where the record was found

        Returns:
            the record

        Raises:
            ValueError: if the record is no dict
        """
        if not isinstance(record, dict):
            raise ValueError(f"{context}: record with fields expected but got {record}")
        return record

    @classmethod
    def of_dict(cls, row: Dict[str, Any], template: Optional[str] = None) -> PageRecord:
        """
        Get the page record for the given row. Empty values are left out so
        that they never blank existing values.

        Args:
            row: the fields including pageTitle and optionally isA
            template: the name of the template if there is no isA

        Returns:
            the record

        Raises:
            ValueError: if the page title, the template or a plain value is missing
        """
        page_title = str(row.get(cls.PAGE_TITLE) or "").strip()
        if not page_title:
            raise ValueError(f"{cls.PAGE_TITLE} missing in {row}")
        template_name = row.get(cls.IS_A) or template
        if not template_name:
            raise ValueError(f"{page_title}: {cls.IS_A} or --template needed")
        values = {}
        for name, value in row.items():
            if name in (cls.PAGE_TITLE, cls.IS_A):
                continue
            if name is None or isinstance(value, (dict, list)):
                raise ValueError(f"{page_title}: single value expected for {name}")
            if isinstance(value, bool):
                value = str(value).lower()
            value = "" if value is None else str(value).strip()
            if value and value not in ("null", "~"):
                values[name] = value
        record = PageRecord(page_title, str(template_name), values)
        return record
