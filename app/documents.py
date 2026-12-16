"""Chat-with-your-documents: index files in documents/ and search them by meaning."""
import re
import threading
import time
from pathlib import Path

import numpy as np

from . import store
from .config import CONFIG, DOCS_DIR
from .ollama_client import embed

TEXT_EXT = {
    ".txt", ".md", ".markdown", ".rst", ".csv", ".tsv", ".json", ".yaml", ".yml", ".toml", ".ini",
    ".log", ".xml", ".html", ".htm", ".css", ".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".c",
    ".h", ".cpp", ".hpp", ".cs", ".go", ".rs", ".rb", ".php", ".sql", ".sh", ".ps1", ".bat", ".lua",
    ".kt", ".swift",
}
SUPPORTED = TEXT_EXT | {".pdf", ".docx"}

_index_lock = threading.Lock()
_cache: dict | None = None  # {"paths": [...], "texts": [...], "matrix": np.ndarray}


def extract_text(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == ".pdf":
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        return "\n\n".join((page.extract_text() or "") for page in reader.pages)
    if ext == ".docx":
        import docx
        d = docx.Document(str(path))
        parts = [p.text for p in d.paragraphs]
        for table in d.tables:
            for row in table.rows:
                parts.append(" | ".join(c.text for c in row.cells))
        return "\n".join(parts)
    return path.read_text(encoding="utf-8", errors="replace")


def chunk_text(text: str, size: int, overlap: int) -> list[str]:
    text = re.sub(r"[ \t]+", " ", text).strip()
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks, cur = [], ""
    for p in paras:
        while len(p) > size:  # very long paragraph: hard split
            if cur:
                chunks.append(cur)
                cur = ""
            chunks.append(p[:size])
            p = p[size - overlap:]
        if len(cur) + len(p) + 2 > size and cur:
            chunks.append(cur)
            cur = cur[-overlap:] + "\n\n" + p if overlap else p
        else:
            cur = f"{cur}\n\n{p}" if cur else p
    if cur:
        chunks.append(cur)
    return chunks


def _files() -> dict[str, Path]:
    out = {}
    for f in DOCS_DIR.rglob("*"):
        if f.is_file() and f.suffix.lower() in SUPPORTED and not f.name.startswith("~$"):
            out[f.relative_to(DOCS_DIR).as_posix()] = f
    return out


def _forget(rel: str) -> None:
    store.execute("DELETE FROM chunks WHERE doc_path=?", (rel,))
    store.execute("DELETE FROM documents WHERE path=?", (rel,))


def index_documents() -> dict:
    """Index new/changed files, drop deleted ones. Safe to call repeatedly."""
    global _cache
    with _index_lock:
        files = _files()
        known = {r["path"]: r for r in store.query("SELECT * FROM documents")}
        result = {"indexed": [], "removed": [], "unchanged": 0, "errors": []}
        for rel in set(known) - set(files):
            _forget(rel)
            result["removed"].append(rel)
        for rel, f in sorted(files.items()):
            st = f.stat()
            k = known.get(rel)
            if k and abs(k["mtime"] - st.st_mtime) < 1e-6 and k["size"] == st.st_size:
                result["unchanged"] += 1
                continue
            try:
                text = extract_text(f)
                chunks = chunk_text(text, CONFIG["doc_chunk_chars"], CONFIG["doc_chunk_overlap"])
                vectors = []
                for i in range(0, len(chunks), 16):
                    batch = chunks[i:i + 16]
                    vectors += embed([f"search_document: {rel}\n{c}" for c in batch])
                _forget(rel)
                store.executemany(
                    "INSERT INTO chunks(doc_path, idx, text, embedding) VALUES (?,?,?,?)",
                    [(rel, i, c, np.asarray(v, dtype=np.float32).tobytes())
                     for i, (c, v) in enumerate(zip(chunks, vectors))],
                )
                store.execute(
                    "INSERT INTO documents(path, mtime, size, chunks, indexed_at) VALUES (?,?,?,?,?)",
                    (rel, st.st_mtime, st.st_size, len(chunks), time.time()),
                )
                result["indexed"].append(rel)
            except Exception as e:
                result["errors"].append(f"{rel}: {e}")
        _cache = None
        return result


def _load_cache() -> dict:
    global _cache
    if _cache is None:
        rows = store.query("SELECT doc_path, text, embedding FROM chunks")
        if rows:
            m = np.stack([np.frombuffer(r["embedding"], dtype=np.float32) for r in rows])
            m /= np.linalg.norm(m, axis=1, keepdims=True) + 1e-9
        else:
            m = np.zeros((0, 1), dtype=np.float32)
        _cache = {"paths": [r["doc_path"] for r in rows], "texts": [r["text"] for r in rows], "matrix": m}
    return _cache


def search(q: str, k: int | None = None) -> list[dict]:
    k = k or CONFIG["doc_top_k"]
    c = _load_cache()
    if not c["paths"]:
        return []
    v = np.asarray(embed([f"search_query: {q}"])[0], dtype=np.float32)
    v /= np.linalg.norm(v) + 1e-9
    scores = c["matrix"] @ v
    order = np.argsort(-scores)[:k]
    return [
        {"doc": c["paths"][i], "text": c["texts"][i], "score": round(float(scores[i]), 3)}
        for i in order if scores[i] >= CONFIG["doc_min_score"]
    ]


def list_documents() -> list[dict]:
    indexed = {r["path"]: r for r in store.query("SELECT * FROM documents")}
    out = []
    for rel, f in sorted(_files().items()):
        st = f.stat()
        k = indexed.get(rel)
        fresh = bool(k and abs(k["mtime"] - st.st_mtime) < 1e-6 and k["size"] == st.st_size)
        out.append({"path": rel, "size": st.st_size, "chunks": k["chunks"] if k else 0, "indexed": fresh})
    return out


def storage_info() -> dict:
    files = list(_files().values())
    return {"count": len(files), "bytes": sum(f.stat().st_size for f in files)}


def delete_all() -> int:
    """Delete every document file AI Studio reads (only the supported types it lists) and its whole index."""
    global _cache
    with _index_lock:
        freed = 0
        for f in _files().values():
            try:
                freed += f.stat().st_size
                f.unlink()
            except OSError:
                pass
        for d in sorted((p for p in DOCS_DIR.rglob("*") if p.is_dir()), key=lambda p: -len(p.parts)):
            try:
                d.rmdir()          # only empty folders
            except OSError:
                pass
        store.execute("DELETE FROM chunks")
        store.execute("DELETE FROM documents")
        store.compact()
        _cache = None
        return freed


def safe_doc_path(name: str) -> Path:
    p = (DOCS_DIR / name).resolve()
    if not p.is_relative_to(DOCS_DIR.resolve()) or p == DOCS_DIR.resolve():
        raise ValueError("Invalid document path")
    return p
