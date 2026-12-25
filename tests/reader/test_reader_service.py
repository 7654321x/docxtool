import hashlib
import io
import logging
import sqlite3
import threading

import pytest

from apps.reader import DEFAULT_CONTENT_CHARS, MAX_CONTENT_CHARS, ReaderError, ReaderService
from apps.reader.paths import reader_paths
from apps.reader.storage import ReaderStorageError


def service(monkeypatch, tmp_path):
    monkeypatch.setenv("DOCXTOOL_HOME", str(tmp_path / "home"))
    return ReaderService()


def test_service_imports_without_modifying_the_original_file(monkeypatch, tmp_path):
    reader = service(monkeypatch, tmp_path)
    source = tmp_path / "fixture-book.txt"
    source.write_bytes("第一章 开始\r\n正文内容\n第二章 继续\n更多内容".encode("gb18030"))
    original_hash = hashlib.sha256(source.read_bytes()).hexdigest()

    imported = reader.import_book(source)

    assert hashlib.sha256(source.read_bytes()).hexdigest() == original_hash
    assert imported.book.encoding == "gb18030"
    assert imported.book.chapter_count == 2
    assert (reader.paths.books_dir / imported.book.stored_filename).is_file()
    assert not source.with_name(imported.book.stored_filename).exists()


def test_path_import_reads_at_most_limit_plus_one(monkeypatch, tmp_path):
    reader = service(monkeypatch, tmp_path)
    source = tmp_path / "oversized.txt"
    source.write_bytes(b"x" * 100)
    monkeypatch.setattr("apps.reader.service.MAX_IMPORT_BYTES", 8)
    reads = []

    class TrackedReader(io.BytesIO):
        def read(self, size=-1):
            reads.append(size)
            return super().read(size)

    original_open = type(source).open

    def track_open(path, *args, **kwargs):
        if path == source:
            return TrackedReader(b"x" * 100)
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(type(source), "open", track_open)
    with pytest.raises(ReaderError, match="READER_FILE_TOO_LARGE"):
        reader.import_book(source)
    assert reads == [9]
    assert reader.state()["books"] == []


def test_service_keeps_book_progress_and_settings_after_restart(monkeypatch, tmp_path):
    reader = service(monkeypatch, tmp_path)
    first = reader.import_bytes("第一章\n甲".encode(), "first.txt").book
    second = reader.import_bytes("第一章\n乙".encode(), "second.txt").book
    reader.save_progress(first.id, 0, 2, 0.36, 0)
    reader.save_progress(second.id, 0, 2, 0.18, 0)
    reader.select_book(first.id)
    reader.save_settings({"font_size": 18, "stealth_mode": True})

    restarted = ReaderService(reader.paths)

    assert restarted.get_settings().last_book_id == first.id
    assert restarted.get_settings().font_size == 18
    assert restarted.get_settings().stealth_mode is True
    assert restarted.load_progress(first.id).scroll_ratio == 0.4
    assert restarted.load_progress(second.id).scroll_ratio == 0.4
    assert restarted.load_progress(first.id).revision == 1
    assert restarted.load_progress(second.id).revision == 1


def test_reader_v1_database_migrates_progress_revision_without_data_loss(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("DOCXTOOL_HOME", str(tmp_path / "home"))
    paths = reader_paths()
    paths.ensure_directories()
    with sqlite3.connect(str(paths.database_path)) as conn:
        conn.executescript(
            """
            CREATE TABLE books (
                id TEXT PRIMARY KEY, display_name TEXT NOT NULL,
                stored_filename TEXT NOT NULL UNIQUE, encoding TEXT NOT NULL,
                size_bytes INTEGER NOT NULL, chapter_count INTEGER NOT NULL,
                imported_at INTEGER NOT NULL
            );
            CREATE TABLE chapters (
                book_id TEXT NOT NULL, chapter_index INTEGER NOT NULL,
                title TEXT NOT NULL, start_offset INTEGER NOT NULL,
                end_offset INTEGER NOT NULL,
                PRIMARY KEY (book_id, chapter_index)
            );
            CREATE TABLE progress (
                book_id TEXT PRIMARY KEY, chapter_index INTEGER NOT NULL,
                text_offset INTEGER NOT NULL, scroll_ratio REAL NOT NULL,
                updated_at INTEGER NOT NULL
            );
            CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            INSERT INTO books VALUES ('book-v1','旧书','book-v1.txt','utf-8',4,1,1);
            INSERT INTO chapters VALUES ('book-v1',0,'正文',0,4);
            INSERT INTO progress VALUES ('book-v1',0,2,0.5,10);
            INSERT INTO settings VALUES ('last_book_id','"book-v1"');
            PRAGMA user_version=1;
            """
        )
    (paths.books_dir / "book-v1.txt").write_text("正文", encoding="utf-8")

    migrated = ReaderService(paths)

    progress = migrated.load_progress("book-v1")
    assert progress.text_offset == 2
    assert progress.revision == 0
    state = migrated.state()
    assert state["current_book"].id == "book-v1"
    assert state["progress"].book_id == "book-v1"
    assert [chapter.book_id for chapter in state["chapters"]] == ["book-v1"]
    with sqlite3.connect(str(paths.database_path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 2


def test_service_returns_only_a_bounded_content_block_and_deletes_only_managed_copy(monkeypatch, tmp_path):
    reader = service(monkeypatch, tmp_path)
    source = tmp_path / "large-book.txt"
    source.write_text("第一章\n" + "正文" * 20_000, encoding="utf-8")
    source_bytes = source.read_bytes()
    book = reader.import_book(source).book

    content = reader.get_content(book.id, 0, limit=MAX_CONTENT_CHARS)

    assert len(content.text) == MAX_CONTENT_CHARS
    assert content.end_offset < content.chapter_end_offset
    next_book = reader.delete_book(book.id)
    assert next_book is None
    assert source.read_bytes() == source_bytes
    assert not (reader.paths.books_dir / book.stored_filename).exists()
    with pytest.raises(ReaderError, match="READER_BOOK_NOT_FOUND"):
        reader.get_book(book.id)


def test_reader_defaults_only_when_content_limit_is_omitted(monkeypatch, tmp_path):
    reader = service(monkeypatch, tmp_path)
    book = reader.import_bytes(("正文" * DEFAULT_CONTENT_CHARS).encode(), "book.txt").book
    assert len(reader.get_content(book.id, 0).text) == DEFAULT_CONTENT_CHARS
    for invalid in (0, -1, MAX_CONTENT_CHARS + 1, True, False, 1.5, None, ""):
        with pytest.raises(ReaderError, match="^READER_CONTENT_INVALID$"):
            reader.get_content(book.id, 0, limit=invalid)


def test_service_keeps_successive_content_window_offsets_exact(monkeypatch, tmp_path):
    reader = service(monkeypatch, tmp_path)
    book = reader.import_bytes(("第一章\n" + "正文" * 20_000).encode(), "book.txt").book

    first = reader.get_content(book.id, 0, start_offset=0, limit=12_000)
    second = reader.get_content(book.id, 0, start_offset=first.end_offset, limit=12_000)

    assert second.start_offset == first.end_offset
    assert second.end_offset > second.start_offset


def test_service_rejects_invalid_progress_and_settings(monkeypatch, tmp_path):
    reader = service(monkeypatch, tmp_path)
    book = reader.import_bytes("第一章\n正文".encode(), "book.txt").book

    with pytest.raises(ReaderError, match="READER_PROGRESS_INVALID"):
        reader.save_progress(book.id, 0, -1, 0, 0)


def test_progress_revision_rejects_stale_writer(monkeypatch, tmp_path):
    reader = service(monkeypatch, tmp_path)
    book = reader.import_bytes("正文内容".encode("utf-8"), "revision.txt").book

    saved = reader.save_progress(book.id, 0, 2, 0.2, 0)
    assert saved.revision == 1
    with pytest.raises(ReaderError) as exc_info:
        reader.save_progress(book.id, 0, 3, 0.3, 0)

    assert exc_info.value.code == "READER_PROGRESS_CONFLICT"
    assert reader.load_progress(book.id).text_offset == 2
    assert reader.load_progress(book.id).revision == 1
    with pytest.raises(ReaderError, match="READER_SETTINGS_INVALID"):
        reader.save_settings({"font_size": 100})


@pytest.mark.parametrize("theme", [[], {}, 1, True])
def test_reader_settings_rejects_non_string_theme_values(theme):
    with pytest.raises(ReaderError, match="READER_SETTINGS_INVALID"):
        ReaderService._validate_settings({
            "last_book_id": None,
            "font_size": 18,
            "line_height": 1.8,
            "theme": theme,
            "opacity": 1.0,
            "auto_scroll_speed": 1.0,
            "stealth_mode": False,
        })


def test_reader_navigates_non_empty_lines_without_crossing_chapters(monkeypatch, tmp_path):
    reader = service(monkeypatch, tmp_path)
    book = reader.import_bytes("第一章\n段1\n\n段2\n第二章\n段3".encode(), "book.txt").book
    chapters = reader.list_chapters(book.id)

    assert reader.find_paragraph_target(book.id, 0, chapters[0].start_offset, 1) == chapters[0].start_offset + 4
    assert reader.find_paragraph_target(book.id, 0, chapters[0].start_offset + 4, 1) == chapters[0].start_offset + 8
    assert reader.find_paragraph_target(book.id, 0, chapters[0].start_offset + 8, 1) is None
    assert reader.find_paragraph_target(book.id, 0, chapters[0].start_offset + 4, -1) == chapters[0].start_offset
    assert reader.find_paragraph_target(book.id, 1, chapters[1].start_offset, -1) is None


def test_no_chapter_text_uses_the_same_paragraph_navigation_rule(monkeypatch, tmp_path):
    reader = service(monkeypatch, tmp_path)
    book = reader.import_bytes("段1\n\n段2\n段3".encode(), "book.txt").book

    assert reader.find_paragraph_target(book.id, 0, 0, 1) == 4
    assert reader.find_paragraph_target(book.id, 0, 4, 1) == 7
    assert reader.find_paragraph_target(book.id, 0, 7, 1) is None


def test_settings_are_written_as_one_storage_operation(monkeypatch, tmp_path):
    reader = service(monkeypatch, tmp_path)
    reader.import_bytes("正文".encode(), "book.txt")
    calls = []
    original = reader.storage.set_settings

    def capture(values):
        calls.append(dict(values))
        return original(values)

    monkeypatch.setattr(reader.storage, "set_settings", capture)
    reader.save_settings({"font_size": 18, "line_height": 1.8, "stealth_mode": True})

    assert calls == [{"font_size": 18, "line_height": 1.8, "stealth_mode": True}]


def test_import_keeps_file_and_database_consistent_when_metadata_write_fails(monkeypatch, tmp_path):
    reader = service(monkeypatch, tmp_path)

    def fail_add(*_args, **_kwargs):
        raise ReaderStorageError()

    monkeypatch.setattr(reader.storage, "add_book", fail_add)

    with pytest.raises(ReaderError, match="READER_STORAGE_ERROR"):
        reader.import_bytes("正文".encode("utf-8"), "book.txt")

    assert reader.list_books() == []
    assert list(reader.paths.books_dir.iterdir()) == []


def test_import_cleanup_failure_preserves_primary_error_and_recovers_on_restart(
    monkeypatch, tmp_path
):
    reader = service(monkeypatch, tmp_path)

    def fail_add(*_args, **_kwargs):
        raise ReaderStorageError()

    monkeypatch.setattr(reader.storage, "add_book", fail_add)
    original_unlink = __import__("pathlib").Path.unlink
    failed_targets = []

    def fail_managed_cleanup(path, *args, **kwargs):
        if path.parent == reader.paths.books_dir and path.suffix == ".txt" and not failed_targets:
            failed_targets.append(path)
            raise PermissionError("simulated cleanup failure")
        return original_unlink(path, *args, **kwargs)

    with monkeypatch.context() as context:
        context.setattr("pathlib.Path.unlink", fail_managed_cleanup)
        with pytest.raises(ReaderError, match="READER_STORAGE_ERROR") as caught:
            reader.import_bytes("正文".encode("utf-8"), "book.txt")

    assert isinstance(caught.value.__cause__, ReaderStorageError)
    assert isinstance(caught.value.cleanup_error, PermissionError)
    target = failed_targets[0]
    marker = reader.paths.temp_dir / f"{target.stem}.orphan"
    assert target.is_file()
    assert marker.read_bytes() == b"docxtool-reader-import-orphan-v1\n"

    recovered = ReaderService(reader.paths)

    assert recovered.list_books() == []
    assert not target.exists()
    assert not marker.exists()


def test_reader_recovery_ignores_unrecognized_orphan_markers(monkeypatch, tmp_path):
    reader = service(monkeypatch, tmp_path)
    book_id = "a" * 32
    target = reader.paths.books_dir / f"{book_id}.txt"
    marker = reader.paths.temp_dir / f"{book_id}.orphan"
    target.write_text("unowned content", encoding="utf-8")
    marker.write_text("not a DocxTool recovery marker", encoding="utf-8")

    ReaderService(reader.paths)

    assert target.read_text(encoding="utf-8") == "unowned content"
    assert marker.read_text(encoding="utf-8") == "not a DocxTool recovery marker"


def test_import_temporary_cleanup_failure_does_not_override_success(
    monkeypatch, tmp_path, caplog
):
    reader = service(monkeypatch, tmp_path)
    original_unlink = __import__("pathlib").Path.unlink

    def fail_temporary_cleanup(path, *args, **kwargs):
        if path.parent == reader.paths.temp_dir and path.suffix == ".tmp":
            raise PermissionError("simulated temporary cleanup failure")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr("pathlib.Path.unlink", fail_temporary_cleanup)
    with caplog.at_level(logging.WARNING, logger="docx_tool.reader"):
        imported = reader.import_bytes("第一章\n正文".encode(), "book.txt")

    assert reader.get_book(imported.book.id) == imported.book
    assert any(
        getattr(record, "event", "") == "reader.import.temporary.cleanup.failed"
        for record in caplog.records
    )


def test_reader_content_and_paragraph_navigation_use_one_book_chapter_query(
    monkeypatch, tmp_path
):
    reader = service(monkeypatch, tmp_path)
    book = reader.import_bytes("第一章\n段落一\n段落二".encode(), "book.txt").book
    original_connect = reader.storage._connect
    calls = []

    def tracked_connect():
        calls.append(True)
        return original_connect()

    monkeypatch.setattr(reader.storage, "_connect", tracked_connect)
    monkeypatch.setattr(
        reader.storage,
        "get_book",
        lambda *_args: pytest.fail("content path must use the joined lookup"),
    )
    monkeypatch.setattr(
        reader.storage,
        "get_chapter",
        lambda *_args: pytest.fail("content path must use the joined lookup"),
    )

    content = reader.get_content(book.id, 0)
    assert content.chapter_title
    assert len(calls) == 1

    calls.clear()
    assert reader.find_paragraph_target(book.id, 0, 0, 1) is not None
    assert len(calls) == 1


def test_global_progress_ratio_uses_scalar_chapter_aggregate(monkeypatch, tmp_path):
    reader = service(monkeypatch, tmp_path)
    book = reader.import_bytes("第一章\n甲乙".encode(), "book.txt").book
    monkeypatch.setattr(
        reader.storage,
        "list_chapters",
        lambda *_args: pytest.fail("progress ratio must not materialize all chapters"),
    )

    assert reader._global_progress_ratio(book.id, 3) == 0.5


def test_delete_keeps_book_available_when_metadata_delete_fails(monkeypatch, tmp_path):
    reader = service(monkeypatch, tmp_path)
    book = reader.import_bytes("正文".encode("utf-8"), "book.txt").book

    def fail_delete(*_args, **_kwargs):
        raise ReaderStorageError()

    monkeypatch.setattr(reader.storage, "delete_book", fail_delete)

    with pytest.raises(ReaderError, match="READER_STORAGE_ERROR"):
        reader.delete_book(book.id)

    assert reader.get_book(book.id) == book
    assert (reader.paths.books_dir / book.stored_filename).is_file()


def test_delete_reports_filesystem_rollback_failure(monkeypatch, tmp_path):
    reader = service(monkeypatch, tmp_path)
    book = reader.import_bytes("正文".encode(), "book.txt").book
    original_replace = __import__("apps.reader.service", fromlist=["os"]).os.replace
    calls = []

    def replace(source, target):
        calls.append((source, target))
        if len(calls) == 2:
            raise OSError("restore failed")
        return original_replace(source, target)

    monkeypatch.setattr("apps.reader.service.os.replace", replace)
    monkeypatch.setattr(reader.storage, "delete_book", lambda *_args: (_ for _ in ()).throw(ReaderStorageError()))

    with pytest.raises(ReaderError, match="READER_DELETE_ROLLBACK_FAILED") as caught:
        reader.delete_book(book.id)

    assert getattr(caught.value, "primary_error").code == "READER_STORAGE_ERROR"
    assert type(getattr(caught.value, "rollback_error")).__name__ == "OSError"


def test_delete_succeeds_when_pending_cleanup_fails(monkeypatch, tmp_path, caplog):
    reader = service(monkeypatch, tmp_path)
    book = reader.import_bytes("正文".encode(), "book.txt").book
    original_unlink = __import__("pathlib").Path.unlink

    def fail_pending_cleanup(path, *args, **kwargs):
        if path.name.endswith(".delete"):
            raise OSError("cleanup failed")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr("pathlib.Path.unlink", fail_pending_cleanup)
    with caplog.at_level(logging.WARNING, logger="docx_tool.reader"):
        assert reader.delete_book(book.id) is None

    pending_delete = reader.paths.temp_dir / (book.stored_filename + ".delete")
    assert pending_delete.is_file()
    monkeypatch.setattr("pathlib.Path.unlink", original_unlink)
    restarted = ReaderService(reader.paths)
    assert not pending_delete.exists()
    with pytest.raises(ReaderError, match="READER_BOOK_NOT_FOUND"):
        restarted.get_book(book.id)
    assert any(
        getattr(record, "event", "") == "reader.book.delete.cleanup_failed"
        for record in caplog.records
    )


def test_startup_repairs_a_stale_current_book_id(monkeypatch, tmp_path):
    reader = service(monkeypatch, tmp_path)
    reader.import_bytes("甲".encode("utf-8"), "first.txt")
    reader.import_bytes("乙".encode("utf-8"), "second.txt")
    expected_current = reader.list_books()[0]
    with reader.storage._connect() as conn:
        conn.execute(
            "UPDATE settings SET value=? WHERE key='last_book_id'",
            ('"deleted-book-id"',),
        )

    restarted = ReaderService(reader.paths)

    assert restarted.get_settings().last_book_id == expected_current.id


def test_startup_reconciles_import_files_left_by_a_process_crash(monkeypatch, tmp_path):
    reader = service(monkeypatch, tmp_path)
    orphan_id = "a" * 32
    orphan_target = reader.paths.books_dir / f"{orphan_id}.txt"
    orphan_temporary = reader.paths.temp_dir / f"{orphan_id}.tmp"
    orphan_target.write_text("uncommitted body", encoding="utf-8")
    orphan_temporary.write_text("uncommitted temp", encoding="utf-8")

    restarted = ReaderService(reader.paths)

    assert not orphan_target.exists()
    assert not orphan_temporary.exists()
    assert restarted.list_books() == []


def test_reader_rejects_database_filename_that_escapes_managed_storage(monkeypatch, tmp_path, caplog):
    reader = service(monkeypatch, tmp_path)
    book = reader.import_bytes("正文".encode("utf-8"), "book.txt").book
    outside = tmp_path / "outside.txt"
    outside.write_text("outside secret", encoding="utf-8")
    with reader.storage._connect() as conn:
        conn.execute(
            "UPDATE books SET stored_filename=? WHERE id=?",
            ("../outside.txt", book.id),
        )

    with pytest.raises(ReaderError, match="READER_CONTENT_NOT_FOUND"):
        reader.delete_book(book.id)
    with pytest.raises(ReaderError, match="READER_CONTENT_NOT_FOUND"):
        reader.get_content(book.id, 0)
    with caplog.at_level(logging.WARNING, logger="docx_tool.reader"):
        with pytest.raises(ReaderError, match="READER_BOOK_NOT_FOUND"):
            reader.select_book(book.id)

    assert outside.read_text(encoding="utf-8") == "outside secret"
    assert any(
        getattr(record, "event", "") == "reader.book.select.content_invalid"
        for record in caplog.records
    )


def test_reader_refuses_to_follow_a_symlink_in_managed_book_storage(monkeypatch, tmp_path):
    reader = service(monkeypatch, tmp_path)
    book = reader.import_bytes("正文".encode("utf-8"), "book.txt").book
    target = reader.paths.books_dir / book.stored_filename
    outside = tmp_path / "outside.txt"
    outside.write_text("outside secret", encoding="utf-8")
    target.unlink()
    try:
        target.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlink creation is unavailable in this environment")

    with pytest.raises(ReaderError, match="READER_CONTENT_NOT_FOUND"):
        reader.get_content(book.id, 0)


def test_startup_restores_book_body_from_pending_import_file(monkeypatch, tmp_path):
    reader = service(monkeypatch, tmp_path)
    book = reader.import_bytes("正文".encode("utf-8"), "book.txt").book
    target = reader.paths.books_dir / book.stored_filename
    temporary = reader.paths.temp_dir / f"{book.id}.tmp"
    target.unlink()
    temporary.write_text("正文", encoding="utf-8")

    restarted = ReaderService(reader.paths)

    assert restarted.get_book(book.id) == book
    assert target.read_text(encoding="utf-8") == "正文"
    assert not temporary.exists()


def test_startup_does_not_restore_import_to_an_invalid_managed_filename(monkeypatch, tmp_path):
    reader = service(monkeypatch, tmp_path)
    book = reader.import_bytes("正文".encode("utf-8"), "book.txt").book
    target = reader.paths.books_dir / book.stored_filename
    temporary = reader.paths.temp_dir / f"{book.id}.tmp"
    target.unlink()
    temporary.write_text("正文", encoding="utf-8")
    with reader.storage._connect() as conn:
        conn.execute(
            "UPDATE books SET stored_filename=? WHERE id=?",
            ("corrupt.bin", book.id),
        )

    restarted = ReaderService(reader.paths)

    assert temporary.read_text(encoding="utf-8") == "正文"
    assert not (reader.paths.books_dir / "corrupt.bin").exists()
    with pytest.raises(ReaderError, match="READER_CONTENT_NOT_FOUND"):
        restarted.get_content(book.id, 0)


def test_startup_restores_pending_delete_when_book_metadata_still_exists(monkeypatch, tmp_path):
    reader = service(monkeypatch, tmp_path)
    book = reader.import_bytes("正文".encode("utf-8"), "book.txt").book
    target = reader.paths.books_dir / book.stored_filename
    pending = reader.paths.temp_dir / (book.stored_filename + ".delete")
    __import__("os").replace(target, pending)

    restarted = ReaderService(reader.paths)

    assert restarted.get_book(book.id) == book
    assert target.is_file()
    assert not pending.exists()


def test_select_and_delete_race_never_leaves_a_deleted_current_book(monkeypatch, tmp_path):
    reader = service(monkeypatch, tmp_path)
    first = reader.import_bytes("甲".encode("utf-8"), "first.txt").book
    second = reader.import_bytes("乙".encode("utf-8"), "second.txt").book
    barrier = threading.Barrier(2)
    select_results = []
    delete_results = []

    def select_first():
        barrier.wait()
        try:
            select_results.append(reader.select_book(first.id))
        except ReaderError as exc:
            select_results.append(exc.code)

    def delete_first():
        barrier.wait()
        delete_results.append(reader.delete_book(first.id))

    select_thread = threading.Thread(target=select_first)
    delete_thread = threading.Thread(target=delete_first)
    select_thread.start()
    delete_thread.start()
    select_thread.join(timeout=5)
    delete_thread.join(timeout=5)

    assert not select_thread.is_alive()
    assert not delete_thread.is_alive()
    assert select_results[0] in (first, "READER_BOOK_NOT_FOUND")
    assert delete_results == [second]
    assert reader.get_settings().last_book_id == second.id


def test_deleting_a_non_current_book_preserves_the_current_selection(monkeypatch, tmp_path):
    reader = service(monkeypatch, tmp_path)
    first = reader.import_bytes("甲".encode("utf-8"), "first.txt").book
    second = reader.import_bytes("乙".encode("utf-8"), "second.txt").book
    reader.select_book(first.id)

    remaining = reader.delete_book(second.id)

    assert remaining == first
    assert reader.get_settings().last_book_id == first.id
