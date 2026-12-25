import { assert, requestContext, test } from "./support/wps-runtime-harness.mjs";
import { base, makeLetterheadHarness } from "./support/letterhead-fixture.mjs";

async function start(options) {
  const h = makeLetterheadHarness(options);
  h.runtime.start();
  await h.waitForBridgeReady();
  return h;
}
async function inspect(h) {
  await h.runtime.runCommand("inspect_letterhead", requestContext("inspect_letterhead", "prior-inspection"));
}
async function openRibbon(h) {
  assert.equal(h.runtime.getActionEnabled("add_letterhead"), true);
  h.runtime.handleRibbonAction("add_letterhead");
  for (let i = 0; i < 40 && !h.dialogCalls.length; ++i) {
    await new Promise(resolve => setTimeout(resolve, 5));
  }
  const url = new URL(h.dialogCalls[0][0]);
  return {
    request_id: url.searchParams.get("request_id"),
    source: "ribbon",
    ribbon_document_path_hash: url.searchParams.get("document_path_hash"),
  };
}

for (const path of ["", "C:\\test\\Office.wps", "/tmp/Office.doc"]) {
  test("native replacement is one record, strictly after confirmation: " + (path || "draft"), async () => {
    const h = await start({ existing: true, star: true, path });
    const command = await openRibbon(h);
    assert.deepEqual(h.actions, []);
    await h.submit(command);
    assert.deepEqual(h.actions, ["start", "insert", "delete", "end"]);
    assert.equal(h.state.items[3].text, "测试机关文件");
    assert.equal(h.state.items[8].text, "未保存的正文");
    assert.equal(h.state.items.length, 10);
    assert.equal(h.document.Saved, false);
    assert.equal(h.application.ActiveDocument, h.document);
    assert.equal(h.document.Undo(1), true);
    assert.equal(h.document.WordOpenXML, h.before);
    assert.equal(h.apiCalls.some(item => item.path.includes("/format/") || item.path.includes("/recognize")), false);
    assert.equal(h.apiCalls.some(item => item.path === base + "release"), true);
    assert.equal(h.apiCalls.some(item => item.body?.source_path), false);
    assert.equal(JSON.stringify(h.logs).includes("未保存的正文"), false);
  });
}

for (const fault of ["", "font", "size", "color", "invalid"]) {
  test("a mixed mark uses actual run readback: " + (fault || "ok"), async () => {
    const h = await start();
    const text = "𠮷A2文件";
    h.plan.paragraphs[3].text = text;
    h.plan.mark_color = 0x2222B2;
    h.plan.mark_size_pt = 36.5;
    h.plan.font_runs = [
      { index: 3, start: 0, end: 2, western: false, font: "黑体", size_pt: 36.5 },
      { index: 3, start: 2, end: 3, western: true, font: "Calibri", size_pt: 18 },
      { index: 3, start: 3, end: 4, western: true, font: "Arial", size_pt: 12 },
      { index: 3, start: 4, end: 6, western: false, font: "黑体", size_pt: 36.5 },
      { index: 6, start: 3, end: 7, western: true, font: "Arial", size_pt: 12 },
    ];
    if (fault === "invalid") h.plan.font_runs[3].end++;
    const originalRange = h.document.Range;
    const seen = [];
    h.document.Range = (start, end) => {
      const item = originalRange(start, end);
      if (item.Text === text) item.Font = { Color: fault === "color" ? 255 : 0x2222B2, Size: 9999999 };
      if (item.Text === "A") item.Font = { NameAscii: "Calibri", Size: fault === "size" ? 42 : 18 };
      if (item.Text === "2" || item.Text === "2026") item.Font = {
        NameAscii: fault === "font" && item.Text === "2026" ? "Times New Roman" : "Arial", Size: 12,
      };
      if (item.Text === "𠮷" || item.Text === "文件") item.Font = { NameFarEast: "黑体", Size: 36.5 };
      if (item.Text === "2026") seen.push(item.Text);
      return item;
    };
    if (fault) {
      await assert.rejects(h.submit(), /WPS_LETTERHEAD_(?:READBACK_FAILED|NATIVE_UNAVAILABLE)/);
      assert.deepEqual(h.actions, fault === "invalid" ? [] : ["start", "insert", "end", "undo"]);
      assert.equal(h.document.WordOpenXML, h.before);
      assert.equal(h.runtime.getStateSnapshot().active_request.request_status, "FAIL");
      assert.ok(h.events().includes("letterhead.native.failed"));
      assert.equal(h.events().includes("letterhead.add.completed"), false);
      return;
    }
    await h.submit();
    assert.equal(seen.length, 2); // Before and after EndCustomRecord.
    assert.ok(h.events().includes("letterhead.add.completed"));
    assert.deepEqual(h.actions, ["start", "insert", "end"]);
    assert.equal(h.state.items[3].text, text);
  });
}

for (const style of ["straight", "vml", "drawing", "unknown"]) {
  for (const mismatch of style === "unknown" ? [false] : [false, true]) {
    test("independent separator color readback: " + style + (mismatch ? " mismatch" : ""), async () => {
      const h = await start({ star: style !== "straight" });
      h.plan.separator_color = 0xC0;
      const item = h.document.Paragraphs.Item;
      h.document.Paragraphs.Item = index => {
        const p = item(index);
        if (index === 8) p.Range.Borders.Item = () => ({ Color: mismatch ? 255 : 0xC0, LineStyle: 1 });
        return p;
      };
      const drawing = "http://schemas.openxmlformats.org/drawingml/2006/main";
      const fill = (bad = false) => ({ namespaceURI: drawing, localName: "solidFill",
        firstElementChild: { localName: "srgbClr", children: [], getAttribute: () => bad ? "FF0000" : "C00000" } });
      const geometry = kind => ({ getAttribute: () => kind, parentElement: {
        children: [fill(mismatch)], getElementsByTagNameNS: () => [{ children: [fill()] }],
      } });
      h.context.DOMParser = class extends h.context.DOMParser {
        parseFromString(xml) {
          const parsed = super.parseFromString(xml);
          const sep = parsed.getElementsByTagNameNS()[0].getElementsByTagNameNS()[0].children[7];
          if (sep) sep.getElementsByTagNameNS = (_, name) => {
            if (style === "vml" && name === "group") {
              const line = { getAttribute: () => "#c00000" };
              return [{ getElementsByTagNameNS: (_, kind) => kind === "line" ? [line, line] : [
                { getAttribute: attr => mismatch && attr === "fillcolor" ? "#f00" : "#C00000" },
              ] }];
            }
            if (style === "drawing" && name === "prstGeom") return [geometry("line"), geometry("line"), geometry("star5")];
            return [];
          };
          return parsed;
        }
      };
      if (mismatch) {
        await assert.rejects(h.submit(), /WPS_LETTERHEAD_READBACK_FAILED/);
        assert.equal(h.events().includes("letterhead.add.completed"), false);
        assert.deepEqual(h.actions, ["start", "insert", "end", "undo"]);
        assert.equal(h.document.WordOpenXML, h.before);
      } else {
        await h.submit();
        const completed = h.logs.find(log => log.event === "letterhead.add.completed");
        assert.equal(completed.details.separator_color_verified, style !== "unknown");
      }
    });
  }
}

test("unconfirmed existing letterhead cannot be replaced", async () => {
  const h = await start({ existing: true });
  await inspect(h);
  await assert.rejects(h.submit({ letterhead: { replace_existing: false } }), /WPS_LETTERHEAD_ALREADY_EXISTS/);
  assert.deepEqual(h.actions, []);
});

test("a same-name edit while dialog is open invalidates its approval before prepare", async () => {
  const h = await start({ existing: true });
  const command = await openRibbon(h);
  h.state.items[3].text = "修改后的版头";
  await assert.rejects(h.submit(command), /WPS_LETTERHEAD_DOCUMENT_CHANGED/);
  assert.deepEqual(h.actions, []);
  assert.equal(h.apiCalls.some(item => item.path === base + "prepare"), false);
});

const preflight = ["switch", "edit", "readonly"];
for (const fault of preflight) {
  test("letterhead preflight refuses " + fault + " before writing", async () => {
    const h = await start({ fault });
    await assert.rejects(h.submit(), /WPS_LETTERHEAD_(?:DOCUMENT_CHANGED|NOT_EDITABLE)/);
    assert.deepEqual(h.actions, []);
    if (fault === "switch") assert.equal(h.application.ActiveDocument.FullName, "C:\\fixtures\\other.docx");
    if (fault === "edit") assert.equal(h.state.items[0].text, "外部新输入");
  });
}
for (const fault of ["partial", "extra", "style", "header", "anchor", "title", "color", "dangling", "default"]) {
  test("letterhead rejects " + fault + " and rolls back only its own insertion", async () => {
    const h = await start({ fault });
    await assert.rejects(h.submit(), /WPS_LETTERHEAD_(?:ADD_FAILED|READBACK_FAILED)/);
    assert.equal(h.runtime.getStateSnapshot().active_request.request_status, "FAIL");
    assert.deepEqual(h.actions, ["start", "insert", "end", "undo"]);
    assert.equal(h.document.WordOpenXML, h.before);
    assert.ok(h.events().includes("letterhead.native.failed"));
  });
}
for (const fault of ["switch-after", "lost-record", "settle", "mixed", "undo-fail"]) {
  test("letterhead marks " + fault + " unknown without claiming recovery", async () => {
    const h = await start({ fault });
    await assert.rejects(h.submit(), /WPS_LETTERHEAD_RECOVERY_REQUIRED/);
    assert.equal(h.actions.filter(v => v === "undo").length, fault === "undo-fail" ? 1 : 0);
    assert.equal(h.document.Application.UndoRecord.IsRecordingCustomRecord, false);
    assert.equal(h.runtime.getStateSnapshot().active_request.request_status, "UNKNOWN");
  });
}
for (const fault of ["start", "nochange"]) {
  test("an exception during " + fault + " closes an owned empty record without undoing prior typing", async () => {
    const h = await start({ fault });
    await assert.rejects(h.submit(), /WPS_LETTERHEAD_ADD_FAILED/);
    assert.equal(h.document.Application.UndoRecord.IsRecordingCustomRecord, false);
    assert.equal(h.actions.includes("undo"), false);
    assert.equal(h.document.WordOpenXML, h.before);
  });
}
