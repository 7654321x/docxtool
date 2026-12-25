/* Sole Host-side writer for the independent single-agency letterhead command.
 * WPS Range.InsertFile(file, bookmark, false, false, false) imports just the
 * Engine-rendered paragraphs. No replacement file, clipboard or selection. */
(function (root) {
  "use strict";

  const changed = "WPS_LETTERHEAD_DOCUMENT_CHANGED";
  const unsupported = "WPS_LETTERHEAD_NATIVE_UNAVAILABLE";
  const mismatch = "WPS_LETTERHEAD_READBACK_FAILED";
  const on = (v) => v === true || v === -1 || v === 1;
  const off = (v) => v === false || v === 0;
  function requireValue(value, code = mismatch) {
    if (!value) throw new Error(code);
  }
  function editable(doc) {
    requireValue(doc && off(doc.ReadOnly) && off(doc.TrackRevisions) && doc.ProtectionType === -1,
      "WPS_LETTERHEAD_NOT_EDITABLE");
  }
  function count(collection) {
    const n = collection?.Count;
    requireValue(Number.isSafeInteger(n) && n >= 0, unsupported);
    return n;
  }
  function range(doc, start, end) {
    const item = doc.Range(start, end);
    requireValue(item && item.Start === start && item.End === end, changed);
    return item;
  }

  // Bind physical paragraphs, including their paragraph marks. Never search
  // for an agency name or a number (which might also occur in the body).
  function prefixEnd(doc, rows, offset = 0, start = 0) {
    let next = start;
    for (let i = 0; i < rows.length; i++) {
      const paragraph = doc.Paragraphs.Item(offset + i + 1).Range;
      const text = paragraph.Text, row = rows[i];
      requireValue(paragraph.Start === next && Number.isSafeInteger(paragraph.End) && paragraph.End > next &&
        (text === row.text + "\r" || (row.star && text === "\x01\r")), changed);
      next = paragraph.End;
    }
    return next;
  }

  function protectedBody(doc, prefix, end) {
    const text = range(doc, end, doc.Content.End).Text;
    requireValue(typeof text === "string", unsupported);
    const result = [text, count(doc.Paragraphs) - prefix, count(doc.Sections)];
    for (let index = 1; index <= doc.Sections.Count; index++) {
      const section = doc.Sections.Item(index);
      const page = section.PageSetup;
      for (const property of ["PageWidth", "PageHeight", "LeftMargin", "RightMargin", "TopMargin", "BottomMargin"]) {
        const value = page[property];
        requireValue(Number.isFinite(value), unsupported);
        result.push(value);
      }
      for (const collection of [section.Headers, section.Footers]) {
        const length = count(collection);
        result.push(length);
        for (let j = 1; j <= length; j++) {
          const item = collection.Item(j);
          requireValue(on(item.Exists) || off(item.Exists), unsupported);
          result.push(on(item.Exists));
          if (on(item.Exists)) result.push(item.Range.Text, item.LinkToPrevious, count(item.Shapes));
        }
      }
    }
    for (const name of ["Comments", "Fields", "Tables", "Hyperlinks", "Footnotes", "Endnotes"]) {
      result.push(count(doc[name]));
    }
    for (const name of ["InlineShapes", "Shapes", "Bookmarks"]) {
      const coll = doc[name], n = count(coll);
      result.push(name);
      for (let i = 1; i <= n; i++) {
        const item = coll.Item(i);
        if (name === "Bookmarks" && item.Name === "_GoBack") continue;
        const anchor = name === "Shapes" ? item.Anchor : item.Range;
        requireValue(Number.isSafeInteger(anchor.Start) && Number.isSafeInteger(anchor.End), unsupported);
        if (anchor.Start < end && anchor.StoryType === 1) continue;
        const base = anchor.StoryType === 1 ? end : 0;
        result.push(anchor.StoryType, anchor.Start - base, anchor.End - base,
          name === "Bookmarks" ? item.Name : item.Type);
      }
    }
    return JSON.stringify(result);
  }

  // Inspect WPS's own package synchronously while our undo record is open.
  // Prefix length is measured twice: physical COM paragraphs above and the
  // first body-level w:p nodes here. Formatting, field/comment anchors, tables
  // and sections in the remaining story must be unchanged. In particular a
  // style imported by InsertFile must not redefine an existing style.
  function packageProof(xml, skip, plan) {
    const pkg = "http://schemas.microsoft.com/office/2006/xmlPackage";
    const w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main";
    requireValue(typeof root.DOMParser === "function" && !/<!DOCTYPE|<!ENTITY/i.test(xml), unsupported);
    const parsed = new root.DOMParser().parseFromString(xml, "application/xml");
    requireValue(!parsed.getElementsByTagName("parsererror").length, unsupported);
    const parts = new Map();
    for (const node of parsed.getElementsByTagNameNS(pkg, "part")) {
      const name = node.getAttributeNS(pkg, "name");
      if (/^\/word\/(?:(?:document|styles|header\d+|footer\d+|comments\w*|footnotes|endnotes|numbering|settings)\.xml|media\/.+|_rels\/.+\.rels)$/.test(name)) {
        requireValue(!parts.has(name), unsupported);
        parts.set(name, node);
      }
    }
    const body = parts.get("/word/document.xml")?.getElementsByTagNameNS(w, "body")[0];
    const styles = parts.get("/word/styles.xml")?.getElementsByTagNameNS(w, "styles")[0];
    requireValue(body && styles && body.children.length > skip, unsupported);
    const children = Array.from(body.children);
    requireValue(children.slice(0, skip).every(node => node.namespaceURI === w && node.localName === "p"), changed);
    const nodes = new Map(children.slice(skip).map((node, i) => ["body:" + i, node]));
    for (const node of styles.children) {
      const id = node.localName === "style" ? "style:" + node.getAttributeNS(w, "styleId") : node.localName;
      requireValue(!nodes.has(id), unsupported);
      nodes.set(id, node);
    }
    parts.delete("/word/document.xml");
    parts.delete("/word/styles.xml");
    for (const [name, node] of parts) {
      if (name.endsWith(".rels")) {
        for (const link of node.getElementsByTagNameNS(
          "http://schemas.openxmlformats.org/package/2006/relationships", "Relationship"
        )) {
          const key = name + ":" + link.getAttribute("Id");
          requireValue(!nodes.has(key), unsupported);
          nodes.set(key, link);
        }
      } else {
        nodes.set(name, node);
      }
    }
    const separatorColorVerified = !plan || plan.separator_style === "straight" ||
      verifyStarColor(children[skip - 1], plan.separator_color ?? 255);
    return { nodes, separatorColorVerified };
  }

  // Check the actual imported star, not the requested color or the mere
  // presence of a shape. An unrecognized WPS encoding is not color proof.
  function verifyStarColor(paragraph, expected) {
    const vml = "urn:schemas-microsoft-com:vml";
    const drawing = "http://schemas.openxmlformats.org/drawingml/2006/main";
    function matches(raw) {
      let rgb = String(raw || "").trim().toLowerCase().replace(/^#/, "");
      if (rgb === "red") rgb = "ff0000";
      if (/^[0-9a-f]{3}$/.test(rgb)) rgb = rgb.replace(/./g, "$&$&");
      if (!/^[0-9a-f]{6}$/.test(rgb)) return false;
      const value = parseInt(rgb, 16);
      requireValue(((value & 255) << 16 | (value & 0xff00) | (value >> 16)) === expected);
      return true;
    }
    const colors = [];
    const groups = paragraph.getElementsByTagNameNS(vml, "group");
    for (const group of groups) {
      for (const line of group.getElementsByTagNameNS(vml, "line")) colors.push(matches(line.getAttribute("strokecolor")));
      for (const star of group.getElementsByTagNameNS(vml, "shape")) {
        colors.push(matches(star.getAttribute("fillcolor")), matches(star.getAttribute("strokecolor")));
      }
    }
    // Only literal, untransformed colors inside line and star geometry can
    // be compared: theme references and tint/alpha effects need a renderer.
    const direct = [];
    for (const geometry of paragraph.getElementsByTagNameNS(drawing, "prstGeom")) {
      const kind = geometry.getAttribute("prst");
      if (!["line", "star5"].includes(kind)) continue;
      const owner = geometry.parentElement;
      const line = owner.getElementsByTagNameNS(drawing, "ln")[0];
      for (const target of kind === "star5" ? [owner, line] : [line]) {
        const fill = target && Array.from(target.children).find(n => n.namespaceURI === drawing && n.localName === "solidFill");
        const rgb = fill?.firstElementChild;
        direct.push(rgb?.localName === "srgbClr" && !rgb.children.length && matches(rgb.getAttribute("val")));
      }
    }
    return (colors.length === 4 && colors.every(Boolean)) || (direct.length === 4 && direct.every(Boolean));
  }

  function verifyPackage(original, proposed) {
    for (const [name, node] of original) {
      requireValue(proposed.has(name) && node.isEqualNode(proposed.get(name)));
    }
    const w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main";
    const added = new Set();
    for (const [name, node] of proposed) {
      if (original.has(name)) continue;
      requireValue(name.startsWith("style:") && [null, "0", "false", "off"].includes(node.getAttributeNS(w, "default")));
      added.add(name.slice(6));
    }
    if (!added.size) return;
    // Defining a formerly dangling reference also changes the effective
    // format, even if no glyph or paragraph binding in the body was edited.
    const refs = new Set(["pStyle", "rStyle", "tblStyle", "basedOn", "link", "next", "numStyleLink", "styleLink"]);
    for (const node of original.values()) {
      for (const child of node.getElementsByTagNameNS(w, "*")) {
        if (refs.has(child.localName)) requireValue(!added.has(child.getAttributeNS(w, "val")));
      }
    }
  }

  function verifyAppearance(doc, plan) {
    const mark = doc.Paragraphs.Item(plan.mark_index + 1).Range;
    const font = range(doc, mark.Start, mark.End - 1).Font;
    requireValue(font.Color === (plan.mark_color ?? 255));
    if (!plan.font_runs) {
      requireValue(font.Size === plan.mark_size_pt); // Prior Control: one uniform mark.
    } else {
      // A mixed mark can legitimately report wdUndefined for the full Range.
      // Verify the precise UTF-16 ranges emitted by the shared Engine instead.
      for (const run of plan.font_runs) {
        const p = doc.Paragraphs.Item(run.index + 1).Range;
        const actual = range(doc, p.Start + run.start, p.Start + run.end).Font;
        requireValue(actual.Size === run.size_pt &&
          (run.western ? actual.NameAscii : actual.NameFarEast) === run.font);
      }
    }
    const separator = doc.Paragraphs.Item(plan.paragraphs.length).Range;
    if (plan.separator_style === "straight") {
      const bottom = separator.Borders.Item(-3); // wdBorderBottom
      requireValue(bottom.Color === (plan.separator_color ?? 255) && bottom.LineStyle === 1);
    } else {
      const star = count(separator.InlineShapes) > 0 || Array.from(
        { length: count(doc.Shapes) }, (_, i) => doc.Shapes.Item(i + 1).Anchor
      ).some((a) => a.StoryType === 1 && a.Start >= separator.Start && a.Start < separator.End);
      requireValue(star);
    }
  }

  function apply({ document: doc, plan, confirmed, assertCurrent, readXml, original, sameSnapshot, trace }) {
    assertCurrent();
    editable(doc);
    requireValue(Array.isArray(plan?.previous) && Array.isArray(plan.paragraphs) &&
      plan.paragraphs.length > 0 && plan.paragraphs.length <= 32 && plan.previous.length <= 32 &&
      Number.isInteger(plan.mark_index) && plan.mark_index >= 0 && plan.mark_index < plan.paragraphs.length &&
      ["straight", "star"].includes(plan.separator_style) &&
      /^WpsHead[a-f0-9]{32}$/.test(plan.bookmark) && typeof plan.fragment_path === "string" &&
      /^(?:[a-z]:[\\\/]|\/)(?:[^\\\/]+[\\\/])*wps-head-[\w-]+[\\\/]letterhead\.docx$/i.test(plan.fragment_path), unsupported);
    if (plan.font_runs !== undefined) {
      requireValue(Array.isArray(plan.font_runs) && plan.font_runs.some(r => r.index === plan.mark_index) &&
        plan.font_runs.every(r => Number.isInteger(r.index) && r.index >= 0 && r.index < plan.paragraphs.length &&
          Number.isInteger(r.start) && Number.isInteger(r.end) && r.start >= 0 && r.start < r.end &&
          r.end <= plan.paragraphs[r.index].text.length && Number.isFinite(r.size_pt) &&
          typeof r.font === "string" && !!r.font && typeof r.western === "boolean"), unsupported);
    }
    requireValue(confirmed === (plan.previous.length > 0), "WPS_LETTERHEAD_ALREADY_EXISTS");
    const record = doc.Application?.UndoRecord;
    requireValue(record && off(record.IsRecordingCustomRecord) && Number(record.CustomRecordLevel) === 0 &&
      typeof record.StartCustomRecord === "function" && typeof record.EndCustomRecord === "function" &&
      typeof doc.Range === "function" && typeof doc.Undo === "function" && doc.Content.Start === 0 &&
      count(doc.Paragraphs) > plan.previous.length, unsupported);
    const oldEnd = prefixEnd(doc, plan.previous);
    const before = protectedBody(doc, plan.previous.length, oldEnd);
    const baseline = packageProof(original, plan.previous.length).nodes;
    const start = range(doc, 0, 0);
    requireValue(typeof start.InsertFile === "function" && (!oldEnd ||
      typeof range(doc, 0, oldEnd).Delete === "function"), unsupported);
    const label = oldEnd ? "替换版头" : "添加版头";
    const owns = () => on(record.IsRecordingCustomRecord) &&
      Number(record.CustomRecordLevel) === 1 && record.CustomRecordName === label;
    const closed = () => off(record.IsRecordingCustomRecord) && Number(record.CustomRecordLevel) === 0;
    const contentBefore = doc.Content.Text;
    const originallySaved = doc.Saved;
    requireValue(typeof contentBefore === "string" && sameSnapshot(original, readXml()), changed);
    assertCurrent();
    let started = false, attempted = false, ended = false;
    // No promise, timer, HTTP request, user dialog or yield inside this record.
    try {
      started = true;
      record.StartCustomRecord(label);
      requireValue(owns(), unsupported);
      assertCurrent();
      trace("insert");
      attempted = true;
      start.InsertFile(plan.fragment_path, plan.bookmark, false, false, false);
      assertCurrent();
      requireValue(owns());
      const insertedEnd = prefixEnd(doc, plan.paragraphs);
      // An unrecognized/missing bookmark must never let WPS delete the old
      // header. Prove that the *entire* old story is still present first.
      requireValue(range(doc, insertedEnd, doc.Content.End).Text === contentBefore);
      if (oldEnd) {
        const displacedEnd = prefixEnd(doc, plan.previous, plan.paragraphs.length, insertedEnd);
        requireValue(displacedEnd - insertedEnd === oldEnd);
        assertCurrent();
        trace("replace");
        range(doc, insertedEnd, displacedEnd).Delete();
      }
      assertCurrent();
      trace("readback");
      const end = prefixEnd(doc, plan.paragraphs);
      requireValue(end === insertedEnd && protectedBody(doc, plan.paragraphs.length, end) === before);
      verifyAppearance(doc, plan);
      const verifiedXml = readXml();
      let proof = packageProof(verifiedXml, plan.paragraphs.length, plan);
      verifyPackage(baseline, proof.nodes);
      requireValue(owns());
      assertCurrent();
      record.EndCustomRecord();
      ended = true;
      requireValue(closed());
      assertCurrent();
      requireValue(prefixEnd(doc, plan.paragraphs) === end && protectedBody(doc, plan.paragraphs.length, end) === before);
      verifyAppearance(doc, plan);
      const finalXml = readXml();
      if (!sameSnapshot(finalXml, verifiedXml)) {
        proof = packageProof(finalXml, plan.paragraphs.length, plan);
        verifyPackage(baseline, proof.nodes);
      }
      return { paragraph_count: plan.paragraphs.length, replaced: Boolean(oldEnd), verified: true,
        separator_color_verified: proof.separatorColorVerified };
    } catch (cause) {
      const error = new Error(/^WPS_/.test(cause?.message) ? cause.message : "WPS_LETTERHEAD_ADD_FAILED",
        { cause });
      try {
        let safelyEnded = false;
        if (started && !ended && !closed()) {
          // Closing our own application-level record is not an Undo. Seal it
          // even if WPS switched windows; never undo in the new window.
          requireValue(owns(), unsupported);
          record.EndCustomRecord();
          requireValue(closed(), unsupported);
          safelyEnded = true;
        }
        if (attempted) {
          assertCurrent();
          if (!sameSnapshot(original, readXml())) {
            // Never issue a blind Undo on import failure: an empty record can
            // expose a user's preceding edit as the next undoable action.
            const visible = doc.Content.Text;
            const text = plan.paragraphs.map(p => p.text + "\r").join("");
            const body = JSON.parse(before)[0];
            const imported = visible.replace(/\x01/g, "");
            const owned = [contentBefore, body].some(suffix => {
              const originalSuffix = suffix.replace(/\x01/g, "");
              return imported === text + originalSuffix || imported === text + "\r" + originalSuffix;
            });
            requireValue(safelyEnded && owned && visible !== contentBefore && closed());
            trace("rollback");
            requireValue(on(doc.Undo(1)));
            assertCurrent();
            requireValue(sameSnapshot(original, readXml()) && doc.Saved === originallySaved);
            error.rolledBack = true;
          }
        }
      } catch (recovery) {
        const unknown = new Error("WPS_LETTERHEAD_RECOVERY_REQUIRED", { cause: error });
        unknown.nativeUnknown = true;
        unknown.recoveryCause = recovery;
        throw unknown;
      }
      throw error;
    }
  }

  root.DocxToolNativeLetterhead = Object.freeze({ apply, editable });
})(typeof window === "object" ? window : globalThis);
