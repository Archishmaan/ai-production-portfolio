import re

SIZE, OVERLAP = 700, 120


def chunk(text: str, size: int = SIZE, overlap: int = OVERLAP) -> list[str]:
    """Split on Markdown headings, then pack sentences up to `size` characters.

    Each chunk starts with its heading, so a chunk still says what it is about
    when read alone. Neighbouring chunks in a section share up to `overlap`
    characters of whole sentences.
    """
    out = []
    for section in re.split(r"(?m)^(?=#{1,4} )", text.strip()):
        if not section.strip():
            continue
        heading, body = "", section.strip()
        if m := re.match(r"#{1,4} +(.+)\n?", body):
            heading, body = m.group(1).strip(), body[m.end():].strip()
        if not body:
            continue
        pieces = []
        for s in re.split(r"(?<=[.!?])\s+|\n{2,}|\n(?=[-*] )", body):
            pieces += [s[i:i + size] for i in range(0, len(s), size)]  # no single piece over the limit
        cur: list[str] = []
        for p in pieces:
            if cur and sum(map(len, cur)) + len(cur) + len(p) > size:
                out.append((heading, cur))
                tail = []
                for prev in reversed(cur):
                    if sum(map(len, tail)) + len(prev) > overlap:
                        break
                    tail.insert(0, prev)
                cur = tail
            cur.append(p)
        if cur:
            out.append((heading, cur))
    return [f"{h}\n{' '.join(c)}" if h else " ".join(c) for h, c in out]
