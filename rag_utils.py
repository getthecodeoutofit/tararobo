"""
rag_utils.py
------------
Retrieval for Tara: chunks every knowledge/*.txt AND knowledge/*.pdf file,
builds a TF-IDF vector for each chunk, and retrieves the top-k most similar
chunks per question via cosine similarity. A content-addressed local
JSON cache avoids importing sklearn and extracting PDFs on every boot.
Only document data goes into the cache. Queries are scored in memory.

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

from collections import Counter
import hashlib
import io
import json
import math
import os
import re
import tempfile
from pathlib import Path

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
KNOWLEDGE_FOLDER = os.path.join(BASE_DIR, "knowledge")
_CACHE = Path(BASE_DIR, "__pycache__", "rag-index.json")
_CACHE_VERSION = 1

CHUNK_MAX_CHARS = 800
TOP_K = 3
MIN_SIMILARITY = 0.08

_chunks = []  # sync_server.py reports the count after a rebuild
_index = None


def _read_pdf(content):
    """Extracts text per page, normalizing whitespace since pypdf often
    produces broken mid-word line breaks and odd spacing. Each page stays
    a separate chunk-boundary unit (joined with \\n\\n), then gets
    sentence-split further if too long."""
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(content))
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


def _compile(documents):
    chunks, sources = [], []
    for filename, data in documents:
        try:
            if filename.rstrip().lower().endswith(".txt"):
                text = data.decode("utf-8")
            else:
                text = _read_pdf(data)
        except Exception as exc:
            print(f"[rag] Warning: failed to read {filename}: {exc}")
            continue
        if not text.strip():
            print(f"[rag] Warning: no extractable text in {filename}")
            continue
        for chunk in _split_into_chunks(text):
            chunks.append(chunk)
            sources.append(filename)

    if not chunks:
        return None

    from sklearn.feature_extraction.text import TfidfVectorizer

    vectorizer = TfidfVectorizer(stop_words="english", ngram_range=(1, 2),
                                 sublinear_tf=True)
    try:
        matrix = vectorizer.fit_transform(chunks).tocsc()
    except ValueError as exc:
        print(f"[rag] Warning: unable to index knowledge: {exc}")
        return None

    # The matrix columns already contain L2-normalized document weights.
    # Store only matching (chunk, weight) pairs for each word or phrase.
    terms = {}
    idf = vectorizer.idf_
    for term, column in vectorizer.vocabulary_.items():
        lo, hi = matrix.indptr[column:column + 2]
        terms[term] = (float(idf[column]),
                       matrix.indices[lo:hi].tolist(), matrix.data[lo:hi].tolist())
    return chunks, sources, sorted(vectorizer.get_stop_words()), terms


def _load_or_compile(documents):
    manifest = [[name, hashlib.sha256(data).hexdigest()] for name, data in documents]
    key = [_CACHE_VERSION, CHUNK_MAX_CHARS, manifest]
    try:
        with _CACHE.open(encoding="utf-8") as f:
            cache = json.load(f)
        if cache["key"] == key:
            chunks, sources, stop_words, terms = cache["index"]
            return chunks, sources, stop_words, terms
    except (OSError, ValueError, TypeError, KeyError):
        pass

    index = _compile(documents)
    if index is not None:
        # Save atomically with owner-only permissions. A read-only deployment
        # still works without a cache.
        temp = None
        try:
            _CACHE.parent.mkdir(exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8",
                                             dir=_CACHE.parent, delete=False) as f:
                temp = Path(f.name)
                json.dump({"key": key, "index": index}, f, separators=(",", ":"))
            temp.replace(_CACHE)
        except OSError as exc:
            print(f"[rag] Could not cache index: {exc}")
            if temp:
                temp.unlink(missing_ok=True)
    return index


def build_index():
    global _chunks, _index

    folder = Path(KNOWLEDGE_FOLDER)
    documents = []
    if folder.is_dir():
        for path in sorted(folder.iterdir()):
            # One deployed floor directory has a trailing space after ".txt".
            if path.name.rstrip().lower().endswith((".txt", ".pdf")):
                try:
                    documents.append((path.name, path.read_bytes()))
                except OSError as exc:
                    print(f"[rag] Warning: {exc}")

    index = _load_or_compile(documents) if documents else None
    if index is None:
        _chunks, _index = [], None
        print(f"[rag] No usable knowledge in {folder}")
        return
    chunks, sources, stop_words, terms = index
    _index = (chunks, sources, frozenset(stop_words), terms)
    _chunks = chunks
    print(f"[rag] Indexed {len(chunks)} chunk(s) from {len(set(sources))} file(s) "
          f"in {folder}")


def _scores(question, stop_words, terms, chunk_count):
    # Match the vectorizer's default tokenizer, stop-word filtering,
    # unigrams + bigrams and sublinear term frequency on the query side.
    words = [word for word in re.findall(r"\b\w\w+\b", question.lower())
             if word not in stop_words]
    counts = Counter(words)
    counts.update(a + " " + b for a, b in zip(words, words[1:]))
    scores = [0.0] * chunk_count
    squared_norm = 0.0
    for term, count in counts.items():
        if term not in terms:
            continue
        idf, indices, weights = terms[term]
        weight = (1.0 + math.log(count)) * idf
        squared_norm += weight * weight
        for i, doc_weight in zip(indices, weights):
            scores[i] += weight * doc_weight
    if squared_norm:
        norm = math.sqrt(squared_norm)
        return [score / norm for score in scores]
    return scores


def retrieve(question, k=TOP_K, min_similarity=MIN_SIMILARITY, debug=False):
    """Returns [(chunk_text, source_filename, score), ...], best first.
    Pass debug=True to print every candidate's score, even ones that get
    filtered out - useful for diagnosing 'no information found' cases."""
    # Keep one snapshot throughout a query, even during an upload/rebuild.
    index = _index
    if index is None:
        return []
    chunks, sources, stop_words, terms = index
    scores = _scores(question, stop_words, terms, len(chunks))

    ranked = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)

    if debug:
        print(f"[rag debug] Top candidates for: {question!r}")
        for i in ranked[:k]:
            marker = "OK " if scores[i] >= min_similarity else "cut"
            print(f"  [{marker}] {scores[i]:.3f}  {sources[i]}  "
                  f"{chunks[i][:80]!r}")

    results = []
    for i in ranked[:k]:
        if scores[i] < min_similarity:
            break
        results.append((chunks[i], sources[i], float(scores[i])))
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
