"""Reader bounded-cache and character-offset performance regression."""

import os

from apps.reader import service as reader_service
from apps.reader.service import ReaderService


def test_small_text_cache_reuses_value_and_invalidates_on_file_change(monkeypatch, tmp_path):
    monkeypatch.setenv("DOCXTOOL_HOME", str(tmp_path / "home"))
    reader = ReaderService()
    imported = reader.import_bytes("第一章\n原始正文\n第二行".encode("utf-8"), "book.txt").book
    first = reader.get_content(imported.id, 0, limit=10)
    cached = reader._text_cache_value
    assert first.text == "第一章\n原始正文\n第二行"[:10]
    assert reader.get_content(imported.id, 0, limit=10).text == first.text
    assert reader._text_cache_value is cached

    path = reader.paths.books_dir / imported.stored_filename
    updated = "第一章\n替换正文\n第二行"
    path.write_text(updated, encoding="utf-8")
    current = path.stat()
    os.utime(path, ns=(current.st_atime_ns, current.st_mtime_ns + 1_000_000_000))
    assert reader.get_content(imported.id, 0, limit=10).text == updated[:10]
    assert reader._text_cache_value != cached
    reader.delete_book(imported.id)
    assert reader._text_cache_value is None


def test_large_reader_offsets_are_unicode_character_offsets(monkeypatch, tmp_path):
    monkeypatch.setenv("DOCXTOOL_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(reader_service, "MAX_CACHED_TEXT_BYTES", 32)
    reader = ReaderService()
    text = "第一章\n甲乙🙂\n\n段落甲😀\n" + "多字🙂字符\n" * 20
    book = reader.import_bytes(text.encode("utf-8"), "unicode.txt").book
    offset = text.index("多字🙂") + 2
    chunk = reader.get_content(book.id, 0, start_offset=offset, limit=13)
    assert chunk.text == text[offset : offset + 13]
    assert chunk.start_offset == offset
    assert reader._text_cache_value is None
    chapter = reader.get_chapter(book.id, 0)
    starts = reader.find_paragraph_target(book.id, 0, chapter.start_offset, 1)
    assert starts == len("第一章\n")
    assert reader.find_paragraph_target(book.id, 0, starts, 1) == len("第一章\n甲乙🙂\n\n")


def test_read_settings_uses_single_connection(monkeypatch, tmp_path):
    monkeypatch.setenv("DOCXTOOL_HOME", str(tmp_path / "home"))
    reader = ReaderService()
    reader.save_settings({"font_size": 20, "stealth_mode": True})
    original = reader.storage._connect
    count = [0]

    def connect():
        count[0] += 1
        return original()

    monkeypatch.setattr(reader.storage, "_connect", connect)
    settings = reader.get_settings()
    assert settings.font_size == 20
    assert settings.stealth_mode is True
    assert count[0] == 1
