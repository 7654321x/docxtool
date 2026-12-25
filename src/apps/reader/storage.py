"""SQLite metadata storage for the independent local reader domain."""

from __future__ import annotations

import json
import logging
import sqlite3
from typing import Any, Iterable, Optional

from docxtool.logging_evidence import failure_description, failure_facts

from .models import Book, Chapter, ReaderProgress
from .paths import ReaderPaths


_LOGGER = logging.getLogger("docx_tool.reader.storage")


def _storage_failure(operation: str, error: BaseException) -> None:
    """Record the SQLite boundary without exposing SQL, book data or DB path."""
    fields = failure_facts(error)
    _LOGGER.debug(
        "阅读器数据库现场诊断：" + failure_description(error) + "；记录异常类型链",
        extra={"event": "reader.storage." + operation + ".failed.diagnostic",
               "component": "storage", "docxtool_module": "reader", **fields},
    )
    _LOGGER.error(
        "阅读器数据库" + operation + "未能完成；" + failure_description(error),
        extra={"event": "reader.storage." + operation + ".failed",
               "component": "storage", "docxtool_module": "reader"},
    )


class ReaderStorageError(RuntimeError):
    code = "READER_STORAGE_ERROR"


class ReaderProgressConflict(ReaderStorageError):
    code = "READER_PROGRESS_CONFLICT"


class ReaderStorage:
    def __init__(self, paths: ReaderPaths) -> None:
        self.paths = paths

    def initialize(self) -> None:
        self.paths.ensure_directories()
        try:
            with self._connect() as conn:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS books (
                        id TEXT PRIMARY KEY,
                        display_name TEXT NOT NULL,
                        stored_filename TEXT NOT NULL UNIQUE,
                        encoding TEXT NOT NULL,
                        size_bytes INTEGER NOT NULL,
                        chapter_count INTEGER NOT NULL,
                        imported_at INTEGER NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS chapters (
                        book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
                        chapter_index INTEGER NOT NULL,
                        title TEXT NOT NULL,
                        start_offset INTEGER NOT NULL,
                        end_offset INTEGER NOT NULL,
                        PRIMARY KEY (book_id, chapter_index)
                    );
                    CREATE TABLE IF NOT EXISTS progress (
                        book_id TEXT PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE,
                        chapter_index INTEGER NOT NULL,
                        text_offset INTEGER NOT NULL,
                        scroll_ratio REAL NOT NULL,
                        updated_at INTEGER NOT NULL,
                        revision INTEGER NOT NULL DEFAULT 0
                    );
                    CREATE TABLE IF NOT EXISTS settings (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL
                    );
                    """
                )
                version = int(conn.execute("PRAGMA user_version").fetchone()[0])
                if version > 2:
                    raise ReaderStorageError()
                columns = {
                    str(row["name"])
                    for row in conn.execute("PRAGMA table_info(progress)").fetchall()
                }
                if "revision" not in columns:
                    conn.execute(
                        "ALTER TABLE progress ADD COLUMN revision INTEGER NOT NULL DEFAULT 0"
                    )
                conn.execute("PRAGMA user_version=2")
        except sqlite3.Error as exc:
            _storage_failure("initialize", exc)
            raise ReaderStorageError() from exc
        self._repair_current_selection()

    def _repair_current_selection(self) -> None:
        try:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT value FROM settings WHERE key='last_book_id'"
                ).fetchone()
                if row is None:
                    return
                try:
                    current_book_id = json.loads(row["value"])
                except (ValueError, TypeError) as exc:
                    _storage_failure("repair_current_selection.invalid_last_book_id", exc)
                    current_book_id = ""
                if current_book_id is None:
                    return
                if isinstance(current_book_id, str) and conn.execute(
                    "SELECT 1 FROM books WHERE id=?", (current_book_id,)
                ).fetchone() is not None:
                    return
                next_row = conn.execute(
                    "SELECT id FROM books ORDER BY imported_at DESC, id DESC LIMIT 1"
                ).fetchone()
                next_book_id = str(next_row["id"]) if next_row is not None else None
                conn.execute(
                    """
                    INSERT INTO settings (key,value) VALUES (?,?)
                    ON CONFLICT(key) DO UPDATE SET value=excluded.value
                    """,
                    ("last_book_id", json.dumps(next_book_id, ensure_ascii=False)),
                )
        except (sqlite3.Error, ValueError, TypeError) as exc:
            _storage_failure("repair_current_selection", exc)
            raise ReaderStorageError() from exc

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.paths.database_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def add_book(
        self,
        book: Book,
        chapters: Iterable[Chapter],
        *,
        select_as_current: bool = False,
    ) -> None:
        try:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO books
                    (id,display_name,stored_filename,encoding,size_bytes,chapter_count,imported_at)
                    VALUES (?,?,?,?,?,?,?)
                    """,
                    (
                        book.id,
                        book.display_name,
                        book.stored_filename,
                        book.encoding,
                        book.size_bytes,
                        book.chapter_count,
                        book.imported_at,
                    ),
                )
                conn.executemany(
                    """
                    INSERT INTO chapters (book_id,chapter_index,title,start_offset,end_offset)
                    VALUES (?,?,?,?,?)
                    """,
                    [
                        (
                            chapter.book_id,
                            chapter.chapter_index,
                            chapter.title,
                            chapter.start_offset,
                            chapter.end_offset,
                        )
                        for chapter in chapters
                    ],
                )
                if select_as_current:
                    conn.execute(
                        """
                        INSERT INTO settings (key,value) VALUES (?,?)
                        ON CONFLICT(key) DO UPDATE SET value=excluded.value
                        """,
                        ("last_book_id", json.dumps(book.id, ensure_ascii=False)),
                    )
        except sqlite3.Error as exc:
            _storage_failure("add_book", exc)
            raise ReaderStorageError() from exc

    def list_books(self) -> list[Book]:
        try:
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT * FROM books ORDER BY imported_at DESC, id DESC"
                ).fetchall()
        except sqlite3.Error as exc:
            _storage_failure("list_books", exc)
            raise ReaderStorageError() from exc
        return [_book_from_row(row) for row in rows]

    def get_book(self, book_id: str) -> Optional[Book]:
        try:
            with self._connect() as conn:
                row = conn.execute("SELECT * FROM books WHERE id=?", (book_id,)).fetchone()
        except sqlite3.Error as exc:
            _storage_failure("get_book", exc)
            raise ReaderStorageError() from exc
        return _book_from_row(row) if row is not None else None

    def get_book_with_chapter(
        self, book_id: str, chapter_index: int
    ) -> Optional[tuple[Book, Optional[Chapter]]]:
        try:
            with self._connect() as conn:
                row = conn.execute(
                    """
                    SELECT b.*,
                           c.chapter_index AS chapter_index,
                           c.title AS chapter_title,
                           c.start_offset AS chapter_start_offset,
                           c.end_offset AS chapter_end_offset
                    FROM books AS b
                    LEFT JOIN chapters AS c
                      ON c.book_id=b.id AND c.chapter_index=?
                    WHERE b.id=?
                    """,
                    (chapter_index, book_id),
                ).fetchone()
        except sqlite3.Error as exc:
            _storage_failure("get_book_with_chapter", exc)
            raise ReaderStorageError() from exc
        if row is None:
            return None
        book = _book_from_row(row)
        chapter = None
        if row["chapter_index"] is not None:
            chapter = Chapter(
                book_id=book.id,
                chapter_index=int(row["chapter_index"]),
                title=str(row["chapter_title"]),
                start_offset=int(row["chapter_start_offset"]),
                end_offset=int(row["chapter_end_offset"]),
            )
        return book, chapter

    def total_book_characters(self, book_id: str) -> int:
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT COALESCE(MAX(end_offset), 0) FROM chapters WHERE book_id=?",
                    (book_id,),
                ).fetchone()
        except sqlite3.Error as exc:
            _storage_failure("total_book_characters", exc)
            raise ReaderStorageError() from exc
        return int(row[0]) if row is not None else 0

    def list_chapters(self, book_id: str) -> list[Chapter]:
        try:
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT * FROM chapters WHERE book_id=? ORDER BY chapter_index",
                    (book_id,),
                ).fetchall()
        except sqlite3.Error as exc:
            _storage_failure("list_chapters", exc)
            raise ReaderStorageError() from exc
        return [_chapter_from_row(row) for row in rows]

    def get_chapter(self, book_id: str, chapter_index: int) -> Optional[Chapter]:
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT * FROM chapters WHERE book_id=? AND chapter_index=?",
                    (book_id, chapter_index),
                ).fetchone()
        except sqlite3.Error as exc:
            _storage_failure("get_chapter", exc)
            raise ReaderStorageError() from exc
        return _chapter_from_row(row) if row is not None else None

    def select_book(self, book_id: str) -> bool:
        """Atomically validate a book and publish it as the current selection."""
        try:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT 1 FROM books WHERE id=?", (book_id,)
                ).fetchone()
                if row is None:
                    return False
                conn.execute(
                    """
                    INSERT INTO settings (key,value) VALUES (?,?)
                    ON CONFLICT(key) DO UPDATE SET value=excluded.value
                    """,
                    ("last_book_id", json.dumps(book_id, ensure_ascii=False)),
                )
        except sqlite3.Error as exc:
            _storage_failure("select_book", exc)
            raise ReaderStorageError() from exc
        return True

    def delete_book(self, book_id: str) -> None:
        """Delete book metadata and repair current selection in one SQLite transaction."""
        try:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                current_row = conn.execute(
                    "SELECT value FROM settings WHERE key='last_book_id'"
                ).fetchone()
                current_book_id = json.loads(current_row["value"]) if current_row else None
                conn.execute("DELETE FROM books WHERE id=?", (book_id,))
                if current_book_id == book_id:
                    next_row = conn.execute(
                        "SELECT id FROM books ORDER BY imported_at DESC, id DESC LIMIT 1"
                    ).fetchone()
                    current_book_id = str(next_row["id"]) if next_row is not None else None
                    conn.execute(
                        """
                        INSERT INTO settings (key,value) VALUES (?,?)
                        ON CONFLICT(key) DO UPDATE SET value=excluded.value
                        """,
                        ("last_book_id", json.dumps(current_book_id, ensure_ascii=False)),
                    )
        except (sqlite3.Error, ValueError, TypeError) as exc:
            _storage_failure("delete_book", exc)
            raise ReaderStorageError() from exc

    def load_progress(self, book_id: str) -> Optional[ReaderProgress]:
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT * FROM progress WHERE book_id=?", (book_id,)
                ).fetchone()
        except sqlite3.Error as exc:
            _storage_failure("load_progress", exc)
            raise ReaderStorageError() from exc
        return _progress_from_row(row) if row is not None else None

    def save_progress(self, progress: ReaderProgress, expected_revision: int) -> ReaderProgress:
        try:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT revision FROM progress WHERE book_id=?", (progress.book_id,)
                ).fetchone()
                if row is None:
                    if expected_revision != 0:
                        raise ReaderProgressConflict()
                    revision = 1
                    conn.execute(
                        """INSERT INTO progress
                           (book_id,chapter_index,text_offset,scroll_ratio,updated_at,revision)
                           VALUES (?,?,?,?,?,?)""",
                        (
                            progress.book_id,
                            progress.chapter_index,
                            progress.text_offset,
                            progress.scroll_ratio,
                            progress.updated_at,
                            revision,
                        ),
                    )
                else:
                    revision = expected_revision + 1
                    cursor = conn.execute(
                        """UPDATE progress
                           SET chapter_index=?,text_offset=?,scroll_ratio=?,updated_at=?,revision=?
                           WHERE book_id=? AND revision=?""",
                        (
                            progress.chapter_index,
                            progress.text_offset,
                            progress.scroll_ratio,
                            progress.updated_at,
                            revision,
                            progress.book_id,
                            expected_revision,
                        ),
                    )
                    if cursor.rowcount != 1:
                        raise ReaderProgressConflict()
                return ReaderProgress(
                    progress.book_id,
                    progress.chapter_index,
                    progress.text_offset,
                    progress.scroll_ratio,
                    progress.updated_at,
                    revision,
                )
        except ReaderProgressConflict:
            raise
        except sqlite3.Error as exc:
            _storage_failure("save_progress", exc)
            raise ReaderStorageError() from exc

    def load_state_snapshot(self) -> dict[str, Any]:
        """Read books, current selection, progress, chapters, and settings atomically."""
        try:
            with self._connect() as conn:
                conn.execute("BEGIN")
                settings_rows = conn.execute("SELECT key,value FROM settings").fetchall()
                settings = {
                    str(row["key"]): json.loads(row["value"]) for row in settings_rows
                }
                books = [
                    _book_from_row(row)
                    for row in conn.execute(
                        "SELECT * FROM books ORDER BY imported_at DESC,id DESC"
                    ).fetchall()
                ]
                current_id = settings.get("last_book_id")
                current_book = next((book for book in books if book.id == current_id), None)
                progress = None
                chapters: list[Chapter] = []
                if current_book is not None:
                    progress_row = conn.execute(
                        "SELECT * FROM progress WHERE book_id=?", (current_book.id,)
                    ).fetchone()
                    progress = _progress_from_row(progress_row) if progress_row is not None else None
                    chapters = [
                        _chapter_from_row(row)
                        for row in conn.execute(
                            "SELECT * FROM chapters WHERE book_id=? ORDER BY chapter_index",
                            (current_book.id,),
                        ).fetchall()
                    ]
                return {
                    "settings": settings,
                    "books": books,
                    "current_book": current_book,
                    "progress": progress,
                    "chapters": chapters,
                }
        except (json.JSONDecodeError, sqlite3.Error) as exc:
            _storage_failure("load_state_snapshot", exc)
            raise ReaderStorageError() from exc

    def get_settings(self) -> dict[str, Any]:
        """Read all settings through one consistent SQLite connection."""
        try:
            with self._connect() as conn:
                rows = conn.execute("SELECT key,value FROM settings").fetchall()
            return {str(row["key"]): json.loads(row["value"]) for row in rows}
        except (json.JSONDecodeError, sqlite3.Error) as exc:
            _storage_failure("get_settings", exc)
            raise ReaderStorageError() from exc

    def get_setting(self, key: str) -> Any:
        try:
            with self._connect() as conn:
                row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        except sqlite3.Error as exc:
            _storage_failure("get_setting", exc)
            raise ReaderStorageError() from exc
        return json.loads(row["value"]) if row is not None else None

    def set_setting(self, key: str, value: Any) -> None:
        self.set_settings({key: value})

    def set_settings(self, values: dict[str, Any]) -> None:
        try:
            encoded_values = [
                (key, json.dumps(value, ensure_ascii=False, separators=(",", ":")))
                for key, value in values.items()
            ]
            with self._connect() as conn:
                conn.executemany(
                    """
                    INSERT INTO settings (key,value) VALUES (?,?)
                    ON CONFLICT(key) DO UPDATE SET value=excluded.value
                    """, encoded_values
                )
        except (TypeError, ValueError, sqlite3.Error) as exc:
            _storage_failure("set_settings", exc)
            raise ReaderStorageError() from exc


def _book_from_row(row: sqlite3.Row) -> Book:
    return Book(
        id=str(row["id"]),
        display_name=str(row["display_name"]),
        stored_filename=str(row["stored_filename"]),
        encoding=str(row["encoding"]),
        size_bytes=int(row["size_bytes"]),
        chapter_count=int(row["chapter_count"]),
        imported_at=int(row["imported_at"]),
    )


def _chapter_from_row(row: sqlite3.Row) -> Chapter:
    return Chapter(
        book_id=str(row["book_id"]),
        chapter_index=int(row["chapter_index"]),
        title=str(row["title"]),
        start_offset=int(row["start_offset"]),
        end_offset=int(row["end_offset"]),
    )


def _progress_from_row(row: sqlite3.Row) -> ReaderProgress:
    return ReaderProgress(
        book_id=str(row["book_id"]),
        chapter_index=int(row["chapter_index"]),
        text_offset=int(row["text_offset"]),
        scroll_ratio=float(row["scroll_ratio"]),
        updated_at=int(row["updated_at"]),
        revision=int(row["revision"]),
    )
