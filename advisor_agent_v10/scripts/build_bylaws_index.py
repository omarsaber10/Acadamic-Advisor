"""Build the bylaws search index (article-aware chunks + bge-m3 embeddings).

    python scripts/build_bylaws_index.py                 # chunks + embeddings
    python scripts/build_bylaws_index.py --no-embeddings # chunks only (keyword search still works)

Input: data/bylaws.txt - the extracted bylaws text (extract it once with PyPDF2 like in your notebook,
or better with PyMuPDF/pdfplumber, and save it as UTF-8).
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from advisor.rag.index import build_index  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--no-embeddings", action="store_true")
args = ap.parse_args()
n = build_index(with_embeddings=not args.no_embeddings)
print(f"Indexed {n} chunks.")
