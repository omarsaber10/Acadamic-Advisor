"""Bylaws chunking and keyword retrieval, run on the real extracted bylaws text."""
import unittest

import pgshim  # noqa: F401
from advisor import config
from advisor.rag.chunking import chunk_bylaws
from advisor.rag.index import BylawsIndex, normalize

TEXT = config.BYLAWS_TEXT_PATH.read_text(encoding="utf-8")
CHUNKS = chunk_bylaws(TEXT)
INDEX = BylawsIndex(CHUNKS)


class Chunking(unittest.TestCase):
    def test_articles_found(self):
        arts = {c.article for c in CHUNKS if c.source == "اللائحة" and c.article}
        for n in (1, 7, 11, 18, 31, 34, 39, 40, 41):
            self.assertIn(n, arts)

    def test_chunk_sizes(self):
        self.assertLess(max(len(c.text.split()) for c in CHUNKS), 260)
        self.assertGreater(len(CHUNKS), 100)

    def test_law_articles_labelled(self):
        law = [c for c in CHUNKS if c.article == 123]
        self.assertTrue(law)
        self.assertIn("قانون تنظيم الجامعات", law[0].citation)

    def test_citation_format(self):
        c = next(c for c in CHUNKS if c.article == 40)
        self.assertTrue(c.citation.startswith("مادة (40)"))
        self.assertTrue(c.text.startswith("مادة (40)"))


class Retrieval(unittest.TestCase):
    CASES = [
        ("كم عدد الساعات المعتمدة التي يمكن تسجيلها في حالة الإنذار الأكاديمي", 40),
        ("ماذا يحدث عند الرسوب في مقرر", 31),
        ("كيف يحسب المعدل التراكمي", 34),
        ("شروط المواظبة والحرمان من المقرر", 18),
        ("متطلبات التخرج والحد الأدنى للمعدل", 39),
    ]

    def test_expected_article_in_top3(self):
        for q, art in self.CASES:
            top = [r["article"] for r in INDEX.search(q, 3) if r["source"] == "اللائحة"]
            self.assertIn(art, top, q)

    def test_results_have_citation_and_text(self):
        for r in INDEX.search("إضافة وحذف المقررات", 4):
            self.assertTrue(r["citation"] and r["text"])

    def test_normalize(self):
        self.assertEqual(normalize("اإلنذار"), normalize("الإنذار"))
        self.assertEqual(normalize("المعدّل"), normalize("المعدل"))


if __name__ == "__main__":
    unittest.main()
