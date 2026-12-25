"""Single business facade for the completely local TXT reader."""

from __future__ import annotations

import os
from pathlib import Path
import time
import bisect
import logging
import threading
from typing import Any, Mapping, Optional, Union
from uuid import uuid4

from docxtool.logging_evidence import failure_description, failure_facts

from .import_text import TextImportError, decode_text
from .models import Book, Chapter, ImportResult, ReaderContent, ReaderProgress, ReaderSettings
from .parser import normalize_newlines, paragraph_starts, parse_chapters
from .paths import ReaderPaths, reader_paths
from .storage import ReaderStorage, ReaderStorageError


MAX_IMPORT_BYTES = 64 * 1024 * 1024
DEFAULT_CONTENT_CHARS = 12_000
MAX_CONTENT_CHARS = 24_000
MAX_CACHED_TEXT_BYTES = 4 * 1024 * 1024
_TEXT_READ_CHUNK_CHARS = 64 * 1024
_SETTING_FIELDS = frozenset(
    {
        "last_book_id",
        "font_size",
        "line_height",
        "theme",
        "opacity",
        "auto_scroll_speed",
        "stealth_mode",
    }
)
_LOGGER = logging.getLogger("docx_tool.reader")
_IMPORT_ORPHAN_MARKER_CONTENT = b"docxtool-reader-import-orphan-v1\n"
_READER_FIELDS = frozenset({
    "book_id_short", "chapter_count", "size_bytes", "file_encoding",
    "error_type", "exception_chain", "exception_errno", "http_status",
    "stage", "duration_ms", "source_file_present", "cleanup_pending",
})


def _reader_event(level: int, event: str, message: str, **fields: object) -> None:
    """Log a local-reader step using only safe, bounded diagnostic fields."""
    details = {
        key: value for key, value in fields.items()
        if key in _READER_FIELDS and isinstance(value, (str, int, float, bool, type(None)))
    }
    _LOGGER.log(level, message, extra={
        "event": event, "component": "reader_service",
        "docxtool_module": "reader", **details,
    })


def _reader_failure(event: str, error: BaseException, **fields: object) -> None:
    _reader_event(
        logging.DEBUG, event + ".diagnostic",
        "阅读器失败现场：" + failure_description(error) + "；已记录真实异常类型链",
        **failure_facts(error), **fields,
    )


class ReaderError(RuntimeError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class ReaderService:
    """Owns reader data without importing WPS, Core, or public-account code."""

    def __init__(self, paths: Optional[ReaderPaths] = None) -> None:
        self.paths = paths or reader_paths()
        self.storage = ReaderStorage(self.paths)
        self.storage.initialize()
        self._recover_pending_import_cleanup()
        self._recover_pending_import_files()
        self._recover_pending_delete_files()
        self._text_cache_lock = threading.Lock()
        self._text_cache_key = None
        self._text_cache_value = None

    def _recover_pending_import_cleanup(self) -> None:
        for marker in self.paths.temp_dir.glob("*.orphan"):
            book_id = marker.stem
            if len(book_id) != 32 or any(char not in "0123456789abcdef" for char in book_id):
                continue
            try:
                if marker.is_symlink() or not marker.is_file():
                    continue
                if marker.read_bytes() != _IMPORT_ORPHAN_MARKER_CONTENT:
                    continue
                if self.storage.get_book(book_id) is None:
                    target = self.paths.books_dir / f"{book_id}.txt"
                    target.unlink(missing_ok=True)
                marker.unlink(missing_ok=True)
            except (OSError, ReaderStorageError) as exc:
                _reader_failure(
                    "reader.import.rollback.recovery.failed",
                    exc,
                    stage="startup_recovery",
                    book_id_short=book_id[:12],
                )
                _reader_event(
                    logging.WARNING,
                    "reader.import.rollback.recovery.failed",
                    "导入失败后的托管文件恢复清理仍未完成，将在后续启动重试",
                    book_id_short=book_id[:12],
                    cleanup_pending=True,
                )

    def _recover_pending_import_files(self) -> None:
        temporary_files = tuple(self.paths.temp_dir.glob("*.tmp"))
        managed_files = tuple(self.paths.books_dir.glob("*.txt"))
        if not temporary_files and not managed_files:
            return
        try:
            books_by_id = {book.id: book for book in self.storage.list_books()}
        except ReaderStorageError as exc:
            _reader_failure(
                "reader.import.rollback.recovery.failed", exc, stage="startup_lookup"
            )
            return

        untrusted_orphan_ids = set()
        for marker in self.paths.temp_dir.glob("*.orphan"):
            book_id = marker.stem
            if len(book_id) != 32 or any(char not in "0123456789abcdef" for char in book_id):
                continue
            try:
                if marker.is_symlink() or not marker.is_file() or marker.read_bytes() != _IMPORT_ORPHAN_MARKER_CONTENT:
                    untrusted_orphan_ids.add(book_id)
            except OSError as exc:
                untrusted_orphan_ids.add(book_id)
                _reader_failure(
                    "reader.import.rollback.marker.inspect.failed",
                    exc,
                    stage="startup_marker_validation",
                    book_id_short=book_id[:12],
                )
                _reader_event(
                    logging.WARNING,
                    "reader.import.rollback.marker.inspect.failed",
                    "无法验证导入恢复标记，保留关联文件避免误删",
                    stage="startup_marker_validation",
                    book_id_short=book_id[:12],
                    cleanup_pending=True,
                )

        for temporary in temporary_files:
            book_id = temporary.stem
            if (
                len(book_id) != 32
                or any(char not in "0123456789abcdef" for char in book_id)
                or book_id in untrusted_orphan_ids
            ):
                continue
            try:
                if temporary.is_symlink() or not temporary.is_file():
                    continue
                book = books_by_id.get(book_id)
                if book is None:
                    temporary.unlink()
                    _reader_event(
                        logging.INFO,
                        "reader.import.rollback.recovery.cleaned",
                        "已清理导入中断后未提交的临时正文",
                        book_id_short=book_id[:12],
                    )
                    continue
                try:
                    target = self._managed_book_path(book)
                except ReaderError:
                    _reader_event(
                        logging.ERROR,
                        "reader.import.rollback.recovery.conflict",
                        "数据库记录的托管正文文件名无效，保留临时正文等待检查",
                        stage="startup_temporary_recovery",
                        book_id_short=book_id[:12],
                        cleanup_pending=True,
                    )
                    continue
                if target.exists():
                    if not target.is_file():
                        _reader_event(
                            logging.ERROR,
                            "reader.import.rollback.recovery.conflict",
                            "托管正文恢复目标不是普通文件，保留临时正文等待检查",
                            stage="startup_temporary_recovery",
                            book_id_short=book_id[:12],
                            cleanup_pending=True,
                        )
                        continue
                    temporary.unlink()
                else:
                    os.replace(temporary, target)
                _reader_event(
                    logging.WARNING,
                    "reader.import.rollback.recovery.restored",
                    "已根据书籍元数据恢复导入中断后的托管正文",
                    book_id_short=book_id[:12],
                )
            except OSError as exc:
                _reader_failure(
                    "reader.import.rollback.recovery.failed",
                    exc,
                    stage="startup_temporary_recovery",
                    book_id_short=book_id[:12],
                )

        for target in managed_files:
            book_id = target.stem
            if (
                len(book_id) != 32
                or any(char not in "0123456789abcdef" for char in book_id)
                or book_id in books_by_id
                or book_id in untrusted_orphan_ids
            ):
                continue
            try:
                if target.is_symlink() or not target.is_file():
                    continue
                target.unlink()
                _reader_event(
                    logging.INFO,
                    "reader.import.rollback.recovery.cleaned",
                    "已清理数据库中不存在的托管正文残留",
                    book_id_short=book_id[:12],
                )
            except OSError as exc:
                _reader_failure(
                    "reader.import.rollback.recovery.failed",
                    exc,
                    stage="startup_orphan_recovery",
                    book_id_short=book_id[:12],
                )

    def _recover_pending_delete_files(self) -> None:
        pending_files = tuple(self.paths.temp_dir.glob("*.txt.delete"))
        if not pending_files:
            return
        try:
            books_by_filename = {
                book.stored_filename: book for book in self.storage.list_books()
            }
        except ReaderStorageError as exc:
            _reader_failure(
                "reader.book.delete.recovery.failed", exc, stage="startup_lookup"
            )
            return

        for pending in pending_files:
            stored_filename = pending.name[:-len(".delete")]
            if Path(stored_filename).name != stored_filename or not stored_filename.endswith(".txt"):
                continue
            try:
                if pending.is_symlink() or not pending.is_file():
                    continue
                book = books_by_filename.get(stored_filename)
                if book is not None:
                    target = self.paths.books_dir / stored_filename
                    if target.exists() or target.is_symlink():
                        _reader_event(
                            logging.ERROR,
                            "reader.book.delete.recovery.conflict",
                            "托管正文恢复目标已存在，保留待恢复文件",
                            book_id_short=book.id[:12],
                            cleanup_pending=True,
                        )
                        continue
                    os.replace(pending, target)
                    _reader_event(
                        logging.WARNING,
                        "reader.book.delete.recovery.restored",
                        "删除中断后的托管正文已恢复",
                        book_id_short=book.id[:12],
                    )
                else:
                    pending.unlink()
                    _reader_event(
                        logging.INFO,
                        "reader.book.delete.recovery.cleaned",
                        "已清理数据库删除完成后遗留的托管正文",
                        book_id_short=Path(stored_filename).stem[:12],
                    )
            except OSError as exc:
                _reader_failure(
                    "reader.book.delete.recovery.failed",
                    exc,
                    stage="startup_recovery",
                    book_id_short=Path(stored_filename).stem[:12],
                )
                _reader_event(
                    logging.WARNING,
                    "reader.book.delete.recovery.failed",
                    "删除中断后的文件恢复仍未完成，将在后续启动重试",
                    book_id_short=Path(stored_filename).stem[:12],
                    cleanup_pending=True,
                )

    def _rollback_import_target(self, book_id: str, target: Path) -> Optional[OSError]:
        try:
            target.unlink(missing_ok=True)
        except OSError as cleanup_error:
            _reader_failure(
                "reader.import.rollback.failed",
                cleanup_error,
                stage="cleanup_managed_file",
                book_id_short=book_id[:12],
            )
            marker = self.paths.temp_dir / f"{book_id}.orphan"
            try:
                try:
                    with marker.open("xb") as handle:
                        handle.write(_IMPORT_ORPHAN_MARKER_CONTENT)
                except FileExistsError:
                    if (
                        marker.is_symlink()
                        or not marker.is_file()
                        or marker.read_bytes() != _IMPORT_ORPHAN_MARKER_CONTENT
                    ):
                        raise OSError("Reader cleanup marker is not owned by this recovery flow")
            except OSError as marker_error:
                _reader_failure(
                    "reader.import.rollback.marker.failed",
                    marker_error,
                    stage="record_cleanup",
                    book_id_short=book_id[:12],
                )
                _reader_event(
                    logging.ERROR,
                    "reader.import.rollback.marker.failed",
                    "导入失败后的托管文件清理标记写入失败，残留文件需要检查",
                    book_id_short=book_id[:12],
                    cleanup_pending=True,
                )
            else:
                _reader_event(
                    logging.WARNING,
                    "reader.import.rollback.failed",
                    "导入失败后的托管正文暂时无法清理，已登记下次启动恢复",
                    book_id_short=book_id[:12],
                    cleanup_pending=True,
                )
            return cleanup_error
        return None

    def import_book(self, source_path: Union[str, os.PathLike]) -> ImportResult:
        source = Path(source_path)
        _reader_event(logging.DEBUG, "reader.import.file.start", "开始读取本地 TXT 文件")
        try:
            with source.open("rb") as handle:
                raw = handle.read(MAX_IMPORT_BYTES + 1)
        except OSError as exc:
            _reader_failure("reader.import.file.failed", exc, stage="read_source")
            _reader_event(logging.ERROR, "reader.import.file.failed",
                          "本地 TXT 文件读取失败；" + failure_description(exc))
            raise ReaderError("READER_IMPORT_FAILED") from exc
        _reader_event(logging.DEBUG, "reader.import.file.read",
                      "本地 TXT 读取完成，准备识别编码", size_bytes=len(raw))
        return self.import_bytes(raw, source.name)

    def import_bytes(self, raw: bytes, display_name: str) -> ImportResult:
        if not isinstance(raw, bytes):
            _reader_event(logging.WARNING, "reader.import.input.invalid",
                          "阅读器只接受二进制 TXT 输入，当前输入类型不符合要求")
            raise ReaderError("READER_IMPORT_FAILED")
        _reader_event(logging.INFO, "reader.import.started",
                      "开始解析本地 TXT 内容", size_bytes=len(raw))
        if len(raw) > MAX_IMPORT_BYTES:
            _reader_event(logging.WARNING, "reader.import.size.rejected",
                          "TXT 文件超出允许大小，本次导入已拒绝", size_bytes=len(raw))
            raise ReaderError("READER_FILE_TOO_LARGE")
        try:
            decoded, encoding = decode_text(raw)
        except TextImportError as exc:
            _reader_failure("reader.import.decode.failed", exc, stage="decode")
            _reader_event(logging.ERROR, "reader.import.decode.failed",
                          "TXT 编码解析失败；请确认文件实际编码和字节完整性")
            raise ReaderError(exc.code) from exc
        _reader_event(logging.DEBUG, "reader.import.decoded",
                      "TXT 编码识别完成", file_encoding=encoding, size_bytes=len(raw))
        text = normalize_newlines(decoded)
        if not text.strip():
            raise ReaderError("READER_FILE_EMPTY")
        name = Path(display_name).stem.strip()
        if not name:
            raise ReaderError("READER_IMPORT_FAILED")
        book_id = uuid4().hex
        chapters = parse_chapters(text, book_id)
        _reader_event(logging.DEBUG, "reader.import.chapters.parsed",
                      "TXT 章节结构解析完成", chapter_count=len(chapters))
        book = Book(
            id=book_id,
            display_name=name,
            stored_filename=f"{book_id}.txt",
            encoding=encoding,
            size_bytes=len(raw),
            chapter_count=len(chapters),
            imported_at=int(time.time()),
        )
        temporary = self.paths.temp_dir / f"{book_id}.tmp"
        target = self.paths.books_dir / book.stored_filename
        try:
            with temporary.open("w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
            os.replace(temporary, target)
            _reader_event(logging.DEBUG, "reader.import.file.saved",
                          "TXT 托管正文已写入本地存储，开始提交章节元数据",
                          book_id_short=book_id[:12])
            self.storage.add_book(book, chapters, select_as_current=True)
            _reader_event(logging.INFO, "reader.import.completed",
                          "TXT 导入和元数据保存完成", chapter_count=len(chapters),
                          size_bytes=len(raw), book_id_short=book_id[:12])
            return ImportResult(book=book, chapter_count=len(chapters))
        except ReaderStorageError as exc:
            _reader_failure("reader.import.storage.failed", exc, stage="commit_metadata",
                            book_id_short=book_id[:12])
            _reader_event(logging.ERROR, "reader.import.storage.failed",
                          "TXT 元数据提交失败；" + failure_description(exc),
                          book_id_short=book_id[:12])
            cleanup_error = self._rollback_import_target(book_id, target)
            error = ReaderError(exc.code)
            if cleanup_error is not None:
                error.cleanup_error = cleanup_error
            raise error from exc
        except OSError as exc:
            _reader_failure("reader.import.persist.failed", exc, stage="write_content",
                            book_id_short=book_id[:12])
            _reader_event(logging.ERROR, "reader.import.persist.failed",
                          "TXT 托管文件写入失败；" + failure_description(exc),
                          book_id_short=book_id[:12])
            cleanup_error = self._rollback_import_target(book_id, target)
            error = ReaderError("READER_IMPORT_FAILED")
            if cleanup_error is not None:
                error.cleanup_error = cleanup_error
            raise error from exc
        finally:
            try:
                temporary.unlink(missing_ok=True)
            except OSError as cleanup_error:
                _reader_failure(
                    "reader.import.temporary.cleanup.failed",
                    cleanup_error,
                    stage="cleanup_temporary",
                    book_id_short=book_id[:12],
                )
                _reader_event(
                    logging.WARNING,
                    "reader.import.temporary.cleanup.failed",
                    "TXT 导入临时文件清理失败，不影响已确定的导入结果",
                    book_id_short=book_id[:12],
                )

    def list_books(self) -> list[Book]:
        return self.storage.list_books()

    def get_book(self, book_id: str) -> Book:
        book = self.storage.get_book(book_id)
        if book is None:
            raise ReaderError("READER_BOOK_NOT_FOUND")
        self._managed_book_path(book)
        return book

    def _managed_book_path(self, book: Book, *, require_file: bool = False) -> Path:
        filename = Path(book.stored_filename)
        if filename.name != book.stored_filename or filename.suffix.lower() != ".txt":
            raise ReaderError("READER_CONTENT_NOT_FOUND")
        path = self.paths.books_dir / filename.name
        if path.is_symlink() or (require_file and not path.is_file()):
            raise ReaderError("READER_CONTENT_NOT_FOUND")
        return path

    def select_book(self, book_id: str) -> Book:
        try:
            book = self.get_book(book_id)
            self._managed_book_path(book, require_file=True)
        except ReaderError as exc:
            if exc.code == "READER_CONTENT_NOT_FOUND":
                _reader_failure(
                    "reader.book.select.content_invalid", exc,
                    stage="select_book", book_id_short=book_id[:12],
                )
                _reader_event(
                    logging.WARNING,
                    "reader.book.select.content_invalid",
                    "书籍托管正文不存在或路径无效，无法切换当前书籍",
                    stage="select_book", book_id_short=book_id[:12],
                )
                raise ReaderError("READER_BOOK_NOT_FOUND") from exc
            raise
        if not self.storage.select_book(book.id):
            raise ReaderError("READER_BOOK_NOT_FOUND")
        return book

    def list_chapters(self, book_id: str) -> list[Chapter]:
        self.get_book(book_id)
        return self.storage.list_chapters(book_id)

    def delete_book(self, book_id: str) -> Optional[Book]:
        book = self.get_book(book_id)
        target = self._managed_book_path(book, require_file=True)
        pending_delete = self.paths.temp_dir / (book.stored_filename + ".delete")
        _reader_event(logging.INFO, "reader.book.delete.started",
                      "开始移出托管正文并删除阅读记录", book_id_short=book.id[:12])
        try:
            os.replace(target, pending_delete)
        except FileNotFoundError as exc:
            _reader_failure("reader.book.delete.move.failed", exc, stage="rename",
                            book_id_short=book.id[:12])
            _reader_event(logging.ERROR, "reader.book.delete.move.failed",
                          "删除前无法找到托管正文；" + failure_description(exc),
                          book_id_short=book.id[:12])
            raise ReaderError("READER_CONTENT_NOT_FOUND") from exc
        except OSError as exc:
            _reader_failure("reader.book.delete.move.failed", exc, stage="rename",
                            book_id_short=book.id[:12])
            _reader_event(logging.ERROR, "reader.book.delete.move.failed",
                          "删除前无法移动托管正文；" + failure_description(exc),
                          book_id_short=book.id[:12])
            raise ReaderError("READER_STORAGE_ERROR") from exc
        _reader_event(logging.DEBUG, "reader.book.delete.file.staged",
                      "托管正文已暂时移到删除区，开始数据库事务",
                      book_id_short=book.id[:12])
        try:
            self.storage.delete_book(book.id)
        except ReaderStorageError as exc:
            _reader_failure("reader.book.delete.database.failed", exc,
                            stage="delete_metadata", book_id_short=book.id[:12])
            try:
                os.replace(pending_delete, target)
            except OSError as rollback_exc:
                _reader_failure("reader.book.delete.rollback.failed", rollback_exc,
                                stage="rollback", book_id_short=book.id[:12])
                error = ReaderError("READER_DELETE_ROLLBACK_FAILED")
                error.primary_error = exc
                error.rollback_error = rollback_exc
                _LOGGER.error(
                    "删除回滚失败，原始错误无法恢复",
                    extra={
                        "event": "reader.book.delete.rollback_failed",
                        "component": "storage",
                        "error_code": error.code,
                        "error_type": type(rollback_exc).__name__,
                        "book_id_short": book.id[:12],
                    },
                )
                raise error from rollback_exc
            _reader_event(logging.WARNING, "reader.book.delete.rollback.completed",
                          "数据库删除未成功，托管正文已回滚恢复",
                          book_id_short=book.id[:12])
            raise ReaderError(exc.code) from exc
        _reader_event(logging.DEBUG, "reader.book.delete.database.completed",
                      "阅读元数据删除已提交，开始清理临时正文",
                      book_id_short=book.id[:12])
        try:
            pending_delete.unlink()
        except OSError as exc:
            _reader_failure("reader.book.delete.cleanup.failed", exc,
                            stage="cleanup", book_id_short=book.id[:12])
            _LOGGER.warning(
                "正文删除已提交，但临时文件清理失败",
                extra={
                    "event": "reader.book.delete.cleanup_failed",
                    "component": "storage",
                    "error_code": "READER_STORAGE_CLEANUP_FAILED",
                    "error_type": type(exc).__name__,
                    "book_id_short": book.id[:12],
                },
            )
        with self._text_cache_lock:
            if self._text_cache_key is not None and self._text_cache_key[0] == str(target):
                self._text_cache_key = None
                self._text_cache_value = None
        _reader_event(logging.INFO, "reader.book.delete.completed",
                      "阅读记录删除完成，已保留外部源文件", book_id_short=book.id[:12])
        return self._current_book()

    def _current_book(self) -> Optional[Book]:
        current_book_id = self.get_settings().last_book_id
        return self.storage.get_book(current_book_id) if current_book_id else None

    def get_chapter(self, book_id: str, chapter_index: int):
        result = self.storage.get_book_with_chapter(book_id, chapter_index)
        if result is None:
            raise ReaderError("READER_BOOK_NOT_FOUND")
        _, chapter = result
        if chapter is None:
            raise ReaderError("READER_CONTENT_NOT_FOUND")
        return chapter

    def _read_text_range(self, path: Path, start: int, end: int) -> str:
        """Read by decoded character offset; cache only one small UTF-8 book.

        Large books stream from the start in bounded chunks. A character offset
        is never passed to binary seek; sparse offsets may be added separately.
        """
        try:
            if path.is_symlink() or not path.is_file():
                raise FileNotFoundError("Reader managed content is not a regular file")
            stat = path.stat()
            if stat.st_size <= MAX_CACHED_TEXT_BYTES:
                key = (str(path), stat.st_size, stat.st_mtime_ns)
                with self._text_cache_lock:
                    if self._text_cache_key == key and self._text_cache_value is not None:
                        return self._text_cache_value[start:end]
                text = path.read_text(encoding="utf-8")
                with self._text_cache_lock:
                    self._text_cache_key = key
                    self._text_cache_value = text
                return text[start:end]
            with path.open("r", encoding="utf-8", newline="") as stream:
                remaining = start
                while remaining:
                    skipped = stream.read(min(remaining, _TEXT_READ_CHUNK_CHARS))
                    if not skipped:
                        return ""
                    remaining -= len(skipped)
                return stream.read(end - start)
        except (OSError, UnicodeDecodeError) as exc:
            _reader_failure("reader.content.read.failed", exc, stage="read_content")
            _reader_event(logging.ERROR, "reader.content.read.failed",
                          "阅读正文区间加载失败；" + failure_description(exc))
            raise ReaderError("READER_CONTENT_NOT_FOUND") from exc

    def get_content(
        self,
        book_id: str,
        chapter_index: int,
        *,
        start_offset: Optional[int] = None,
        limit: int = DEFAULT_CONTENT_CHARS,
    ) -> ReaderContent:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_CONTENT_CHARS:
            raise ReaderError("READER_CONTENT_INVALID")
        result = self.storage.get_book_with_chapter(book_id, chapter_index)
        if result is None:
            raise ReaderError("READER_BOOK_NOT_FOUND")
        book, chapter = result
        if chapter is None:
            raise ReaderError("READER_CONTENT_NOT_FOUND")
        start = chapter.start_offset if start_offset is None else start_offset
        if isinstance(start, bool) or not isinstance(start, int) or not chapter.start_offset <= start <= chapter.end_offset:
            raise ReaderError("READER_CONTENT_INVALID")
        end = min(start + limit, chapter.end_offset)
        text = self._read_text_range(
            self._managed_book_path(book, require_file=True), start, end
        )
        return ReaderContent(
            book_id=book.id,
            chapter_index=chapter.chapter_index,
            chapter_title=chapter.title,
            chapter_start_offset=chapter.start_offset,
            start_offset=start,
            end_offset=end,
            chapter_end_offset=chapter.end_offset,
            text=text,
        )

    def find_paragraph_target(
        self,
        book_id: str,
        chapter_index: int,
        text_offset: int,
        direction: int,
    ) -> Optional[int]:
        """Return an adjacent non-empty logical line in the same chapter."""
        result = self.storage.get_book_with_chapter(book_id, chapter_index)
        if result is None:
            raise ReaderError("READER_BOOK_NOT_FOUND")
        book, chapter = result
        if chapter is None:
            raise ReaderError("READER_CONTENT_NOT_FOUND")
        if isinstance(text_offset, bool) or not isinstance(text_offset, int):
            raise ReaderError("READER_CONTENT_INVALID")
        if not chapter.start_offset <= text_offset <= chapter.end_offset:
            raise ReaderError("READER_CONTENT_INVALID")
        if direction not in {-1, 1}:
            raise ReaderError("READER_CONTENT_INVALID")
        text = self._read_text_range(
            self.paths.books_dir / book.stored_filename,
            chapter.start_offset,
            chapter.end_offset,
        )
        starts = paragraph_starts(text, chapter.start_offset)
        if not starts:
            return None
        current_index = bisect.bisect_right(starts, text_offset) - 1
        target_index = current_index + direction
        if target_index < 0 or target_index >= len(starts):
            return None
        return starts[target_index]

    def load_progress(self, book_id: str) -> ReaderProgress:
        book = self.get_book(book_id)
        current = self.storage.load_progress(book.id)
        if current is not None:
            return ReaderProgress(
                book_id=current.book_id,
                chapter_index=current.chapter_index,
                text_offset=current.text_offset,
                scroll_ratio=self._global_progress_ratio(book.id, current.text_offset),
                updated_at=current.updated_at,
                revision=current.revision,
            )
        chapter = self.get_chapter(book.id, 0)
        return ReaderProgress(book.id, chapter.chapter_index, chapter.start_offset, 0.0, 0)

    def save_progress(
        self,
        book_id: str,
        chapter_index: int,
        text_offset: int,
        scroll_ratio: float,
        expected_revision: int,
    ) -> ReaderProgress:
        chapter = self.get_chapter(book_id, chapter_index)
        if isinstance(text_offset, bool) or not isinstance(text_offset, int):
            raise ReaderError("READER_PROGRESS_INVALID")
        if not chapter.start_offset <= text_offset <= chapter.end_offset:
            raise ReaderError("READER_PROGRESS_INVALID")
        if isinstance(scroll_ratio, bool) or not isinstance(scroll_ratio, (int, float)):
            raise ReaderError("READER_PROGRESS_INVALID")
        ratio = float(scroll_ratio)
        if not 0.0 <= ratio <= 1.0:
            raise ReaderError("READER_PROGRESS_INVALID")
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 0:
            raise ReaderError("READER_PROGRESS_INVALID")
        progress = ReaderProgress(
            book_id=book_id,
            chapter_index=chapter_index,
            text_offset=text_offset,
            scroll_ratio=self._global_progress_ratio(book_id, text_offset),
            updated_at=int(time.time()),
        )
        try:
            progress = self.storage.save_progress(progress, expected_revision)
        except ReaderStorageError as exc:
            _reader_failure("reader.progress.save.failed", exc,
                            stage="save_progress", book_id_short=book_id[:12])
            _reader_event(logging.ERROR, "reader.progress.save.failed",
                          "阅读进度保存未完成；" + failure_description(exc),
                          book_id_short=book_id[:12])
            raise ReaderError(exc.code) from exc
        _reader_event(logging.DEBUG, "reader.progress.saved",
                      "阅读进度已提交，版本递增成功", book_id_short=book_id[:12])
        return progress

    def _global_progress_ratio(self, book_id: str, text_offset: int) -> float:
        total_chars = self.storage.total_book_characters(book_id)
        if total_chars <= 0:
            return 0.0
        return max(0.0, min(1.0, text_offset / total_chars))

    def get_settings(self) -> ReaderSettings:
        values = self.storage.get_settings()
        return ReaderSettings(**{key: value for key, value in values.items() if value is not None})

    def save_settings(self, values: Mapping[str, Any]) -> ReaderSettings:
        if not isinstance(values, Mapping) or not set(values).issubset(_SETTING_FIELDS):
            raise ReaderError("READER_SETTINGS_INVALID")
        current = self.get_settings()
        merged = {field: getattr(current, field) for field in _SETTING_FIELDS}
        merged.update(values)
        self._validate_settings(merged)
        try:
            self.storage.set_settings(dict(values))
        except ReaderStorageError as exc:
            _reader_failure("reader.settings.save.failed", exc, stage="save_settings")
            _reader_event(logging.ERROR, "reader.settings.save.failed",
                          "阅读设置写入失败；" + failure_description(exc))
            raise ReaderError(exc.code) from exc
        _reader_event(logging.DEBUG, "reader.settings.saved",
                      "阅读设置保存完成，未记录设置内容")
        return ReaderSettings(**merged)

    def state(self) -> dict[str, Any]:
        snapshot = self.storage.load_state_snapshot()
        settings = ReaderSettings(
            **{
                key: value
                for key, value in snapshot["settings"].items()
                if key in _SETTING_FIELDS and value is not None
            }
        )
        current_book = snapshot["current_book"]
        progress = snapshot["progress"]
        if progress is None and current_book is not None and snapshot["chapters"]:
            first = snapshot["chapters"][0]
            progress = ReaderProgress(current_book.id, first.chapter_index, first.start_offset, 0.0, 0, 0)
        return {
            "books": snapshot["books"],
            "current_book": current_book,
            "progress": progress,
            "chapters": snapshot["chapters"],
            "settings": settings,
        }

    @staticmethod
    def _validate_settings(values: Mapping[str, Any]) -> None:
        last_book_id = values["last_book_id"]
        if last_book_id is not None and (not isinstance(last_book_id, str) or not last_book_id):
            raise ReaderError("READER_SETTINGS_INVALID")
        if isinstance(values["font_size"], bool) or not isinstance(values["font_size"], int) or not 12 <= values["font_size"] <= 28:
            raise ReaderError("READER_SETTINGS_INVALID")
        if isinstance(values["line_height"], bool) or not isinstance(values["line_height"], (int, float)) or not 1.4 <= float(values["line_height"]) <= 2.0:
            raise ReaderError("READER_SETTINGS_INVALID")
        if not isinstance(values["theme"], str) or values["theme"] not in {"light", "soft_gray", "eye_care"}:
            raise ReaderError("READER_SETTINGS_INVALID")
        if isinstance(values["opacity"], bool) or not isinstance(values["opacity"], (int, float)) or not 0.55 <= float(values["opacity"]) <= 1.0:
            raise ReaderError("READER_SETTINGS_INVALID")
        if isinstance(values["auto_scroll_speed"], bool) or not isinstance(values["auto_scroll_speed"], (int, float)) or not 0.5 <= float(values["auto_scroll_speed"]) <= 2.0:
            raise ReaderError("READER_SETTINGS_INVALID")
        if not isinstance(values["stealth_mode"], bool):
            raise ReaderError("READER_SETTINGS_INVALID")
