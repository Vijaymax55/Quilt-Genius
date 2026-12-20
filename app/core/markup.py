"""Markdown-lite for reviewed content: paragraphs, `code`, ```blocks```, **bold**, - lists. Escapes everything else."""
import html
import re

from markupsafe import Markup

_FENCE = re.compile(r"```[^\n]*\n(.*?)```", re.S)


def _inline(text: str) -> str:
    text = html.escape(text)
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
    return re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)


def md(text: str | None) -> Markup:
    if not text:
        return Markup("")
    out, blocks = [], []

    def stash(m):
        blocks.append(f"<pre><code>{html.escape(m.group(1).rstrip())}</code></pre>")
        return f"\n\n\x00{len(blocks) - 1}\x00\n\n"

    text = _FENCE.sub(stash, text.strip())
    for para in re.split(r"\n\s*\n", text):
        para = para.strip()
        if not para:
            continue
        if para.startswith("\x00"):
            out.append(blocks[int(para.strip("\x00"))])
        elif all(ln.lstrip().startswith("- ") for ln in para.splitlines()):
            out.append("<ul>" + "".join(f"<li>{_inline(ln.lstrip()[2:])}</li>" for ln in para.splitlines()) + "</ul>")
        else:
            out.append(f"<p>{_inline(' '.join(ln.strip() for ln in para.splitlines()))}</p>")
    return Markup("\n".join(out))
