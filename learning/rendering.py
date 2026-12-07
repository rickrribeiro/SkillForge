"""Safe rendering of AI-written Markdown.

The model never gets to emit HTML or JavaScript: raw HTML is escaped,
the output is sanitized with nh3 against a small allowlist, and Mermaid
diagrams are passed as plain text to a client renderer in strict mode,
only for a few diagram types and without directives, links or styles.
"""

import html
import re

import markdown
import nh3
from django.utils.safestring import SafeString, mark_safe

MERMAID_TYPES = ("flowchart", "graph", "sequenceDiagram", "stateDiagram-v2", "stateDiagram", "erDiagram", "classDiagram")
MERMAID_FORBIDDEN = re.compile(r"%%\{|\bclick\b|\bhref\b|<|javascript:|\bstyle\b|\bclassDef\b|\blinkStyle\b", re.I)
MAX_DIAGRAMS = 8
FENCE = re.compile(r"^```mermaid[ \t]*\n(.*?)^```[ \t]*$", re.M | re.S)
BLOCKQUOTE = re.compile(r"<blockquote>(.*?)</blockquote>", re.S)
KINDS = "NOTE|TIP|IMPORTANT|WARNING|EXAMPLE|ANSWER"
CALLOUT = re.compile(rf"^\s*<p>\[!({KINDS})\][ \t]*(.*)$", re.S)
CALLOUT_TITLES = {
    "NOTE": "Note", "TIP": "Tip", "IMPORTANT": "Important",
    "WARNING": "Watch out", "EXAMPLE": "Example",
}

ALLOWED_TAGS = {
    "p", "br", "hr", "h1", "h2", "h3", "h4", "strong", "em", "code", "pre", "span", "div",
    "ul", "ol", "li", "blockquote", "table", "thead", "tbody", "tr", "th", "td", "a",
    "details", "summary", "del", "sup", "sub",
}
ALLOWED_ATTRIBUTES = {
    "a": {"href", "title"},
    "p": {"class"},
    "span": {"class"},
    "div": {"class"},
    "pre": {"class"},
    "code": {"class"},
    "details": {"class"},
    "th": {"align"},
    "td": {"align"},
}


def safe_mermaid(source: str) -> bool:
    first = source.strip().splitlines()[0].strip() if source.strip() else ""
    return first.split(" ")[0] in MERMAID_TYPES and not MERMAID_FORBIDDEN.search(source)


def _blockquote(match: re.Match) -> str:
    """Turn ``> [!KIND]`` blockquotes into callouts; adjacent ones are split apart."""
    inner = match.group(1)
    parts = re.split(rf"(?=<p>\[!(?:{KINDS})\])", inner)
    out = []
    for part in parts:
        if not part.strip():
            continue
        callout = CALLOUT.match(part)
        out.append(_callout(callout) if callout else f"<blockquote>{part}</blockquote>")
    return "".join(out)


def _callout(match: re.Match) -> str:
    kind, body = match.group(1), match.group(2)
    if kind == "ANSWER":
        return (
            '<details class="answer"><summary>Show answer</summary><div class="answer-body"><p>'
            f"{body}</div></details>"
        )
    return (
        f'<div class="callout callout-{kind.lower()}"><p class="callout-title">{CALLOUT_TITLES[kind]}</p>'
        f"<p>{body}</div>"
    )


def render_markdown(text: str) -> SafeString:
    diagrams: list[str] = []

    def stash(match: re.Match) -> str:
        source = match.group(1)
        if len(diagrams) < MAX_DIAGRAMS and safe_mermaid(source):
            diagrams.append(source)
            return f"\n\nMERMAIDPLACEHOLDER{len(diagrams) - 1}\n\n"
        return f"```text\n{source}```"

    # Raw HTML from the model is removed by nh3 below; code blocks are escaped by Markdown.
    text = FENCE.sub(stash, text or "")
    rendered = markdown.markdown(
        text,
        extensions=["fenced_code", "tables", "sane_lists", "codehilite"],
        extension_configs={"codehilite": {"css_class": "highlight", "guess_lang": False}},
        output_format="html",
    )
    rendered = BLOCKQUOTE.sub(_blockquote, rendered)
    for i, source in enumerate(diagrams):
        block = f'<pre class="mermaid">{html.escape(source)}</pre>'
        rendered = rendered.replace(f"<p>MERMAIDPLACEHOLDER{i}</p>", block)
    clean = nh3.clean(
        rendered,
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRIBUTES,
        url_schemes={"http", "https"},
        link_rel="noopener noreferrer nofollow",
    )
    return mark_safe(clean)
