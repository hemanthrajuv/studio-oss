# SPDX-License-Identifier: AGPL-3.0-or-later
"""Research settings: the sites the research job may search and fetch.

`STUDIO_RESEARCH_DOMAINS` (comma-separated host names) replaces the default list. A host matches a
listed domain when it is that domain or a subdomain of it (`upload.wikimedia.org` matches
`wikimedia.org`). The list goes to the model-side web tools and is enforced again when the job
downloads the pictures the model proposed.
"""
from __future__ import annotations

import os
from urllib.parse import urlsplit

DEFAULT_DOMAINS = (
    "wikimedia.org", "wikipedia.org", "archive.org", "loc.gov", "si.edu", "metmuseum.org",
    "rijksmuseum.nl", "europeana.eu", "nationalarchives.gov.uk", "vam.ac.uk", "nypl.org",
    "flickr.com", "staticflickr.com", "unsplash.com", "pexels.com",
)


def research_domains() -> tuple[str, ...]:
    raw = os.environ.get("STUDIO_RESEARCH_DOMAINS", "")
    listed = tuple(d.strip().lower().lstrip(".") for d in raw.split(",") if d.strip())
    return listed or DEFAULT_DOMAINS


def allowed(url: str, domains: tuple[str, ...] | None = None) -> bool:
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    if not host:
        return False
    return any(host == d or host.endswith("." + d) for d in (domains or research_domains()))
