"""MCP server: full-text search over a read-only folder of PDFs.

A background thread keeps a SQLite FTS5 index (one row per page) in sync with
the folder. Tools only read the index, so they can never open other files.
"""

import logging
import re
import sqlite3
import threading
from contextlib import closing
from pathlib import Path

from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from pypdf import PdfReader
from starlette.requests import Request
from starlette.responses import PlainTextResponse

DOCUMENTS = Path("/documents")
DB = "/index/pages.db"
SCAN_SECONDS = 15
MAX_PAGES_PER_READ = 20

log = logging.getLogger("docs-mcp")
first_scan_done = threading.Event()

mcp = MCPServer(
    "company-documents",
    instructions=(
        "Searches the company's PDF documents by keyword (not by meaning). Use distinctive words, "
        "in the language the documents are written in, and retry with synonyms if nothing fits. "
        "Then call read_document for the full text of the relevant pages. Cite file name and page."
    ),
)


def connect() -> sqlite3.Connection:
    db = sqlite3.connect(DB, timeout=30)
    db.execute("PRAGMA journal_mode=WAL")
    return db


def init_db() -> None:
    with closing(connect()) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS files"
            " (path TEXT PRIMARY KEY, mtime INTEGER, size INTEGER, pages INTEGER, note TEXT)"
        )
        db.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS pages USING fts5"
            " (path, page UNINDEXED, text, tokenize='unicode61 remove_diacritics 2')"
        )


def extract(file: Path) -> tuple[list[str], str]:
    """Return the text of every page and a note for the user if something is off."""
    try:
        texts = [page.extract_text() or "" for page in PdfReader(file).pages]
    except Exception as error:  # a broken PDF must not stop the indexer
        log.warning("Cannot read %s: %s", file, error)
        return [], "unreadable (damaged or password-protected)"
    if not any(text.strip() for text in texts):
        return texts, "no text layer (probably a scan, needs OCR)"
    return texts, ""


def scan(db: sqlite3.Connection) -> None:
    known = {path: (mtime, size) for path, mtime, size in db.execute("SELECT path, mtime, size FROM files")}
    found = set()
    for file in sorted(DOCUMENTS.rglob("*")):
        if file.suffix.lower() != ".pdf" or not file.is_file():
            continue
        path = str(file.relative_to(DOCUMENTS))
        found.add(path)
        stat = file.stat()
        if known.get(path) == (stat.st_mtime_ns, stat.st_size):
            continue
        texts, note = extract(file)
        with db:
            db.execute("DELETE FROM pages WHERE path = ?", (path,))
            db.executemany("INSERT INTO pages VALUES (?, ?, ?)", [(path, i, t) for i, t in enumerate(texts, 1)])
            db.execute(
                "REPLACE INTO files VALUES (?, ?, ?, ?, ?)",
                (path, stat.st_mtime_ns, stat.st_size, len(texts), note),
            )
        log.info("Indexed %s (%d pages) %s", path, len(texts), note)
    for path in known.keys() - found:
        with db:
            db.execute("DELETE FROM pages WHERE path = ?", (path,))
            db.execute("DELETE FROM files WHERE path = ?", (path,))
        log.info("Removed %s", path)


def index_forever() -> None:
    while True:
        try:
            with closing(connect()) as db:
                scan(db)
            first_scan_done.set()
        except Exception:
            log.exception("Scan failed, retrying")
        threading.Event().wait(SCAN_SECONDS)


def with_status(result: dict) -> dict:
    if not first_scan_done.is_set():
        result["warning"] = "Indexing is still running, results may be incomplete."
    return result


@mcp.tool()
def search_documents(query: str, limit: int = 8) -> dict:
    """Search all company PDFs. Returns the best matching pages with a snippet, best first."""
    words = re.findall(r"\w+", query)
    if not words:
        return {"error": "The query contains no words."}
    # Any word may match, also as a prefix; bm25 ranks pages matching more and rarer words first
    match = " OR ".join(f'"{word}"*' for word in words)
    with closing(connect()) as db:
        rows = db.execute(
            "SELECT path, page, snippet(pages, 2, '**', '**', ' ... ', 48) FROM pages"
            " WHERE pages MATCH ? ORDER BY bm25(pages, 3.0) LIMIT ?",
            (match, max(1, min(limit, 25))),
        ).fetchall()
    return with_status({"results": [{"file": f, "page": p, "snippet": s} for f, p, s in rows]})


@mcp.tool()
def list_documents(name_contains: str = "", offset: int = 0) -> dict:
    """List available PDFs with page counts, 200 at a time, and notes on files without readable text."""
    with closing(connect()) as db:
        rows = db.execute("SELECT path, pages, note FROM files ORDER BY path").fetchall()
    rows = [row for row in rows if name_contains.casefold() in row[0].casefold()]
    page = rows[max(0, offset) :][:200]
    return with_status(
        {
            "total": len(rows),
            "documents": [{"file": f, "pages": n, **({"note": note} if note else {})} for f, n, note in page],
        }
    )


@mcp.tool()
def read_document(file: str, first_page: int = 1, last_page: int | None = None) -> dict:
    """Read the full text of up to 20 pages. `file` must be exactly as returned by the other tools."""
    first_page = max(1, first_page)
    last_page = min(last_page or first_page, first_page + MAX_PAGES_PER_READ - 1)
    with closing(connect()) as db:
        known = db.execute("SELECT pages, note FROM files WHERE path = ?", (file,)).fetchone()
        if not known:
            return with_status({"error": f"Unknown document: {file}"})
        rows = db.execute(
            "SELECT page, text FROM pages WHERE path = ? AND page BETWEEN ? AND ? ORDER BY page",
            (file, first_page, last_page),
        ).fetchall()
    result = {"file": file, "total_pages": known[0], "pages": [{"page": p, "text": t} for p, t in rows]}
    if known[1]:
        result["note"] = known[1]
    return result


@mcp.custom_route("/health", methods=["GET"])
async def health(_: Request) -> PlainTextResponse:
    return PlainTextResponse("ok")


if __name__ == "__main__":
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    init_db()
    threading.Thread(target=index_forever, daemon=True).start()
    mcp.run(
        "streamable-http",
        host="0.0.0.0",
        port=8000,
        stateless_http=True,
        transport_security=TransportSecuritySettings(allowed_hosts=["docs-mcp:8000"]),
    )
