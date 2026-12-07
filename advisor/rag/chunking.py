"""Split the bylaws text into chunks that remember their article number.

Part 1 (general rules) is organised in articles ("مادة (18): المواظبة"), so each article becomes one
chunk (long articles are split at line boundaries but keep the article number).  Part 2 (department
programs: course tables and descriptions) has no article headings, so it is cut into windows and
labelled with the part name instead.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass

# heading: optional page number / "(" before the word, then the article number, then ":" and a title
_ARTICLE = re.compile(
    r"^[ \t]*(?:\d{1,3}[ \t]+)?\(?[ \t]*مادة[ \t]*\(?[ \t]*(\d{1,3})[ \t]*[:)\-]*[ \t]*[:)]?[ \t]*(.*)$"
)
_PART = re.compile(r"^[ \t]*(الجزء[ \t]+\S+(?:[ \t]*:[^\n]*)?)$")
# running page header / footer lines to drop
_NOISE = re.compile(r"^[ \t]*(?:\d{1,3}[ \t]*|كليةالهندسة.*|الالئحة الداخلية لمرحلة البكالوريوس.*|-?\d+)$")

MAX_WORDS = 220


@dataclass
class Chunk:
    id: int
    article: int | None
    title: str
    part: str
    text: str
    source: str = "اللائحة"   # or "قانون تنظيم الجامعات" for articles the bylaws quote from the law

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def citation(self) -> str:
        if self.article is not None and self.source != "اللائحة":
            return f"مادة ({self.article}) من {self.source}"
        if self.article is not None:
            return f"مادة ({self.article})" + (f": {self.title}" if self.title else "")
        return self.part or "اللائحة"


def clean_title(title: str) -> str:
    return re.sub(r"[\s:()]+$", "", re.sub(r"^[\s:()]+", "", title)).strip()


def _flush(buf: list[str], article, title, part, out: list[Chunk]) -> None:
    text = " ".join(" ".join(buf).split())
    if len(text.split()) < 4:
        return
    prefix = f"مادة ({article}): {title}\n" if article is not None else ""
    source = "قانون تنظيم الجامعات" if title.startswith("من قانون") else "اللائحة"
    out.append(Chunk(id=len(out), article=article, title=title, part=part, text=prefix + text, source=source))


def chunk_bylaws(raw: str) -> list[Chunk]:
    chunks: list[Chunk] = []
    part = ""
    article: int | None = None
    title = ""
    buf: list[str] = []
    words = 0

    for line in raw.splitlines():
        if not line.strip() or _NOISE.match(line):
            continue
        pm = _PART.match(line)
        if pm:
            _flush(buf, article, title, part, chunks)
            buf, words, article, title = [], 0, None, ""
            part = " ".join(pm.group(1).split())
            continue
        am = _ARTICLE.match(line)
        if am and 0 < int(am.group(1)) < 200 and part.startswith("الجزء األول"):
            _flush(buf, article, title, part, chunks)
            buf, words = [], 0
            article, title = int(am.group(1)), clean_title(am.group(2))
            continue
        n = len(line.split())
        if words + n > MAX_WORDS and buf:
            _flush(buf, article, title, part, chunks)
            buf, words = [], 0
        buf.append(line.strip())
        words += n
    _flush(buf, article, title, part, chunks)
    return chunks
