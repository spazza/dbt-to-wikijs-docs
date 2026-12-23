"""Wiki.js clients: GraphQL for 2.x, REST for 3.x, and how to tell them apart."""

from dbt_to_wikijs_docs.wikijs.detect import (
    Connection,
    WikiJsVersion,
    connect,
    detect_version,
)
from dbt_to_wikijs_docs.wikijs.http import JsonApi, WikiJsHttpError
from dbt_to_wikijs_docs.wikijs.pages import PageId, WikiPage, WikiPageContent
from dbt_to_wikijs_docs.wikijs.v2 import WikiJsV2Client
from dbt_to_wikijs_docs.wikijs.v3 import WikiJsV3Client

__all__ = [
    "Connection",
    "JsonApi",
    "PageId",
    "WikiJsHttpError",
    "WikiJsV2Client",
    "WikiJsV3Client",
    "WikiJsVersion",
    "WikiPage",
    "WikiPageContent",
    "connect",
    "detect_version",
]
