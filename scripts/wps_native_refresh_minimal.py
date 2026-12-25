
"""Isolated A/B WPS probe: three paragraph formatting writes, no Save.

The cooperative yield is in the automation client, not a verified WPS
frame callback. A hidden COM test cannot certify the visible animation.
"""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from shutil import copyfile
from tempfile import mkdtemp
from time import perf_counter_ns

if __package__:
    from .wps_native_background_verify import OwnedWps, ROOT
else:
    from wps_native_background_verify import OwnedWps, ROOT


def elapsed_ms(start: int) -> float:
    return round((perf_counter_ns() - start) / 1_000_000, 3)


def chinese_sample(doc):
    for paragraph_index in range(1, min(int(doc.Paragraphs.Count), 12) + 1):
        characters = doc.Paragraphs.Item(paragraph_index).Range.Characters
        spans = []
        for index in range(1, min(int(characters.Count), 56) + 1):
            char = characters.Item(index)
            value = char.Text
            if len(value) == 1 and "\u4e00" <= value <= "\u9fff":
                spans.append(char)
                if len(spans) == 8:
                    return spans
            else:
                spans.clear()
    raise ValueError("WPS_REFRESH_PROBE_NO_CONTIGUOUS_SAMPLE")


async def trial(session: OwnedWps, method: str, log, *, characters=False) -> dict:
    session.check_target()
    doc, app = session.doc, session.app
    ranges = chinese_sample(doc) if characters else [doc.Paragraphs.Item(i).Range for i in range(1, 4)]
    prop = "NameFarEast" if characters else "Size"
    def fonts():
        return [getattr(r.Font, prop) for r in ranges]
    old = fonts()
    new = [("宋体" if name == "楷体" else "楷体") for name in old] if characters else [size + 6 for size in old]
    before = tuple(r.Text for r in ranges)
    undo = app.UndoRecord
    refreshes, yields = 0, 0
    session.check_target()
    started = perf_counter_ns()
    undo.StartCustomRecord("WPS minimal repaint probe")
    try:
        for index, rng in enumerate(ranges, 1):
            session.check_window()
            setattr(rng.Font, prop, new[index - 1])
            assert getattr(rng.Font, prop) == new[index - 1]
            session.check_window()
            refresh_start = perf_counter_ns()
            app.ScreenRefresh()
            refreshes += 1
            log({"stage": "paragraph_refresh_returned", "mode": method,
                 "unit": "character" if characters else "paragraph", "index": index, "elapsed_ms": elapsed_ms(started),
                 "refresh_ms": elapsed_ms(refresh_start)})
            if method in ("yield_between", "paced") and index < len(ranges):
                before_yield = perf_counter_ns()
                await asyncio.sleep(0.09 if method == "paced" else 0)
                yield_ms = elapsed_ms(before_yield)
                before_verify = perf_counter_ns()
                yields += 1
                session.check_target()
                assert fonts() == new[:index] + old[index:]
                log({"stage": "client_yield_resumed", "mode": method, "index": index,
                     "yield_ms": yield_ms, "verify_ms": elapsed_ms(before_verify)})
    finally:
        session.check_target()
        undo.EndCustomRecord()
    assert fonts() == new
    assert tuple(r.Text for r in ranges) == before
    session.check_target()
    if not doc.Undo(1):
        raise RuntimeError("single Undo not confirmed")
    assert fonts() == old
    assert tuple(r.Text for r in ranges) == before
    return {"mode": method, "refresh_calls": refreshes, "client_yields": yields,
            "single_undo": True, "elapsed_ms": elapsed_ms(started)}


def main() -> None:
    import pythoncom

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--characters", action="store_true", help="Compare eight native character font changes")
    args = parser.parse_args()
    source = args.input.resolve(strict=True)
    output_parent = ROOT / "local_recycle" / "test-runs"
    output_parent.mkdir(parents=True, exist_ok=True)
    workspace = Path(mkdtemp(prefix="wps-minimal-paint-", dir=output_parent))
    scratch = workspace / "sample.docx"
    copyfile(source, scratch)
    session = OwnedWps(scratch)
    records = []

    def log(event):
        records.append(event)
        print(json.dumps(event), flush=True)

    pythoncom.CoInitialize()
    try:
        session.open()
        session.check_target()
        log({"stage": "target_bound", "hwnd": session.hwnd, "pid": session.pid,
             "process_created": session.processes[session.pid][2]})
        session.app.ScreenUpdating = True
        for mode in ("continuous", "paced" if args.characters else "yield_between"):
            log({"stage": "trial_completed", **asyncio.run(trial(session, mode, log, characters=args.characters))})
    except Exception as error:
        log({"stage": "probe_failed", "error_type": type(error).__name__, "code": "WPS_MINIMAL_REFRESH_PROBE_FAILED"})
        raise
    finally:
        try:
            session.close()
        finally:
            pythoncom.CoUninitialize()
            (workspace / "trace.json").write_text(json.dumps(records, indent=2), encoding="utf-8")

    assert source.read_bytes() == scratch.read_bytes()
    log({"stage": "complete", "run": workspace.name, "disk_unchanged": True,
         "visual_acceptance": False})
    (workspace / "trace.json").write_text(json.dumps(records, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
