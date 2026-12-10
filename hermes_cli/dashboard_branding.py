"""Per-agent dashboard brand (name + abbreviation), resolved at runtime.

A fork's derived agents share ONE bundle, so the brand cannot be baked into the build: the
backend resolves it per request and injects it into ``index.html`` alongside the rest of the
SPA bootstrap (``hermes_cli.web_server_dashboard._serve_index``).

Precedence, first hit wins: ``HERMES_BRAND`` / ``HERMES_BRAND_SHORT`` env, then
``dashboard.brand`` / ``dashboard.brand_short`` in config.yaml, then this fork's defaults — a
host that configures neither keeps saying "Zeus Agent" exactly as before.
"""

import logging
import os
import re
from html import escape

DEFAULT_BRAND = "Zeus Agent"
DEFAULT_BRAND_SHORT = "ZA"

# The abbreviation lands in a fixed-width avatar/badge: longer strings overflow it.
_SHORT_MAX_CHARS = 3

# ``.*?`` + DOTALL: a built index.html keeps the title on one line, but a hand-written or
# prettified page may wrap it. ``count=1`` so only the document title is touched.
_TITLE_RE = re.compile(r"<title>.*?</title>", re.IGNORECASE | re.DOTALL)

_log = logging.getLogger("hermes_cli.web_server")


def _clean(value: object) -> str:
    """``value`` as a stripped string — "" for anything (None, non-str, blank) that cannot name
    a brand, so an empty override falls through to the next source instead of blanking the UI."""
    return value.strip() if isinstance(value, str) else ""


def _initials(name: str) -> str:
    """Abbreviation derived from ``name``: one initial per word, or the leading characters of a
    single-word brand. Capped at ``_SHORT_MAX_CHARS``; "" when ``name`` holds no words."""
    words = name.split()
    if not words:
        return ""
    source = words[0] if len(words) == 1 else "".join(word[0] for word in words)
    return source[:_SHORT_MAX_CHARS].upper()


def _configured_brand() -> tuple[str, str]:
    """``dashboard.brand`` / ``dashboard.brand_short`` from config.yaml, ("", "") when unset.

    Read-only, so it uses the no-deepcopy loader; a config this process cannot parse must not
    stop the dashboard from being served, hence the swallowed error.
    """
    try:
        from hermes_cli.config import cfg_get, load_config_readonly
        cfg = load_config_readonly()
        return (
            _clean(cfg_get(cfg, "dashboard", "brand", default="")),
            _clean(cfg_get(cfg, "dashboard", "brand_short", default="")),
        )
    except Exception:
        _log.debug("dashboard brand config read failed", exc_info=True)
        return "", ""


def dashboard_brand() -> dict[str, str]:
    """The brand this process serves: ``{"name": ..., "short": ...}``, both non-empty."""
    name = _clean(os.environ.get("HERMES_BRAND"))
    short = _clean(os.environ.get("HERMES_BRAND_SHORT"))
    if not name or not short:
        cfg_name, cfg_short = _configured_brand()
        name = name or cfg_name
        short = short or cfg_short
    name = name or DEFAULT_BRAND
    # A brand with no abbreviation gets its initials ("Zeus Agent" -> "ZA", so the default is
    # unchanged); DEFAULT_BRAND_SHORT only backstops a name that yields none.
    short = (short or _initials(name) or DEFAULT_BRAND_SHORT)[:_SHORT_MAX_CHARS]
    return {"name": name, "short": short}


def apply_brand_title(html: str, name: str) -> str:
    """``html`` with its ``<title>`` rewritten to ``"<name> - Dashboard"``.

    HTML-escaped: the name is operator-supplied and must not be able to close the element or
    inject markup. A page without a ``<title>`` is returned unchanged, and the default brand
    reproduces the built title byte for byte. The replacement goes through a lambda so a
    backslash in the name is never read as a regex group reference.
    """
    title = f"<title>{escape(name)} - Dashboard</title>"
    return _TITLE_RE.sub(lambda _match: title, html, count=1)
