"""Bylaws index and search (tool 10).

Two retrievers, combined with reciprocal-rank fusion when both are available:
  * keyword  - character n-gram TF-IDF (pure Python, always available, tolerant of the odd Arabic
               letter order produced by PDF extraction)
  * dense    - BAAI/bge-m3 embeddings (needs sentence-transformers; built by scripts/build_bylaws_index.py)
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path

from .. import config
from .chunking import Chunk, chunk_bylaws

_TATWEEL_DIACRITICS = re.compile(r"[ـً-ْ]")
_NON_WORD = re.compile(r"[^\w]+", re.UNICODE)


def normalize(text: str) -> str:
    """Light Arabic normalisation applied to documents and queries alike."""
    text = _TATWEEL_DIACRITICS.sub("", text)
    text = re.sub(r"ا([أإآ])ل", r"ال\1", text)  # PDF extraction swaps 'ا' + hamza + 'ل'
    text = re.sub(r"[أإآ]", "ا", text)
    text = text.replace("ى", "ي").replace("ة", "ه")
    text = text.replace("٠", "0")
    return _NON_WORD.sub(" ", text.lower()).strip()


def _ngrams(text: str, sizes=(3, 4)) -> Counter:
    grams: Counter = Counter()
    for word in normalize(text).split():
        padded = f" {word} "
        if len(word) <= 2:
            grams[padded] += 1
            continue
        for n in sizes:
            for i in range(len(padded) - n + 1):
                grams[padded[i : i + n]] += 1
    return grams


class KeywordIndex:
    def __init__(self, chunks: list[Chunk]):
        self.n = len(chunks)
        self.postings: dict[str, list[tuple[int, float]]] = defaultdict(list)
        self.norms: list[float] = []
        docs = [_ngrams(c.text) for c in chunks]
        df: Counter = Counter()
        for d in docs:
            df.update(d.keys())
        self.idf = {g: math.log((1 + self.n) / (1 + f)) + 1 for g, f in df.items()}
        for i, d in enumerate(docs):
            weights = {g: (1 + math.log(tf)) * self.idf[g] for g, tf in d.items()}
            norm = math.sqrt(sum(w * w for w in weights.values())) or 1.0
            self.norms.append(norm)
            for g, w in weights.items():
                self.postings[g].append((i, w / norm))

    def scores(self, query: str) -> dict[int, float]:
        q = _ngrams(query)
        qw = {g: (1 + math.log(tf)) * self.idf[g] for g, tf in q.items() if g in self.idf}
        qn = math.sqrt(sum(w * w for w in qw.values())) or 1.0
        out: dict[int, float] = defaultdict(float)
        for g, w in qw.items():
            for i, dw in self.postings[g]:
                out[i] += (w / qn) * dw
        return out


class BylawsIndex:
    def __init__(self, chunks: list[Chunk], embeddings=None):
        self.chunks = chunks
        self.keyword = KeywordIndex(chunks)
        self.embeddings = embeddings  # numpy array (n_chunks, dim), L2-normalised, or None
        self._model = None

    # ---- dense side ------------------------------------------------------------------------
    def _dense_scores(self, query: str) -> dict[int, float]:
        if self.embeddings is None:
            return {}
        try:
            if self._model is None:
                from sentence_transformers import SentenceTransformer

                self._model = SentenceTransformer(config.EMBEDDING_MODEL)
            import numpy as np

            q = self._model.encode([query], normalize_embeddings=True)[0]
            sims = self.embeddings @ q
            return {int(i): float(sims[i]) for i in np.argsort(-sims)[:50]}
        except Exception:  # model not installed / not downloaded: fall back to keyword only
            self.embeddings = None
            return {}

    # ---- search ----------------------------------------------------------------------------
    def search(self, query: str, top_k: int = 4) -> list[dict]:
        top_k = max(1, min(int(top_k), 8))
        kw = self.keyword.scores(query)
        dn = self._dense_scores(query)
        fused: dict[int, float] = defaultdict(float)
        for ranking in (kw, dn):
            for rank, (i, _) in enumerate(sorted(ranking.items(), key=lambda x: -x[1])[:50]):
                fused[i] += 1.0 / (60 + rank)
        best = sorted(fused.items(), key=lambda x: -x[1])[:top_k]
        results = []
        for i, score in best:
            c = self.chunks[i]
            results.append(
                {
                    "citation": c.citation,
                    "article": c.article,
                    "title": c.title,
                    "source": c.source,
                    "part": c.part,
                    "text": c.text,
                    "score": round(score, 4),
                }
            )
        return results


# ---------------------------------------------------------------------------------------------
# build / load
# ---------------------------------------------------------------------------------------------
def build_index(text_path: Path | None = None, out_dir: Path | None = None, with_embeddings: bool = True) -> int:
    text_path = Path(text_path or config.BYLAWS_TEXT_PATH)
    out_dir = Path(out_dir or config.BYLAWS_INDEX_DIR)
    out_dir.mkdir(parents=True, exist_ok=True)
    chunks = chunk_bylaws(text_path.read_text(encoding="utf-8"))
    (out_dir / "chunks.json").write_text(
        json.dumps([c.to_dict() for c in chunks], ensure_ascii=False, indent=1), encoding="utf-8"
    )
    if with_embeddings:
        from sentence_transformers import SentenceTransformer
        import numpy as np

        model = SentenceTransformer(config.EMBEDDING_MODEL)
        emb = model.encode([c.text for c in chunks], normalize_embeddings=True, show_progress_bar=True)
        np.save(out_dir / "embeddings.npy", np.asarray(emb, dtype="float32"))
    return len(chunks)


@lru_cache(maxsize=1)
def load_index() -> BylawsIndex:
    d = Path(config.BYLAWS_INDEX_DIR)
    if (d / "chunks.json").exists():
        chunks = [Chunk(**row) for row in json.loads((d / "chunks.json").read_text(encoding="utf-8"))]
        emb = None
        if (d / "embeddings.npy").exists():
            import numpy as np

            emb = np.load(d / "embeddings.npy")
        return BylawsIndex(chunks, emb)
    if Path(config.BYLAWS_TEXT_PATH).exists():  # no prebuilt index: keyword-only on the fly
        return BylawsIndex(chunk_bylaws(Path(config.BYLAWS_TEXT_PATH).read_text(encoding="utf-8")))
    raise FileNotFoundError("Bylaws index not found. Run scripts/build_bylaws_index.py first.")


def search_bylaws(query: str, top_k: int = 4) -> dict:
    query = (query or "").strip()
    if not query:
        return {"error": "query is empty"}
    try:
        index = load_index()
    except FileNotFoundError as e:
        return {"error": str(e)}
    return {"query": query, "results": index.search(query, top_k)}
