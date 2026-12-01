"""Resource-fetching policy for HTML-to-PDF rendering.

WeasyPrint's default URL fetcher resolves whatever the document references,
including ``http(s)://`` and ``file://`` URLs. Because the rendered HTML is
built from attacker-controlled uploads, the default fetcher turns any
conversion into a server-side request forgery and local file read primitive.

All legitimate inline media reaches the renderer already inlined as a
``data:`` URI, so the renderer never needs to touch the network or disk.
"""


def make_safe_url_fetcher():
    """Create a per-render WeasyPrint fetcher limited to inline resources."""
    from weasyprint.urls import URLFetcher

    return URLFetcher(allowed_protocols={'data'})
