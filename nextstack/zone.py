"""The time zone of the site: a time without a zone is meant in it, and answers are written in it."""

import os
from zoneinfo import ZoneInfo


def site_zone():
    return ZoneInfo(os.environ.get("BLACKLODGE_TIMEZONE") or "UTC")
