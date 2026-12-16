"""
rag_utils.py
------------
Retrieval for Tara: chunks every knowledge/*.txt AND knowledge/*.pdf file,
builds a TF-IDF vector for each chunk, and retrieves the top-k most similar
chunks per question via cosine similarity.

Tuning notes (why these settings):
- ngram_range=(1, 2): matches two-word phrases (e.g. "dress code", "work
  hours") not just single words, which helps a lot when a visitor's
  phrasing differs slightly from the document's wording.
- sublinear_tf=True: dampens the effect of a word appearing many times in
  one chunk, so one repeated word doesn't dominate the score.
- TOP_K = 3, MIN_SIMILARITY = 0.08 (tightened from 6 / 0.03): fewer,
  strongly-matched chunks are handed to the LLM. Loosely-matched chunks
  encouraged the model to "summarize/list" everything it was given rather
  than actually answer the question, which is what made replies feel
  copy-pasted from the source documents. If real questions start getting
  under-matched (empty results), ease MIN_SIMILARITY down toward 0.06
  rather than reverting all the way to 0.03.
"""

import os
import re

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
from pypdf import PdfReader

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
KNOWLEDGE_FOLDER = os.path.join(BASE_DIR, "knowledge")

CHUNK_MAX_CHARS = 800
TOP_K = 3
MIN_SIMILARITY = 0.08

_chunks = []
_chunk_sources = []
_vectorizer = None
_tfidf_matrix = None


def _read_txt(filepath):
    with open(filepath, "r", encoding="utf-8") as f:
        return f.read()


def _read_pdf(filepath):
    """Extracts text per page, normalizing whitespace since pypdf often
    produces broken mid-word line breaks and odd spacing. Each page stays
    a separate chunk-boundary unit (joined with \\n\\n), then gets
    sentence-split further if too long."""
    reader = PdfReader(filepath)
    pages_text = []
    for page in reader.pages:
        page_text = page.extract_text() or ""
        page_text = re.sub(r"\s+", " ", page_text).strip()
        if page_text:
            pages_text.append(page_text)
    return "\n\n".join(pages_text)


def _split_into_chunks(text):
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    chunks = []
    for para in paragraphs:
        if len(para) <= CHUNK_MAX_CHARS:
            chunks.append(para)
            continue
        sentences = re.split(r"(?<=[.!?])\s+", para)
        current = ""
        for sentence in sentences:
            if len(current) + len(sentence) + 1 <= CHUNK_MAX_CHARS:
                current = f"{current} {sentence}".strip()
            else:
                if current:
                    chunks.append(current)
                current = sentence
        if current:
            chunks.append(current)
    return chunks


def build_index():
    global _chunks, _chunk_sources, _vectorizer, _tfidf_matrix

    _chunks = []
    _chunk_sources = []

    if not os.path.exists(KNOWLEDGE_FOLDER):
        print(f"[rag] Warning: knowledge folder not found at {KNOWLEDGE_FOLDER}")
        _vectorizer, _tfidf_matrix = None, None
        return

    files_loaded = 0
    for filename in sorted(os.listdir(KNOWLEDGE_FOLDER)):
        filepath = os.path.join(KNOWLEDGE_FOLDER, filename)
        lower = filename.lower()

        try:
            if lower.endswith(".txt"):
                text = _read_txt(filepath)
            elif lower.endswith(".pdf"):
                text = _read_pdf(filepath)
            else:
                continue
        except Exception as e:
            print(f"[rag] Warning: failed to read {filename}: {e}")
            continue

        if not text.strip():
            print(f"[rag] Warning: no extractable text in {filename} "
                  f"(scanned/image PDFs need OCR first - this doesn't do OCR)")
            continue

        for chunk in _split_into_chunks(text):
            _chunks.append(chunk)
            _chunk_sources.append(filename)
        files_loaded += 1

    if not _chunks:
        print(f"[rag] Warning: no usable .txt or .pdf content found in {KNOWLEDGE_FOLDER}")
        _vectorizer, _tfidf_matrix = None, None
        return

    _vectorizer = TfidfVectorizer(
        stop_words="english",
        ngram_range=(1, 2),
        sublinear_tf=True,
    )
    _tfidf_matrix = _vectorizer.fit_transform(_chunks)
    print(f"[rag] Indexed {len(_chunks)} chunk(s) from {files_loaded} file(s) "
          f"in {KNOWLEDGE_FOLDER}")


def retrieve(question, k=TOP_K, min_similarity=MIN_SIMILARITY, debug=False):
    """Returns [(chunk_text, source_filename, score), ...], best first.
    Pass debug=True to print every candidate's score, even ones that get
    filtered out - useful for diagnosing 'no information found' cases."""
    if _vectorizer is None or _tfidf_matrix is None:
        return []

    question_vec = _vectorizer.transform([question])
    scores = cosine_similarity(question_vec, _tfidf_matrix)[0]

    ranked = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)

    if debug:
        print(f"[rag debug] Top candidates for: {question!r}")
        for i in ranked[:k]:
            marker = "OK " if scores[i] >= min_similarity else "cut"
            print(f"  [{marker}] {scores[i]:.3f}  {_chunk_sources[i]}  "
                  f"{_chunks[i][:80]!r}")

    results = []
    for i in ranked[:k]:
        if scores[i] < min_similarity:
            break
        results.append((_chunks[i], _chunk_sources[i], float(scores[i])))
    return results


build_index()


if __name__ == "__main__":
    import sys
    q = " ".join(sys.argv[1:]) or "What is TCS?"
    print(f"Query: {q}\n")
    results = retrieve(q, debug=True)
    print()
    if not results:
        print("(no chunks cleared MIN_SIMILARITY)")
    for chunk, source, score in results:
        print(f"[{source}] score={score:.3f}\n{chunk}\n")