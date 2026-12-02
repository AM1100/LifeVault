import re
from html import escape


def matcher(tokens: list[str]) -> re.Pattern | None:
    if not tokens:
        return None
    return re.compile(
        "|".join(map(re.escape, sorted(tokens, key=len, reverse=True))),
        re.IGNORECASE,
    )


def snippet(body: str, pattern: re.Pattern | None, width: int = 160) -> str:
    match = pattern.search(body) if pattern else None
    start = max(0, match.start() - 45) if match else 0
    end = min(len(body), start + width)
    if match and match.end() > end:
        end = match.end()
    chunk = body[start:end]
    fragments = ["…" if start else ""]
    prior = 0
    for highlight in pattern.finditer(chunk) if pattern else ():
        fragments.append(escape(chunk[prior : highlight.start()]))
        fragments.extend(("<mark>", escape(highlight.group()), "</mark>"))
        prior = highlight.end()
    fragments.append(escape(chunk[prior:]))
    if end < len(body):
        fragments.append("…")
    return "".join(fragments)
