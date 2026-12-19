from html import escape

from fastapi import APIRouter, Request

from api.security_headers import html_page
from core import get_settings

router = APIRouter(prefix="/docs", tags=["docs"], redirect_slashes=True)

# Update the version and SHA-384 together from the npm redoc standalone bundle.
REDOC_URL = "https://cdn.jsdelivr.net/npm/redoc@2.5.4/bundles/redoc.standalone.js"
REDOC_INTEGRITY = "sha384-w447zOpYfw/1Tv/5AK9NfHTlQIqE3RVR6KY62jCyy9zNDgO64cMwGGP1Fj0zJVf5"
# Before Redoc.init can pass the nonce to styled-components, the standalone
# bundle inserts an empty style and fills it with its scrollbar CSS.
REDOC_STYLE_HASHES = (
    "'sha256-47DEQpj8HBSa+/TImW+5JCeuQeRkm5NMpJWZG3hSuFU='",
    "'sha256-QMIg+bpjm3JdElJ388KYke01izlUW0UoNOeKjpMxdgc='",
)


@router.get("", include_in_schema=False)
def overridden_redoc(request: Request):
    root = escape(request.scope.get("root_path", ""))
    title = escape(get_settings().app_name)
    template = f"""<!doctype html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>{title} API - ReDoc</title>
    <link rel="icon" href="{root}/icons/beaker-red-bg.png">
    <style nonce="__CSP_NONCE__">body {{ margin: 0 }}</style>
</head>
<body>
    <noscript>Enable JavaScript to browse the API documentation.</noscript>
    <div id="docs" data-spec="{root}/openapi.json"></div>
    <script nonce="__CSP_NONCE__" src="{REDOC_URL}" integrity="{REDOC_INTEGRITY}" crossorigin="anonymous"></script>
    <script nonce="__CSP_NONCE__">
        const docs = document.getElementById('docs');
        Redoc.init(docs.dataset.spec, {{ nonce: document.currentScript.nonce }}, docs);
    </script>
</body>
</html>"""
    return html_page(
        template,
        resources=(
            "connect-src 'self'; worker-src blob:; "
            "img-src 'self' data: https://cdn.redoc.ly/redoc/logo-mini.svg"
        ),
        style_hashes=REDOC_STYLE_HASHES,
    )
