"""Safe rendering of AI-written Markdown.

The model never gets to emit HTML or JavaScript: raw HTML is escaped,
the output is sanitized with nh3 against a small allowlist, and Mermaid
diagrams are passed as plain text to a client renderer in strict mode,
only for a few diagram types and without directives, links, styles or HTML.
"""

import html
import re

import markdown
import nh3
from django.utils.safestring import SafeString, mark_safe

MERMAID_TYPES = (
    "flowchart", "graph", "sequenceDiagram", "stateDiagram-v2", "stateDiagram", "erDiagram", "classDiagram",
    "timeline", "mindmap",
)
# Directives, interaction, styling and anything that opens an HTML tag. Arrows (`<--`, `<|--`), comparisons
# (`a < b`) and stereotypes (`<<interface>>`, `<<choice>>`) are diagram syntax, not HTML, and stay allowed.
MERMAID_FORBIDDEN = re.compile(
    r"%%\{|javascript:|\bhref\b|::icon\(|<\s*[A-Za-z/!?]|^\s*(click|style|classDef|linkStyle)\b", re.I | re.M
)
STEREOTYPE = re.compile(r"<<[A-Za-z][\w-]*>>")
# In a sequence diagram `;` ends a statement, so one inside a message or note breaks the diagram.
INNER_SEMICOLON = re.compile(r";(?=[ \t]*\S)")
MAX_DIAGRAMS = 15  # a safety cap, above the largest reference range in the lesson prompt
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


def mermaid_problem(source: str) -> str:
    """Why a diagram would not be rendered, or "" when it is safe to hand to the client renderer."""
    first = source.strip().splitlines()[0].strip() if source.strip() else ""
    if first.split(" ")[0] not in MERMAID_TYPES:
        return f"unsupported diagram type '{first[:40]}'"
    found = MERMAID_FORBIDDEN.search(STEREOTYPE.sub("", source))
    if found:
        return f"forbidden syntax '{found.group(0).strip()[:20]}' (no directives, links, styling, icons or HTML)"
    return ""


def safe_mermaid(source: str) -> bool:
    return not mermaid_problem(source)


def client_mermaid(source: str) -> str:
    """The diagram as the client renderer must receive it: a `;` inside sequence text becomes Mermaid's `#59;`."""
    if source.lstrip().startswith("sequenceDiagram"):
        return INNER_SEMICOLON.sub("#59;", source)
    return source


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
        block = f'<pre class="mermaid">{html.escape(client_mermaid(source))}</pre>'
        rendered = rendered.replace(f"<p>MERMAIDPLACEHOLDER{i}</p>", block)
    clean = nh3.clean(
        rendered,
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRIBUTES,
        url_schemes={"http", "https"},
        link_rel="noopener noreferrer nofollow",
    )
    return mark_safe(clean)
