/* WPS Host owner: apply an existing Engine plan to an already-bound live document.
 * No recognition, format defaults, package replacement, file access or automatic retry.
 */
(function () {
  "use strict";

  // Allowed COM setters, in dependency order. Never interpret a plan key as an arbitrary COM method.
  const FIELDS = {
    section: "Orientation PageWidth PageHeight TopMargin BottomMargin LeftMargin RightMargin HeaderDistance FooterDistance Gutter LayoutMode CharsLine LinesPage",
    paragraph: "Alignment LeftIndent RightIndent FirstLineIndent CharacterUnitLeftIndent CharacterUnitRightIndent CharacterUnitFirstLineIndent SpaceBeforeAuto SpaceAfterAuto SpaceBefore SpaceAfter LineUnitBefore LineUnitAfter LineSpacingRule LineSpacing KeepTogether KeepWithNext PageBreakBefore WidowControl NoSpaceBetweenParagraphsOfSameStyle DisableLineHeightGrid OutlineLevel FarEastLineBreakControl HangingPunctuation WordWrap",
    font: "NameFarEast NameAscii NameOther NameBi Size SizeBi Bold BoldBi Italic ItalicBi Color Spacing Underline Superscript Subscript",
    locale: "LanguageIDFarEast",
    gallery: "Priority QuickStyle Visibility UnhideWhenUsed",
    table: "PreferredWidthType PreferredWidth TopPadding LeftPadding BottomPadding RightPadding HeadingFormat Alignment Bold FarEastLineBreakControl HangingPunctuation",
  };
  Object.keys(FIELDS).forEach((group) => { FIELDS[group] = FIELDS[group].split(" "); });
  const BOOLEAN = new Set(("SpaceBeforeAuto SpaceAfterAuto KeepTogether KeepWithNext PageBreakBefore WidowControl " +
    "FarEastLineBreakControl HangingPunctuation WordWrap " +
    "NoSpaceBetweenParagraphsOfSameStyle DisableLineHeightGrid Bold BoldBi Italic ItalicBi Superscript Subscript QuickStyle Visibility UnhideWhenUsed HeadingFormat").split(" "));
  const NAMES = new Set(["NameFarEast", "NameAscii", "NameOther", "NameBi"]);
  // Ordinary section setters may only read these values. A separately bound
  // text-grid operation restores the independent drawing grid before saving.
  const SECTION_GRID = new Set(["LayoutMode", "CharsLine", "LinesPage"]);
  const BUILTIN = Object.freeze({ Normal: -1, Heading1: -2, Heading2: -3, Heading3: -4, Heading4: -5 });
  const hex = (v) => typeof v === "string" && /^[a-f0-9]{64}$/.test(v);
  const uint = (v) => Number.isSafeInteger(v) && v >= 0;
  const record = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
  const own = (o, k) => Object.prototype.hasOwnProperty.call(o, k);
  const on = (v) => v === true || v === -1 || v === 1;
  const off = (v) => v === false || v === 0;
  class NativeIssue extends Error {}
  const fail = (code, evidence) => {
    const error = new NativeIssue(code);
    error.evidence = evidence;
    throw error;
  };
  const demand = (condition, code, evidence) => { if (!condition) fail(code, evidence); };
  const invalid = () => fail("WPS_NATIVE_PLAN_INVALID");
  const known = (value, names) => record(value) && Object.keys(value).every((key) => names.includes(key));
  function validValue(key, value) {
    if (BOOLEAN.has(key)) return on(value) || off(value);
    if (NAMES.has(key)) return typeof value === "string" && value.length > 0;
    return typeof value === "number" && Number.isFinite(value) && Math.abs(value) !== 9999999;
  }
  function same(key, a, b) {
    if (!validValue(key, a) || !validValue(key, b)) return false;
    if (BOOLEAN.has(key)) return on(a) === on(b);
    return NAMES.has(key) ? a === b : Math.abs(a - b) <= 0.0001;
  }
  function propertyEvidence(group, key, action, expected, actual) {
    const evidence = { property_group: group, property_name: key, property_action: action };
    // Text from the COM host (including font names) is never diagnostic data.
    if (!NAMES.has(key)) {
      if (validValue(key, expected)) evidence.expected_value = expected;
      if (validValue(key, actual)) evidence.actual_value = actual;
    }
    evidence.actual_state = validValue(key, actual) ? "valid" : "unavailable";
    return evidence;
  }
  function keys(group, values) {
    if (!record(values) || Object.keys(values).some((key) => !FIELDS[group].includes(key) || !validValue(key, values[key]))) invalid();
    return FIELDS[group].filter((key) => own(values, key));
  }
  function collectionCount(coll) {
    const count = coll?.Count;
    demand(uint(count) && typeof coll.Item === "function", "WPS_NATIVE_COLLECTION_UNAVAILABLE");
    return count;
  }
  function item(coll, index, boundCount) {
    demand(uint(index) && index < (boundCount ?? collectionCount(coll)), "WPS_NATIVE_POSITION_INVALID");
    const result = coll.Item(index + 1);
    demand(result, "WPS_NATIVE_POSITION_INVALID");
    return result;
  }
  function rawText(range) {
    const text = range?.Text;
    demand(typeof text === "string", "WPS_NATIVE_RANGE_UNAVAILABLE");
    return text.replace(/\r\f$|\r\x07$|\x07$|\r$/, "");
  }
  function utf16Boundary(text, offset) {
    return uint(offset) && offset <= text.length && !(
      offset > 0 && offset < text.length && /[\uD800-\uDBFF]/.test(text[offset - 1]) && /[\uDC00-\uDFFF]/.test(text[offset])
    );
  }
  let graphemeSegmenter;
  function validateFontBoundaries(text, ranges, location) {
    const Segmenter = typeof Intl === "object" && Intl ? Intl.Segmenter : null;
    demand(typeof Segmenter === "function", "WPS_NATIVE_PROPERTY_UNAVAILABLE", {
      property_name: "Intl.Segmenter", property_action: "grapheme_segmentation"
    });
    if (!graphemeSegmenter) {
      try { graphemeSegmenter = new Segmenter("und", { granularity: "grapheme" }); }
      catch (_) { fail("WPS_NATIVE_PROPERTY_UNAVAILABLE", { property_name: "Intl.Segmenter", property_action: "grapheme_segmentation" }); }
    }
    let boundary = 0, index = 0;
    for (const { index: start, segment } of graphemeSegmenter.segment(text)) {
      const end = start + segment.length, target = ranges[boundary].end;
      if (end > target) fail("WPS_NATIVE_PLAN_INVALID", {
        ...location, property_action: "grapheme_run_conflict", grapheme_index: index,
        grapheme_start_utf16: start, grapheme_end_utf16: end
      });
      // Stop after the last interior boundary. Uniform paragraphs need no segmentation.
      if (end === target && ++boundary === ranges.length - 1) return;
      index++;
    }
    fail("WPS_NATIVE_PLAN_INVALID", { property_action: "grapheme_coverage" });
  }
  function boundedRange(doc, start, end, text) {
    const r = doc.Range(start, end);
    demand(r && r.Start === start && r.End === end && r.Text === text, "WPS_NATIVE_RUN_POSITION_CHANGED");
    return r;
  }
  // A bridge may support individual ranges only. A returned range with
  // different bounds or text is a document change, never a fallback signal.
  function aggregateRange(doc, start, end, text) {
    let range, matches;
    try {
      range = doc.Range(start, end);
      if (!range) return null;
      matches = range.Start === start && range.End === end && range.Text === text;
    } catch (_) { return null; }
    demand(matches, "WPS_NATIVE_RUN_POSITION_CHANGED");
    return range;
  }
  function liveXml(doc) {
    const value = doc.WordOpenXML;
    demand(typeof value === "string" && value.length > 0, "WPS_NATIVE_SNAPSHOT_UNAVAILABLE");
    return value;
  }
  function normalizeTrialSnapshot(xml) {
    // Opt-in only for the configured isolated sample. Do not modify the live
    // document, rebind to a new hash, or ignore other OOXML/asset changes.
    const pkg = "http://schemas.microsoft.com/office/2006/xmlPackage";
    const w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main";
    if (typeof DOMParser !== "function" || typeof XMLSerializer !== "function" || /<!DOCTYPE|<!ENTITY/i.test(xml)) return xml;
    const parsed = new DOMParser().parseFromString(xml, "application/xml");
    const root = parsed.documentElement;
    if (!root || root.namespaceURI !== pkg || root.localName !== "package" ||
        parsed.getElementsByTagName("parsererror").length) return xml;
    const children = (parent, ns, name) => Array.from(parent.children).filter(
      (child) => child.namespaceURI === ns && child.localName === name
    );
    const parts = children(root, pkg, "part").filter((part) => part.getAttributeNS(pkg, "name") === "/word/document.xml");
    if (parts.length !== 1) return xml;
    const mains = children(parts[0], pkg, "xmlData");
    if (mains.length !== 1 || mains[0].children.length !== 1 ||
        children(mains[0], w, "document").length !== 1) return xml;
    const plain = (element) => Array.from(element.childNodes).every(
      (n) => n.nodeType === 1 || n.nodeType === 3 && !n.nodeValue.trim()
    );
    const edges = (margin) => {
      if (!margin || margin.attributes.length || !plain(margin) || margin.children.length !== 4) return null;
      const values = ["top", "left", "bottom", "right"].map((edge) => {
        const sides = children(margin, w, edge);
        if (sides.length !== 1) return null;
        const side = sides[0], value = side.getAttributeNS(w, "w");
        return side.attributes.length === 2 && !side.children.length && plain(side) &&
          side.getAttributeNS(w, "type") === "dxa" && /^[0-9]+$/.test(value ?? "") ? value : null;
      });
      return values.includes(null) ? null : values.join(":");
    };
    for (const table of mains[0].getElementsByTagNameNS(w, "tbl")) {
      const props = children(table, w, "tblPr");
      if (props.length !== 1) continue;
      const margins = children(props[0], w, "tblCellMar");
      const expected = margins.length === 1 ? edges(margins[0]) : null;
      if (expected === null) continue;
      for (const row of children(table, w, "tr")) {
        const exceptions = children(row, w, "tblPrEx");
        if (exceptions.length !== 1) continue;
        const exception = exceptions[0];
        if (exception.attributes.length || !plain(exception)) continue;
        const overrides = children(exception, w, "tblCellMar");
        if (overrides.length !== 1 || edges(overrides[0]) !== expected) continue;
        if (exception.children.length === 1) row.removeChild(exception);
        else if (exception.children.length === 2 && exception.children[1] === overrides[0] &&
            exception.children[0].namespaceURI === w && exception.children[0].localName === "tblBorders") {
          exception.removeChild(overrides[0]);
        }
      }
    }
    return new XMLSerializer().serializeToString(parsed);
  }
  // WPS may add/drop an exactly inherited table-row margin when reading
  // WordOpenXML. Compare the untouched bytes of every other part/byte.
  // Deliberately recognize only WPS's compact, prefix-stable four-side form;
  // unknown XML, true overrides and all other changes remain significant.
  function stableRowMargins(xml) {
    const marker = '<pkg:part pkg:name="/word/document.xml"';
    const at = xml.indexOf(marker), end = xml.indexOf("</pkg:part>", at);
    if (at < 0 || end < at || xml.indexOf(marker, at + 1) !== -1) return xml;
    const body = xml.slice(at, end + 11);
    const ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"';
    if (!body.includes("<w:tblPrEx>") || !body.includes(ns) || /<!|<\?/.test(body) ||
        [...body.matchAll(/\bxmlns:w\s*=\s*(?:"[^"]*"|'[^']*')/g)].some((m) => m[0] !== ns)) return xml;
    // All tokens are host-produced XML. Refuse an unrecognized markup token
    // rather than guessing its nesting; no rewriting, parsing or hashing on
    // the overwhelmingly common exact-equality fast path.
    const tags = /<(\/?)([A-Za-z_][\w.:-]*)(?:\s+(?:[^'"<>]|"[^"]*"|'[^']*')*?)?(\/?)>/g;
    const edge = (name) => '<w:' + name + ' w:w="\\d+" w:type="dxa"\\/>';
    const marginShape = new RegExp("^<w:tblCellMar>" + ["top","left","bottom","right"].map(edge).join("") +
      "<\\/w:tblCellMar>$");
    const stack = [], drops = [];
    let last = 0;
    for (const m of body.matchAll(tags)) {
      if (body.slice(last, m.index).includes("<")) return xml;
      last = m.index + m[0].length;
      const [, slash, name, empty] = m;
      if (!slash) {
        const parent = stack[stack.length - 1];
        const element = {name, start:m.index, parent, end:empty ? last : 0};
        if (name === "w:tbl") { element.props=0; element.margins=0; element.rows=[]; }
        if (name === "w:tblPr" && parent?.name === "w:tbl") parent.props++;
        if (name === "w:tblCellMar" && parent?.name === "w:tblPr" && parent.parent?.name === "w:tbl") parent.parent.margins++;
        if (name === "w:tr" && parent?.name === "w:tbl") { element.exceptions=[]; parent.rows.push(element); }
        if (name === "w:tblPrEx" && parent?.exceptions) { element.children=[]; parent.exceptions.push(element); }
        if (parent?.children) parent.children.push(element);
        if (!empty) stack.push(element);
      } else {
        const element = stack.pop(), parent = element?.parent;
        if (element?.name !== name) return xml;
        element.end = last;
        if (name === "w:tblCellMar" && parent?.name === "w:tblPr" && parent.parent?.name === "w:tbl") {
          const raw=body.slice(element.start,last);
          if (marginShape.test(raw)) parent.parent.margin=raw;
        }
        if (name === "w:tbl" && element.margin && element.props === 1 && element.margins === 1) {
          for (const row of element.rows) if (row.exceptions.length === 1) {
            const exception=row.exceptions[0];
            const [first, second] = exception.children;
            if (!first || body.slice(exception.start, first.start) !== "<w:tblPrEx>") continue;
            const margin=exception.children.length === 1 ? first :
              exception.children.length === 2 && first.name === "w:tblBorders" && first.end === second.start ? second : null;
            if (!margin || margin.name !== "w:tblCellMar" || body.slice(margin.start, margin.end) !== element.margin ||
                body.slice(margin.end, exception.end) !== "</w:tblPrEx>") continue;
            // When WPS keeps an existing row border, compare its exact bytes;
            // remove just the redundant four-side margin, not its owner.
            drops.push(margin === first ? [at+exception.start, at+exception.end] : [at+margin.start, at+margin.end]);
          }
        }
      }
    }
    if (stack.length || !drops.length || body.slice(last).includes("<")) return xml;
    let cursor=0, pieces=[];
    for (const [a,b] of drops.sort((x,y)=>x[0]-y[0])) { pieces.push(xml.slice(cursor,a)); cursor=b; }
    pieces.push(xml.slice(cursor)); return pieces.join("");
  }
  function sameSnapshot(a, b) {
    return a === b || typeof a === "string" && typeof b === "string" &&
      (a.includes("<w:tblPrEx>") || b.includes("<w:tblPrEx>")) && stableRowMargins(a) === stableRowMargins(b);
  }
  function editable(doc, saveToDisk = true) {
    demand(doc && (!saveToDisk || typeof doc.Save === "function") && typeof doc.Range === "function" &&
      typeof doc.FullName === "string" && doc.FullName && (on(doc.Saved) || off(doc.Saved)) &&
      off(doc.ReadOnly) && doc.ProtectionType === -1 && off(doc.TrackRevisions), "WPS_NATIVE_DOCUMENT_NOT_EDITABLE");
  }
  function rangeSig(range, projection, isContent = false) {
    const start = range?.Start, end = range?.End, text = range?.Text;
    demand(uint(start) && uint(end) && end >= start && typeof text === "string",
      "WPS_NATIVE_ANCHOR_UNAVAILABLE");
    return projection ? projection(range, start, end, text, isContent) : [start, end, text];
  }
  // A property set must not move/destroy a Word object or replace text. These are transient,
  // in-memory comparisons of the bound document, never diagnostics/transport data.
  function protectedState(doc, pageBoxes, preserveObjects, structuralProjection) {
    const signature = structuralProjection?.projectedRange;
    const sig = [rangeSig(doc.Content, signature, true), structuralProjection?.expectedCount ?? collectionCount(doc.Paragraphs),
      collectionCount(doc.Sections)];
    for (const [name, rangeKeys, detail] of [
      ["Tables", ["Range"]], ["Comments", ["Scope", "Range"]], ["Footnotes", ["Reference", "Range"]],
      ["Endnotes", ["Reference", "Range"]], ["Fields", ["Code", "Result"], ["Type"]],
      ["Bookmarks", ["Range"], ["Name"]], ["Hyperlinks", ["Range"], ["Address", "SubAddress"]],
      ["InlineShapes", ["Range"], ["Type"]], ["Shapes", ["Anchor"], ["Type"]],
    ]) {
      const coll = doc[name], count = collectionCount(coll);
      sig.push(name);
      let retained = 0;
      for (let n = 0; n < count; n++) {
        const obj = item(coll, n);
        if (pageBoxes && name === "Shapes" && pageBoxes.ownsShape(obj)) continue;
        if (pageBoxes && name === "Bookmarks" && pageBoxes.ownsMarker(obj)) continue;
        if (name === "Bookmarks" && obj.Name === "_GoBack") {
          const location = obj.Range;
          if (location.Start === location.End && location.Text === "") continue;
        }
        retained++;
        for (const key of rangeKeys) sig.push(rangeSig(obj[key], signature));
        for (const key of detail || []) {
          const val = obj[key];
          demand(val === null || ["string", "number"].includes(typeof val), "WPS_NATIVE_ANCHOR_UNAVAILABLE");
          sig.push(val);
        }
      }
      sig.push(retained);
    }
    // Accessing a virtual WPS HeaderFooter.Range can create an empty part
    // or refresh a PAGE cache before writing. Protected-object plans already
    // require full Flat OPC verification, including every linked story.
    if (pageBoxes || preserveObjects) return JSON.stringify(sig);
    // Main-story formatting never owns a header/footer or its links/contents.
    for (let s = 0; s < doc.Sections.Count; s++) {
      const section = item(doc.Sections, s);
      for (const key of ["Headers", "Footers"]) {
        const coll = section[key], n = collectionCount(coll);
        sig.push(key, n);
        for (let i = 0; i < n; i++) {
          const hf = item(coll, i);
          demand(on(hf.Exists) || off(hf.Exists), "WPS_NATIVE_ANCHOR_UNAVAILABLE");
          sig.push(on(hf.Exists));
          if (on(hf.Exists)) {
            demand(on(hf.LinkToPrevious) || off(hf.LinkToPrevious), "WPS_NATIVE_ANCHOR_UNAVAILABLE");
            sig.push(on(hf.LinkToPrevious), rangeSig(hf.Range), collectionCount(hf.Shapes));
          }
        }
      }
    }
    return JSON.stringify(sig);
  }
  function styleData(doc, ref) {
    const style = typeof ref === "string" || typeof ref === "number" ? doc.Styles.Item(ref) : ref;
    const name = style?.NameLocal, builtin = style?.BuiltIn;
    demand(typeof name === "string" && name && (on(builtin) || off(builtin)),
      "WPS_NATIVE_STYLE_UNAVAILABLE");
    return { style, name, builtin: on(builtin) };
  }
  function resolveStyle(doc, id, name) {
    const styles = doc.Styles;
    demand(typeof id === "string" && id && styles && typeof styles.Item === "function", "WPS_NATIVE_STYLE_UNAVAILABLE");
    const builtin = own(BUILTIN, id);
    demand(builtin || (typeof name === "string" && name), "WPS_NATIVE_STYLE_UNAVAILABLE");
    // WPS assigns its own serialized style ID. Object lookup uses the
    // exact display name or the standard built-in constant, not that ID.
    let data;
    try { data = styleData(doc, styles.Item(builtin ? BUILTIN[id] : name)); }
    catch (_) { fail("WPS_NATIVE_STYLE_UNAVAILABLE"); }
    demand(data.builtin === builtin && (builtin || data.name === name), "WPS_NATIVE_STYLE_IDENTITY_INVALID");
    return data;
  }
  function fieldOps(ops, target, group, values, location = {}, captured, bind, fontReadback, commandOnly = false) {
    for (const key of keys(group, values)) {
      const describe = (action, actual, expected = values[key]) => ({
        ...location, ...propertyEvidence(group, key, action, expected, actual)
      });
      let original;
      if (!commandOnly) {
        try { original = captured && own(captured, key) ? captured[key] : target && target[key]; }
        catch (_) { fail("WPS_NATIVE_PROPERTY_UNAVAILABLE", describe("read_original")); }
        if (!validValue(key, original)) fail("WPS_NATIVE_PROPERTY_UNAVAILABLE", describe("read_original", original));
      }
      if (group === "section" && SECTION_GRID.has(key)) {
        if (!same(key, original, values[key])) fail("WPS_NATIVE_PLAN_SECTION_GRID_UNSUPPORTED", describe("check_existing_grid", original));
        ops.push({ read: () => target[key], same: (a, b) => same(key, a, b), value: values[key], original, describe });
        continue;
      }
      // Some native bridges expose ordinary JS descriptors, others a late-bound COM dispatch.
      // Reject an explicitly read-only field in preflight; actual dispatch failures are also journalled.
      const descriptor = commandOnly && !target ? null : Object.getOwnPropertyDescriptor(target, key);
      demand(!descriptor || (own(descriptor, "value") ? descriptor.writable : typeof descriptor.set === "function")
        || same(key, original, values[key]), "WPS_NATIVE_PROPERTY_UNAVAILABLE", describe("property_read_only", original));
      ops.push({ group, key, commandOnly, fontStart: group === "font" ? location.property_range_start : undefined,
        ...(fontReadback && FIELDS.font.includes(key) ? { fontReadback } : {}),
        read: (cursor) => {
          if (!cursor || !bind || group !== "paragraph") return (bind ? bind() : target)[key];
          // Share only adjacent read-only lookups. A setter can invalidate the proxy.
          if (cursor.bind !== bind || !cursor.format) { cursor.format = bind(cursor.fresh); cursor.bind = bind; }
          return cursor.format[key];
        },
        set: (v, cursor) => {
          // A paired before-set read already resolved this exact live bag.
          // Reuse only for this setter, never across a mutating dispatch.
          const paired = group === "paragraph" && bind && cursor?.bind === bind && cursor.format;
          (paired ? cursor.format : bind ? bind() : target)[key] = v;
        },
        same: (a, b) => same(key, a, b), value: values[key], original, describe });
    }
    // Do not retain thousands of live WPS Font proxies through the entire transaction.
    if (bind) target = null;
  }
  // The Engine owns alignment/content decisions. Bind only authorized top-level
  // table and cell properties; never send text or end-of-cell marks to a setter.
  async function tableOps(doc, tables, ops, hashText, slice) {
    if (!Array.isArray(tables) || !tables.length) invalid();
    let lastTable = -1, lastHost = -1, lastEnd = -1;
    for (const spec of tables) {
      if (!known(spec, ["table_index", "width_pct", "padding_pt", "header_repeat", "paragraphs"]) ||
          !uint(spec.table_index) || spec.table_index <= lastTable || Object.keys(spec).length < 2) invalid();
      lastTable = spec.table_index;
      const table = item(doc.Tables, lastTable), tableRange = table.Range;
      const location = {property_origin: "native_table", table_index: lastTable};
      demand((table.NestingLevel === undefined || table.NestingLevel === 1) &&
        (tableRange.StoryType === undefined || tableRange.StoryType === 1), "WPS_NATIVE_PROTECTED_RANGE", location);
      const values = {};
      if (own(spec, "width_pct")) {
        if (!Number.isFinite(spec.width_pct) || spec.width_pct < 10 || spec.width_pct > 100) invalid();
        values.PreferredWidthType = doc.Application?.Enum?.wdPreferredWidthPercent ?? 2;
        values.PreferredWidth = spec.width_pct;
      }
      if (own(spec, "padding_pt")) {
        const sides = ["top", "left", "bottom", "right"];
        if (!known(spec.padding_pt, sides)) invalid();
        for (const side of sides) {
          const pt = spec.padding_pt[side];
          if (!Number.isFinite(pt) || pt < 0 || pt > 28.35) invalid();
          values[side[0].toUpperCase() + side.slice(1) + "Padding"] = pt;
        }
      }
      fieldOps(ops, table, "table", values, location);
      if (own(spec, "header_repeat")) {
        if (spec.header_repeat !== true) invalid();
        fieldOps(ops, item(table.Rows, 0), "table", {HeadingFormat: true}, {...location, row_index: 0});
      }
      if (!own(spec, "paragraphs")) continue;
      if (!Array.isArray(spec.paragraphs) || !spec.paragraphs.length) invalid();
      for (const p of spec.paragraphs) {
        if (!known(p, ["row_index", "cell_index", "paragraph_index", "host_paragraph_index", "range_start",
          "range_end", "text_length_utf16", "text_sha256", "alignment", "bold", "far_east_line_break", "hanging_punctuation"]) ||
          ![p.row_index,p.cell_index,p.paragraph_index,p.host_paragraph_index,p.range_start,p.range_end,
            p.text_length_utf16].every(uint) || !hex(p.text_sha256) ||
          p.host_paragraph_index <= lastHost || p.range_start < lastEnd ||
          !["alignment","bold","far_east_line_break","hanging_punctuation"].some(key=>own(p,key)) ||
          (own(p, "far_east_line_break") && typeof p.far_east_line_break !== "boolean") ||
          (own(p, "hanging_punctuation") && typeof p.hanging_punctuation !== "boolean") ||
          (own(p,"alignment") && ![0,1,2].includes(p.alignment)) ||
          (own(p,"bold") && (p.row_index !== 0 || p.bold !== true || !p.text_length_utf16))) invalid();
        lastHost = p.host_paragraph_index; lastEnd = p.range_end;
        const at = {...location, row_index:p.row_index, cell_index:p.cell_index, host_paragraph_index:lastHost};
        const cell = item(item(table.Rows, p.row_index).Cells, p.cell_index).Range;
        const local = item(cell.Paragraphs, p.paragraph_index).Range;
        const range = item(doc.Paragraphs, lastHost).Range, raw = rawText(range);
        demand(tableRange.Start <= cell.Start && cell.End <= tableRange.End && cell.Start <= range.Start &&
          range.End <= cell.End && range.Start === p.range_start && range.End === p.range_end &&
          range.Start === local.Start && range.End === local.End && range.Text === local.Text &&
          (range.StoryType === undefined || range.StoryType === 1) && range.Tables?.Count === 1 &&
          raw.length === p.text_length_utf16 && range.Start + raw.length <= range.End &&
          await hashText(raw) === p.text_sha256, "WPS_NATIVE_PROTECTED_RANGE", {...at, property_action:"cell_binding"});
        const format = {};
        if (own(p, "alignment")) format.Alignment = p.alignment;
        if (own(p, "far_east_line_break")) format.FarEastLineBreakControl = p.far_east_line_break;
        if (own(p, "hanging_punctuation")) format.HangingPunctuation = p.hanging_punctuation;
        if (Object.keys(format).length) fieldOps(ops, range.ParagraphFormat, "table", format, at);
        if (p.bold) {
          const font = boundedRange(doc, p.range_start, p.range_start + raw.length, raw).Font;
          fieldOps(ops, font, "table", {Bold: true}, at);
        }
        if (slice) {
          const pending = slice(lastHost, ops.length);
          if (pending) await pending;
        }
      }
    }
  }

  function bindingOp(ops, doc, p, target, commandOnly = false) {
    if (commandOnly) {
      // Plain rows have already been bound to the authentic text range.
      // No old style needed: the same UndoRecord + original XML own rollback.
      ops.push({ binding:true, commandOnly:true, get value(){ return target.style; },
        read:() => styleData(doc,p.Style),
        set(v){p.Style=v;this.rebound=true;},
        same(a,b){return !!a&&!!b&&a.name===b.NameLocal&&a.builtin===on(b.BuiltIn);} });
      return;
    }
    const initial = styleData(doc, p.Style);
    // Keep the actual style for restoration, but compare against its captured
    // identity. Reading a live proxy twice can mask an intervening rename.
    ops.push({ binding: true, original: initial.style, get value() { return target.style; },
      read: () => styleData(doc, p.Style),
      set(v) { p.Style = v; this.rebound = true; },
      same: (a, b) => {
        const actual = a === initial.style ? initial : a;
        if (b === initial.style) return actual.name === initial.name && actual.builtin === initial.builtin;
        return actual.name === b.NameLocal && actual.builtin === on(b.BuiltIn);
      } });
  }
  function fontPhysicalRange(cursor, doc, start, text) {
    const end = start + text.length;
    if (!cursor || !cursor.reuseRange || !SIMPLE_FONT_TEXT.test(text)) {
      if (cursor) cursor.range = null;
      return boundedRange(doc, start, end, text);
    }
    // SetRange changes the position of our private range, not the document.
    // Never retain a previous Font proxy through a movement. Verify the native
    // start, end and complete actual text exactly as with a freshly bound range.
    cursor.owner = cursor.font = null;
    if (cursor.range) {
      try { cursor.range.SetRange(start, end); }
      catch (_) {
        // Some bridges expose the positioning method but do not implement it.
        // Discard this private range and bind a fresh, fully checked range.
        cursor.reuseRange = false; cursor.range = null;
        return boundedRange(doc, start, end, text);
      }
      demand(cursor.range.Start === start && cursor.range.End === end && cursor.range.Text === text,
        "WPS_NATIVE_RUN_POSITION_CHANGED");
      return cursor.range;
    }
    const range = boundedRange(doc, start, end, text);
    if (typeof range.SetRange === "function") cursor.range = range;
    return range;
  }
  function bindFont(cursor, doc, start, text) {
    // Keep only the current physical range. All its fields share one COM lookup.
    return function resolveFont() {
      if (cursor.owner !== resolveFont) {
        const font = fontPhysicalRange(cursor, doc, start, text).Font;
        demand(font, "WPS_NATIVE_PROPERTY_UNAVAILABLE");
        cursor.owner = resolveFont;
        cursor.font = font;
      }
      return cursor.font;
    };
  }
  // If other fields still need the individual font proxies, amortize the
  // extra Range/Start/End/Text/Font lookup over at least eight leaf reads.
  const MIN_SHARED_FONT_LEAVES = 8;
  function fontOpsRange(ops, doc, absolute, text, font, location, cursor, runEnds, proofRow, originalProof, inheritedXml) {
    const wanted = keys("font", font);
    const rangeLocation = { ...location, property_range_start: absolute, property_range_end: absolute + text.length };
    const underlineBoundaries = wanted.includes("Underline") && proofRow && originalProof?.underlineBoundaries
      ? originalProof.underlineBoundaries({row:proofRow,start:absolute,end:absolute+text.length}) : [];
    // A known markup transition defeats the host's false-uniform underline
    // getter even when all other native properties happen to be uniform.
    const underlineSplit = underlineBoundaries.length
      ? underlineBoundaries[Math.floor(underlineBoundaries.length/2)] - absolute : null;
    let mixed = underlineSplit === null ? undefined : "Underline";
    let knownSplit = underlineSplit, nativeMixed = false;
    const xmlOriginals = Object.create(null);
    if (originalProof && proofRow) {
      const witness = {row:proofRow,start:absolute,end:absolute+text.length};
      for (const key of wanted) {
        const value = inheritedXml && own(inheritedXml,key) ? inheritedXml[key] : originalProof(witness,key);
        if (value !== READBACK_UNKNOWN) xmlOriginals[key] = value;
        else if (!mixed && originalProof.mixedBoundary) {
          const boundary = originalProof.mixedBoundary(witness,key);
          if (boundary !== null) { mixed = key; knownSplit = boundary-absolute; }
        }
      }
    }
    // A proven split binds every exact child; do not first resolve a parent
    // Range/Font that will immediately be discarded. Empty plans still bind.
    let target;
    if (!mixed) {
      if (cursor) cursor.owner = cursor.font = null;
      const r = fontPhysicalRange(cursor, doc, absolute, text);
      if (!wanted.length) return;
      target = r.Font;
      demand(target, "WPS_NATIVE_PROPERTY_UNAVAILABLE");
    }
    const originals = {};
    for (const key of mixed ? [] : wanted) {
      let value;
      // The exact bound source snapshot can prove literal original values.
      // Unknown, mixed or nonliteral fields still use the live getter.
      const fromXml = own(xmlOriginals,key) ? xmlOriginals[key] : READBACK_UNKNOWN;
      if (fromXml !== READBACK_UNKNOWN) { value = fromXml; originalProof.proven++; }
      else if (originalProof) originalProof.native++;
      try { if (fromXml === READBACK_UNKNOWN) value = target[key]; }
      catch (_) { fail("WPS_NATIVE_PROPERTY_UNAVAILABLE", {
        ...rangeLocation, ...propertyEvidence("font", key, "read_original", font[key])
      }); }
      if (Math.abs(value) === 9999999 || (NAMES.has(key) && value === "")) { mixed = key; nativeMixed = true; break; }
      originals[key] = value;
    }
    if (mixed) {
      // Preserve mixed originals for rollback. These splits never create a display boundary.
      // When identical targets merged source Runs, try their known boundaries
      // before subdividing a single mixed Run. Keep all original values for Undo.
      const firstChild = ops.length;
      const pivot = runEnds?.length ? Math.floor(runEnds.length / 2) : -1;
      let mid = knownSplit ?? (pivot < 0 ? Math.floor(text.length / 2) : runEnds[pivot] - location.run_start_utf16);
      if (!utf16Boundary(text, mid)) mid++;
      demand(mid > 0 && mid < text.length, "WPS_NATIVE_PROPERTY_UNAVAILABLE", rangeLocation);
      const split = location.run_start_utf16 + mid;
      fontOpsRange(ops, doc, absolute, text.slice(0, mid), font, {
        ...rangeLocation, property_range_end: absolute + mid
      }, cursor, runEnds?.filter(end => end < split), proofRow, originalProof, xmlOriginals);
      fontOpsRange(ops, doc, absolute + mid, text.slice(mid), font, {
        ...rangeLocation, run_start_utf16: split,
        property_range_start: absolute + mid
      }, cursor, runEnds?.filter(end => end > split), proofRow, originalProof, xmlOriginals);
      // Only trust a multi-run getter that actually signalled a mixture on
      // this exact range and property before writing. Never infer support
      // for a different field or a neighbouring range from the same bridge.
      // Underline is not a reliable uniform aggregate on the measured host.
      if (nativeMixed && proofRow?.groupMixed && ["Size", "Bold", "Italic", "Color"].includes(mixed) &&
          (wanted.length === 1 || ops.length - firstChild >= MIN_SHARED_FONT_LEAVES * wanted.length)) {
        const group = { start: absolute, text, key: mixed };
        for (let i = firstChild; i < ops.length; i++) if (ops[i].key === mixed) ops[i].mixedGroup = group;
      }
    } else {
      const proof = proofRow && !proofRow.groupMixed && { row: proofRow, start: absolute, end: absolute + text.length };
      const first = ops.length;
      fieldOps(ops, target, "font", font, rangeLocation, originals, cursor && bindFont(cursor, doc, absolute, text), proof);
      if (proofRow) {
        const witness = { row: proofRow, start: absolute, end: absolute + text.length };
        for (let i = first; i < ops.length; i++) {
          ops[i].writeFontReadback = witness;
          if (own(xmlOriginals, ops[i].key)) ops[i].originalXmlProven = true;
        }
      }
    }
  }
  // Compile independently coalesced, disjoint target intervals per property.
  // Never widen across a gap, a differing value, or a manual break.
  // Other properties are not touched when a span contains local title/number text.
  function commandFontRanges(ranges) {
    // Validate the entire settings-derived font plan, including properties
    // which will not occur in any coalesced interval. Unknown keys must not
    // disappear simply because this writer skips original-value getters.
    for (const run of ranges) keys("font", run.font);
    const result=new Map();
    const buckets=new Map();
    for(const key of FIELDS.font){
      let current=null;
      const flush=()=>{
        if(!current)return;
        const id=current.start+":"+current.end;
        if(!buckets.has(id))buckets.set(id,{start:current.start,end:current.end,font:{}});
        buckets.get(id).font[key]=current.value;current=null;
      };
      for(const run of ranges){
        if(!own(run.font,key)){flush();continue;}
        if(current&&current.end===run.start&&!current.softBreak&&!run.softBreak&&same(key,current.value,run.font[key]))
          current.end=run.end;
        else {flush();current={start:run.start,end:run.end,value:run.font[key],softBreak:run.softBreak};}
      }
      flush();
    }
    // Keep the standard per-field dependency order, including font slots
    // before size/weight and Superscript before Subscript.
    // Group exact adjacent sets in the original field order only.
    for(const key of FIELDS.font){
      result.set(key,[...buckets.values()].filter(x=>own(x.font,key))
        .sort((a,b)=>a.start-b.start||a.end-b.end));
    }
    return result;
  }
  function commandFontOps(ops,doc,start,raw,ranges,location,cursor,proofRow,controlRow=null){
    const groups=commandFontRanges(ranges);
    const bound=new Map();
    for(const [key,spans] of groups)for(const span of spans){
      const fragment=raw.slice(span.start,span.end),a=start+span.start,b=start+span.end;
      const witness=proofRow&&{row:proofRow,start:a,end:b},id=a+":"+b;
      if(!bound.has(id))bound.set(id,bindFont(cursor,doc,a,fragment));
      const before=ops.length;
      fieldOps(ops,null,"font",{[key]:span.font[key]},{...location,property_origin:"native_run",
        run_start_utf16:span.start,property_range_start:a,property_range_end:b},null,bound.get(id),witness,true);
      if(witness)ops[before].writeFontReadback=witness;
      if(controlRow&&key==="Underline")ops[before].commandControlUnderline={row:controlRow,start:a,end:b};
    }
  }
  // Fresh independent visible Underline proof for source-layout rows whose
  // sole controls are isolated soft/page breaks. Native hull Getter can
  // return none despite an explicitly underlined suffix (real 30321 case).
  // Explicit mismatches are never overruled by that Getter. Unknowns use
  // native exact glyph ranges, including surrogate-safe boundaries.
  function commandControlUnderlineProof(xml){
    let paragraphs;
    const cache=new Map();
    if(typeof xml==="string")try{paragraphs=Array.from(nativeBody(xml,true).body.childNodes).filter(n=>readbackChild(n,"p"));}catch(_){}
    return witness=>{
      const {row,start,end}=witness,lo=start-row.start,hi=end-row.start;
      if(!utf16Boundary(row.text,lo)||!utf16Boundary(row.text,hi)||lo>=hi||/[\x00-\x1f\ufffc]/.test(row.text.slice(lo,hi)))return null;
      if(!cache.has(row)){
        let spans=null;
        try{
          const paragraph=paragraphs?.[row.index];
          if(paragraph){
            const proposed=[],append=(text,value)=>{if(text){const position=raw.length;raw+=text;proposed.push({position,end:raw.length,value});}};
            let raw="",pprSeen=false,seenRun=false,valid=true;
            for(const run of Array.from(paragraph.childNodes)){
              if(readbackWhitespace(run))continue;
              if(readbackChild(run,"pPr")&&!pprSeen&&!seenRun){pprSeen=true;continue;}
              if(!readbackChild(run,"r")){valid=false;break;}
              seenRun=true;
              let props=null,seenText=false;
              for(const node of Array.from(run.childNodes)){
                if(readbackWhitespace(node))continue;
                if(readbackChild(node,"rPr")&&!props&&!seenText){props=node;continue;}
                seenText=true;
                if(readbackChild(node,"t")&&Array.from(node.childNodes).every(n=>n.nodeType===3)){
                  const text=Array.from(node.childNodes).map(n=>n.nodeValue).join("");
                  if(/[\x00-\x1f\ufffc]/.test(text)){valid=false;break;}
                  append(text,props?parseDirectFontValue(props,"Underline"):READBACK_UNKNOWN);
                }else if(readbackChild(node,"br")&&Array.from(node.childNodes).every(readbackWhitespace)){
                  const kind=node.getAttributeNS(TITLE_BLANK_WORD,"type")??"textWrapping";
                  if(!["textWrapping","page"].includes(kind)){valid=false;break;}
                  append(kind==="page"?"\f":"\v",READBACK_UNKNOWN);
                }else{valid=false;break;}
              }
              if(!valid)break;
            }
            if(valid&&raw===row.text)spans=proposed;
          }
        }catch(_){}
        cache.set(row,spans);
      }
      const source=cache.get(row);
      if(!source)return [{lo,hi,value:READBACK_UNKNOWN}];
      const spans=source.filter(s=>s.end>lo&&s.position<hi).map(s=>({lo:Math.max(lo,s.position),hi:Math.min(hi,s.end),value:s.value}));
      return spans.length&&spans[0].lo===lo&&spans.at(-1).hi===hi&&spans.every((s,i)=>!i||spans[i-1].hi===s.lo)?spans:[{lo,hi,value:READBACK_UNKNOWN}];
    };
  }
  // Source witness is read only from the exact bound source Flat OPC.
  // Empty and internal-control extensions never depend on target-reported flags alone.
  function commandSourceShapes(xml){
    const shapes=new Map();
    try{
      const context=nativeBody(xml,true),rows=Array.from(context.body.childNodes).filter(x=>readbackChild(x,"p"));
      const elements=n=>Array.from(n?.childNodes||[]).filter(x=>x.nodeType===1);
      const onlyText=n=>Array.from(n?.childNodes||[]).every(x=>x.nodeType===3);
      const ids=new Set();
      const ppAllowed=new Set(["pStyle","keepNext","keepLines","widowControl","spacing","ind","jc"]);
      const fontAllowed=new Set(["rFonts","b","bCs","i","iCs","color","sz","szCs","u"]);
      for(const p of rows){
        const id=p.getAttributeNS(TITLE_BLANK_WORD14,"paraId")?.toUpperCase();
        if(!id||!(/^[0-9A-F]{8}$/.test(id))||Number.parseInt(id,16)<=0||Number.parseInt(id,16)>0x7fffffff||ids.has(id))return new Map();
        ids.add(id);
      }
      for(const [index,p] of rows.entries()){
        const id=Number.parseInt(p.getAttributeNS(TITLE_BLANK_WORD14,"paraId"),16);
        if(Array.from(p.childNodes).some(x=>x.nodeType!==1&&!readbackWhitespace(x)))continue;
        const children=elements(p);
        if(!children.length){shapes.set(index,{kind:"empty",id,raw:""});continue;}
        if(children.some(x=>!readbackChild(x,"pPr")&&!readbackChild(x,"r")))continue;
        let raw="",valid=true,breaks=0,ppCount=0;
        for(const child of children){
          if(readbackChild(child,"pPr")){
            if(++ppCount!==1||elements(child).some(x=>x.namespaceURI!==TITLE_BLANK_WORD||
                !ppAllowed.has(x.localName)||elements(x).length)){valid=false;break;}
            continue;
          }
          if(Array.from(child.childNodes).some(x=>x.nodeType!==1&&!readbackWhitespace(x))||
              elements(child).filter(x=>readbackChild(x,"rPr")).length>1){valid=false;break;}
          for(const node of elements(child)){
            if(readbackChild(node,"rPr")){
              if(elements(node).some(x=>x.namespaceURI!==TITLE_BLANK_WORD||!fontAllowed.has(x.localName)||elements(x).length||
                  (x.localName==="rFonts"&&Array.from(x.attributes).some(a=>a.namespaceURI!==TITLE_BLANK_WORD||!["ascii","hAnsi","eastAsia","cs"].includes(a.localName)))||
                  (x.localName!=="rFonts"&&Array.from(x.attributes).some(a=>a.namespaceURI!==TITLE_BLANK_WORD||a.localName!=="val")))){valid=false;break;}
            }else if(readbackChild(node,"t")&&onlyText(node)){
              const value=Array.from(node.childNodes).map(x=>x.nodeValue).join("");
              if(/[\x00-\x1f\ufffc]/.test(value)){valid=false;break;}
              raw+=value;
            }else if(readbackChild(node,"br")&&!elements(node).length&&Array.from(node.childNodes).every(readbackWhitespace)&&
                Array.from(node.attributes).every(a=>a.namespaceURI===TITLE_BLANK_WORD&&a.localName==="type")){
              const type=node.getAttributeNS(TITLE_BLANK_WORD,"type")??"textWrapping";
              if(type!=="textWrapping"&&type!=="page"){valid=false;break;}
              raw+=type==="page"?"\f":"\v";breaks++;
            }else{valid=false;break;}
          }
          if(!valid)break;
        }
        if(valid&&breaks)shapes.set(index,{kind:"internal_break",id,raw});
      }
    }catch(_){return new Map();}
    return shapes;
  }
  function commandControlRanges(ranges,raw){
    const direct=[],legacy=[];
    for(const run of ranges){
      keys("font",run.font); // Malformed fields still fail the ordinary plan contract.
      const text=raw.slice(run.start,run.end);
      if(!text)return null;
      if(/[\x00-\x1f\ufffc]/.test(text)){
        // All controls are isolated plan runs; page feeds are digest-only,
        // a proven soft break may have only the two authorized font fields.
        if(text.length!==1||!/[\v\f]/.test(text))return null;
        if(text==="\f"&&Object.keys(run.font).length||
            text==="\v"&&Object.keys(run.font).some(k=>k!=="Size"&&k!=="Bold"))return null;
        legacy.push(run);continue;
      }
      // This is the authoritative target, not the false-uniform old
      // Underline getter. Direct-write every planned visible property.
      if(Object.keys(run.font).length)direct.push(run);
    }
    return {direct,legacy};
  }
  function sameFontPlan(left, right) {
    const a = keys("font", left), b = keys("font", right);
    return a.length === b.length && a.every((key, index) => key === b[index] && same(key, left[key], right[key]));
  }

  const PAGE_BOX_SLOTS = Object.freeze({ default: [0, 9], first: [1, 11], even: [2, 8] });

  function unoccupiedStory(story) {
    // WPS reports the virtual primary story as Exists even when the captured
    // package has no header/footer references. Only an empty, object-free
    // virtual story can pass; ownership still comes from the Engine plan.
    if (off(story.Exists)) return true;
    if (!on(story.Exists) || !story.Range) return false;
    const range = story.Range;
    return rawText(range) === "" && collectionCount(story.Shapes) === 0 &&
      ["Fields", "InlineShapes", "Tables"].every((key) => collectionCount(range[key]) === 0);
  }

  // WPS wdShapePosition values are alignment sentinels, not page offsets.
  const PAGE_LEFT = Object.freeze({ outside: -999993, center: -999995, left: -999998, right: -999996 });
  const PAGE_ALIGN = Object.freeze({ left: 0, center: 1, right: 2 });
  const INLINE_PAGES = Object.freeze({
    plain: { literal: "", pageAt: 0, result: /^\d+$/ },
    cn: { literal: "第  页", pageAt: 2, result: /^第 \d+ 页$/ },
    cn_total: { literal: "第  页 共  页", pageAt: 2, totalAt: 7, result: /^第 \d+ 页 共 \d+ 页$/ },
  });

  function pageBoxLayout(format, box) {
    format.Alignment = box.alignment;
    if (!box.indent_chars) {
      format.CharacterUnitFirstLineIndent = 0;
      format.CharacterUnitLeftIndent = format.CharacterUnitRightIndent = 0;
    } else if (box.indent_side === "left") {
      // WPS persists both representations only in this order for the even footer.
      format.CharacterUnitFirstLineIndent = 0;
      format.FirstLineIndent = 0;
      format.CharacterUnitLeftIndent = box.indent_chars;
    } else {
      format.FirstLineIndent = 0;
      format.CharacterUnitFirstLineIndent = 0;
      format.CharacterUnitRightIndent = box.indent_chars;
    }
  }

  function formatPageText(text, box) {
    const font = text.Font;
    for (const key of NAMES) font[key] = box.font_name;
    font.Size = font.SizeBi = box.font_size_pt;
    font.Bold = font.BoldBi = box.bold ? -1 : 0;
    pageBoxLayout(text.ParagraphFormat, box);
  }

  function writeInlinePageNumber(footer, box) {
    // Empty story already proven inside UndoRecord. Insert at a collapsed
    // range, never replace the story or its mandatory paragraph mark.
    const spec = INLINE_PAGES[box.style];
    const insert = (offset) => {
      const range = footer.Range.Duplicate;
      const point = range.Start + offset;
      range.SetRange(point, point);
      return range;
    };
    if (spec.literal) insert(0).Text = spec.literal;
    // Work backwards: the first field may immediately acquire a cached result.
    if (spec.totalAt) footer.Range.Fields.Add(insert(spec.totalAt), 26, "", false);
    footer.Range.Fields.Add(insert(spec.pageAt), 33, "", false);
    formatPageText(footer.Range, box);
  }

  function writePageBox(footer, box, expectedStory) {
    const footerRange = footer.Range;
    demand(footerRange.StoryType === expectedStory, "WPS_NATIVE_PROTECTED_RANGE");
    if (box.style) return writeInlinePageNumber(footer, box);
    pageBoxLayout(footerRange.ParagraphFormat, box);
    const anchor = footerRange.Duplicate;
    anchor.Collapse(1);
    const shape = footer.Shapes.AddTextbox(1, 0, 0, 144, 144, anchor);
    shape.Name = box.shape_name;
    shape.RelativeHorizontalPosition = 0;
    shape.RelativeVerticalPosition = 2;
    shape.Left = PAGE_LEFT[box.position || "outside"];
    shape.Top = 0;
    shape.WrapFormat.Type = 3;
    shape.WrapFormat.DistanceLeft = 9;
    shape.WrapFormat.DistanceRight = 9;
    shape.Fill.Visible = 0;
    shape.Line.Visible = 0;
    const frame = shape.TextFrame;
    frame.MarginLeft = frame.MarginRight = frame.MarginTop = frame.MarginBottom = 0;
    frame.WordWrap = 0;
    frame.AutoSize = -1;
    let text = frame.TextRange;
    text.Text = box.prefix + box.suffix;
    const insertion = text.Duplicate;
    insertion.SetRange(text.Start + box.prefix.length, text.Start + box.prefix.length);
    text.Fields.Add(insertion, 33, "", false);
    formatPageText(frame.TextRange, box);
    return shape;
  }

  function verifyPageText(text, box) {
    const format = text.ParagraphFormat, font = text.Font;
    const aligned = box.indent_chars ? (
      box.indent_side === "left" ? same("CharacterUnitLeftIndent", format.CharacterUnitLeftIndent, 1) &&
        same("FirstLineIndent", format.FirstLineIndent, 0) : same("CharacterUnitRightIndent", format.CharacterUnitRightIndent, 1)
    ) : same("CharacterUnitLeftIndent", format.CharacterUnitLeftIndent, 0) &&
        same("CharacterUnitRightIndent", format.CharacterUnitRightIndent, 0);
    demand(aligned && format.Alignment === box.alignment &&
      same("CharacterUnitFirstLineIndent", format.CharacterUnitFirstLineIndent, 0) &&
      same("Size", font.Size, box.font_size_pt) && same("SizeBi", font.SizeBi, box.font_size_pt) &&
      same("Bold", font.Bold, box.bold) && same("BoldBi", font.BoldBi, box.bold) &&
      [...NAMES].every((key) => font[key] === box.font_name), "WPS_NATIVE_READBACK_MISMATCH");
  }

  function verifyInlinePageNumber(footer, box, story) {
    const text = footer.Range, spec = INLINE_PAGES[box.style];
    const fields = text.Fields;
    demand(on(footer.Exists) && text.StoryType === story && spec.result.test(rawText(text)) &&
      collectionCount(fields) === (spec.totalAt ? 2 : 1), "WPS_NATIVE_READBACK_MISMATCH");
    const page = item(fields, 0);
    demand(page.Type === 33 && page.Code.Text.trim() === "PAGE", "WPS_NATIVE_READBACK_MISMATCH");
    if (spec.totalAt) {
      const total = item(fields, 1);
      demand(total.Type === 26 && total.Code.Text.trim() === "NUMPAGES", "WPS_NATIVE_READBACK_MISMATCH");
    }
    verifyPageText(text, box);
  }

  function verifyPageBox(shape, box, story) {
    // Footer.Shapes includes shapes from other stories in WPS. Verify the
    // actual anchor and field, not the collection's aggregate count.
    demand(shape.Type === 17 && shape.Name === box.shape_name &&
      shape.Anchor.StoryType === story, "WPS_NATIVE_READBACK_MISMATCH");
    const frame = shape.TextFrame, wrap = shape.WrapFormat, text = frame.TextRange;
    demand(shape.RelativeHorizontalPosition === 0 && shape.RelativeVerticalPosition === 2 &&
      same("LeftIndent", shape.Left, PAGE_LEFT[box.position || "outside"]) && same("TopMargin", shape.Top, 0) &&
      wrap.Type === 3 && same("LeftIndent", wrap.DistanceLeft, 9) && same("RightIndent", wrap.DistanceRight, 9) &&
      off(shape.Fill.Visible) && off(shape.Line.Visible) &&
      [frame.MarginLeft, frame.MarginRight, frame.MarginTop, frame.MarginBottom].every((v) => same("TopMargin", v, 0)) &&
      off(frame.WordWrap) && on(frame.AutoSize), "WPS_NATIVE_READBACK_MISMATCH");
    demand(collectionCount(text.Fields) === 1, "WPS_NATIVE_READBACK_MISMATCH");
    const field = item(text.Fields, 0);
    demand(field.Type === 33 && field.Code.Text.trim() === "PAGE" &&
      text.Text.startsWith(box.prefix) && text.Text.replace(/\r$/, "").endsWith(box.suffix),
    "WPS_NATIVE_READBACK_MISMATCH");
    verifyPageText(text, box);
  }

  const pageMarker = (box) => ["DctWpsPN1", box.kind, box.style || "dash", box.position || "outside"].join("_");

  function pageBoxEntries(boxes) {
    if (!Array.isArray(boxes) || ![2, 3].includes(boxes.length)) invalid();
    const seen = new Set();
    const entries = boxes.map((box) => {
      if (!record(box)) invalid();
      const inline = own(box, "style"), position = own(box, "position") ? box.position : "outside";
      const side = position === "outside" ? (box.kind === "even" ? "left" : "right") : position;
      if (!known(box, ["kind", "alignment", "indent_side", "indent_chars", "position",
        "font_name", "font_size_pt", "bold", ...(inline ? ["style"] : ["shape_name", "prefix", "suffix"])]) ||
          typeof box.kind !== "string" || !own(PAGE_BOX_SLOTS, box.kind) || seen.has(box.kind) ||
          typeof position !== "string" || !own(PAGE_LEFT, position) || box.indent_side !== side ||
          box.alignment !== PAGE_ALIGN[side] || box.indent_chars !== Number(position === "outside") ||
          typeof box.font_name !== "string" || !box.font_name || box.font_name.length > 128 ||
          !Number.isInteger(box.font_size_pt * 2) || !Number.isFinite(box.font_size_pt) ||
          box.font_size_pt < 1 || box.font_size_pt > 200 || typeof box.bold !== "boolean" ||
          (inline ? typeof box.style !== "string" || !own(INLINE_PAGES, box.style) :
            box.shape_name !== "DocxTool Page Number" || box.prefix !== "— " || box.suffix !== " —") ||
          ["style", "position", "font_name", "font_size_pt", "bold"].some((key) => box[key] !== boxes[0][key])) invalid();
      seen.add(box.kind);
      const [index, story] = PAGE_BOX_SLOTS[box.kind];
      return { index, story, box };
    });
    const even = seen.has("even");
    if (!seen.has("default") || !seen.has("first") || (!even && (!boxes[0].position || boxes[0].position === "outside"))) invalid();
    return { entries, even };
  }

  function pageShape(footer, story) {
    const found = [], shapes = footer.Shapes, count = collectionCount(shapes);
    for (let i = 0; i < count; i++) {
      const shape = item(shapes, i);
      if (shape.Anchor.StoryType === story) found.push(shape);
    }
    demand(found.length === 1, "WPS_NATIVE_READBACK_MISMATCH");
    return found[0];
  }

  function ownedPageTarget(footer, entry, marker) {
    const { box, story } = entry, range = footer.Range;
    demand(on(footer.Exists) && off(footer.LinkToPrevious) && range.StoryType === story &&
      marker?.Name === pageMarker(box) && marker.Range.StoryType === story &&
      marker.Range.Start === range.Start && marker.Range.End === range.Start &&
      typeof marker.Delete === "function", "WPS_NATIVE_PROTECTED_RANGE");
    let target;
    if (box.style) {
      verifyInlinePageNumber(footer, box, story);
      // Only the proven fields and their literal decoration. Never include
      // the paragraph mark or replace a footer's full Range.Text.
      demand(range.Text.endsWith("\r") && range.End > range.Start + 1, "WPS_NATIVE_PROTECTED_RANGE");
      target = range.Duplicate;
      target.SetRange(range.Start, range.End - 1);
    } else {
      demand(rawText(range) === "", "WPS_NATIVE_PROTECTED_RANGE");
      target = pageShape(footer, story);
      verifyPageBox(target, box, story);
      demand(/^— [0-9]+ —\r?$/.test(target.TextFrame.TextRange.Text), "WPS_NATIVE_PROTECTED_RANGE");
    }
    demand(typeof target.Delete === "function", "WPS_NATIVE_PROTECTED_RANGE");
    return () => {
      marker.Delete();
      target.Delete();
      demand(rawText(footer.Range) === "", "WPS_NATIVE_PROTECTED_RANGE");
    };
  }

  // WPS stores one automatic outside number as a floating PAGE textbox
  // plus a section-level dash format. A second copy in the XML is a VML
  // fallback; there must be exactly one live shape, not two deletions.
  function migrateWpsPage(section) {
    const primary = item(section.Footers, 0), range = primary.Range;
    const info = {property_origin: "generated_footer", property_action: "check_wps_page_field"};
    const guard = ok => demand(ok, "WPS_NATIVE_PROTECTED_RANGE", info);
    info.property_name = "Footer.Range";
    guard(off(section.PageSetup.DifferentFirstPageHeaderFooter) &&
      off(section.PageSetup.OddAndEvenPagesHeaderFooter) && on(primary.Exists) &&
      off(primary.LinkToPrevious) && range.StoryType === 9 && rawText(range) === "" &&
      ["Fields", "InlineShapes", "Tables"].every(key => collectionCount(range[key]) === 0));
    info.property_name = "Shape.Anchor";
    const target = pageShape(primary, 9), numbers = primary.PageNumbers;
    guard(target.Type === 17 && typeof target.Delete === "function" &&
      target.Anchor.Start === range.Start && off(target.Line.Visible) && off(target.Fill.Visible) &&
      target.RelativeHorizontalPosition === 0 && target.Left === PAGE_LEFT.outside);
    info.property_name = "TextFrame.Fields";
    const text = target.TextFrame.TextRange;
    guard(collectionCount(text.Fields) === 1);
    const field = item(text.Fields, 0);
    info.property_name = "Field.Code";
    guard(field.Type === 33 && off(field.Locked) && /^\s*PAGE\s+\\\*\s+MERGEFORMAT\s*$/.test(field.Code.Text) &&
      /^(?:[0-9]+|[-–—]\s*[0-9]+\s*[-–—])$/.test(rawText(text)));
    info.property_name = "NumberStyle";
    guard(numbers.NumberStyle === 57); // wdPageNumberStyleNumberInDash
    // The Engine output uses decimal PAGE plus the requested decoration.
    // Never leave the WPS dash number format active under explicit dashes.
    info.property_action = "normalize_page_number_style";
    numbers.NumberStyle = 0; // wdPageNumberStyleArabic
    demand(numbers.NumberStyle === 0, "WPS_NATIVE_READBACK_MISMATCH", info);
    info.property_name = "Shape.Delete";
    target.Delete();
    guard(unoccupiedStory(primary));
  }

  // The enclosing native transaction owns the single UndoRecord. Snapshot
  // provenance and live ownership must both agree before the first deletion.
  function prepareNewPageBoxes(doc, boxes) {
    if (!Array.isArray(boxes) || !boxes.every(record)) invalid();
    const replacing = boxes.some((box) => own(box, "replaces"));
    const previous = replacing ? pageBoxEntries(boxes.map((box) => box.replaces)).entries : [];
    const migrating = boxes.some(box => own(box, "wps_number_in_dash"));
    if (migrating && (replacing || boxes[0].kind !== "default" || boxes[0].wps_number_in_dash !== true ||
        boxes.slice(1).some(box => own(box, "wps_number_in_dash")))) invalid();
    const { entries, even } = pageBoxEntries(boxes.map(({ replaces, wps_number_in_dash, ...target }) => target));
    if (replacing && entries.some((entry, i) => entry.story !== previous[i].story)) invalid();
    demand(collectionCount(doc.Sections) === 1, "WPS_NATIVE_PROTECTED_RANGE");
    const section = item(doc.Sections, 0), page = section.PageSetup;
    const matchesMode = (setup) => on(setup.DifferentFirstPageHeaderFooter) &&
      (even ? on(setup.OddAndEvenPagesHeaderFooter) : off(setup.OddAndEvenPagesHeaderFooter));
    const created = [];
    const markers = new Map([...entries, ...previous].map(({ box, story }) => [pageMarker(box), story]));
    let started = false, marking = false;
    return {
      ownsShape(obj) {
        return obj.Name === "DocxTool Page Number" && [8, 9, 11].includes(obj.Anchor.StoryType) ||
          migrating && obj.Type === 17 && obj.Anchor.StoryType === 9;
      },
      ownsMarker(obj) {
        if (!markers.has(obj.Name)) return false;
        const range = obj.Range;
        return markers.get(obj.Name) === range.StoryType && range.Start === range.End;
      },
      write() {
        demand(!started, "WPS_NATIVE_PLAN_INVALID");
        started = true;
        // Reading a virtual WPS story's Range can materialize an empty OOXML
        // part. Inspect it here, inside the enclosing UndoRecord, not during preflight.
        const bookmarks = doc.Bookmarks;
        const reserved = new Map();
        marking = typeof bookmarks?.Add === "function";
        if (marking) {
          const count = collectionCount(bookmarks);
          for (let i = 0; i < count; ++i) {
            const marker = item(bookmarks, i), key = marker.Name.toLowerCase();
            if (!key.startsWith("dctwpspn1_")) continue;
            demand(!reserved.has(key), "WPS_NATIVE_PROTECTED_RANGE");
            reserved.set(key, marker);
          }
        }
        if (replacing) {
          demand(marking && matchesMode(page) && reserved.size === entries.length, "WPS_NATIVE_PROTECTED_RANGE");
          const removals = previous.map((entry) => ownedPageTarget(item(section.Footers, entry.index),
            entry, reserved.get(pageMarker(entry.box).toLowerCase())));
          for (const remove of removals) remove();
        } else {
          if (migrating) {
            demand(marking && !reserved.size, "WPS_NATIVE_PROTECTED_RANGE");
            migrateWpsPage(section);
          }
          // Never steal a customer's bookmark, even on case-insensitive hosts.
          marking = marking && !reserved.size;
          for (const { index } of entries) demand(unoccupiedStory(item(section.Headers, index)) &&
            unoccupiedStory(item(section.Footers, index)), "WPS_NATIVE_PROTECTED_RANGE");
          page.DifferentFirstPageHeaderFooter = -1;
          page.OddAndEvenPagesHeaderFooter = even ? -1 : 0;
        }
        for (const entry of entries) {
          const footer = item(section.Footers, entry.index);
          const shape = writePageBox(footer, entry.box, entry.story);
          if (marking) {
            const anchor = footer.Range.Duplicate;
            anchor.SetRange(footer.Range.Start, footer.Range.Start);
            bookmarks.Add(pageMarker(entry.box), anchor);
          }
          created.push({ ...entry, shape });
        }
      },
      verify() {
        demand(created.length === entries.length && matchesMode(page), "WPS_NATIVE_READBACK_MISMATCH");
        for (const { index, shape, box, story } of created) {
          if (box.style) verifyInlinePageNumber(item(section.Footers, index), box, story);
          else verifyPageBox(shape, box, story);
        }
      },
      verifyFresh() {
        const current = item(doc.Sections, 0), setup = current.PageSetup;
        demand(matchesMode(setup) && (!migrating || item(current.Footers, 0).PageNumbers.NumberStyle === 0),
          "WPS_NATIVE_READBACK_MISMATCH");
        for (const { index, story, box } of entries) {
          const header = item(current.Headers, index), footer = item(current.Footers, index);
          if (on(header.Exists)) demand(rawText(header.Range) === "", "WPS_NATIVE_PRESERVATION_MISMATCH");
          if (box.style) {
            verifyInlinePageNumber(footer, box, story);
            continue;
          }
          demand(on(footer.Exists) && rawText(footer.Range) === "", "WPS_NATIVE_PRESERVATION_MISMATCH");
          verifyPageBox(pageShape(footer, story), box, story);
        }
      },
    };
  }

  function flatOpcStyles(xml) {
    const start = xml.indexOf('<pkg:part pkg:name="/word/styles.xml"');
    if (start < 0) return null;
    const end = xml.indexOf("</pkg:part>", start);
    return end < 0 ? null : xml.slice(start, end);
  }

  // WPS exposes point and character indents as coupled setters. A planned
  // explicit zero in both units must finish with the point zero, not the
  // character setter that can restore a stale inherited point value.
  function styleParagraphOps(ops, style, values, location, sourceAlignment) {
    const format = style.ParagraphFormat;
    const leading = { ...values }, characters = {}, points = {};
    for (const key of ["LeftIndent", "RightIndent", "FirstLineIndent"]) {
      const charKey = "CharacterUnit" + key;
      if (values[key] === 0 && values[charKey] === 0) {
        delete leading[key];
        delete leading[charKey];
        characters[charKey] = points[key] = 0;
      }
    }
    if (sourceAlignment !== undefined) {
      const { Alignment, ...remaining } = leading;
      fieldOps(ops, format, "paragraph", { Alignment }, location, { Alignment: sourceAlignment });
      ops[ops.length - 1].snapshotAlignment = true;
      fieldOps(ops, format, "paragraph", remaining, location);
    } else {
      fieldOps(ops, format, "paragraph", leading, location);
    }
    if (!Object.keys(points).length) return;
    const start = ops.length, bind = () => style.ParagraphFormat;
    fieldOps(ops, format, "paragraph", characters, location, null, bind);
    fieldOps(ops, format, "paragraph", points, location, null, bind);
    for (let i = start; i < ops.length; i++) ops[i].styleIndentReset = true;
  }

  function loadStyleFields(doc, plan, def, target, location, ops, gallery, readCheckpoint, verifiedStyles, targetStyle, sourceAlignment) {
    if (def.based_on) {
      const ref = own(BUILTIN, def.based_on) ? (targetStyle ? targetStyle(def.based_on) : resolveStyle(doc, def.based_on)).name :
        (plan.styles.find((d) => d.style_id === def.based_on) || {}).name;
      demand(ref && styleData(doc, target.BaseStyle).name === ref, "WPS_NATIVE_STYLE_BASE_UNSUPPORTED");
    }
    fieldOps(ops, target.Font, "font", def.font, location);
    readCheckpoint({ ...location, property_group: "font" });
    // Resolving ParagraphFormat can mark the saved document dirty. A verified
    // unchanged serialized style part is enough for this post-save readback.
    if (!verifiedStyles) {
      styleParagraphOps(ops, target, def.format, location, sourceAlignment);
      readCheckpoint({ ...location, property_group: "paragraph" });
    }
    fieldOps(gallery, target, "gallery", def.gallery, location);
    readCheckpoint({ ...location, property_group: "gallery" });
  }

  function createStyle(doc, plan, task, ops, gallery) {
    const { def, location, target } = task;
    if (task.builtin) {
      // Writer may insert the heading and renumber footer style references
      // on first access. Resolve by its built-in constant; never Styles.Add.
      target.style = resolveStyle(doc, def.style_id).style;
      loadStyleFields(doc, plan, def, target.style, location, ops, gallery, () => {}, false);
      return;
    }
    try {
      const created = styleData(doc, doc.Styles.Add(def.name, 1)); // wdStyleTypeParagraph
      demand(!created.builtin && created.name === def.name && created.style.Type === 1,
        "WPS_NATIVE_STYLE_IDENTITY_INVALID");
      created.style.BaseStyle = resolveStyle(doc, "Normal").name;
      target.style = resolveStyle(doc, def.style_id, def.name).style;
    } catch (e) {
      if (e instanceof NativeIssue) throw e;
      fail("WPS_NATIVE_HOST_FAILURE", { ...location, property_name: "Styles.Add", property_action: "set" });
    }
    loadStyleFields(doc, plan, def, target.style, location, ops, gallery, () => {}, false);
  }

  const DRAWING_NUMBERS = ["GridDistanceHorizontal", "GridDistanceVertical",
    "GridSpaceBetweenHorizontalLines", "GridSpaceBetweenVerticalLines"];
  const DRAWING_FLAGS = ["GridOriginFromMargin", "SnapToGrid"];
  const GRID_ORIGINS = ["GridOriginHorizontal", "GridOriginVertical"];
  const gridSame = (a, b) => Number.isFinite(a) && Number.isFinite(b) && Math.abs(a - b) < 0.011;

  function stableTextGrid(xml, disabled) {
    const start = xml.indexOf('<pkg:part pkg:name="/word/document.xml"');
    const end = xml.indexOf("</pkg:part>", start);
    demand(start >= 0 && end > start, "WPS_NATIVE_PLAN_SECTION_GRID_UNSUPPORTED");
    const matches = [...xml.slice(start, end).matchAll(/<w:docGrid\s+([^<>]*?)\s*\/>/g)];
    if (disabled && !matches.length && !xml.slice(start, end).includes("<w:docGrid")) return "";
    demand(matches.length === 1, "WPS_NATIVE_PLAN_SECTION_GRID_UNSUPPORTED");
    return [...matches[0][1].matchAll(/([\w:]+)="([^"]*)"/g)].map((m) => m[1] + "=" + m[2]).sort().join("|");
  }

  function matchesBoundTextGrid(xml, wanted) {
    const mode = wanted.layout_mode ?? 1;
    let signature;
    try { signature = stableTextGrid(xml, mode === 0); }
    catch (error) {
      if (error instanceof NativeIssue && error.message === "WPS_NATIVE_PLAN_SECTION_GRID_UNSUPPORTED") return false;
      throw error;
    }
    if (!signature) return mode === 0;
    const attrs = new Map();
    const allowed = ["type", "charsPerLine", "linesPerPage", "charSpace", "linePitch"];
    for (const attribute of signature.split("|")) {
      const match = /^w:(\w+)=([^=]*)$/.exec(attribute);
      if (!match || !allowed.includes(match[1]) || attrs.has(match[1])) return false;
      attrs.set(match[1], match[2]);
    }
    if ((attrs.get("type") ?? "default") !== ["default", "linesAndChars", "lines", "snapToChars"][mode]) return false;
    // The native package may omit the two counts. COM independently proves
    // the active counts; the serialized active pitches must agree exactly.
    return [["chars", "charsPerLine"], ["lines", "linesPerPage"], ["char_space", "charSpace"], ["line_pitch", "linePitch"]]
      .every(([key, name]) => !own(wanted, key) ||
        ((key === "chars" || key === "lines") && !attrs.has(name)) || attrs.get(name) === String(wanted[key]));
  }

  function validateTextGrid(grid) {
    if (!known(grid, ["layout_mode", "chars", "lines", "line_pitch", "char_space"])) invalid();
    const mode = own(grid, "layout_mode") ? grid.layout_mode : 1;
    if (![0, 1, 2, 3].includes(mode)) invalid();
    if (mode === 0) {
      if (own(grid, "lines") || own(grid, "line_pitch")) invalid();
    } else if (![grid.lines, grid.line_pitch].every((v) => uint(v) && v > 0)) invalid();
    if (mode === 1 || mode === 3) {
      if (!uint(grid.chars) || !grid.chars || !Number.isSafeInteger(grid.char_space)) invalid();
    } else if (own(grid, "chars") || own(grid, "char_space")) invalid();
  }

  function prepareTextGrid(doc, wanted) {
    const mode = wanted.layout_mode ?? 1;
    const expected = [["LayoutMode", mode]];
    if (own(wanted, "chars")) expected.push(["CharsLine", wanted.chars]);
    if (own(wanted, "lines")) expected.push(["LinesPage", wanted.lines]);
    const fields = Object.create(null);
    for (const key of [...DRAWING_NUMBERS, ...GRID_ORIGINS, ...DRAWING_FLAGS]) {
      const value = doc[key];
      demand(DRAWING_FLAGS.includes(key) ? (on(value) || off(value)) : Number.isFinite(value),
        "WPS_NATIVE_PROPERTY_UNAVAILABLE", { property_origin: "drawing_grid", property_name: key });
      fields[key] = value;
    }
    const page = () => item(doc.Sections, 0).PageSetup;
    // The target's active grid axes can differ from the source's. They are
    // not rollbackOps (text_grid owns them separately), so preserve the
    // actual original native mode and only its active counts.
    const sourceSetup = page(), sourceMode = sourceSetup.LayoutMode;
    demand([0,1,2,3].includes(sourceMode), "WPS_NATIVE_PROPERTY_UNAVAILABLE",
      { property_origin: "text_grid", property_name: "LayoutMode" });
    const sourceText = [["LayoutMode", sourceMode]];
    for (const key of [...(sourceMode===1||sourceMode===3?["CharsLine"]:[]),
        ...(sourceMode!==0?["LinesPage"]:[])]) {
      const value = sourceSetup[key];
      demand(uint(value)&&value>0&&validValue(key,value), "WPS_NATIVE_PROPERTY_UNAVAILABLE",
        { property_origin: "text_grid", property_name: key });
      sourceText.push([key,value]);
    }
    const originalDrawingKeys=[...DRAWING_NUMBERS,...GRID_ORIGINS,...DRAWING_FLAGS];
    const verifyOriginal = () => {
      let drawingFailure=null, textFailure=null;
      for (const key of originalDrawingKeys) {
        let matches=false;
        try {
          const value=doc[key], prior=fields[key];
          matches=DRAWING_FLAGS.includes(key)?(on(value)||off(value))&&on(value)===on(prior):
            validValue(key,value)&&validValue(key,prior)&&gridSame(value,prior);
        } catch (_) { /* An unavailable native getter is not restoration evidence. */ }
        if (!matches&&!drawingFailure) drawingFailure=key;
      }
      let setup;
      try { setup=page(); } catch (_) { /* Every active source count remains unconfirmed. */ }
      for (const [key,prior] of sourceText) {
        let matches=false;
        try { matches=!!setup&&same(key,setup[key],prior); }
        catch (_) { /* Continue collecting both independent grid groups. */ }
        if (!matches&&!textFailure) textFailure=key;
      }
      return {drawingFailure,textFailure};
    };
    const geometry = ["PageHeight", "TopMargin", "BottomMargin"];
    if (mode) {
      const setup = page();
      demand(geometry.every((key) => Number.isFinite(setup[key])), "WPS_NATIVE_PROPERTY_UNAVAILABLE");
    }
    // A verified no-op keeps the bound, live drawing origin as the baseline.
    // A real page/grid write below rebinds it after the page geometry setters.
    let origins = Object.fromEntries(GRID_ORIGINS.map(key => [key, fields[key]]));
    const verify = () => {
      const setup = page();
      for (const [key, target] of expected) {
        const value = setup[key];
        demand(same(key, value, target), "WPS_NATIVE_READBACK_MISMATCH",
          { property_origin: "text_grid", ...propertyEvidence("section", key, "verify", target, value) });
      }
      for (const key of [...DRAWING_NUMBERS, ...GRID_ORIGINS, ...DRAWING_FLAGS]) {
        const value = doc[key];
        const matches = DRAWING_FLAGS.includes(key) ? on(value) === on(fields[key]) && (on(value) || off(value)) :
          gridSame(value, GRID_ORIGINS.includes(key) ? origins[key] : fields[key]);
        demand(matches, "WPS_NATIVE_READBACK_MISMATCH", { property_origin: "drawing_grid", property_name: key });
      }
    };
    return { verify, verifyOriginal, disabled: mode === 0, matchesPitch() {
      const setup = page();
      return expected.every(([key, target]) => same(key, setup[key], target));
    }, write() {
      const setup = page();
      origins = Object.fromEntries(GRID_ORIGINS.map((key) =>
        [key, on(fields.GridOriginFromMargin) ? doc[key] : fields[key]]));
      setup.LayoutMode = mode;
      if (own(wanted, "chars")) setup.CharsLine = wanted.chars;
      if (own(wanted, "lines")) {
        const bottom = setup.BottomMargin;
        const height = setup.PageHeight;
        const temporary = height - setup.TopMargin - wanted.line_pitch * wanted.lines / 20;
        demand(Number.isFinite(temporary) && temporary >= 0 && temporary < height,
          "WPS_NATIVE_PLAN_SECTION_GRID_UNSUPPORTED", { property_origin: "text_grid", property_name: "BottomMargin" });
        const moveBottom = !gridSame(bottom, temporary);
        try {
          if (moveBottom) setup.BottomMargin = temporary;
          demand(gridSame(setup.BottomMargin, temporary), "WPS_NATIVE_READBACK_MISMATCH",
            { property_origin: "text_grid", property_name: "BottomMargin" });
          setup.LinesPage = wanted.lines;
        } finally {
          if (moveBottom) setup.BottomMargin = bottom;
        }
        demand(gridSame(setup.BottomMargin, bottom), "WPS_NATIVE_READBACK_MISMATCH",
          { property_origin: "text_grid", property_name: "BottomMargin" });
      }
      for (const key of DRAWING_NUMBERS) if (!gridSame(doc[key], fields[key])) doc[key] = fields[key];
      verify();
      return expected.length;
    } };
  }

  const TITLE_BLANK_WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main";
  const TITLE_BLANK_PKG = "http://schemas.microsoft.com/office/2006/xmlPackage";
  const TITLE_BLANK_WORD14 = "http://schemas.microsoft.com/office/word/2010/wordml";
  function nativeBody(xml, withFontContext = false) {
    demand(typeof DOMParser === "function" && !/<!DOCTYPE|<!ENTITY/i.test(xml), "WPS_NATIVE_PLAN_STRUCTURE_UNSUPPORTED");
    const root = new DOMParser().parseFromString(xml, "application/xml");
    const exactNodes = (el, ns, key) => Array.from(el.childNodes).filter(n => n.namespaceURI === ns && n.localName === key);
    demand(root.documentElement?.namespaceURI === TITLE_BLANK_PKG, "WPS_NATIVE_PLAN_STRUCTURE_UNSUPPORTED");
    const dem = exactNodes(root.documentElement, TITLE_BLANK_PKG, "part").filter(n =>
      n.getAttributeNS(TITLE_BLANK_PKG, "name") === "/word/document.xml");
    const data = dem.length === 1 && exactNodes(dem[0], TITLE_BLANK_PKG, "xmlData");
    const story = data?.length === 1 && exactNodes(data[0], TITLE_BLANK_WORD, "document");
    const body = story?.length === 1 && exactNodes(story[0], TITLE_BLANK_WORD, "body");
    demand(body?.length === 1, "WPS_NATIVE_PLAN_STRUCTURE_UNSUPPORTED");
    if (!withFontContext) return body[0];
    const stylePart = exactNodes(root.documentElement, TITLE_BLANK_PKG, "part").filter(n =>
      n.getAttributeNS(TITLE_BLANK_PKG, "name") === "/word/styles.xml");
    const styleData = stylePart.length === 1 && exactNodes(stylePart[0], TITLE_BLANK_PKG, "xmlData");
    const styles = styleData?.length === 1 && exactNodes(styleData[0], TITLE_BLANK_WORD, "styles");
    return { body: body[0], styles: styles?.length === 1 ? styles[0] : null };
  }

  // Long, simple main stories can prove physical rows using one native body
  // text plus true native bounds and ParaIDs, checked against the live XML.
  // Any uncertain structure uses the existing full native capture instead.
  function capturePhysicalRows(doc, snapshot) {
    const W = TITLE_BLANK_WORD, W14 = TITLE_BLANK_WORD14;
    const elements = node => Array.from(node.childNodes).filter(n => n.nodeType === 1);
    const w = (node, name) => elements(node).filter(n => n.namespaceURI === W && n.localName === name);
    const val = (node, name) => node.getAttributeNS(W, name);
    const require = ok => { if (!ok) throw new Error("unproven_physical_rows"); };
    const contains = (node, name) => {
      const pending = [node];
      while (pending.length) {
        const el = pending.pop();
        if (el.namespaceURI === W && el.localName === name) return true;
        pending.push(...elements(el));
      }
      return false;
    };
    try {
      const paragraphs = doc.Paragraphs, count = paragraphs?.Count;
      // Reserve this path for long documents; small documents retain the already
      // profiled native capture and avoid an extra XML read solely for this proof.
      if (!Number.isInteger(count) || count < 100) return null;
      require(doc.Tables?.Count === 0 && doc.Lists?.Count === 0 && doc.InlineShapes?.Count === 0);
      const xml = typeof snapshot === "function" ? snapshot() : snapshot;
      const { body, styles } = nativeBody(xml, true);
      require(styles && !w(styles, "docDefaults").some(n => contains(n, "numPr")));
      const nodes = elements(body), last = nodes[nodes.length - 1];
      require(nodes.length === count + 1 && last.namespaceURI === W && last.localName === "sectPr" &&
        nodes.slice(0, -1).every(n => n.namespaceURI === W && n.localName === "p"));
      const styleMap = new Map(), defaults = [], checked = new Set();
      for (const s of w(styles, "style")) {
        if (val(s, "type") !== "paragraph") continue;
        const id = val(s, "styleId");
        require(id && !styleMap.has(id));
        styleMap.set(id, s);
        if (["1", "true", "on"].includes(val(s, "default"))) defaults.push(id);
      }
      require(defaults.length === 1);
      function unnumbered(id) {
        const seen = new Set();
        while (id !== null && !checked.has(id)) {
          require(id && !seen.has(id) && styleMap.has(id));
          seen.add(id);
          const s = styleMap.get(id), parents = w(s, "basedOn");
          require(!contains(s, "numPr") && parents.length <= 1);
          id = parents.length ? val(parents[0], "val") : null;
          if (parents.length) require(id);
        }
        for (const id of seen) checked.add(id);
      }
      const content = doc.Content, base = content?.Start, end = content?.End, text = content?.Text;
      require(Number.isInteger(base) && Number.isInteger(end) && base >= 0 && end >= base &&
        typeof text === "string" && text.length === end - base);
      const ids = new Set(), marks = new Map(), rows = [];
      let previousEnd = base;
      for (let i = 0; i < count; i++) {
        const p = nodes[i], properties = w(p, "pPr");
        require(properties.length <= 1);
        let style = defaults[0];
        if (properties.length) {
          require(!["numPr", "sectPr", "pPrChange"].some(name => contains(properties[0], name)));
          const sid = w(properties[0], "pStyle");
          require(sid.length <= 1);
          if (sid.length) style = val(sid[0], "val");
        }
        require(style); unnumbered(style);
        let expected = "";
        for (const x of elements(p)) {
          require(x.namespaceURI === W);
          if (x.localName === "pPr") continue;
          if (["bookmarkStart", "bookmarkEnd"].includes(x.localName)) {
            const id = val(x, "id"), old = marks.get(id);
            require(id !== null && !elements(x).length);
            if (x.localName === "bookmarkStart") { require(old === undefined); marks.set(id, 1); }
            else { require(old === 1); marks.set(id, 0); }
            continue;
          }
          require(x.localName === "r");
          for (const y of elements(x)) {
            require(y.namespaceURI === W);
            if (y.localName === "rPr") { require(!contains(y, "rPrChange")); continue; }
            if (y.localName === "t") {
              require(!elements(y).length && Array.from(y.childNodes).every(n => n.nodeType === 3));
              expected += Array.from(y.childNodes).map(n => n.nodeValue).join("");
              continue;
            }
            if (y.localName === "br") {
              const kind = val(y, "type") ?? "textWrapping";
              require(["textWrapping", "page"].includes(kind) && !elements(y).length);
              expected += kind === "page" ? "\f" : "\v";
              continue;
            }
            require(false);
          }
        }
        const xmlId = p.getAttributeNS(W14, "paraId");
        require(/^[0-9a-f]{8}$/i.test(xmlId ?? ""));
        const id = Number.parseInt(xmlId, 16), native = paragraphs.Item(i + 1), range = native.Range;
        const start = range.Start, stop = range.End;
        require(id > 0 && id <= 0x7fffffff && !ids.has(id) && native.ParaID === id &&
          start === previousEnd && Number.isInteger(stop) && stop > start && stop <= end);
        const actual = text.slice(start - base, stop - base);
        require(actual === expected + "\r");
        ids.add(id); previousEnd = stop;
        rows.push({ native_para_id: id, host_paragraph_id: `main:${String(i).padStart(6, "0")}`,
          host_paragraph_index: i, story_id: "main", story_type: "main", story_paragraph_index: i,
          section_index: null, is_in_table: false, range_start: start, range_end: stop, raw_text: expected });
      }
      require(previousEnd === end && [...marks.values()].every(value => value === 0));
      return rows;
    } catch (_) {
      // No partially inferred row can enter the plan. Full original capture
      // remains responsible for reporting any actual native failure.
      return null;
    }
  }

  // A complex main story may still have many independently provable ordinary
  // paragraphs. The native interval witnesses prevent a table/list/picture
  // range from being mistaken for a plain body paragraph, even if IDs repeat.
  function capturePartialPhysicalRows(doc, snapshot) {
    const W=TITLE_BLANK_WORD, W14=TITLE_BLANK_WORD14;
    const elements=n=>Array.from(n.childNodes).filter(x=>x.nodeType===1);
    const w=(n,name)=>elements(n).filter(x=>x.namespaceURI===W&&x.localName===name);
    const val=(n,name)=>n.getAttributeNS(W,name);
    const require=ok=>{if(!ok)throw new Error('unproven_partial_physical_rows');};
    function contains(n,name){return n.namespaceURI===W&&n.localName===name||elements(n).some(x=>contains(x,name));}
    function interval(r){const start=r?.Start,end=r?.End;require(Number.isSafeInteger(start)&&Number.isSafeInteger(end)&&start>=0&&end>start);return [start,end];}
    function count(c){const n=c?.Count;require(Number.isSafeInteger(n)&&n>=0);return n;}
    try {
      const paragraphs=doc.Paragraphs,n=count(paragraphs);if(n<100)return null;
      const tables=doc.Tables,shapes=doc.InlineShapes,lists=doc.Lists;
      const tableCount=count(tables),shapeCount=count(shapes),listCount=count(lists);
      const excluded=[];
      for(let i=1;i<=tableCount;i++)excluded.push(interval(tables.Item(i).Range));
      for(let i=1;i<=shapeCount;i++)excluded.push(interval(shapes.Item(i).Range));
      if(listCount){
        for(let i=1;i<=listCount;i++){
          const members=lists.Item(i).ListParagraphs,m=count(members);require(m>0);
          for(let j=1;j<=m;j++)excluded.push(interval(members.Item(j).Range));
        }
      }
      // Coalesce protected intervals once; checking each ordinary row is
      // logarithmic even when the document contains many lists or objects.
      excluded.sort((a,b)=>a[0]-b[0]);
      const blocked=[];
      for(const span of excluded){const last=blocked[blocked.length-1];if(last&&span[0]<=last[1])last[1]=Math.max(last[1],span[1]);else blocked.push(span);}
      function overlaps(start,end){let lo=0,hi=blocked.length;while(lo<hi){const mid=(lo+hi)>>>1;if(blocked[mid][1]<=start)lo=mid+1;else hi=mid;}return lo<blocked.length&&blocked[lo][0]<end;}
      const {body,styles}=nativeBody(typeof snapshot==='function'?snapshot():snapshot,true);
      require(styles&&!w(styles,'docDefaults').some(x=>contains(x,'numPr')));
      const nodes=elements(body),endNode=nodes[nodes.length-1];
      require(endNode?.namespaceURI===W&&endNode.localName==='sectPr');
      require(tableCount>=nodes.filter(x=>x.namespaceURI===W&&x.localName==='tbl').length);
      const styleMap=new Map(),defaults=[],checked=new Set();
      for(const s of w(styles,'style')){
        if(val(s,'type')!=='paragraph')continue;
        const id=val(s,'styleId');require(id&&!styleMap.has(id));styleMap.set(id,s);
        if(['1','true','on'].includes(val(s,'default')))defaults.push(id);
      }
      require(defaults.length===1);
      function unnumbered(id){
        const seen=new Set();
        while(id!==null&&!checked.has(id)){
          if(!id||seen.has(id)||!styleMap.has(id))return false;
          seen.add(id);const s=styleMap.get(id),parents=w(s,'basedOn');
          if(contains(s,'numPr')||parents.length>1)return false;
          id=parents.length?val(parents[0],'val'):null;if(parents.length&&!id)return false;
        }
        for(const id of seen)checked.add(id);return true;
      }
      function xmlId(p){const s=p.getAttributeNS(W14,'paraId');if(!/^[0-9a-f]{8}$/i.test(s??''))return null;const id=Number.parseInt(s,16);return id>0&&id<=0x7fffffff?id:null;}
      const allIds=new Map();
      function ids(el){if(el.namespaceURI===W&&el.localName==='p'){const id=xmlId(el);if(id!==null)allIds.set(id,(allIds.get(id)||0)+1);}for(const x of elements(el))ids(x);}
      ids(body);
      const plain=new Map();
      for(const p of w(body,'p')){
        const id=xmlId(p);if(id===null||allIds.get(id)!==1)continue;
        const props=w(p,'pPr');if(props.length>1)continue;
        let style=defaults[0],text='',ok=true;
        if(props.length){if(['numPr','sectPr','pPrChange'].some(k=>contains(props[0],k)))continue;const sid=w(props[0],'pStyle');if(sid.length>1)continue;if(sid.length)style=val(sid[0],'val');}
        if(!style||!unnumbered(style))continue;
        for(const r of elements(p)){
          if(r.namespaceURI!==W){ok=false;break;}if(r.localName==='pPr')continue;
          if(r.localName!=='r'){ok=false;break;}
          for(const x of elements(r)){
            if(x.namespaceURI!==W){ok=false;break;}
            if(x.localName==='rPr'){if(contains(x,'rPrChange'))ok=false;continue;}
            if(x.localName==='t'&&Array.from(x.childNodes).every(y=>y.nodeType===3)){text+=Array.from(x.childNodes).map(y=>y.nodeValue).join('');continue;}
            if(x.localName==='br'&&!elements(x).length&&['textWrapping','page'].includes(val(x,'type')??'textWrapping')){text+=(val(x,'type')==='page'?'\f':'\v');continue;}
            if(x.localName==='tab'&&!elements(x).length){text+='\t';continue;}
            ok=false;break;
          }
          if(!ok)break;
        }
        if(ok)plain.set(id,text);
      }
      if(!plain.size)return null;
      const content=doc.Content,base=content?.Start,limit=content?.End,allText=content?.Text;
      require(Number.isSafeInteger(base)&&Number.isSafeInteger(limit)&&limit>=base&&typeof allText==='string');
      const sliceable=allText.length===limit-base;
      const nativeIds=new Set(),rows=Array(n).fill(null);
      for(let i=0;i<n;i++){
        const p=paragraphs.Item(i+1),r=p.Range,start=r.Start,end=r.End;
        require(Number.isSafeInteger(start)&&Number.isSafeInteger(end)&&start>=base&&end<=limit&&end>start);
        if(overlaps(start,end))continue;
        const id=p.ParaID;require(id!==undefined);
        if(!Number.isSafeInteger(id)||id<=0||id>0x7fffffff)continue;
        require(!nativeIds.has(id));nativeIds.add(id);
        const text=plain.get(id);if(text===undefined)continue;
        const actual=sliceable?allText.slice(start-base,end-base):r.Text;
        if(actual!==text+'\r'||end-start!==text.length+1)continue;
        rows[i]={native_para_id:id,host_paragraph_id:`main:${String(i).padStart(6,'0')}`,host_paragraph_index:i,story_id:'main',story_type:'main',story_paragraph_index:i,section_index:null,is_in_table:false,range_start:start,range_end:end,raw_text:text};
      }
      return rows.some(Boolean)?rows:null;
    }catch(_){
      // This is only optional positive evidence. Any unavailable/ambiguous
      // native collection or XML means the original capture owns the result.
      return null;
    }
  }

  // Holder for a synchronous, phase-owned already parsed Flat OPC main body.
  // Exact direct properties only; this does not resolve a style chain or an effective font family.
  const READBACK_UNKNOWN = Symbol("unproven_native_font");
  const DIRECT_FONT_KEYS = Object.freeze({ Size: "sz", Bold: "b", Italic: "i", Color: "color", Underline: "u",
    NameAscii: "rFonts", NameFarEast: "rFonts", NameOther: "rFonts" });
  const EXPLICIT_FONT_SLOTS = Object.freeze({ NameAscii: "ascii", NameFarEast: "eastAsia", NameOther: "hAnsi" });
  const LITERAL_FONT_SLOT_ATTRIBUTES = new Set(Object.values(EXPLICIT_FONT_SLOTS));
  const EXPLICIT_UNDERLINE = Object.freeze({ none: 0, single: 1, words: 2, double: 3, dotted: 4 });
  const SIMPLE_FONT_TEXT = /^[\u0020-\u007e\u3000-\u303f\u3400-\u9fff\uff00-\uffef]+$/u;
  const PACKET_TEXT = /^[\u0020-\u007e\u00b7\u2014\u201c\u201d\u3000-\u303f\u3400-\u9fff\uff00-\uffef]+$/u;
  const FONT_AMBIGUITY = new Set(["rStyle", "rtl", "cs", "oMath", "lang", "rPrChange"]);
  const SCRIPT_SWITCHES = new Set(["bidi", "rtl", "cs"]);
  const COMPLEX_COUNTERPART = Object.freeze({ Size: "szCs", Bold: "bCs", Italic: "iCs" });
  const readbackChild = (node, name) =>
    node.nodeType === 1 && node.namespaceURI === TITLE_BLANK_WORD && node.localName === name;
  const readbackWhitespace = (node) =>
    node.nodeType === 3 && !String(node.nodeValue ?? "").trim();

  function forcesComplexFont(node) {
    return node.namespaceURI === TITLE_BLANK_WORD && (SCRIPT_SWITCHES.has(node.localName) ||
      (node.localName === "rFonts" && node.getAttributeNS(TITLE_BLANK_WORD, "hint") === "cs"));
  }
  function nativeFontContext(styles) {
    if (!styles) return false;
    // Do not infer effective complex-script behavior from defaults or an inherited
    // style. Until an exact chain proof exists, any such switch retains live checks.
    const pending = [styles];
    while (pending.length) {
      const element = pending.pop();
      if (forcesComplexFont(element)) return false;
      for (const child of Array.from(element.childNodes)) if (child.nodeType === 1) pending.push(child);
    }
    return true;
  }
  function parseDirectFontValue(pr, key) {
    const field = DIRECT_FONT_KEYS[key];
    if (!field) return READBACK_UNKNOWN;
    const children = Array.from(pr.childNodes);
    if (children.some(n => n.nodeType === 1 ? n.namespaceURI !== TITLE_BLANK_WORD ||
        FONT_AMBIGUITY.has(n.localName) || forcesComplexFont(n) ||
        n.localName === COMPLEX_COUNTERPART[key] || (key === "Size" && n.localName === "vertAlign") : !readbackWhitespace(n))) {
      return READBACK_UNKNOWN;
    }
    const candidates = children.filter(n => readbackChild(n, field));
    if (candidates.length !== 1 || Array.from(candidates[0].childNodes).some(n => !readbackWhitespace(n))) {
      return READBACK_UNKNOWN;
    }
    const candidate = candidates[0];
    if (own(EXPLICIT_FONT_SLOTS, key)) {
      // Prove this declared WPS font slot only. Never resolve a theme, inherit
      // another slot, or infer which installed face produced visible glyphs.
      if (Array.from(candidate.attributes).some(a => a.namespaceURI !== TITLE_BLANK_WORD ||
          !LITERAL_FONT_SLOT_ATTRIBUTES.has(a.localName))) return READBACK_UNKNOWN;
      const name = candidate.getAttributeNS(TITLE_BLANK_WORD, EXPLICIT_FONT_SLOTS[key]);
      return typeof name === "string" && name.length > 0 && name.length <= 128 && name.trim() === name &&
        !/[\u0000-\u001f\u007f-\u009f\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]/u.test(name) ? name : READBACK_UNKNOWN;
    }
    if (Array.from(candidate.attributes).some(a => a.namespaceURI !== TITLE_BLANK_WORD || a.localName !== "val")) {
      return READBACK_UNKNOWN;
    }
    const value = candidate.getAttributeNS(TITLE_BLANK_WORD, "val");
    if (key === "Color") {
      // WPS WdColor is packed BGR. A theme, auto or unspecified color remains native.
      return value?.length === 6 && /^[\da-f]{6}$/i.test(value)
        ? Number.parseInt(value.slice(4, 6) + value.slice(2, 4) + value.slice(0, 2), 16) : READBACK_UNKNOWN;
    }
    if (key === "Underline") return own(EXPLICIT_UNDERLINE, value) ? EXPLICIT_UNDERLINE[value] : READBACK_UNKNOWN;
    if (key === "Size") return /^[1-9]\d{0,4}$/.test(value ?? "") ? Number(value) / 2 : READBACK_UNKNOWN;
    if (value === null || ["1", "on", "true"].includes(value)) return true;
    if (["0", "off", "false"].includes(value)) return false;
    return READBACK_UNKNOWN;
  }

  function literalFontSpans(paragraph, witness, textPattern=SIMPLE_FONT_TEXT) {
    const groups = [];
    let position = witness.start, text = "", paragraphPr = 0, seenRun = false;
    const append = (run, props, unproven = false) => {
      if (!run) return true;
      if (!unproven && !textPattern.test(run)) return false;
      const end = position + run.length;
      groups.push({ position, end, props, parsed: new Map(), unproven });
      position = end; text += run;
      return true;
    };
    for (const child of Array.from(paragraph.childNodes)) {
      if (readbackWhitespace(child)) continue;
      if (readbackChild(child, "pPr") && ++paragraphPr === 1 && !seenRun) {
        if (Array.from(child.childNodes).some(n => n.nodeType === 1 && forcesComplexFont(n))) return null;
        continue;
      }
      if (!readbackChild(child, "r")) return null;
      seenRun = true;
      let run = "", props = null, seenText = false;
      for (const node of Array.from(child.childNodes)) {
        if (readbackWhitespace(node)) continue;
        if (readbackChild(node, "rPr") && !props && !seenText) props = node;
        else if (readbackChild(node, "t") && Array.from(node.childNodes).every(n => n.nodeType === 3)) {
          seenText = true; run += Array.from(node.childNodes).map(n => n.nodeValue).join("");
        } else if (readbackChild(node,"br") && Array.from(node.attributes).length===1 &&
                   node.getAttributeNS(TITLE_BLANK_WORD,"type")==="textWrapping" &&
                   Array.from(node.childNodes).every(readbackWhitespace)) {
          seenText = true;
          if (!append(run,props)) return null;
          run = "";
          // The break gets its own opaque one-unit interval. Native proof
          // remains mandatory for the marker and any range spanning it.
          append("\v",null,true);
        } else return null; // page/column breaks, fields, drawings, tabs etc.
      }
      if (!append(run,props)) return null;
    }
    return text === witness.text && position === witness.start + witness.text.length ? groups : null;
  }
  // Compare source metadata independently of the packet compiler and target
  // font oracle. Planned properties are checked separately at final readback.
  const PACKET_SLOT=Object.freeze({...EXPLICIT_FONT_SLOTS,NameBi:"cs"});
  const PACKET_PROP=Object.freeze({...DIRECT_FONT_KEYS,SizeBi:"szCs",BoldBi:"bCs",ItalicBi:"iCs",
    Spacing:"spacing",Superscript:"vertAlign",Subscript:"vertAlign"});
  function packetPreservationSignature(paragraph,witness,masks){
    if(!paragraph)return null;
    const groups=literalFontSpans(paragraph,witness,PACKET_TEXT);
    if(!groups?.length||groups.some(group=>group.unproven))return null;
    const ppr=Array.from(paragraph.childNodes).filter(node=>readbackChild(node,"pPr"));
    if(ppr.length>1)return null;
    const marks=Array.from(ppr[0]?.childNodes||[]).filter(node=>readbackChild(node,"rPr"));
    if(marks.length>1)return null;
    const mark=marks[0];
    const markShape=mark&&(Array.from(mark.childNodes).some(n=>!readbackWhitespace(n))||mark.attributes.length)?exactBodyShape(mark):null;
    const spans=[];
    let groupIndex=0,maskIndex=0,at=0;
    while(at<witness.text.length){
      const group=groups[groupIndex],mask=masks[maskIndex];
      if(!group||!mask||group.position-witness.start>at||mask.start>at)return null;
      const end=Math.min(group.end-witness.start,mask.end);
      if(end<=at)return null;
      const excludedSlots=new Set(mask.keys.filter(k=>own(PACKET_SLOT,k)).map(k=>PACKET_SLOT[k]));
      const excludedProps=new Set(mask.keys.filter(k=>own(PACKET_PROP,k)&&!own(PACKET_SLOT,k)).map(k=>PACKET_PROP[k]));
      const properties=[];
      for(const n of Array.from(group.props?.childNodes||[])){
        if(readbackWhitespace(n))continue;
        if(n.nodeType!==1||n.namespaceURI!==TITLE_BLANK_WORD)return null;
        if(n.localName==="rFonts"){
          const attrs=Array.from(n.attributes).filter(a=>a.namespaceURI!==TITLE_BLANK_WORD||!excludedSlots.has(a.localName))
            .map(a=>[a.namespaceURI,a.localName,a.value]).sort();
          if(attrs.length||Array.from(n.childNodes).some(c=>!readbackWhitespace(c)))properties.push(JSON.stringify(["rFonts",attrs]));
        }else if(!excludedProps.has(n.localName))properties.push(exactBodyShape(n));
      }
      const signature=JSON.stringify(properties.sort()),previous=spans.at(-1);
      if(previous&&previous[1]===signature)previous[0]=end;
      else spans.push([end,signature]);
      at=end;
      if(group.end-witness.start===at)groupIndex++;
      if(mask.end===at)maskIndex++;
    }
    return JSON.stringify([markShape,spans]);
  }

  function measuredLiteralFontOptions(doc) {
    // These WPS language options were both on during the independent slot
    // witness. Other or unavailable host settings use the original live getters.
    try {
      const options = doc.Application?.Options;
      return on(options?.ApplyFarEastFontsToAscii) && on(options?.ConvertHighAnsiToFarEast);
    } catch (_) { return false; }
  }

  function boundNativeFontReadback({ body, styles }, directRgbUnderline, directFontSlots = false, textPattern=SIMPLE_FONT_TEXT) {
    if (!nativeFontContext(styles)) return () => READBACK_UNKNOWN;
    const paragraphs = Array.from(body.childNodes).filter(el => readbackChild(el, "p"));
    const cached = new Map();
    const groupsFor = (witness) => {
      if (!cached.has(witness)) cached.set(witness, literalFontSpans(paragraphs[witness.index], witness,textPattern));
      return cached.get(witness);
    };
    const lookup = (range, key) => {
      const witness = range?.row;
      if (!witness || !own(DIRECT_FONT_KEYS, key) ||
          (!directRgbUnderline && (key === "Color" || key === "Underline")) ||
          (!directFontSlots && own(EXPLICIT_FONT_SLOTS, key)) || !Number.isSafeInteger(witness.index) ||
          !Number.isSafeInteger(witness.start) || typeof witness.text !== "string" ||
          !Number.isSafeInteger(range.start) || !Number.isSafeInteger(range.end) || range.end <= range.start ||
          range.start < witness.start || range.end > witness.start + witness.text.length ||
          !utf16Boundary(witness.text, range.start - witness.start) ||
          !utf16Boundary(witness.text, range.end - witness.start)) return READBACK_UNKNOWN;
      const paragraph = paragraphs[witness.index];
      if (!paragraph) return READBACK_UNKNOWN;
      const groups = groupsFor(witness);
      if (!groups) return READBACK_UNKNOWN;
      let first = 0, last = groups.length;
      while (first < last) {
        const pivot = (first + last) >>> 1;
        if (groups[pivot].end <= range.start) first = pivot + 1;
        else last = pivot;
      }
      let coveredThrough = range.start, value = READBACK_UNKNOWN;
      for (; first < groups.length; first++) {
        const group = groups[first];
        if (group.position > coveredThrough || !group.props) return READBACK_UNKNOWN;
        if (!group.parsed.has(key)) group.parsed.set(key, parseDirectFontValue(group.props, key));
        const actual = group.parsed.get(key);
        if (actual === READBACK_UNKNOWN || (value !== READBACK_UNKNOWN && value !== actual)) return READBACK_UNKNOWN;
        value = actual;
        coveredThrough = group.end;
        if (coveredThrough >= range.end) {
          // Language settings matter only if every span proved this literal slot.
          if (own(EXPLICIT_FONT_SLOTS, key) && typeof directFontSlots === "function") {
            directFontSlots = directFontSlots();
            if (!directFontSlots) return READBACK_UNKNOWN;
          }
          return value;
        }
      }
      return READBACK_UNKNOWN;
    };
    lookup.sourceSpans = witness => paragraphs[witness.index] ? groupsFor(witness) : null;
    lookup.allowsNativeBi = (witness, start, end) => {
      if (!paragraphs[witness.index]) return false;
      const groups = groupsFor(witness);
      if (!groups) return false;
      let reviewed = start, firstFonts;
      for (const group of groups) {
        if (group.end <= reviewed) continue;
        if (group.position > reviewed || group.unproven) return false;
        const props = group.props ? Array.from(group.props.childNodes) : [];
        if (props.some(node => node.nodeType === 1 &&
            (node.namespaceURI !== TITLE_BLANK_WORD || forcesComplexFont(node) ||
             FONT_AMBIGUITY.has(node.localName)))) return false;
        const fonts = props.filter(node => readbackChild(node, "rFonts"));
        if (fonts.length > 1) return false;
        const signature = fonts.length ? JSON.stringify(Array.from(fonts[0].attributes)
          .map(attr => [attr.namespaceURI, attr.localName, attr.value]).sort()) : "";
        if (firstFonts === undefined) firstFonts = signature;
        else if (firstFonts !== signature) return false;
        reviewed = group.end;
        if (reviewed >= end) return true;
      }
      return false;
    };
    return lookup;
  }

  // WPS 30321 can return Underline=0 for a range containing explicit
  // none/single runs (real long-source witness). XML supplies boundaries,
  // never the native values of a mixed range. Keep the check on simple,
  // exactly bound text and compare direct underline / character-style markup.
  function underlineBoundaryProof({body}, textPattern=SIMPLE_FONT_TEXT, strict=false) {
    const paragraphs = Array.from(body.childNodes).filter(el => readbackChild(el, "p"));
    const cache = new Map();
    return ({row, start, end}) => {
      if (!row || !paragraphs[row.index] || start < row.start || end > row.start+row.text.length ||
          end <= start || !utf16Boundary(row.text,start-row.start) || !utf16Boundary(row.text,end-row.start)) return strict?null:[];
      try {
        if (!cache.has(row)) {
          const spans = literalFontSpans(paragraphs[row.index], row, textPattern);
          if(strict&&(!spans||spans.some(s=>s.unproven)))return null;
          const transitions = [];
          let prior;
          for (const span of spans ?? []) {
            const signature=span.unproven?"<unproven-break>":JSON.stringify(Array.from(span.props?.childNodes ?? [])
              .filter(n => readbackChild(n,"u") || readbackChild(n,"rStyle")).map(exactBodyShape));
            if (prior !== undefined && prior !== signature) transitions.push(span.position);
            prior=signature;
          }
          cache.set(row,transitions);
        }
        const transitions=cache.get(row);
        let first=0,last=transitions.length;
        while(first<last){
          const pivot=(first+last)>>>1;
          if(transitions[pivot]<=start)first=pivot+1;else last=pivot;
        }
        const boundaries=[];
        for(;first<transitions.length&&transitions[first]<end;first++)boundaries.push(transitions[first]);
        return boundaries;
      } catch (_) { /* No optional boundary witness. */ }
      return strict?null:[];
    };
  }

  // Exact-build final direct paragraph evidence: 92 simple live paragraphs,
  // 552 matching native checks (alignment, two keep flags, widow off, exact
  // line rule/value). SpaceBefore/After disagree on this host: never infer
  // them, character-unit indents, style binding, or implicit defaults here.
  function boundDirectParagraphReadback({body,styles}, ordinaryOnly = false) {
    const W=TITLE_BLANK_WORD,unknown=READBACK_UNKNOWN;
    const elements=n=>Array.from(n?.childNodes??[]).filter(x=>x.nodeType===1);
    const children=(n,key)=>elements(n).filter(x=>readbackChild(x,key));
    const one=(n,key)=>{
      const nodes=children(n,key);
      if(nodes.length>1)throw Error("duplicate_paragraph_property");
      return nodes[0]??null;
    };
    const val=(n,key)=>n?.getAttributeNS(W,key)??null;
    const literal=n=>n && !elements(n).length &&
      Array.from(n.attributes).every(a=>a.namespaceURI===W&&a.localName==="val");
    const prohibited=new Set(["numPr","sectPr","pPrChange","bidi","framePr","textDirection"]);
    const simple=pp=>!elements(pp).some(n=>n.namespaceURI!==W||prohibited.has(n.localName));
    const rows=children(body,"p"), byId=new Map(), defaults=[], safeStyles=new Map(), cache=new Map();
    try {
      for(const s of children(styles,"style")){
        if(val(s,"type")!=="paragraph")continue;
        const id=val(s,"styleId");
        if(!id||byId.has(id))return ()=>unknown;
        byId.set(id,s);
        if(["1","true","on"].includes(val(s,"default")))defaults.push(id);
      }
      if(defaults.length!==1 || !simple(one(one(one(styles,"docDefaults"),"pPrDefault"),"pPr")))return ()=>unknown;
    }catch(_){return ()=>unknown;}
    const styleSafe=id=>{
      if(!id)return false;
      if(safeStyles.has(id))return safeStyles.get(id);
      let current=id,seen=new Set();
      try{
        while(current){
          if(seen.has(current)||!byId.has(current))throw Error("unbound_paragraph_style");
          seen.add(current);
          const s=byId.get(current);
          if(!simple(one(s,"pPr")))throw Error("complex_paragraph_style");
          const base=one(s,"basedOn");
          current=base?val(base,"val"):null;
          if(base&&(!literal(base)||!current))throw Error("unbound_paragraph_style");
        }
        safeStyles.set(id,true);
      }catch(_){safeStyles.set(id,false);}
      return safeStyles.get(id);
    };
    const keys={KeepWithNext:"keepNext",KeepTogether:"keepLines",WidowControl:"widowControl"};
    const alignment={left:0,center:1,right:2,both:3};
    return (witness,key)=>{
      if(!witness||typeof witness.text!=="string"||witness.text.includes("\v")||(!own(keys,key)&&!["Alignment","LineSpacingRule","LineSpacing"].includes(key)))return unknown;
      try{
        if(!cache.has(witness)){
          const p=rows[witness.index],pp=p&&one(p,"pPr"),ps=one(pp,"pStyle");
          const spans = pp && literalFontSpans(p,witness);
          cache.set(witness,pp&&simple(pp)&&(!ps||literal(ps))&&styleSafe(ps?val(ps,"val"):defaults[0])&&
            (!ordinaryOnly||!spans||spans.length===1&&!spans[0].unproven)?pp:null);
        }
        const pp=cache.get(witness);
        if(!pp)return unknown;
        if(own(keys,key)){
          const n=one(pp,keys[key]);if(!literal(n))return unknown;
          const v=val(n,"val");
          if(![null,"1","true","on","0","false","off"].includes(v))return unknown;
          const enabled=[null,"1","true","on"].includes(v);
          return key==="WidowControl"&&enabled?unknown:enabled;
        }
        if(key==="Alignment"){
          const n=one(pp,"jc"),v=val(n,"val");
          return literal(n)&&own(alignment,v)?alignment[v]:unknown;
        }
        const n=one(pp,"spacing"),v=val(n,"line");
        if(!n||elements(n).length||Array.from(n.attributes).some(a=>a.namespaceURI!==W||
          !["before","after","beforeLines","afterLines","beforeAutospacing","afterAutospacing","line","lineRule"].includes(a.localName))||
          val(n,"lineRule")!=="exact"||typeof v!=="string"||!/^\d{1,6}$/.test(v)||Number(v)<=0)return unknown;
        return key==="LineSpacingRule"?4:Number(v)/20;
      }catch(_){return unknown;}
    };
  }

  // Exact source and stage evidence for a previously mixed Underline row.
  function createMixedUnderlineEvidence({same,valid,unknown,explicit,boundary}) {
    const enumU=v=>Number.isInteger(v)&&v>=0&&v<=4;
    const wEq=(a,b)=>!!a&&!!b&&a.start===b.start&&a.end===b.end&&a.row?.index===b.row?.index&&a.row?.start===b.row?.start&&a.row?.text===b.row?.text;
    const bounded=(w,a,b)=>Number.isSafeInteger(a)&&Number.isSafeInteger(b)&&w.start<=a&&a<b&&b<=w.start+w.text.length&&boundary(w.text,a-w.start)&&boundary(w.text,b-w.start);
    function exactGroups(w,groups,source){
      if(!Array.isArray(groups)||!groups.length)return null;
      const result=[];let at=w.start;
      for(const g of groups){
        if(g.unproven||g.position!==at||!bounded(w,g.position,g.end))return null;
        const value=explicit(g.props);
        if(source?value!==0&&value!==1:value!==unknown&&!enumU(value))return null;
        result.push({a:g.position,b:g.end,v:value});at=g.end;
      }
      return at===w.start+w.text.length?result:null;
    }
    function operationRecords(w,ops){
      if(!Array.isArray(ops)||!ops.length)return null;
      const entries=new Map(),underline=[],seen=new Set();
      for(const op of ops){
        const x=op.fontReadback,y=op.packetFontWitness;
        if(op.group!=='font'||op.pinLocal||!x||!y||!wEq(x,y)||x.row.index!==w.index||x.row.start!==w.start||x.row.text!==w.text||
            !bounded(w,x.start,x.end)||!valid(op.key,op.original)||!valid(op.key,op.value)||entries.has(op))return null;
        const identity=op.key+':'+x.start+':'+x.end;if(seen.has(identity))return null;seen.add(identity);
        const e={op,key:op.key,a:x.start,b:x.end,original:op.original,target:op.value,xml:!!op.originalXmlProven};entries.set(op,e);
        if(op.key==='Underline'){
          if(!enumU(e.original)||!enumU(e.target))return null;
          underline.push(e);
        }
      }
      underline.sort((a,b)=>a.a-b.a||a.b-b.b);
      let at=w.start;for(const o of underline){if(o.a!==at)return null;at=o.b;}
      if(at!==w.start+w.text.length)return null;
      return {entries,underline};
    }
    function source(w,groups,ops,get){
      const spans=exactGroups(w,groups,true),bound=operationRecords(w,ops);
      if(!spans||!bound)return null;
      const regimes=[],edges=new Set();
      for(const g of spans){const prior=regimes.at(-1);if(prior&&prior.v===g.v)prior.b=g.b;else{if(prior)edges.add(g.a);regimes.push({...g,needs:0});}}
      if(edges.size===0||new Set(regimes.map(g=>g.v)).size!==2)return null;
      let k=0;for(const op of bound.underline){while(regimes[k]?.b<=op.a)k++;const g=regimes[k];
        if(!g||op.a<g.a||op.b>g.b||!same('Underline',g.v,op.original))return null;
        if(op.xml)g.needs++;
      }
      for(const g of regimes){if(g.needs===0)continue;
        const actual=get(g.a,g.b);
        if(!enumU(actual)||!same('Underline',actual,g.v))return null;
      }
      return {w,entries:bound.entries,sourceEdges:edges,underline:bound.underline};
    }
    function stillBound(receipt,w,ops){
      const next=operationRecords(w,ops);
      if(!receipt||!next||w.index!==receipt.w.index||w.start!==receipt.w.start||w.text!==receipt.w.text||next.entries.size!==receipt.entries.size)return false;
      for(const [op,e] of next.entries){const old=receipt.entries.get(op);if(!old||old.key!==e.key||old.a!==e.a||old.b!==e.b||old.xml!==e.xml||!same(e.key,old.original,e.original)||!same(e.key,old.target,e.target))return false;}
      return true;
    }
    function stage(receipt,w,groups,ops,get){
      if(!stillBound(receipt,w,ops))return null;
      const atoms=exactGroups(w,groups,false);if(!atoms)return null;
      const boundaries=[...new Set([w.start,w.start+w.text.length,...receipt.sourceEdges,...atoms.flatMap(x=>[x.a,x.b]),...receipt.underline.flatMap(x=>[x.a,x.b])])].sort((a,b)=>a-b);
      const segments=[];let i=0;
      for(let j=1;j<boundaries.length;j++){
        const a=boundaries[j-1],b=boundaries[j];while(atoms[i]?.b<=a)i++;const g=atoms[i];if(!g||g.a>a||g.b<b)return null;
        const prior=segments.at(-1);
        if(prior&&prior.b===a&&!receipt.sourceEdges.has(a)&&g.v!==unknown&&prior.v===g.v)prior.b=b;
        else segments.push({a,b,v:g.v});
      }
      for(const g of segments){
        const actual=get(g.a,g.b);
        if(!enumU(actual)||g.v!==unknown&&!same('Underline',actual,g.v))return null;
        g.actual=actual;
      }
      const values=new Map();let cursor=0;
      for(const op of receipt.underline){
        while(segments[cursor]?.b<=op.a)cursor++;
        let h=cursor,covered=op.a,value=undefined;
        while(covered<op.b){const g=segments[h++];if(!g||g.a>covered||g.b<=covered||value!==undefined&&!same('Underline',value,g.actual))return null;value=g.actual;covered=Math.min(g.b,op.b);}
        values.set(op.op,value);
      }
      return values;
    }
    return {source,stage,stillBound};
  }
  // Measured on this exact WPS build over the real long unformatted source
  // (39,031 independently matched original plan fields after adversarial
  // narrowing, with 534/534 synthetic style-property matches); the same-session
  // native/XML/native witness covered 3,545 planned operations without change.
  // Short documents do not benefit. No other build inherits this authority.
  function originalFontProof(doc, plan, xml, documentBatch) {
    if (!documentBatch || plan?.scope_mode !== "whole" || !Array.isArray(plan.paragraphs) ||
        plan.paragraphs.length < 100 || plan.numbering || plan.title_blank_deletions?.length ||
        typeof DOMParser !== "function") return null;
    try {
      if (!WPS_STYLE_PROVEN_BUILDS.has(doc.Application?.Build)) return null;
      const context = nativeBody(xml, true);
      const direct = boundNativeFontReadback(context, true, () => measuredLiteralFontOptions(doc));
      const inherited = boundInheritedFontProof(context);
      const proof = (range, key) => {
        const value = direct(range, key);
        return value !== READBACK_UNKNOWN ? value : inherited(range, key);
      };
      proof.underlineBoundaries = underlineBoundaryProof(context);
      proof.packetUnderlineBoundaries=underlineBoundaryProof(context,PACKET_TEXT,true);
      // Use the exact preflight parser already created; no second source XML
      // export or document-wide DOM parse. Cache lazily for actual candidates.
      proof.localMixedSourceSpans=direct.sourceSpans;
      proof.localMixedSourceId=(index)=>{
        const rows=proof.localMixedSourceRows ||= Array.from(context.body.childNodes).filter(el=>readbackChild(el,"p"));
        const id=rows[index]?.getAttributeNS(TITLE_BLANK_WORD14,"paraId")?.toUpperCase()||null;
        if(!id||!(/^[0-9A-F]{8}$/.test(id))||id==='00000000')return null;
        const ids=proof.localMixedSourceIdCounts ||= rows.reduce((m,node)=>{const k=node.getAttributeNS(TITLE_BLANK_WORD14,"paraId")?.toUpperCase()||null;m.set(k,(m.get(k)||0)+1);return m;},new Map());
        return ids.get(id)===1?id:null;
      };
      // Per-property source transitions: only a pair of independently proven
      // unequal adjacent values can avoid a discarded native parent probe.
      // Cache uniform source evidence separately from mixed fields; no native
      // parent value is inherited, and every child binds its exact live text.
      const transitionsByRow = new Map();
      proof.mixedBoundary = ({row,start,end},key) => {
        if (!["Size","Bold","Italic","Color"].includes(key)) return null;
        try {
          let byKey = transitionsByRow.get(row);
          if (!byKey) transitionsByRow.set(row,byKey=new Map());
          if (!byKey.has(key)) {
            const transitions=[];
            let prior=READBACK_UNKNOWN;
            for (const span of direct.sourceSpans(row)??[]) {
              const value=proof({row,start:span.position,end:span.end},key);
              if (prior!==READBACK_UNKNOWN && value!==READBACK_UNKNOWN && !same(key,prior,value))
                transitions.push(span.position);
              prior=value;
            }
            byKey.set(key,transitions);
          }
          const transitions=byKey.get(key);
          let first=0,last=transitions.length;
          while(first<last){const pivot=(first+last)>>>1;if(transitions[pivot]<=start)first=pivot+1;else last=pivot;}
          if(first===transitions.length||transitions[first]>=end)return null;
          const low=first;
          last=transitions.length;
          while(first<last){const pivot=(first+last)>>>1;if(transitions[pivot]<end)first=pivot+1;else last=pivot;}
          return transitions[(low+first-1)>>>1];
        }catch(_){return null;}
      };
      proof.proven = 0;
      proof.native = 0;
      return proof;
    } catch (_) {
      // Optional literal evidence is unavailable; the existing exact native
      // preflight owns every original value. Never relax the final readback.
      return null;
    }
  }

  // One style-chain interpreter, with separately witnessed original and
  // final-readback field sets. Unknown theme/script/toggle states are native.
  function boundInheritedFontProof({body,styles},literalFontOptions=false,finalReadback=false,textPattern=SIMPLE_FONT_TEXT) {
    const unknown=READBACK_UNKNOWN,W=TITLE_BLANK_WORD;
    const e=n=>Array.from(n?.childNodes??[]).filter(x=>x.nodeType===1);
    const w=(n,k)=>e(n).filter(x=>x.namespaceURI===W&&x.localName===k);
    const one=(n,k)=>{const a=w(n,k);if(a.length>1)throw new Error('duplicate_style_property');return a[0]??null;};
    const val=(n,k)=>n?.getAttributeNS(W,k)??null;
    const relevant=new Set(finalReadback?['b','i','sz','bCs','iCs','szCs','spacing','vertAlign','rFonts','color','u']:['bCs','iCs','szCs','spacing','vertAlign']);
    const eligible=new Set(finalReadback?FIELDS.font:['BoldBi','ItalicBi','SizeBi','Spacing','Superscript','Subscript']);
    if(!nativeFontContext(styles))return ()=>unknown;
    const sm=new Map(),defaults=[];
    try{
      for(const style of w(styles,'style')){
        const id=val(style,'styleId');if(!id||sm.has(id))return ()=>unknown;
        sm.set(id,style);
        if(['1','true','on'].includes(val(style,'default'))){
          if(val(style,'type')==='paragraph')defaults.push(id);
          else if(val(style,'type')==='character'&&(one(style,'basedOn')||e(one(style,'rPr')).some(x=>relevant.has(x.localName))))return ()=>unknown;
        }
      }
      if(defaults.length!==1)return ()=>unknown;
    }catch(_){return ()=>unknown;}
    let dd;try{dd=one(one(one(styles,'docDefaults'),'rPrDefault'),'rPr');}catch(_){return ()=>unknown;}
    const paragraphs=e(body).filter(x=>x.namespaceURI===W&&x.localName==='p');
    const styleCache=new Map(),rowCache=new Map();
    const nodeValue=(n)=>{if(e(n).length||Array.from(n.attributes).some(x=>x.namespaceURI!==W||x.localName!=='val'))throw new Error('unknown_style_value');return val(n,'val');};
    function scopesFor(p){
      const pp=one(p,'pPr');if(one(pp,'numPr')||one(pp,'sectPr')||one(pp,'pPrChange'))return null;const ps=one(pp,'pStyle'),id=ps?val(ps,'val'):defaults[0];if(!id)return null;
      if(styleCache.has(id))return styleCache.get(id);
      const seen=new Set(),chain=[];let current=id;
      while(current){if(seen.has(current)||!sm.has(current))return null;seen.add(current);const style=sm.get(current);if(val(style,'type')!=='paragraph'||one(one(style,'pPr'),'numPr'))return null;const rp=one(style,'rPr');if(e(rp).some(x=>x.namespaceURI!==W||forcesComplexFont(x)||['rStyle','rPrChange','oMath'].includes(x.localName)))return null;chain.push(rp);const base=one(style,'basedOn');current=base?val(base,'val'):null;if(base&&!current)return null;}
      const scopes=[...(dd?[{pr:dd,absolute:true}]:[]),...chain.reverse().filter(Boolean).map(pr=>({pr,absolute:false}))];
      styleCache.set(id,scopes);return scopes;
    }
    function values(scopes,props,key){
      if(props&&e(props).some(n=>n.namespaceURI!==W||FONT_AMBIGUITY.has(n.localName)||forcesComplexFont(n)))return unknown;
      const all=props?[...scopes,{pr:props,absolute:true}]:scopes;
      const names={NameAscii:'ascii',NameFarEast:'eastAsia',NameOther:'hAnsi',NameBi:'cs'};
      if(own(names,key)){
        if(!(typeof literalFontOptions === "function" ? literalFontOptions() : literalFontOptions))return unknown;const slot=names[key],themes={ascii:'asciiTheme',hAnsi:'hAnsiTheme',eastAsia:'eastAsiaTheme',cs:'cstheme'};let font=unknown;
        for(const scope of all){const n=one(scope.pr,'rFonts');if(!n)continue;if(e(n).length||forcesComplexFont(n)||Array.from(n.attributes).some(x=>x.namespaceURI!==W||!['ascii','hAnsi','eastAsia','cs','asciiTheme','hAnsiTheme','eastAsiaTheme','cstheme','csTheme','hint'].includes(x.localName)))return unknown;if(val(n,themes[slot])!==null||slot==='cs'&&val(n,'csTheme')!==null)font=unknown;else{const v=val(n,slot);if(v!==null)font=typeof v==='string'&&v.length&&v.length<=128&&v.trim()===v?v:unknown;}}
        return font;
      }
      const name={Bold:'b',Italic:'i',Size:'sz',Color:'color',Underline:'u',BoldBi:'bCs',ItalicBi:'iCs',SizeBi:'szCs',Spacing:'spacing',Superscript:'vertAlign',Subscript:'vertAlign'}[key];
      const boolean=['Bold','Italic','BoldBi','ItalicBi'].includes(key),isSize=['Size','SizeBi'].includes(key);
      let value=boolean?false:key==='Spacing'||key==='Underline'?0:key==='Superscript'||key==='Subscript'?'baseline':unknown;
      if(isSize&&all.some(s=>{const v=one(s.pr,'vertAlign');return v&&nodeValue(v)!=='baseline';}))return unknown;
      // Actual 30321 adversarial style chains disprove generic toggle
      // inference for multiple inherited declarations / explicit style off.
      // Direct values are absolute; only a single unambiguous inherited on
      // or an absent default is admissible for an original proof.
      if(['Bold','Italic','BoldBi','ItalicBi'].includes(key)){
        const direct=props?one(props,name):null;
        if(direct){const v=nodeValue(direct);return [null,'1','0','true','false','on','off'].includes(v)?[null,'1','true','on'].includes(v):unknown;}
        const declarations=all.filter(scope=>!scope.absolute).map(scope=>one(scope.pr,name)).filter(Boolean);
        if(declarations.length>1||declarations.some(n=>![null,'1','true','on'].includes(nodeValue(n))))return unknown;
        const absolute=all.filter(scope=>scope.absolute).map(scope=>one(scope.pr,name)).filter(Boolean);
        if(absolute.length)return unknown;
      }
      for(const s of all){const n=one(s.pr,name);if(!n)continue;const v=nodeValue(n);
        if(boolean){
          if(![null,'1','0','true','false','on','off'].includes(v))return unknown;
          const on=[null,'1','true','on'].includes(v);if(s.absolute)value=on;else if(on)value=!value;
        }else if(isSize||key==='Spacing'){
          if(typeof v!=='string'||!/^[-+]?\d{1,5}$/.test(v))return unknown;const a=Number(v);if(isSize&&a<=0)return unknown;value=a/(isSize?2:20);
        }else if(key==='Color'){
          if(typeof v!=='string'||!/^[\da-f]{6}$/i.test(v))return unknown;value=Number.parseInt(v.slice(4,6)+v.slice(2,4)+v.slice(0,2),16);
        }else if(key==='Underline'){
          if(!own(EXPLICIT_UNDERLINE,v))return unknown;value=EXPLICIT_UNDERLINE[v];
        }else{if(!['baseline','superscript','subscript'].includes(v))return unknown;value=v;}
      }
      return key==='Superscript'?value==='superscript':key==='Subscript'?value==='subscript':value;
    }
    return (range,key)=>{
      if(!eligible.has(key)||!range?.row)return unknown;
      const witness=range.row,p=paragraphs[witness.index];if(!p||range.start<witness.start||range.end>witness.start+witness.text.length||range.end<=range.start)return unknown;
      try{
        if(!rowCache.has(witness)){const scopes=scopesFor(p),spans=literalFontSpans(p,witness,textPattern);rowCache.set(witness,scopes&&spans?{scopes,spans}:null);}
        const row=rowCache.get(witness);if(!row)return unknown;
        let first=0,last=row.spans.length;
        while(first<last){const pivot=(first+last)>>>1;if(row.spans[pivot].end<=range.start)first=pivot+1;else last=pivot;}
        let covered=range.start,result=unknown;
        for(;first<row.spans.length;first++){const span=row.spans[first];if(span.end<=covered)continue;if(span.position>covered||span.unproven)return unknown;
          const cacheKey='inherited:'+key;
          if(!span.parsed.has(cacheKey))span.parsed.set(cacheKey,values(row.scopes,span.props,key));
          const v=span.parsed.get(cacheKey);if(v===unknown||result!==unknown&&result!==v)return unknown;
          result=v;covered=span.end;if(covered>=range.end)return result;
        }
      }catch(_){return unknown;}
      return unknown;
    };
  }

  const NATIVE_BI_READBACK = new Set(["BoldBi", "ItalicBi"]);
  const MIN_BI_READBACK_RANGES = 32;
  const WPS_READBACK_PROVEN_BUILD = "12.1.0.29690";
  // Only add builds after native/XML, write, and ownership witnesses. A version
  // prefix or API presence alone does not prove COM formatting semantics.
  const WPS_STYLE_PROVEN_BUILDS = new Set(["12.1.0.30321"]);
  const NATIVE_BI_PROVEN_TEXT = /^[\u3400-\u9fff]+$/u;

  // Only unify consecutive, same-row ranges with the same requested Bi value.
  // An ambiguous aggregate is never evidence for its individual children.
  function batchNativeBiReadback(doc, ops, allowsRange) {
    const accepted = new Set(), rows = new Map();
    let aggregateGetters = 0, aggregateRanges = 0;
    for (const op of ops) {
      const range = op.fontReadback;
      if (!range || !NATIVE_BI_READBACK.has(op.key)) continue;
      const { row, start, end } = range;
      if (!row || !utf16Boundary(row.text, start - row.start) ||
          !utf16Boundary(row.text, end - row.start) || end <= start) continue;
      let byKey = rows.get(row);
      if (!byKey) rows.set(row, byKey = new Map());
      let current = byKey.get(op.key);
      if (!current) byKey.set(op.key, current = []);
      const prior = current[current.length - 1];
      if (prior && prior.end === start && op.same(prior.expected, op.value)) {
        prior.end = end;
        prior.ops.push(op);
      } else current.push({ key: op.key, start, end, expected: op.value, ops: [op] });
    }
    for (const [row, keys] of rows) {
      const hulls = new Map();
      for (const runs of keys.values()) {
        for (const run of runs) {
          if (run.ops.length < MIN_BI_READBACK_RANGES) continue;
          const id = run.start + ":" + run.end;
          const hull = hulls.get(id);
          if (hull) hull.push(run);
          else hulls.set(id, [run]);
        }
      }
      for (const runs of hulls.values()) {
        // The measured threshold applies to both properties sharing the same
        // validated hull. One property cannot amortize the same boundary cost.
        if (runs.length !== NATIVE_BI_READBACK.size) continue;
        const { start, end } = runs[0];
        const text = row.text.slice(start - row.start, end - row.start);
        if (!NATIVE_BI_PROVEN_TEXT.test(text) || !allowsRange(row, start, end)) continue;
        let hull;
        aggregateRanges++;
        try { hull = boundedRange(doc, start, end, text); }
        catch (_) { continue; } // The original per-range evidence remains mandatory.
        for (const run of runs) {
          aggregateGetters++;
          let actual;
          try { actual = hull[run.key]; }
          catch (_) { continue; }
          if (run.ops[0].same(actual, run.expected)) for (const child of run.ops) accepted.add(child);
        }
      }
    }
    return { accepted, aggregateGetters, aggregateRanges };
  }

  function exactBodyShape(body) {
    // XML prefix allocation and attribute order do not affect meaning. Keep
    // every element, attribute, text node, object and native paragraph ID.
    const shape = (node) => node.nodeType === 1 ? [
      node.namespaceURI, node.localName,
      Array.from(node.attributes)
        .filter(a => a.namespaceURI !== "http://www.w3.org/2000/xmlns/")
        .map(a => [a.namespaceURI ?? "", a.localName, a.value])
        .sort((a, b) => JSON.stringify(a).localeCompare(JSON.stringify(b))),
      Array.from(node.childNodes).map(shape)
    ] : [node.nodeType, node.nodeValue];
    return JSON.stringify(shape(body));
  }

  // Only the explicitly planned zero point/line spacing pair is mutable.
  // The full FlatOPC package is compared while the owned record is open;
  // no local paragraph, unrelated style or other document part is copied.
  function styleZeroSpacingState(xml, name, sides) {
    const W=TITLE_BLANK_WORD,P=TITLE_BLANK_PKG;
    const safe=ok=>demand(ok,"WPS_NATIVE_PRESERVATION_MISMATCH",{property_action:"style_zero_spacing_xml"});
    safe(typeof DOMParser==="function" && !/<!DOCTYPE|<!ENTITY/i.test(xml));
    const root=new DOMParser().parseFromString(xml,"application/xml").documentElement;
    const children=(el,ns,key)=>Array.from(el?.childNodes||[]).filter(n=>n.namespaceURI===ns&&n.localName===key);
    const exactly=(el,ns,key,optional=false)=>{
      const nsNodes=children(el,ns,key);safe(nsNodes.length===1||optional&&nsNodes.length===0);
      return nsNodes[0];
    };
    safe(root?.namespaceURI===P&&root.localName==="package");
    const parts=children(root,P,"part").filter(n=>n.getAttributeNS(P,"name")==="/word/styles.xml");
    safe(parts.length===1);
    const styles=exactly(exactly(parts[0],P,"xmlData"),W,"styles");
    const matches=children(styles,W,"style").filter(n=>n.getAttributeNS(W,"type")==="paragraph"&&
      children(n,W,"name").some(v=>v.getAttributeNS(W,"val")===name));
    safe(matches.length===1);
    const target=matches[0], targetName=exactly(target,W,"name");
    safe(targetName.getAttributeNS(W,"val")===name&&!!target.getAttributeNS(W,"styleId"));
    const ppr=exactly(target,W,"pPr",true), spacing=exactly(ppr,W,"spacing",true);
    if(spacing)safe(Array.from(spacing.childNodes).every(n=>n.nodeType===3&&!String(n.nodeValue||"").trim()));
    const allowed=new Set(sides.flatMap(side=>[side,side+"Lines"]));
    const zero=side=>{
      const point=spacing?.getAttributeNS(W,side)??null, line=spacing?.getAttributeNS(W,side+"Lines")??null;
      const auto=spacing?.getAttributeNS(W,side+"Autospacing")??null;
      // Both unit declarations were observed explicitly on the measured
      // 30321 assignments. Omission can expose the frozen parent's spacing.
      return point==="0"&&line==="0"&&[null,"0","false","off"].includes(auto);
    };
    const shape=node=>{
      if(node.nodeType!==1)return [node.nodeType,node.nodeValue];
      const attrs=Array.from(node.attributes).filter(a=>a.namespaceURI!=="http://www.w3.org/2000/xmlns/"&&
        !(node===spacing&&a.namespaceURI===W&&allowed.has(a.localName)))
        .map(a=>[a.namespaceURI??"",a.localName,a.value])
        .sort((a,b)=>JSON.stringify(a).localeCompare(JSON.stringify(b)));
      const kids=Array.from(node.childNodes).map(shape).filter(child=>child!==null);
      // The authorized zero attributes may be the only materialized properties.
      if((node===spacing||node===ppr)&&!attrs.length&&kids.every(child=>child[0]===3&&!String(child[1]||"").trim()))return null;
      return [node.namespaceURI,node.localName,attrs,kids];
    };
    const zeroSides=sides.filter(zero);
    return {packageShape:JSON.stringify(shape(root)), styleShape:JSON.stringify(shape(target)),
      zero:zeroSides.length===sides.length,zeroSides};
  }

  const listProtection = ["Tables", "Fields", "Bookmarks", "InlineShapes", "Comments", "ContentControls", "Revisions"];
  const listFree = range => listProtection.every(name => range[name]?.Count === 0);
  const listBound = (p, start, end) => p?.Start === start && p.End === end && p.StoryType === 1;
  function liveList(range, memberships) {
    const f = range.ListFormat, kind = f?.ListType;
    demand(uint(kind), "WPS_NATIVE_PROPERTY_UNAVAILABLE", { property_name: "ListType" });
    if (kind !== 3 && kind !== 4) return { list_type: kind };
    const level = f.ListLevelNumber, nativeList = f.List;
    const list = nativeList.ListParagraphs, count = collectionCount(list);
    // Reuse only the very same native object within one synchronous read
    // phase; independent phases and unstable COM proxies get a fresh proof.
    let membership = memberships?.get(nativeList);
    if (!membership || membership.members.length !== count || !membership.starts.has(range.Start)) {
      const members = Array.from({length: count}, (_, i) => item(list, i).Range.Start);
      demand(members.every(uint), "WPS_NATIVE_PROPERTY_UNAVAILABLE");
      membership = { members, starts: new Set(members) };
      memberships?.set(nativeList, membership);
    }
    demand(membership.starts.has(range.Start), "WPS_NATIVE_PROPERTY_UNAVAILABLE");
    const label = f.ListString, trailing = item(f.ListTemplate.ListLevels, level - 1).TrailingCharacter;
    demand(typeof label === "string" && uint(trailing), "WPS_NATIVE_PROPERTY_UNAVAILABLE");
    return { list_type: kind, level, label, trailing, member_starts: membership.members };
  }

  // Only a live, fully readable witness can grant conversion authority.
  function captureNumbering(range, session) {
    try {
      const witness = liveList(range, session?.memberships);
      if (!witness.member_starts) return undefined;
      return listFree(range) && typeof range.ListFormat.ConvertNumbersToText === "function"
        ? witness : { ...witness, protected: true };
    } catch (_) {
      if (session) session.unavailable = true;
      return undefined;
    }
  }

  function checkListGroup(doc, group, rows) {
    const starts = group.map(e => e.start), memberships = new Map(), checked = new Set();
    for (const e of group) {
      const r = item(doc.Paragraphs, e.host_index).Range, witness = liveList(r, memberships);
      if (!checked.has(witness.member_starts)) {
        demand(JSON.stringify(witness.member_starts) === JSON.stringify(starts), "WPS_NATIVE_PARAGRAPH_CHANGED",
          { property_action: "bind_native_list", host_paragraph_index: e.host_index });
        checked.add(witness.member_starts);
      }
      demand(listBound(r, e.start, e.end) && listFree(r) && r.Text === rows[e.host_index].text &&
        witness.list_type === e.list_type && witness.level === e.level && witness.label === e.label &&
        ["\t", " ", ""][witness.trailing] === e.separator, "WPS_NATIVE_PARAGRAPH_CHANGED",
        { property_action: "bind_native_list", host_paragraph_index: e.host_index });
    }
    const first = group[0].start, end = group[group.length - 1].end, r = doc.Range(first, end);
    demand(listBound(r, first, end) && r.Paragraphs?.Count === group.length &&
      typeof r.ListFormat?.ConvertNumbersToText === "function", "WPS_NATIVE_PROTECTED_RANGE");
    return r;
  }

  async function compileLists(plan, doc, writtenRows, hashText) {
    const groups = plan.numbering?.groups || [], byHost = new Map();
    if (!groups.length) return { groups, byHost };
    const memberships = new Map();
    const rows = Array.from({length: collectionCount(doc.Paragraphs)}, (_, i) => {
      const r = item(doc.Paragraphs, i).Range;
      return { start: r.Start, end: r.End, text: r.Text, witness: liveList(r, memberships) };
    });
    let limit = doc.Content.End;
    for (const group of groups) {
      if (!Array.isArray(group) || !group.length) invalid();
      let prev;
      for (const e of group) {
        if (!known(e, ["source_index", "host_index", "start", "end", "list_type", "level", "label",
          "separator", "prefix_runs", "projected_sha256"]) ||
          ![e.source_index, e.host_index, e.start, e.end, e.level].every(uint) || e.end > limit ||
          e.level < 1 || e.level > 9 || ![3, 4].includes(e.list_type) || !["\t", " ", ""].includes(e.separator) ||
          typeof e.label !== "string" || !e.label || e.label !== e.label.trim() || /[\p{C}]/u.test(e.label) ||
          !Array.isArray(e.prefix_runs) || !hex(e.projected_sha256) || byHost.has(e.host_index) ||
          (prev && (prev.end !== e.start || prev.host_index + 1 !== e.host_index ||
            prev.source_index + 1 !== e.source_index))) invalid();
        const row = writtenRows.get(e.source_index), original = rows[e.host_index]?.text;
        if (!row || row.host_paragraph_index !== e.host_index || row.range_start !== e.start ||
            row.range_end !== e.end || row.protected_attachment_page_break || !original?.endsWith("\r") ||
            original.length !== e.end - e.start || original.startsWith(e.label)) invalid();
        const prefix = e.label + e.separator, text = prefix + original.slice(0, -1);
        const runs = [];
        let offset = 0;
        for (const part of e.prefix_runs) {
          if (!known(part, ["length", "text_sha256", "font"]) || !uint(part.length) || !part.length ||
              !utf16Boundary(prefix, offset + part.length) ||
              await hashText(prefix.slice(offset, offset + part.length)) !== part.text_sha256) invalid();
          keys("font", part.font);
          runs.push({ start_utf16: offset, end_utf16: offset + part.length, font: part.font, text_sha256: part.text_sha256 });
          offset += part.length;
        }
        if (offset !== prefix.length || await hashText(text) !== e.projected_sha256) invalid();
        for (const run of row.runs) runs.push({ ...run, start_utf16: run.start_utf16 + offset, end_utf16: run.end_utf16 + offset });
        validateFontBoundaries(text, runs.map(r => ({start:r.start_utf16, end:r.end_utf16})),
          { host_paragraph_index: e.host_index });
        byHost.set(e.host_index, { ...e, prefix, projected: {
          runs, text_length_utf16: text.length, text_sha256: e.projected_sha256,
        } });
        prev = e;
      }
      checkListGroup(doc, group, rows);
      limit = group[0].start;
    }

    const convert = (group, beforeMutation) => {
      const range = checkListGroup(doc, group, rows);
      beforeMutation();
      range.ListFormat.ConvertNumbersToText(1);
      let delta = 0;
      const missing = [];
      for (const e of group) {
        const r = item(doc.Paragraphs, e.host_index).Range, suffix = rows[e.host_index].text;
        const text = r.Text;
        demand(listBound(r, e.start + delta, e.start + delta + text.length) && r.ListFormat.ListType === 0 &&
          text.endsWith(suffix), "WPS_NATIVE_PRESERVATION_MISMATCH");
        const prefix = text.slice(0, -suffix.length);
        demand(prefix === e.label || prefix === e.label + e.separator, "WPS_NATIVE_READBACK_MISMATCH");
        if (e.separator && prefix === e.label) missing.push([e, r.Start + e.label.length]);
        delta += prefix.length;
      }
      for (const [e, point] of missing.reverse()) {
        const label = doc.Range(point - e.label.length, point), insert = doc.Range(point, point);
        demand(listBound(label, point - e.label.length, point) && label.Text === e.label &&
          listBound(insert, point, point) && insert.Text === "" && listFree(insert) &&
          typeof insert.InsertBefore === "function", "WPS_NATIVE_PROTECTED_RANGE");
        beforeMutation();
        insert.InsertBefore(e.separator);
        delta += e.separator.length;
      }
      demand(delta === group.reduce((sum, e) => sum + byHost.get(e.host_index).prefix.length, 0),
        "WPS_NATIVE_READBACK_MISMATCH");
      return { growth: delta, writes: 1 + missing.length };
    };

    const verifyRows = (removed, shift, indexShift) => {
      const readbackMemberships = new Map(), shiftedMemberships = new Map();
      for (const [i, row] of rows.entries()) {
        if (removed.has(i)) continue;
        const r = item(doc.Paragraphs, indexShift("host_index", i)).Range;
        const insertion = byHost.get(i);
        const expected = insertion ? { list_type: 0 } : { ...row.witness };
        if (expected.member_starts) {
          const original = expected.member_starts;
          if (!shiftedMemberships.has(original)) shiftedMemberships.set(original, original.map(shift));
          expected.member_starts = shiftedMemberships.get(original);
        }
        demand(listBound(r, shift(row.start), shift(row.end)) && r.Text === (insertion?.prefix || "") + row.text &&
          JSON.stringify(liveList(r, readbackMemberships)) === JSON.stringify(expected), "WPS_NATIVE_PRESERVATION_MISMATCH",
          { property_action: "verify_native_list", host_paragraph_index: i });
      }
    };
    return { groups, byHost, convert, verifyRows };
  }

  // Compare the pre-format XML immediately after conversion. An inserted
  // prefix may split a run, but must leave the original suffix's rPr intact.
  function numberedShape(p, entry, after) {
    const children = node => Array.from(node.childNodes).filter(n => n.nodeType === 1);
    const word = (node, names) => node.namespaceURI === TITLE_BLANK_WORD && names.includes(node.localName);
    const reject = (reason, group) => fail("WPS_NATIVE_PRESERVATION_MISMATCH", {
      property_action: "verify_list_suffix", property_group: group, failure_reason: reason,
      binding_status: after ? "after_conversion" : "before_conversion",
      source_index: entry.source_index, host_paragraph_index: entry.host_index,
    });
    const clean = node => Array.from(node.childNodes).every(n =>
      n.nodeType === 1 || (n.nodeType === 3 && !String(n.nodeValue || "").trim()));
    const exactLeaf = (node, name, value) => {
      const attrs = Array.from(node.attributes);
      return word(node, [name]) && children(node).length === 0 && clean(node) &&
        attrs.length === 1 && attrs[0].namespaceURI === TITLE_BLANK_WORD &&
        attrs[0].localName === "val" && attrs[0].value === value;
    };
    const disabledNumber = node => {
      const fields = children(node);
      return !node.attributes.length && clean(node) &&
        ((fields.length === 1 && exactLeaf(fields[0], "numId", "0")) ||
          (fields.length === 2 && exactLeaf(fields[0], "ilvl", String(entry.level - 1)) &&
           exactLeaf(fields[1], "numId", "0")));
    };
    const parts = children(p), runs = [];
    let skip = after ? entry.prefix : "";
    if (parts.some(n => !word(n, ["pPr", "r"]))) reject("unexpected_paragraph_node", "paragraph");
    for (const run of parts.filter(n => word(n, ["r"]))) {
      const fields = children(run);
      if (fields.some(n => !word(n, ["rPr", "t", "tab"]))) reject("unexpected_run_node", "runs");
      const formats = fields.filter(n => word(n, ["rPr"]));
      if (formats.length > 1) reject("duplicate_run_properties", "runs");
      const format = formats.length ? exactBodyShape(formats[0]) : "";
      for (const node of fields.filter(n => !word(n, ["rPr"]))) {
        let text = node.localName === "tab" ? "\t" : Array.from(node.childNodes).map(n => n.nodeValue).join("");
        if (skip) {
          const length = Math.min(skip.length, text.length);
          if (skip.slice(0, length) !== text.slice(0, length)) reject("prefix_not_exact", "runs");
          skip = skip.slice(length);
          text = text.slice(length);
        }
        if (!text) continue;
        const last = runs[runs.length - 1];
        if (last && last[0] === format) last[1] += text;
        else runs.push([format, text]);
      }
    }
    if (skip || !runs.length) reject("missing_prefix_or_suffix", "runs");
    const ppr = parts.filter(n => word(n, ["pPr"]));
    if (ppr.length > 1) reject("duplicate_paragraph_properties", "paragraph");
    const properties = ppr.length ? children(ppr[0]) : [];
    const numbering = properties.filter(n => word(n, ["numPr"]));
    // convert()/verifyRows() already proved ListType=0 and the exact original
    // suffix. Only WPS's empty numbering override can be omitted from shape
    // comparison; additional defining properties are still preserved/checked.
    if (after ? numbering.length > 1 || (numbering.length === 1 && !disabledNumber(numbering[0]))
              : numbering.length !== 1) {
      reject(after ? "numbering_not_cleared" : "source_numbering_not_unique", "numbering");
    }
    return [p.getAttributeNS(TITLE_BLANK_WORD14, "paraId"),
      properties.filter(n => !word(n, ["numPr"])).map(exactBodyShape), runs];
  }

  async function compileStructure(plan, doc, originalXml, hashText) {
    if (own(plan, "numbering")) {
      const lists = plan.numbering;
      if (!known(lists, ["groups", "held"]) || !Array.isArray(lists.groups) || !Array.isArray(lists.held) ||
          !lists.held.every(uint) || (!lists.held.length && !lists.groups.length) ||
          plan.paragraphs.some(r => lists.held.includes(r.source_index))) invalid();
    }
    if (plan.title_blank_deletions === undefined && !plan.numbering?.groups.length) return null;
    const edits = plan.title_blank_deletions ?? [];
    if (!Array.isArray(edits) || (own(plan, "title_blank_deletions") && !edits.length)) invalid();
    // Numbering can trigger the same verified, redundant WPS row-margin
    // serialization as formatting. Compare the same body shape on both sides
    // without discarding any real table changes or changing the live snapshot.
    const source = nativeBody(stableRowMargins(originalXml));
    const blocks = Array.from(source.childNodes).filter(n => n.nodeType === 1);
    const paragraphs = blocks.filter(n => n.localName === "p" && n.namespaceURI === TITLE_BLANK_WORD);
    const writtenRows = new Map(plan.paragraphs.map(r => [r.source_index, r]));
    let prevStart = doc.Content.End, prevHost = collectionCount(doc.Paragraphs), prevSource = paragraphs.length;
    const deletionOrigins = new Set();
    for (const e of edits) {
      if (!known(e, ["source_index", "host_index", "start", "end", "para_id", "title_index", "side"]) ||
          ![e.source_index, e.host_index, e.start, e.end, e.title_index].every(uint) ||
          e.source_index >= prevSource || e.host_index >= prevHost || e.end > prevStart || e.end !== e.start + 1 ||
          !["before","after"].includes(e.side) || e.title_index !== e.source_index + (e.side === "before" ? 1 : -1) ||
          !(e.para_id === null || /^[0-9A-F]{8}$/.test(e.para_id))) invalid();
      const title = writtenRows.get(e.title_index);
      const index = blocks.indexOf(paragraphs[e.source_index]);
      const paraId = paragraphs[e.source_index]?.getAttributeNS(TITLE_BLANK_WORD14, "paraId")?.toUpperCase() || null;
      if (!title || index < 0 || blocks[index + (e.side === "before" ? 1 : -1)] !== paragraphs[e.title_index] ||
          paraId !== e.para_id || writtenRows.get(e.source_index)?.text_length_utf16) invalid();
      prevSource = e.source_index; prevHost = e.host_index; prevStart = e.start;
      deletionOrigins.add(e.source_index);
    }
    const lists = await compileLists(plan, doc, writtenRows, hashText);
    const insertions = Array.from(lists.byHost.values());
    if (insertions.some(e => deletionOrigins.has(e.source_index) || !paragraphs[e.source_index] ||
        edits.some(b => b.start < e.end && b.end > e.start))) invalid();
    const actions = [...edits, ...lists.groups.map(group => ({ start: group[0].start, group }))].sort((a,b) => b.start - a.start);
    const indexShift = (key, value) => value - edits.filter(e => e[key] < value).length;
    const posShift = (value) => value - edits.filter(e => e.end <= value).length +
      insertions.reduce((n, e) => n + (e.start < value ? e.prefix.length : 0), 0);
    const rebind = (r) => ({...r,
      host_paragraph_index: indexShift("host_index", r.host_paragraph_index),
      range_start: posShift(r.range_start), range_end: posShift(r.range_end),
    });
    const projectedPlan = { ...plan,
      paragraphs: plan.paragraphs.filter(r => !deletionOrigins.has(r.source_index)).map(r => ({
        ...rebind(r), ...lists.byHost.get(r.host_paragraph_index)?.projected,
        source_index: indexShift("source_index", r.source_index),
        output_index: indexShift("source_index", r.output_index),
      })),
      ...(plan.tables ? { tables: plan.tables.map(table => !table.paragraphs ? table : ({
        ...table, paragraphs: table.paragraphs.map(rebind),
      })) } : {}),
    };
    delete projectedPlan.title_blank_deletions;
    for (const e of edits) source.removeChild(paragraphs[e.source_index]);
    delete projectedPlan.numbering;
    const bodyShape = (body, after) => {
      const nodes = Array.from(body.childNodes).filter(n => n.namespaceURI === TITLE_BLANK_WORD && n.localName === "p");
      const converted = insertions.map(e => {
        const node = nodes[indexShift("source_index", e.source_index)];
        demand(node, "WPS_NATIVE_PRESERVATION_MISMATCH");
        const result = [Array.from(body.childNodes).indexOf(node), numberedShape(node, e, after)];
        body.removeChild(node);
        return result;
      });
      return JSON.stringify([exactBodyShape(body), converted]);
    };
    const expectedBody = bodyShape(source, false);
    const expectedEnd = posShift(doc.Content.End);
    const expectedCount = collectionCount(doc.Paragraphs) - edits.length;
    const projectedRange = (range, start, end, text, isContent) => {
      if (!isContent && range.StoryType !== 1) return [start, end, text];
      if (!isContent) {
        // A marker inside an existing bookmarked/linked/protected span is
        // not an ordinary spacer even if the marker has no tag of its own.
        demand(![...edits, ...insertions].some(e => e.start < end && e.end > start), "WPS_NATIVE_PROTECTED_RANGE");
        return [posShift(start), posShift(end), text];
      }
      // Host coordinates in a table need not equal raw JS text offsets;
      // read exact spans, then prove their original concatenation first.
      const kept = [], original = [];
      let at = start;
      const take = (last) => {
        if (at === last) return;
        const part = doc.Range(at, last);
        demand(part.Start === at && part.End === last && typeof part.Text === "string",
          "WPS_NATIVE_ANCHOR_UNAVAILABLE");
        kept.push(part.Text);
        original.push(part.Text);
      };
      for (const e of [...edits, ...insertions].sort((a,b) => a.start - b.start)) {
        take(e.start);
        if (e.prefix) {
          kept.push(e.prefix);
          at = e.start;
        } else {
          original.push("\r");
          at = e.end;
        }
      }
      take(end);
      demand(original.join("") === text, "WPS_NATIVE_PLAN_STRUCTURE_UNSUPPORTED");
      return [start, expectedEnd, kept.join("")];
    };
    const marker = (e) => {
      const p = item(doc.Paragraphs, e.host_index)?.Range;
      const r = doc.Range(e.start, e.end);
      const label = { host_paragraph_index: e.host_index, property_action: "bind_title_blank" };
      demand(p?.Start === e.start && p?.End === e.end && p?.Text === "\r" &&
        r?.Start === e.start && r?.End === e.end && r?.StoryType === 1 && r?.Text === "\r" &&
        typeof r.Delete === "function" && r.ListFormat?.ListType === 0, "WPS_NATIVE_PARAGRAPH_CHANGED", label);
      for (const k of ["Tables", "Fields", "Bookmarks", "InlineShapes", "Revisions", "ContentControls", "Comments"]) {
        if (r[k] != null) demand(r[k].Count === 0, "WPS_NATIVE_PROTECTED_RANGE", label);
      }
      return r;
    };
    for (const edit of edits) marker(edit); // Proof on the original before starting Undo.
    const removedHosts = new Set(edits.map(e => e.host_index));
    return { actions, edits, projectedPlan, expectedEnd, expectedCount, projectedRange, marker,
      convert: lists.convert, inserted: insertions.length,
      verifyRows: () => lists.verifyRows?.(removedHosts, posShift, indexShift),
      verifyBody: (xml) => demand(bodyShape(nativeBody(stableRowMargins(xml)), true) === expectedBody,
        "WPS_NATIVE_PRESERVATION_MISMATCH", { property_origin: "host_snapshot",
          property_action: "verify_structural_body", failure_reason: "body_shape_outside_planned_edit" }),
    };
  }


  // Only independent string digests overlap. COM access stays serial.
  // Share equal fragments only within this row and still check every receipt.
  const RUN_DIGEST_BATCH = 16;
  async function verifyRunDigests(runs, raw, hashText, slice, host, count) {
    const digests = new Map();
    for (let i = 0; i < runs.length; i += RUN_DIGEST_BATCH) {
      const group = runs.slice(i, i + RUN_DIGEST_BATCH);
      const values = await Promise.all(group.map(async run => {
        const text = raw.slice(run.start_utf16, run.end_utf16);
        if (!digests.has(text)) digests.set(text, hashText(text));
        return digests.get(text);
      }));
      for (let j = 0; j < group.length; j++) {
        demand(values[j] === group[j].text_sha256, "WPS_NATIVE_RUN_CHANGED");
      }
      if (slice && i + group.length < runs.length) {
        const pending = slice(host, count);
        if (pending) await pending;
      }
    }
  }

  async function preflight(doc, plan, hashText, readCheckpoint = () => {}, verifiedStyles = false, afterSave = false, animated = false, slice, batchProof = false, documentBatch = false, originalProof, commandWrite = false, commandShapes = null) {
    if (!known(plan, ["kind", "schema_version", "document_identity", "document_revision", "host_generation",
      "scope_mode", "styles", "sections", "paragraphs", "page_boxes", "tables", "preserve_section_layout", "preserve_body_objects",
      "title_blank_deletions", "numbering", "normal_language"]) || plan.kind !== "wps_native_format_plan" || plan.schema_version !== 1 ||
        !hex(plan.document_identity) || !hex(plan.document_revision) || !uint(plan.host_generation) ||
        !["selected", "whole"].includes(plan.scope_mode) || !Array.isArray(plan.styles) ||
        !Array.isArray(plan.sections) || !Array.isArray(plan.paragraphs) ||
        !(plan.paragraphs.length || plan.sections.length || plan.page_boxes || plan.tables)) invalid();
    if (own(plan, "preserve_body_objects") && plan.preserve_body_objects !== true) invalid();
    if (own(plan, "preserve_section_layout") && (plan.preserve_section_layout !== true ||
        plan.scope_mode !== "whole" || plan.page_boxes ||
        (plan.sections.length && (doc.Sections.Count <= 1 || plan.sections.some(s =>
          !known(s, ["section_index", "format"]) || !known(s.format, ["HeaderDistance", "FooterDistance"]) ||
          !Object.keys(s.format).length || Object.values(s.format).some(x => !Number.isFinite(x) || x < 0)) )) ||
        !plan.paragraphs.length)) invalid();
    if (plan.scope_mode === "selected" && (plan.styles.length || plan.sections.length || plan.page_boxes || plan.tables)) invalid();
    const ops = [], gallery = [], styles = new Set(), creates = new Map();
    // Scope the cache to one binding pass. A fresh pass after a save must
    // resolve the new WPS objects, even if their names are unchanged.
    const resolved = new Map();
    const targetStyle = (id, name) => {
      if (!resolved.has(id)) resolved.set(id, resolveStyle(doc, id, name));
      const value = resolved.get(id);
      demand(value.builtin || value.name === name, "WPS_NATIVE_STYLE_IDENTITY_INVALID");
      return value;
    };
    for (const def of plan.styles) {
      if (!known(def, ["style_id", "name", "source_exists", "source_name", "based_on", "format", "font", "gallery", "create_native", "source_alignment"])
          || typeof def.style_id !== "string" || !def.style_id || typeof def.source_exists !== "boolean" || styles.has(def.style_id)
          || (own(def, "create_native") && def.create_native !== true)) invalid();
      if (own(def, "source_alignment") && (def.style_id !== "Normal" || def.name !== "Normal" ||
          !def.source_exists || def.source_name !== "Normal" || def.based_on !== null ||
          def.source_alignment !== 3 || def.format?.Alignment !== def.source_alignment)) invalid();
      styles.add(def.style_id);
      const builtin = own(BUILTIN, def.style_id);
      const location = { property_origin: "native_style", style_index: styles.size - 1 };
      const newStyle = !builtin && !def.source_exists && def.create_native === true &&
        /^DCT-[A-Za-z0-9]+$/.test(def.style_id) && typeof def.name === "string" &&
        /^Docxtool [A-Za-z0-9 ]{1,48}$/.test(def.name) && def.source_name === null && def.based_on === "Normal";
      if (def.create_native && !newStyle) invalid();
      demand(def.source_exists || builtin || newStyle, "WPS_NATIVE_STYLE_UNAVAILABLE");
      if (!builtin && !newStyle) demand(def.source_name === def.name, "WPS_NATIVE_STYLE_IDENTITY_INVALID");
      // Absent built-in headings are lazy mutations in WPS, even on a getter.
      // Validate the plan now; materialize and bind only inside our UndoRecord.
      const lazyHeading = builtin && def.style_id !== "Normal" && !def.source_exists;
      if ((newStyle || lazyHeading) && !afterSave) {
        if (newStyle) {
          demand(typeof doc.Styles?.Add === "function", "WPS_NATIVE_STYLE_UNAVAILABLE");
          let existing;
          try { existing = doc.Styles.Item(def.name); } catch (_) { /* The bound source proves absence. */ }
          demand(!existing, "WPS_NATIVE_STYLE_IDENTITY_INVALID");
        }
        keys("font", def.font); keys("paragraph", def.format); keys("gallery", def.gallery);
        creates.set(def.style_id, { def, location, builtin, target: { style: null } });
        continue;
      }
      const target = targetStyle(def.style_id, def.name).style;
      if (newStyle) demand(target.Type === 1, "WPS_NATIVE_STYLE_IDENTITY_INVALID");
      readCheckpoint({ ...location, property_group: "style", property_name: "Styles.Item" });
      loadStyleFields(doc, plan, def, target, location, ops, gallery, readCheckpoint, verifiedStyles, targetStyle,
        afterSave ? undefined : def.source_alignment);
    }
    if (own(plan, "normal_language")) {
      const v=plan.normal_language;
      if (plan.scope_mode!=="whole" || !known(v,["source_locale","target_locale","source_lcid","target_lcid"]) ||
          !uint(v.source_lcid) || !uint(v.target_lcid) || v.source_lcid===v.target_lcid ||
          typeof v.source_locale!=="string" || v.target_locale!=="zh-CN" || v.target_lcid!==2052) invalid();
      const target=targetStyle("Normal","Normal").style;
      const loc={property_origin:"native_default_language",property_group:"locale"};
      const orig=target.LanguageIDFarEast;
      demand(orig===(afterSave?v.target_lcid:v.source_lcid),"WPS_NATIVE_PROPERTY_UNAVAILABLE",loc);
      if(!afterSave)originalProof?.localMixedInit?.(target,orig);
      fieldOps(ops,target,"locale",{ LanguageIDFarEast:v.target_lcid },loc,{ LanguageIDFarEast:orig });
    }
    let lastSection = -1, wantedGrid = null;
    for (const sec of plan.sections) {
      if (!known(sec, ["section_index", "format", "text_grid"]) || !uint(sec.section_index) || sec.section_index <= lastSection) invalid();
      lastSection = sec.section_index;
      if (own(sec, "text_grid")) {
        const wanted = sec.text_grid;
        validateTextGrid(wanted);
        if (lastSection !== 0 ||
            plan.sections.length !== 1 || doc.Sections.Count !== 1 ||
            !styles.has("Normal") || Object.keys(sec.format).some((key) => SECTION_GRID.has(key))) invalid();
        wantedGrid = wanted;
      }
      const location = { property_origin: "native_section", section_index: sec.section_index };
      fieldOps(ops, item(doc.Sections, sec.section_index).PageSetup, "section", sec.format, location);
      readCheckpoint(location);
    }
    const fontCursor = animated || documentBatch ? { reuseRange: documentBatch } : null;
    const bodyRows = new Map(), cleanup = [];
    const cleanupStats = {eligible_count:0, unchanged_count:0, protected_count:0, unavailable_count:0};
    const paragraphs = plan.paragraphs.length ? doc.Paragraphs : null;
    // Count is a COM call. Bind it for this read-only pass only, and confirm
    // it again before leaving. Each individual item, range and text is still
    // checked, and a structural rebind gets its own fresh count.
    const boundCount = documentBatch && plan.paragraphs.length > 2 ? collectionCount(paragraphs) : undefined;
    let lastHost = -1, lastSource = -1, lastOutput = -1, lastEnd = -1;
    for (const row of plan.paragraphs) {
      if (slice) {
        const pending = slice(lastHost, ops.length);
        if (pending) await pending;
      }
      if (!known(row, ["source_index", "output_index", "host_paragraph_index", "range_start", "range_end", "text_length_utf16",
        "text_sha256", "style_id", "style_name", "format", "runs", "protected_attachment_page_break",
        "verify_contextual_spacing_off", "verify_source_layout", "terminal_section_break", "direct_cleanup",
        "decoration_cleanup"]) || !uint(row.host_paragraph_index) || row.host_paragraph_index <= lastHost ||
          !uint(row.source_index) || row.source_index <= lastSource || !uint(row.output_index) || row.output_index <= lastOutput ||
          !uint(row.range_start) || !uint(row.range_end) || row.range_start < lastEnd || row.range_end < row.range_start ||
          !uint(row.text_length_utf16) || !hex(row.text_sha256) || !Array.isArray(row.runs)) invalid();
      if (own(row, "direct_cleanup") && (!documentBatch || !known(row.direct_cleanup, ["paragraph", "font"]) ||
          !Object.keys(row.direct_cleanup).length || Object.values(row.direct_cleanup).some(value => value !== true) ||
          row.protected_attachment_page_break || row.terminal_section_break ||
          !row.text_length_utf16 || row.range_end !== row.range_start + row.text_length_utf16 + 1)) invalid();
      if (own(row, "decoration_cleanup") && (!row.verify_source_layout || !row.direct_cleanup ||
          !known(row.decoration_cleanup, ["paragraph", "font"]) || !Object.keys(row.decoration_cleanup).length ||
          Object.entries(row.decoration_cleanup).some(([kind, value]) =>
            value !== true || row.direct_cleanup[kind] !== true))) invalid();
      if (own(row, "verify_contextual_spacing_off") && (row.verify_contextual_spacing_off !== true ||
          (plan.scope_mode === "selected" && row.style_id !== "Normal") || own(row, "protected_attachment_page_break") ||
          own(row.format, "NoSpaceBetweenParagraphsOfSameStyle"))) invalid();
      if ((own(row, "verify_source_layout") && (row.verify_source_layout !== true ||
          own(row, "protected_attachment_page_break"))) ||
          (own(row.format, "WordWrap") && row.verify_source_layout !== true)) invalid();
      lastHost = row.host_paragraph_index; lastSource = row.source_index; lastOutput = row.output_index; lastEnd = row.range_end;
      const location = { property_origin: "native_paragraph", host_paragraph_index: lastHost,
        source_index: lastSource, output_index: lastOutput };
      const p = item(paragraphs, lastHost, boundCount), range = p.Range;
      let raw = rawText(range);
      if (own(row, "terminal_section_break")) {
        if (row.terminal_section_break !== true || row.protected_attachment_page_break ||
            row.range_end - row.range_start !== row.text_length_utf16 + 1) invalid();
        demand(raw === range.Text && raw.endsWith("\f") && raw.length === row.text_length_utf16 + 1,
          "WPS_NATIVE_PARAGRAPH_CHANGED", {...location, property_action: "section_break_binding"});
        raw = raw.slice(0, -1);
      }
      const startMatches = range.Start === row.range_start, endMatches = range.End === row.range_end;
      demand(startMatches && endMatches && raw.length === row.text_length_utf16 &&
        await hashText(raw) === row.text_sha256, "WPS_NATIVE_PARAGRAPH_CHANGED", {
          ...location, property_action: "range_binding",
          expected_length: row.text_length_utf16, actual_length: raw.length,
          range_start_matches: startMatches, range_end_matches: endMatches
        });
      const story = range.StoryType;
      demand(range.Tables?.Count === 0 && (story === undefined || story === 1), "WPS_NATIVE_PROTECTED_RANGE");
      // The Engine also proves simple paragraph topology from the bound Flat OPC. If the
      // host reports an additional field, drawing, revision or locked-content boundary,
      // this is not that simple range and no setter may run.
      if (own(row, "protected_attachment_page_break")) {
        if (row.protected_attachment_page_break !== true || plan.scope_mode !== "whole" ||
            row.runs.length || own(row, "style_id") || own(row, "style_name") ||
            !known(row.format, ["PageBreakBefore"]) || row.format.PageBreakBefore !== true) invalid();
        demand(range.InlineShapes?.Count === 1, "WPS_NATIVE_PROTECTED_RANGE");
        for (const key of ["Fields", "Revisions", "ContentControls"]) {
          const collection = range[key];
          if (collection != null) demand(collection.Count === 0, "WPS_NATIVE_PROTECTED_RANGE");
        }
        const paragraphStart = ops.length;
        fieldOps(ops, range.ParagraphFormat, "paragraph", row.format, location);
        for (let i = paragraphStart; i < ops.length; i++) ops[i].visibleParagraph = lastHost;
        readCheckpoint(location);
        continue;
      }
      for (const key of ["Fields", "InlineShapes", "Revisions", "ContentControls"]) {
        const coll = range[key];
        if (coll == null) continue;
        const count = coll.Count;
        if (count !== 0) fail("WPS_NATIVE_PROTECTED_RANGE", {
          ...location, property_name: key, property_action: "protected_collection",
          ...(uint(count) ? { observed_count: count } : {})
        });
      }
      const paragraphStart = ops.length;
      const pendingStyle = creates.get(row.style_id);
      if (pendingStyle) demand(row.style_name === pendingStyle.def.name, "WPS_NATIVE_STYLE_IDENTITY_INVALID");
      const commandBound=commandWrite&&!row.terminal_section_break&&!row.protected_attachment_page_break&&
        row.range_end===row.range_start+raw.length+1;
      const shape=commandBound?commandShapes?.get(lastSource):null;
      const ordinary=commandBound&&!row.verify_source_layout&&raw.length>0&&!/[\x00-\x1f\ufffc]/.test(raw)&&
        /^(?:Normal|DCT-Body|DCT-Title|DCT-DateLine|(?:DCT-)?Heading[1-4])$/.test(row.style_id);
      let empty=commandBound&&shape?.kind==="empty"&&!raw.length&&!row.runs.length&&!row.verify_source_layout&&
        row.style_id==="Normal"&&row.verify_contextual_spacing_off===true&&!row.direct_cleanup&&!row.decoration_cleanup;
      let control=commandBound&&shape?.kind==="internal_break"&&shape.raw===raw&&row.verify_source_layout&&
        !row.direct_cleanup&&!row.decoration_cleanup&&/[\v\f]/.test(raw)&&!/[^\x20-\uffff\v\f]/.test(raw)&&
        /^(?:Normal|DCT-Body|(?:DCT-)?Heading[1-4])$/.test(row.style_id);
      if(empty||control){
        // A native markup ID mismatch is a document change, never an
        // optimization fallback on the same unbound paragraph.
        let actualId;
        try{actualId=p.ParaID;}catch(_){}
        if(!uint(actualId)||!actualId){empty=false;control=false;}
        else demand(actualId===shape.id,"WPS_NATIVE_PARAGRAPH_CHANGED",{...location,property_action:"command_special_para_id"});
      }
      const commandRow=ordinary||empty;
      bindingOp(ops, doc, p, pendingStyle?.target || targetStyle(row.style_id, row.style_name),commandRow);
      if (row.verify_contextual_spacing_off && plan.scope_mode === "selected") {
        const binding = ops[paragraphStart];
        demand(binding.same(binding.original, binding.value), "WPS_NATIVE_STYLE_IDENTITY_INVALID",
          { ...location, property_name: "Style", property_action: "verify_scoped_normal" });
      }
      // Reacquire the live property bag for explicit dual-unit resets across
      // style bindings; the preflight COM proxy can retain old point values.
      const role = row.style_id === "DCT-Recipient" ? "recipient" :
        row.style_id === "DCT-AttachmentMark" ? "attachment_page_mark" :
        row.style_id === "DCT-AttachmentTitle" ? "attachment_title" : null;
      const reset = ["FirstLineIndent", "LeftIndent", "RightIndent"].some(key =>
        row.format?.[key] === 0 && row.format["CharacterUnit" + key] === 0);
      const bag = range.ParagraphFormat;
      let values = row.format, capturedWrap;
      if (own(values, "WordWrap")) {
        // A legacy Writer can lack the WordWrap getter. Preserve via the
        // required XML receipt, not an invented native default/setter.
        let wrap;
        try { wrap = bag.WordWrap; } catch (_) { wrap = undefined; }
        if (validValue("WordWrap", wrap)) capturedWrap = { WordWrap: wrap };
        else {
          const { WordWrap: _preserved, ...other } = values;
          values = other;
        }
      }
      const binding = ops[paragraphStart];
      // Reuse a stable binding for ordinary writes. Reacquire after a style
      // transition, at final verification and after Undo, even for a no-op.
      const liveFormat = reset || role === "attachment_title" || own(values, "WordWrap")
        ? () => p.Range.ParagraphFormat
        : documentBatch ? fresh => (fresh || binding.rebound ? p.Range.ParagraphFormat : bag) : undefined;
      // The Writer couples character and point indents on every style, including
      // Normal. A dual-zero request must settle the point after character units.
      const finalFirstLine = values.FirstLineIndent === 0 && values.CharacterUnitFirstLineIndent === 0;
      if (finalFirstLine) {
        const { FirstLineIndent: _deferred, ...leading } = values;
        fieldOps(ops, bag, "paragraph", leading, location, capturedWrap, liveFormat, null,commandRow);
      } else fieldOps(ops, bag, "paragraph", values, location, capturedWrap, liveFormat,null,commandRow);
      let end = 0;
      const ranges = [];
      const batchDigests = documentBatch && row.runs.length > 1;
      for (const run of row.runs) {
        if (!known(run, ["start_utf16", "end_utf16", "text_sha256", "font"]) || !utf16Boundary(raw, run.start_utf16) ||
            !utf16Boundary(raw, run.end_utf16) || run.start_utf16 !== end || run.end_utf16 <= run.start_utf16 || !hex(run.text_sha256)) invalid();
        if (!batchDigests) {
          const fragment = raw.slice(run.start_utf16, run.end_utf16);
          const digest = fragment === raw ? row.text_sha256 : await hashText(fragment);
          demand(digest === run.text_sha256, "WPS_NATIVE_RUN_CHANGED");
        }
        // Only merge target format ranges. The original run list stays intact
        // for individual text checks before any font is bound.
        const last = ranges[ranges.length - 1];
        // A one-unit manual break has an independent native Font value even
        // when both adjacent visible glyphs agree. Never merge across it.
        const softBreak = run.end_utf16 === run.start_utf16 + 1 && /[\v\n]/.test(raw[run.start_utf16]);
        if ((animated || documentBatch) && last && !last.softBreak && !softBreak && sameFontPlan(last.font, run.font)) {
          last.runEnds.push(last.end);
          last.end = run.end_utf16;
        } else ranges.push({ start: run.start_utf16, end: run.end_utf16, font: run.font, runEnds: [], softBreak });
        end = run.end_utf16;
      }
      if (end !== raw.length) invalid();
      if (batchDigests) await verifyRunDigests(row.runs, raw, hashText, slice, lastHost, ops.length);
      if ((animated || documentBatch) && ranges.length > 1) validateFontBoundaries(raw, ranges, location);
      // Preflight already bound this physical main-story row to the exact live
      // UTF-16 text. Keep it on the closure, not in descriptions or telemetry.
      const proofRow = (batchProof || documentBatch) && !row.terminal_section_break && SIMPLE_FONT_TEXT.test(raw.replace(/\v/g,""))
        ? { index: lastSource, start: row.range_start, text: raw, groupMixed: documentBatch && !batchProof } : null;
      // A valid plan may have a control format outside this measured direct
      // lane. Preserve the old writer for that row instead of introducing an
      // optimization-specific rejection; malformed fields still fail above.
      const controlRanges=control?commandControlRanges(ranges,raw):null;
      if(commandRow) commandFontOps(ops,doc,row.range_start,raw,ranges,location,fontCursor,proofRow);
      else if(controlRanges) commandFontOps(ops,doc,row.range_start,raw,controlRanges.direct,location,fontCursor,proofRow,{index:lastSource,start:row.range_start,text:raw});
      for (const run of commandRow?[]:controlRanges?controlRanges.legacy:ranges) {
        const fragment = raw.slice(run.start, run.end);
        fontOpsRange(ops, doc, row.range_start + run.start, fragment, run.font, {
          ...location, property_origin: "native_run", run_start_utf16: run.start
        }, fontCursor, run.runEnds, proofRow, originalProof);
        if (slice) {
          const pending = slice(lastHost, ops.length);
          if (pending) await pending;
        }
      }
      if (finalFirstLine) {
        fieldOps(ops, bag, "paragraph", { FirstLineIndent: values.FirstLineIndent }, location, null, liveFormat,null,commandRow);
        if (role) {
          const character = ops.slice(paragraphStart).find(op => op.key === "CharacterUnitFirstLineIndent");
          const proof = { role, character };
          character.indentCharacterProof = proof;
          ops[ops.length - 1].indentProof = proof;
        }
      }
      // Exact row text witness; original capture remains unchanged.
      const packetRow = !row.terminal_section_break&&PACKET_TEXT.test(raw.replace(/\v/g,""))
        ? {index:lastSource,start:row.range_start,text:raw} : null;
      for (let i = paragraphStart; i < ops.length; i++) {
        ops[i].visibleParagraph = lastHost;
        if(packetRow&&ops[i].group==="font"){
          const meta=ops[i].describe("shadow_plan");
          ops[i].packetFontWitness={row:packetRow,start:meta.property_range_start,end:meta.property_range_end};
        }
        if (proofRow && ops[i].group === "paragraph" && !row.verify_source_layout)
          ops[i].paragraphReadback = proofRow;
      }
      if(!commandRow&&proofRow&&packetRow)originalProof?.localMixedCapture?.(p,range,row,raw,ops,paragraphStart,proofRow);
      if (row.direct_cleanup) {
        cleanupStats.eligible_count++;
        // The plan only authorizes categories. Resolve exact ranges here and
        // skip each category whose live original already meets the target.
        const entry = { start:row.range_start, raw, binding };
        for (let i = paragraphStart + 1; i < ops.length; i++) {
          const op = ops[i];
          // The private source snapshot can prove that a resettable effect
          // exists even if all template setters already match the live range.
          if (row.direct_cleanup[op.group] && !entry[op.group] &&
              (row.decoration_cleanup?.[op.group] || !op.same(op.original, op.value))) entry[op.group] = op;
        }
        if (row.decoration_cleanup && Object.keys(row.decoration_cleanup).some(kind => !entry[kind])) invalid();
        const changed = Number(!!entry.paragraph) + Number(!!entry.font);
        cleanupStats.unchanged_count += Object.keys(row.direct_cleanup).length - changed;
        if (/[\x00-\x1f\ufffc]/.test(raw)) cleanupStats.protected_count += changed;
        else if (changed) cleanup.push(entry);
      }
      if (documentBatch && plan.scope_mode === "whole" && !plan.numbering &&
          (row.style_id === "Normal" || row.style_id === "DCT-Body") && !row.terminal_section_break &&
          !row.verify_source_layout && raw && !/[\r\n\f\x07\x0b\x01]/.test(raw) &&
          row.range_end === row.range_start + raw.length + 1) {
        bodyRows.set(lastHost, { row, raw });
      }
      readCheckpoint(location);
    }
    if (boundCount !== undefined) demand(collectionCount(paragraphs) === boundCount, "WPS_NATIVE_DOCUMENT_CHANGED");
    if (own(plan, "tables")) {
      const first = ops.length;
      await tableOps(doc, plan.tables, ops, hashText, slice);
      // A matching inherited/default value is not necessarily an explicit
      // cell format. The verified reference requests a direct property.
      for (let i = first; i < ops.length; i++) ops[i].pinLocal = true;
    }
    // WPS resets the target style's Visibility when assigning it to a paragraph.
    // Capture all original values now, but apply gallery properties after paragraph binding.
    const stageBindings = animated ? planStaging(doc, plan, ops) : new Map();
    return { ops: ops.concat(gallery), creates, wantedGrid, stageBindings, fontCursor, bodyRows, cleanup, cleanupStats };
  }

  function cleanupRange(doc, { start, raw }) {
    // Exactly one main-story paragraph, excluding its terminator. Missing
    // optional collection APIs disable Reset, never the ordinary setters.
    const span = aggregateRange(doc, start, start + raw.length, raw);
    if (!span) return {skip:"unavailable_count"};
    const mismatch = value => ({skip: value == null ? "unavailable_count" : "protected_count"});
    try {
      const story = span.StoryType;
      if (story !== 1) return mismatch(story);
      for (const key of ["Paragraphs", "Sections", ...listProtection, "Hyperlinks"]) {
        const count = span[key]?.Count;
        if (count !== (key === "Paragraphs" || key === "Sections" ? 1 : 0)) return mismatch(count);
      }
      const list = span.ListFormat?.ListType;
      return list === 0 ? {span} : mismatch(list);
    } catch (_) { return {skip:"unavailable_count"}; }
  }

  // The cross-paragraph Range owns only ParagraphFormat. Never include a
  // paragraph mark in a font assignment, or extend a selection to a neighbour.
  function bodyGroup(doc, batches, start, rows, wide = false) {
    const first = rows.get(batches[start].index);
    if (!first) return null;
    const fields = batches[start].ops.filter(op => op.group === "paragraph");
    if (!fields.length) return null;
    // Font leaves must not consume the paragraph aggregation budget; their
    // writes are separately bounded and never include the paragraph mark.
    const workCount = batch => wide ? batch.ops.filter(op => op.binding || op.group === "paragraph").length : batch.ops.length;
    const maxRows = wide ? 128 : 32, maxWork = wide ? 256 : 128;
    let work = workCount(batches[start]);
    const items = [{ batch:batches[start], fields }];
    const text = [first.raw];
    let previous = first.row;
    for (let i = start + 1; i < batches.length && items.length < maxRows; i++) {
      work += workCount(batches[i]);
      const next = rows.get(batches[i].index);
      if (!next || work > maxWork || next.row.style_id !== first.row.style_id ||
          next.row.host_paragraph_index !== previous.host_paragraph_index + 1 ||
          next.row.source_index !== previous.source_index + 1 ||
          next.row.output_index !== previous.output_index + 1 || next.row.range_start !== previous.range_end) break;
      const values = batches[i].ops.filter(op => op.group === "paragraph");
      if (fields.length !== values.length || !fields.every((op, j) =>
        op.key === values[j].key && op.value === values[j].value)) break;
      items.push({ batch:batches[i], fields:values });
      text.push(next.raw);
      previous = next.row;
    }
    if (items.length < 2 || !fields.some((_, j) => items.every(({fields}) =>
      !fields[j].same(fields[j].original, fields[j].value)))) return null;
    const end = previous.range_start + previous.text_length_utf16;
    const span = aggregateRange(doc, first.row.range_start, end, text.join("\r"));
    const individual = { items, span: null };
    if (!span) return individual;
    try {
      // Some hosts expose only single-paragraph formatting. Do not widen a
      // write unless the host corroborates both the story and all boundaries.
      if (span.StoryType !== 1 || span.Paragraphs.Count !== items.length || span.Sections.Count !== 1 ||
          !listFree(span) || span.ListFormat.ListType !== 0 || !span.ParagraphFormat) return individual;
    } catch (_) { return individual; }
    return { items, span };
  }

  // A proven mixed parent covers every original leaf with the same final
  // target. Resolve unsupported or non-uniform results on the exact leaves.
  function fontGroupVerifier(doc) {
    const checked = new Map();
    return {
      proven:0, rangeCount:0, getterCount:0,
      covers(op) {
        const group = op.mixedGroup;
        if (!group) return false;
        if (!checked.has(group)) {
          const { start, text, key } = group;
          const range = aggregateRange(doc, start, start + text.length, text);
          let actual;
          this.rangeCount++;
          try {
            const font = range?.Font;
            if (font) { this.getterCount++; actual = font[key]; }
          } catch (_) { /* Mandatory individual verification follows. */ }
          checked.set(group, actual);
        }
        if (!op.same(checked.get(group), op.value)) return false;
        this.proven++;
        return true;
      }
    };
  }

  function planStaging(doc, plan, ops) {
    const rows = new Map(plan.paragraphs.map(row => [row.host_paragraph_index, row]));
    const definitions = new Map(plan.styles.map(def => [def.style_id, def]));
    const sharedChange = ops.some(op => Number.isSafeInteger(op.describe?.("order").style_index) &&
      (op.group === "font" || op.group === "paragraph") && !op.same(op.original, op.value));
    const result = new Map();
    const groups = new Map();
    for (const op of ops) {
      if (!op.binding) continue;
      const row = rows.get(op.visibleParagraph), def = definitions.get(row.style_id);
      const switching = !op.value || !op.same(op.original, op.value);
      if (!sharedChange && !switching) continue;
      const key = row.style_id + "\0" + op.original.NameLocal;
      if (!groups.has(key)) {
        groups.set(key, { def, op, fields: new Set(Object.keys(def?.font || {})), indexes: [] });
      }
      const group = groups.get(key);
      group.indexes.push(op.visibleParagraph);
      if (switching) for (const run of row.runs) {
        for (const name of Object.keys(run.font)) group.fields.add(name);
      }
    }
    for (const group of groups.values()) {
      const { op, def, fields, indexes } = group;
      const original = op.original.Font, target = op.value?.Font;
      const font = {}, changingDefaults = new Set();
      let needsStage = sharedChange || !target;
      for (const key of fields) {
        const value = original[key];
        demand(validValue(key, value), "WPS_NATIVE_PROPERTY_UNAVAILABLE", {
          property_origin: "native_style", property_group: "font", property_name: key,
          property_action: "read_staged_original"
        });
        font[key] = value;
        const finalDefault = def?.font?.[key] ?? target?.[key];
        if (!same(key, value, finalDefault)) {
          changingDefaults.add(key);
          needsStage = true;
        }
      }
      if (!needsStage) continue;
      demand(typeof doc.Styles.Add === "function", "WPS_NATIVE_STYLE_UNAVAILABLE");
      const staging = { font, format: def?.format || {}, changingDefaults };
      for (const index of indexes) result.set(index, staging);
    }
    return result;
  }

  // Build the entire ordering from the already-recognized, preflighted rows
  // before opening an undo record. A batch describes the original physical
  // paragraph, never a guessed line number or a substring matched on screen.
  function phasePlan(plan, prepared) {
    const stages = { page: [], body_base: [], headings: [], body_detail: [], structures: [] };
    const rows = new Map(plan.paragraphs.map((row) => [row.host_paragraph_index, row]));
    const buckets = new Map(), lastStage = new Map();
    let fontPropertyOpCount = 0, fontRangeCount = 0, previousParagraph, previousStart;
    const baseFont = ["NameFarEast","NameAscii","NameOther","NameBi","Size","SizeBi"];
    const uniformFields = new Map();
    for (const [idx, row] of rows) {
      const first = row.runs[0]?.font;
      if (first) uniformFields.set(idx, new Set(baseFont.filter(key =>
        own(first, key) && row.runs.every(run => run.font[key] === first[key]))));
    }
    for (const op of prepared.ops) {
      const idx = op.visibleParagraph;
      if (Number.isSafeInteger(op.fontStart)) {
        // Each bound range contributes adjacent properties, including mixed subranges.
        if (idx !== previousParagraph || op.fontStart !== previousStart) fontRangeCount++;
        previousParagraph = idx;
        previousStart = op.fontStart;
        fontPropertyOpCount++;
        const staged = prepared.stageBindings.get(idx);
        // A matching temporary default may mask a required local override.
        // Establish it on this exact range before rebinding the canonical style.
        if (staged?.changingDefaults.has(op.key) && op.same(staged.font[op.key], op.value)) op.pinLocal = true;
      }
      if (!Number.isSafeInteger(idx)) {
        if (op.describe?.("plan")?.property_origin === "native_section") stages.page.push(op);
        continue;
      }
      const row = rows.get(idx), id = row.style_id || "";
      const h = /^(?:DCT-)?Heading([1-4])$/.exec(id);
      const level = id === "DCT-Title" || id === "DCT-AttachmentTitle" ? 0 : h ? Number(h[1]) : null;
      const body = id === "Normal" || id === "DCT-Body" || id === "DCT-AttachmentBody";
      const uniformBaseFont = op.group === "font" && uniformFields.get(idx)?.has(op.key);
      const stage = level !== null ? "headings" : body && (op.binding || op.group === "paragraph" || uniformBaseFont)
        ? "body_base" : "body_detail";
      const key = stage + ":" + idx;
      if (!buckets.has(key)) {
        const batch={ index:idx, level, ops:[] };
        stages[stage].push(batch); buckets.set(key,batch);
      }
      buckets.get(key).ops.push(op);
    }
    stages.headings.sort((a,b) => a.level-b.level || a.index-b.index);
    // Protected table/image stories inherit canonical styles without direct
    // writes. The final binding is its own structural batch, before any planned
    // first/odd/even footer set; otherwise their text visibly changes too early.
    if (plan.normal_language || plan.styles.length || prepared.wantedGrid || prepared.stageBindings.size) stages.structures.push(Object.freeze({kind:"canonical"}));
    if (plan.tables) stages.structures.push(Object.freeze({kind:"tables"}));
    if (plan.page_boxes) stages.structures.push(Object.freeze({kind:"page_boxes"}));
    for (const [stage,batches] of Object.entries(stages)) {
      if (stage !== "page" && stage !== "structures") for (const batch of batches) {
        Object.freeze(batch.ops); Object.freeze(batch); lastStage.set(batch.index,stage);
      }
      Object.freeze(batches);
    }
    const count = stages.body_base.length+stages.headings.length+stages.body_detail.length +
      Number(!!(stages.page.length || prepared.wantedGrid)) + stages.structures.length;
    return Object.freeze({stages:Object.freeze(stages), count, fontRangeCount,
      fontPropertyOpCount, last:(index)=>lastStage.get(index)});
  }

  // A global Normal/Heading mutation otherwise repaints every paragraph
  // that inherits it at once. A temporary style freezes the old inherited font
  // fields while keeping the final paragraph layout; actual font changes then
  // arrive only through the character ranges. Separate original styles must not
  // share a staging style because their pre-animation fonts may differ.
  function stagedParagraphs(doc, staged, ops, label, stages, writeStyleField) {
    const byTarget = new Map(), bindings = new Map();
    for (const op of ops) {
      if (!Number.isSafeInteger(op.visibleParagraph) || !op.binding) continue;
      const definition = staged.get(op.visibleParagraph);
      if (!definition) continue;
      let stage = byTarget.get(definition);
      if (!stage) {
        const name = label + " · " + (stages.length + 1);
        const previousCount=collectionCount(doc.Styles);
        stage = doc.Styles.Add(name, 1); // A failure is real, not proof of absence.
        demand(collectionCount(doc.Styles) > previousCount && stage && stage.NameLocal === name &&
          off(stage.BuiltIn) && typeof stage.Delete === "function",
          "WPS_NATIVE_STYLE_UNAVAILABLE");
        stages.push(stage);
        stage.BaseStyle = op.value.NameLocal;
        const styleOps = [];
        fieldOps(styleOps, stage.Font, "font", definition.font, { property_origin: "native_style", property_action: "freeze_original_font" });
        styleParagraphOps(styleOps, stage, definition.format, { property_origin: "native_style" });
        for (const field of styleOps) writeStyleField(field);
        byTarget.set(definition, stage);
      }
      bindings.set(op.visibleParagraph, { ...op, value: stage });
    }
    return bindings;
  }

  function canCommandWrite(doc, plan) {
    // Only the measured WPS build and a whole-document, nonstructural
    // ordinary text plan qualify. Mixed objects and sections retain the
    // original writer, without blocking formatting on those documents.
    if (plan?.scope_mode !== "whole" || plan.numbering || plan.title_blank_deletions?.length ||
        plan.tables?.length || plan.preserve_section_layout === true || !Array.isArray(plan.paragraphs) ||
        plan.paragraphs.some(row => row?.protected_attachment_page_break)) return false;
    try {
      return doc.Application?.Build === "12.1.0.30321" && doc.Sections?.Count === 1 &&
        doc.Tables?.Count === 0 && doc.InlineShapes?.Count === 0 && doc.Shapes?.Count === 0;
    } catch (_) { return false; } // Unknown host topology uses the original writer.
  }

  async function apply({ document: doc, plan, hashText, assertCurrent, beforeSave, onRollbackFailure, verifyStructure, onCheckpoint, onProgress,
    snapshotTrial = false, saveToDisk = true, refreshParagraphs = false, animation, boundSnapshotXml, snapshotAccess,
    batchFontReadback, trustedReadbackBuild, documentBatch = false, writeFastPath, wideBodyGroups, compilePackets, packetAuthorizedRows, mixedUnderlinePackets = false,
    paragraphDeltaMode, formatVerification, commandWrite = false, commandRollbackBinding }) {
    // Old loaded hosts and the explicit display probe still negotiate paragraph
    // refresh. Current Ribbon uses the same bulk writer as silent verification.
    documentBatch = documentBatch === true && !saveToDisk && !refreshParagraphs;
    // Only an explicitly negotiated live transaction can omit final format readback.
    // Keep all preparation, in-write decisions, object protection and Undo checks.
    const applicationOnly = formatVerification === "not_run";
    commandWrite = commandWrite === true && applicationOnly && documentBatch &&
      !snapshotTrial && canCommandWrite(doc, plan);
    const animated = !saveToDisk && refreshParagraphs && !!animation;
    const interactive = animated || (documentBatch && !!animation);
    const writeMode = documentBatch && interactive ? "document_batch" :
      refreshParagraphs ? "paragraph_batch" : "document_sync";
    // The owned validation driver may explicitly select native or hybrid
    // readback for same-source A/B. An omitted option uses the exact-build
    // long-document route; no field in the formatting plan selects it.
    const eligibleBatchProof = !saveToDisk && !refreshParagraphs && plan?.scope_mode === "whole" &&
      !plan.numbering && !plan.title_blank_deletions?.length && typeof DOMParser === "function";
    let currentReadbackBuild = null;
    if (documentBatch && eligibleBatchProof && plan.paragraphs?.length >= 100) {
      try { currentReadbackBuild = doc.Application?.Build; }
      catch (_) { /* Unavailable build keeps the original all-native final check. */ }
    }
    const currentStyleReadback = WPS_STYLE_PROVEN_BUILDS.has(currentReadbackBuild);
    const batchProof = eligibleBatchProof && (batchFontReadback === true ||
      (batchFontReadback === undefined && currentStyleReadback));
    const readbackBuild = currentStyleReadback ? currentReadbackBuild : trustedReadbackBuild;
    const editGuard = interactive && snapshotAccess?.editGuard;
    const snapshotXml = interactive && snapshotAccess ? () => snapshotAccess.readSnapshot(doc) :
      () => snapshotTrial === true ? normalizeTrialSnapshot(liveXml(doc)) : liveXml(doc);
    const sameLive = (a,b) => a === b || !saveToDisk && sameSnapshot(a,b);
    let phase = "preflight", attempted = false, irreversible = false, ackPending = false, ownershipLost = false;
    let originalXml, ownedXml, initialProtected, originalProtected, initiallySaved, path, ops, rollbackOps,
      writes = 0, rollback, pageBoxes, textGrid;
    let commandRollbackReceipt, initiallySavedKnown;
    let structural, rollbackFontCursor;
    let record, fontCursor, recordOpen = false, recordUncertain = false, recordWasOpened = false;
    let contentEnd;
    const unchanged = () => !editGuard.changed && doc.Content.End === contentEnd;
    const recordLabel = interactive ? "一键排版 · " + Date.now().toString(36) + "-" +
      Math.random().toString(36).slice(2, 7) : "一键排版";
    const ownsRecord = () => on(record.IsRecordingCustomRecord) &&
      Number(record.CustomRecordLevel) === 1 && record.CustomRecordName === recordLabel;
    const cancelIfRequested = () => {
      if (interactive && animation.isCancelled?.()) fail("WPS_NATIVE_FORMAT_CANCELLED");
    };
    let animationRefreshFailed = false;
    const undo = [];
    // A skipped setter must not be certified by the same XML interpreter.
    // Record operation identities (not document content) for this transaction.
    const skippedWriteProof = new Set();
    const styleZeroSpacingReceipts=[];
    const now = typeof window.performance?.now === "function" ? () => window.performance.now() : Date.now;
    const scheduler = interactive && typeof window.scheduler?.yield === "function" ? window.scheduler : null;
    // One outstanding task per transaction. A port task avoids nested timer
    // clamping on older WPS engines while still allowing input and painting.
    const yieldMethod = scheduler ? "scheduler" : interactive && typeof window.MessageChannel === "function"
      ? "message_channel" : "timeout";
    let channel;
    const yieldTurn = () => {
      if (scheduler) return scheduler.yield();
      if (yieldMethod === "timeout") return new Promise(resolve => window.setTimeout(resolve, 0));
      if (!channel) channel = new window.MessageChannel();
      return new Promise((resolve, reject) => {
        channel.port1.onmessage = () => resolve();
        channel.port1.onmessageerror = reject;
        channel.port2.postMessage(null);
      });
    };
    const startedAt = now();
    const note = (checkpoint, fields = {}) => {
      try { onCheckpoint?.({ checkpoint, host_phase: phase, duration_ms: now() - startedAt, ...fields }); }
      catch (_) { /* A diagnostic must not interrupt the transaction. */ }
    };
    const describe = (op, action, actual, expected) => op.describe?.(action, actual, expected);
    const read = (op, action, cursor) => {
      // The bound source is authoritative only until a write is attempted.
      // A true live no-op must not dirty Saved. Writes and Undo always read COM.
      if (op.snapshotAlignment && !attempted && (phase === "preflight" || !saveToDisk)) return op.original;
      try { return op.read(cursor); } catch (_) { fail("WPS_NATIVE_HOST_FAILURE", describe(op, action)); }
    };
    const recipientReadback = {}, titleReadbacks = [];
    const preserveObjects = plan?.preserve_section_layout || plan?.preserve_body_objects || Boolean(plan?.title_blank_deletions?.length || plan?.numbering);
    const verifyField = (op, field, cursor) => {
      const actual = read(op, "verify_" + field, cursor);
      if (!op.same(actual, op[field])) fail("WPS_NATIVE_READBACK_MISMATCH", describe(op, "verify_" + field, actual, op[field]));
      if (op.indentCharacterProof && field === "value") op.indentCharacterProof.actualChars = actual;
      if (op.indentProof && field === "value") {
        // Character units were checked first in this same verification pass.
        const { role, character, actualChars } = op.indentProof;
        const proof = { type_id: role, unit: "characters", observed_indent_pt: actual };
        if (role === "recipient") {
          Object.assign(recipientReadback, describe(character, "verify_recipient_indent", actualChars), proof);
        } else if (role === "attachment_title") {
          if (phase === "applied") titleReadbacks.push({ ...describe(character, "verify_attachment_title_indent", actualChars), ...proof });
        } else if (phase === "applied" || phase === "after_save") {
          note("attachment_mark_readback", { ...describe(character, "verify_attachment_mark_indent", actualChars), ...proof });
        }
      }
      return actual;
    };
    const exactReadbackBuild = readbackBuild === WPS_READBACK_PROVEN_BUILD || WPS_STYLE_PROVEN_BUILDS.has(readbackBuild);
    const packetLiteralValues=new Map();
    let packetLiteralXml=null;
    const packetLiteralKeys=new Set(["NameFarEast","NameAscii","NameOther","Size","Bold","Spacing","Color"]);
    // Existing independent final XML proof was additionally compared to
    // native WPS on 6393 preserved obligations (4017 ordinary packet fields).
    // Do not widen the measured field set or infer an unavailable value.
    const packetPreservedProvenKeys=new Set(["NameFarEast","NameAscii","NameOther","SizeBi","Bold","BoldBi","Italic","Underline","Spacing","Subscript"]);
    const verifyProtection = (field) => {
      demand(doc.FullName === path && protectedState(doc, pageBoxes, preserveObjects) === initialProtected,
        "WPS_NATIVE_PRESERVATION_MISMATCH");
      if (field === "value") structural?.verifyRows();
      if (field === "value" && pageBoxes) pageBoxes.verifyFresh();
      if (field === "value" && textGrid) textGrid.verify();
    };
    const verifyBoundSnapshot = (xml, action) => {
      if (doc.FullName !== path || !sameLive(snapshotXml(), xml)) {
        // A revision that moved during consumption is not our rollback target.
        ownershipLost = attempted;
        fail("WPS_NATIVE_DOCUMENT_CHANGED", { property_origin: "host_snapshot", property_action: action });
      }
    };
    const verify = (field, selectedOps = ops, currentXml) => {
      const verificationCursor = { fresh:true };
      if (fontCursor) fontCursor.owner = fontCursor.font = fontCursor.range = null;
      let prove, proveParagraph, underlineBoundaries, packetUnderlineBoundaries, packetFinalProof;
      // Both proof families consume the same independently captured terminal
      // XML. Share its parse within this verification pass, not its verdicts.
      let finalContext;
      const finalBody = () => finalContext ??= nativeBody(currentXml, true);
      if(field==='value'&&currentXml&&currentStyleReadback&&selectedOps.some(op=>op.packetWritten)){
        try{const ctx=finalBody();let literal;const options=()=>literal??=measuredLiteralFontOptions(doc);const direct=boundNativeFontReadback(ctx,true,options,PACKET_TEXT),inherited=boundInheritedFontProof(ctx,options,true,PACKET_TEXT);packetFinalProof=(w,k)=>{const v=direct(w,k);return v!==READBACK_UNKNOWN?v:inherited(w,k);};}catch(_){packetFinalProof=null;}
      }
      const needsUnderlineBoundary = currentStyleReadback && selectedOps.some(op => op.key === "Underline" && (op.writeFontReadback||op.packetWritten&&op.packetFontWitness));
      if ((batchProof || needsUnderlineBoundary) && field === "value" && currentXml) {
        try {
          const context = finalBody();
          if (needsUnderlineBoundary) {underlineBoundaries = underlineBoundaryProof(context);packetUnderlineBoundaries=underlineBoundaryProof(context,PACKET_TEXT,true);}
          if (batchProof) {
            let literalOptions;
            const options = exactReadbackBuild && (() => literalOptions ??= measuredLiteralFontOptions(doc));
            const direct = boundNativeFontReadback(context, exactReadbackBuild, options);
            if (WPS_STYLE_PROVEN_BUILDS.has(readbackBuild)) {
              if (currentStyleReadback) proveParagraph = boundDirectParagraphReadback(context);
              const inherited = boundInheritedFontProof(context, options, true);
              prove = (range, key) => {
                const observed = direct(range, key);
                return observed !== READBACK_UNKNOWN ? observed : inherited(range, key);
              };
              // Preserve the direct parser's exact text/font-slot admission.
              prove.allowsNativeBi = direct.allowsNativeBi;
            } else prove = direct;
          }
        }
        catch (error) {
          // Flat OPC availability is not format evidence. Native checks still
          // apply when the known unsupported markup cannot be proven.
          if (batchProof && (!(error instanceof NativeIssue) || error.message !== "WPS_NATIVE_PLAN_STRUCTURE_UNSUPPORTED")) throw error;
        }
      }
      const merged = documentBatch && !batchProof && field === "value" && phase === "applied"
        ? fontGroupVerifier(doc) : null;
      // 30321: independent real WPS Range/Font witnesses covered uniform,
      // head/tail and alternating Bi values, both direct and inherited. Never
      // use an aggregate to overrule a concrete XML disagreement; consider
      // only unknown Bi fields. Preserve the older build's measured route.
      const oldBiBuild = readbackBuild === WPS_READBACK_PROVEN_BUILD;
      // Cache only the Bi leaves examined twice, including UNKNOWN, for this
      // immutable verification snapshot. Never carry evidence across phases.
      const biEvidence = new Map();
      const biOps = oldBiBuild ? selectedOps : currentStyleReadback && prove?.allowsNativeBi
        ? selectedOps.filter(op => {
          if (skippedWriteProof.has(op) || !op.fontReadback || !NATIVE_BI_READBACK.has(op.key)) return false;
          const observed = prove(op.fontReadback, op.key);
          biEvidence.set(op, observed);
          return observed === READBACK_UNKNOWN;
        }) : [];
      const nativeBatch = (oldBiBuild || currentStyleReadback) && prove?.allowsNativeBi
        ? batchNativeBiReadback(doc, biOps, prove.allowsNativeBi) : null;
      let xmlCount = 0, xmlDisagreement = 0, xmlColorCount = 0, xmlUnderlineCount = 0, xmlFontSlotCount = 0;
      let splitUnderlineCount = 0, xmlParagraphCount = 0;
      const controlUnderline=field==="value"&&selectedOps.some(op=>op.commandControlUnderline)?commandControlUnderlineProof(currentXml):null;
      for (const op of selectedOps) {
        if(controlUnderline&&op.commandControlUnderline){
          const witness=op.commandControlUnderline;
          const spans=controlUnderline(witness);
          demand(spans,"WPS_NATIVE_RUN_POSITION_CHANGED",describe(op,"verify_control_underline_range"));
          let usedXml=false,usedNative=false;
          for(const span of spans){
            if(span.value!==READBACK_UNKNOWN){
              demand(op.same(span.value,op.value),"WPS_NATIVE_READBACK_MISMATCH",describe(op,"verify_control_underline_xml",span.value,op.value));
              usedXml=true;
              continue;
            }
            const text=witness.row.text;
            for(let offset=span.lo;offset<span.hi;){
              let next=offset+1;
              while(next<span.hi&&!utf16Boundary(text,next))next++;
              demand(utf16Boundary(text,next),"WPS_NATIVE_RUN_POSITION_CHANGED",describe(op,"verify_control_underline_glyph"));
              const actual=boundedRange(doc,witness.row.start+offset,witness.row.start+next,text.slice(offset,next)).Font.Underline;
              demand(op.same(actual,op.value),"WPS_NATIVE_READBACK_MISMATCH",describe(op,"verify_control_underline_glyph",actual,op.value));
              offset=next;usedNative=true;
            }
          }
          if(usedXml&&!usedNative){xmlCount++;xmlUnderlineCount++;}
          if(usedNative)splitUnderlineCount++;
          continue;
        }
        let packetPreservedUnderlineSafe=op.key!=="Underline";
        if (field==="value"&&op.key==="Underline"&&op.packetWritten || op.key==="Underline"&&op.writeFontReadback&&underlineBoundaries) {
          const witness = op.packetWritten?(op.packetFontWitness||op.writeFontReadback):op.writeFontReadback;
          demand(witness,"WPS_NATIVE_PROPERTY_UNAVAILABLE",describe(op,"verify_underline_packet_boundary"));
          let boundaries = op.packetWritten?packetUnderlineBoundaries?.(witness):underlineBoundaries(witness);
          if(op.packetWritten)packetPreservedUnderlineSafe=Array.isArray(boundaries)&&boundaries.length===0;
          if(op.packetWritten&&boundaries==null){
            boundaries=[];
            const text=witness.row.text;
            for(let offset=witness.start-witness.row.start+1;offset<witness.end-witness.row.start;offset++)if(utf16Boundary(text,offset))boundaries.push(witness.row.start+offset);
          }
          if (boundaries.length) {
            // The final snapshot can expose a NEW mixed run after preflight.
            // Verify each physical span with COM instead of its false-uniform hull.
            let start = witness.start;
            for (const end of [...boundaries,witness.end]) {
              const text = witness.row.text.slice(start-witness.row.start,end-witness.row.start);
              let actual;
              try { actual = boundedRange(doc,start,end,text).Font.Underline; }
              catch (error) {
                if (error instanceof NativeIssue) throw error;
                fail("WPS_NATIVE_HOST_FAILURE",describe(op,"verify_"+field));
              }
              if (!op.same(actual,op[field])) fail("WPS_NATIVE_READBACK_MISMATCH",describe(op,"verify_"+field,actual,op[field]));
              start=end;
            }
            splitUnderlineCount++;
            continue;
          }
        }
        if (field === "value" && skippedWriteProof.has(op)) {
          // Independent leaf-level native verification, even if a fresh XML
          // snapshot repeats the stage witness or a group could cover it.
          // New actual post-write XML, not the compiler input or source proof.
          // Only proven properties of packets actually applied; unknowns and
          // disagreements continue through the native verifier.
          if(batchProof&&op.packetChanged&&packetFinalProof&&["NameFarEast","NameAscii","NameOther","Size","SizeBi","Bold","BoldBi","Color","Spacing"].includes(op.key)){
            const witness=op.packetFontWitness||op.writeFontReadback;
            const observed=witness?packetFinalProof(witness,op.key):READBACK_UNKNOWN;
            if(observed!==READBACK_UNKNOWN){
              if(op.same(observed,op[field])){
                xmlCount++;
                if(op.key==="Color")xmlColorCount++;
                if(own(EXPLICIT_FONT_SLOTS,op.key))xmlFontSlotCount++;
                continue;
              }
              xmlDisagreement++;
            }
          }
          if(batchProof&&op.packetWritten&&!op.packetChanged&&currentXml===packetLiteralXml&&
              packetLiteralKeys.has(op.key)&&packetLiteralValues.has(op)){
            const actual=packetLiteralValues.get(op);
            if(op.same(actual,op[field])){
              xmlCount++;
              if(own(EXPLICIT_FONT_SLOTS,op.key))xmlFontSlotCount++;
              continue;
            }
            xmlDisagreement++;
          } else if(batchProof&&currentStyleReadback&&currentXml&&currentXml===ownedXml&&
                    op.packetWritten&&!op.packetChanged&&op.packetParaId&&packetPreservedUnderlineSafe&&packetPreservedProvenKeys.has(op.key)&&
                    prove&&op.fontReadback&&op.packetFontWitness){
            // The same actual ownedXml already passed packet identity and
            // metadata preservation. Use the existing ordinary verifier only
            // for an identical character-range witness; unknown is native.
            const w=op.fontReadback,pw=op.packetFontWitness;
            if(w.start===pw.start&&w.end===pw.end&&w.row.index===pw.row.index&&
                w.row.start===pw.row.start&&w.row.text===pw.row.text){
              const actual=prove(w,op.key);
              if(actual!==READBACK_UNKNOWN){
                if(op.same(actual,op[field])){
                  xmlCount++;
                  if(op.key==="Color")xmlColorCount++;
                  if(op.key==="Underline")xmlUnderlineCount++;
                  if(own(EXPLICIT_FONT_SLOTS,op.key))xmlFontSlotCount++;
                  continue;
                }
                xmlDisagreement++;
              }
            }
          }
          verifyField(op, field, verificationCursor);
          continue;
        }
        if (merged?.covers(op) || nativeBatch?.accepted.has(op)) continue;
        const observed = biEvidence.has(op) ? biEvidence.get(op) :
          prove && op.fontReadback ? prove(op.fontReadback, op.key) :
          proveParagraph && op.paragraphReadback ? proveParagraph(op.paragraphReadback, op.key) : READBACK_UNKNOWN;
        if (observed !== READBACK_UNKNOWN) {
          if (op.same(observed, op[field])) {
            xmlCount++;
            if (op.paragraphReadback) xmlParagraphCount++;
            if (op.key === "Color") xmlColorCount++;
            if (op.key === "Underline") xmlUnderlineCount++;
            if (own(EXPLICIT_FONT_SLOTS, op.key)) xmlFontSlotCount++;
            continue;
          }
          xmlDisagreement++;
        }
        verifyField(op, field, verificationCursor);
      }
      verifyProtection(field);
      if (xmlCount || nativeBatch?.accepted.size || splitUnderlineCount) {
        verifyBoundSnapshot(currentXml, "consume_live_font_readback");
      }
      if (merged) return {
        native_batch_proven_property_count: merged.proven, native_batch_getter_count: merged.getterCount,
        native_batch_range_count: merged.rangeCount, native_readback_property_count: selectedOps.length - merged.proven
      };
      return batchProof && field === "value" ? { xml_readback_property_count: xmlCount,
        native_readback_property_count: selectedOps.length - xmlCount,
        xml_readback_disagreement_count: xmlDisagreement,
        xml_color_readback_property_count: xmlColorCount,
        xml_underline_readback_property_count: xmlUnderlineCount,
        xml_font_slot_readback_property_count: xmlFontSlotCount,
        xml_paragraph_readback_property_count: xmlParagraphCount,
        native_batch_proven_property_count: nativeBatch?.accepted.size ?? 0,
        native_batch_getter_count: nativeBatch?.aggregateGetters ?? 0,
        native_batch_range_count: nativeBatch?.aggregateRanges ?? 0 } : {};
    };
    const verifyValue = (xml) => verify("value", ops, xml);
    const check = async (stage, requireRevision) => {
      demand(await assertCurrent({ phase: stage, requireRevision, writerChecksSnapshot: interactive && stage === "before_write" }) !== false, "WPS_NATIVE_DOCUMENT_CHANGED");
    };
    try {
      demand(typeof hashText === "function" && typeof assertCurrent === "function" && (!saveToDisk || typeof beforeSave === "function"),
        "WPS_NATIVE_BINDING_UNAVAILABLE");
      demand(!(applicationOnly||commandWrite) || (documentBatch && !snapshotTrial && typeof verifyStructure === "function"),
        "WPS_NATIVE_BINDING_UNAVAILABLE");
      await check(phase, true);
      editable(doc, saveToDisk);
      const originalSavedFlag = doc.Saved;
      initiallySaved = on(originalSavedFlag);
      initiallySavedKnown = initiallySaved || off(originalSavedFlag);
      path = doc.FullName;
      if (editGuard) {
        // Host has checked this exact immutable string's revision against the
        // returned plan. Its change subscription predates capture and upload.
        demand(!editGuard.changed && typeof boundSnapshotXml === "string" && boundSnapshotXml.length > 0,
          "WPS_NATIVE_DOCUMENT_CHANGED");
        originalXml = boundSnapshotXml;
        contentEnd = doc.Content.End;
        demand(uint(contentEnd), "WPS_NATIVE_ANCHOR_UNAVAILABLE");
      } else {
        originalXml = snapshotXml();
        demand(plan && (await hashText(originalXml) === plan.document_revision ||
          (!saveToDisk && typeof boundSnapshotXml === "string" && sameSnapshot(originalXml, boundSnapshotXml) &&
          await hashText(boundSnapshotXml) === plan.document_revision)), "WPS_NATIVE_DOCUMENT_CHANGED");
      }

      let sliceStart = now(), lastProgress = sliceStart, stepStart = sliceStart;
      // Silent in-place mode performs the same bindings. Keep their
      // boundaries observable without per-paragraph progress or UI yields.
      // The historical disk API keeps its existing event contract.
      const trace = (stage, action) => {
        if (saveToDisk && !animated) return;
        const stamp = now();
        note("preflight_step", { stage, property_action: action,
          ...(action === "completed" ? { duration_ms: stamp - stepStart } : {}) });
        stepStart = stamp;
      };
      const slice = (paragraph, count, stage = "range_binding") => {
        cancelIfRequested();
        const stamp = now();
        if (stamp - sliceStart < 50) return;
        const elapsed = stamp - lastProgress;
        if (elapsed >= 1000) {
          note("preflight_progress", { ...(uint(paragraph) ? {host_paragraph_index: paragraph} : {}), planned_property_count: count,
            duration_ms: stamp - startedAt, stage });
          lastProgress = stamp;
        }
        return (async () => {
          try { await yieldTurn(); }
          catch (_) { fail("WPS_NATIVE_BATCH_DISPLAY_UNAVAILABLE"); }
          cancelIfRequested();
          await check("preflight_resume", false);
          if (editGuard) demand(unchanged(), "WPS_NATIVE_DOCUMENT_CHANGED");
          sliceStart = now();
        })();
      };
      if (interactive) {
        demand(yieldMethod !== "timeout" || typeof window.setTimeout === "function", "WPS_NATIVE_BATCH_DISPLAY_UNAVAILABLE");
        cancelIfRequested();
      }
      trace("range_binding", "start");
      const originalProof = originalFontProof(doc, plan, originalXml, documentBatch);
      // The original proof remains production-owned. This optional receipt
      // is a narrow additional witness on already captured row operations.
      const localMixedAuthorized=new Set(Array.isArray(packetAuthorizedRows)?packetAuthorizedRows.filter(x=>uint(x)):[]);
      const localMixedRows=new Map();
      let localMixedSourceScope=null,localMixedSourceAttempted=false;
      const literalMixedUnderline=props=>{
        const u=Array.from(props?.childNodes??[]).filter(x=>readbackChild(x,"u"));
        if(!u.length)return READBACK_UNKNOWN;
        const v=parseDirectFontValue(props,"Underline");
        // A malformed/ambiguous present u is not equivalent to an absent u.
        return u.length===1&&v!==READBACK_UNKNOWN?v:null;
      };
      const mixedLocalCore=createMixedUnderlineEvidence({same,valid:validValue,unknown:READBACK_UNKNOWN,explicit:literalMixedUnderline,boundary:utf16Boundary});
      const localNativeUnderline=(w,a,b)=>{
        // Do not manufacture a value for an unavailable getter. A returned
        // wrong range is a document change, not a recoverable capability gap.
        let r;
        try {
          r=boundedRange(doc,a,b,w.text.slice(a-w.start,b-w.start));
          const story=r.StoryType;if(story==null)return undefined;
          demand(story===1,"WPS_NATIVE_RUN_POSITION_CHANGED");
        }
        catch(error){if(error instanceof NativeIssue){if(phase==='write')ownershipLost=true;throw error;}return undefined;}
        try{return r.Font.Underline;}catch(_){return undefined;}
      };
      const localSourceOwner=()=>{
        const scope=localMixedSourceScope,saved=doc.Saved;
        demand(scope&&phase==='preflight'&&doc.FullName===path&&(!editGuard||!editGuard.changed)&&off(scope.rec.IsRecordingCustomRecord)&&(on(saved)||off(saved))&&on(saved)===scope.saved,"WPS_NATIVE_DOCUMENT_CHANGED");
      };
      if(mixedUnderlinePackets===true&&originalProof&&documentBatch&&batchProof&&!animated&&!snapshotTrial&&currentStyleReadback&&localMixedAuthorized.size&&
          typeof compilePackets==='function'&&(!interactive||editGuard)&&plan.scope_mode==='whole'&&!plan.numbering&&!plan.title_blank_deletions?.length&&
          plan.normal_language?.source_locale==='en-US'&&plan.normal_language?.source_lcid===1033&&plan.normal_language?.target_lcid===2052){
        originalProof.localMixedInit=(normal,actual)=>{
          if(actual!==1033||!measuredLiteralFontOptions(doc))return;
          try{
            const rec=doc.Application?.UndoRecord,saved=doc.Saved;
            if(!rec||!off(rec.IsRecordingCustomRecord)||!(on(saved)||off(saved)))return;
            localMixedSourceScope={normal,rec,saved:on(saved)};localSourceOwner();
          }catch(error){if(error instanceof NativeIssue)throw error;localMixedSourceScope=null;}
        };
        originalProof.localMixedCapture=(p,range,row,raw,allOps,begin,w)=>{
          if(!localMixedSourceScope||!localMixedAuthorized.has(row.source_index)||!SIMPLE_FONT_TEXT.test(raw)||row.protected_attachment_page_break||row.terminal_section_break||row.range_end!==row.range_start+raw.length+1)return;
          const edges=originalProof.packetUnderlineBoundaries({row:w,start:row.range_start,end:row.range_start+raw.length});
          if(!edges?.length)return;
          try{
            localSourceOwner();
            let id,story,start,end,text;
            try{id=p.ParaID;story=range.StoryType;start=range.Start;end=range.End;text=range.Text;}
            catch(error){if(error instanceof NativeIssue)throw error;return;}
            const sourceId=originalProof.localMixedSourceId(row.source_index);
            if(story==null||!uint(id)||!id||id>0xffffffff||!sourceId||id.toString(16).padStart(8,"0").toUpperCase()!==sourceId)return;
            demand(start===row.range_start&&end===row.range_end&&text===raw+'\r'&&story===1,"WPS_NATIVE_PARAGRAPH_CHANGED");
            const sourceSpans=originalProof.localMixedSourceSpans?.(w);
            const fontOps=allOps.slice(begin).filter(op=>op.group==='font');
            const receipt=mixedLocalCore.source(w,sourceSpans,fontOps,(a,b)=>{localMixedSourceAttempted=true;return localNativeUnderline(w,a,b);});
            if(receipt&&receipt.sourceEdges.size===edges.length&&edges.every(edge=>receipt.sourceEdges.has(edge)))localMixedRows.set(row.source_index,{...receipt,id,hostIndex:row.host_paragraph_index});
          }finally{localSourceOwner();}
        };
      }
      const commandShapes=commandWrite?commandSourceShapes(originalXml):null;
      let prepared = await preflight(doc, plan, hashText, undefined, false, false, animated,
        interactive ? slice : null, batchProof, documentBatch, originalProof,commandWrite,commandShapes);
      if (originalProof) note("original_font_proof", {
        xml_readback_property_count: originalProof.proven, native_readback_property_count: originalProof.native
      });
      structural = await compileStructure(plan, doc, originalXml, hashText);
      trace("range_binding", "completed");
      ops = rollbackOps = prepared.ops;
      if(commandWrite){
        const counts={font:0,paragraph:0,binding:0},remaining={};
        const rows=new Set();
        for(const op of ops){
          const group=op.binding?"binding":op.group||"verify_only";
          if(op.commandOnly){counts[group]++;rows.add(op.visibleParagraph);}
          else remaining[group]=(remaining[group]||0)+1;
        }
        note("command_plan_compiled",{paragraph_count:rows.size,planned_property_count:ops.length,
          command_font_count:counts.font,command_paragraph_count:counts.paragraph,command_binding_count:counts.binding,
          retained_original_validation_obligations_count:Object.values(remaining).reduce((a,b)=>a+b,0)});
      }
      fontCursor = rollbackFontCursor = prepared.fontCursor;
      // Foreground and silent in-place dispatch consume the same frozen plan.
      // Explicit old-host refresh probes and the historical disk API stay on
      // their unnegotiated contract; neither is a new end-user product route.
      const phased = !saveToDisk && (!refreshParagraphs || animated);
      let execution = phased ? phasePlan(plan, prepared) : null;
      if (execution) note("native_stage_planned", {stage:"plan", paragraph_count:plan.paragraphs.length,
        block_count:execution.count, write_mode:writeMode,
        font_range_count:execution.fontRangeCount, font_property_op_count:execution.fontPropertyOpCount});
      trace("layout_binding", "start");
      if (prepared.wantedGrid) textGrid = prepareTextGrid(doc, prepared.wantedGrid);
      const attachmentBreaks = plan.paragraphs.some((row) => row.protected_attachment_page_break === true);
      const spacingReadback = plan.paragraphs.some((row) => row.verify_contextual_spacing_off === true);
      const sourceLayout = plan.paragraphs.some((row) => row.verify_source_layout === true);
      const needsStructureCheck = Boolean(structural || plan.page_boxes || textGrid || attachmentBreaks || spacingReadback || plan.tables ||
        preserveObjects || sourceLayout);
      if (needsStructureCheck || applicationOnly || commandWrite) {
        demand(typeof verifyStructure === "function", "WPS_NATIVE_PLAN_SECTION_STRUCTURE_UNSUPPORTED");
      }
      if (plan.page_boxes) {
        pageBoxes = prepareNewPageBoxes(doc, plan.page_boxes);
      }
      // An already formatted attachment still needs a structural receipt.
      // Starting an empty UndoRecord can reserialize a legacy SHAPE field even
      // when no property will be written, so only record actual mutations.
      const otherMutation = Boolean(structural || pageBoxes || prepared.creates.size || plan.tables || prepared.cleanup.length ||
        ((attachmentBreaks || !saveToDisk) && ops.some((op) => !op.same(op.original, op.value))));
      // Do not perturb page geometry for local text changes. WPS derives the
      // pitch from page geometry and Normal; check it again after rebinding.
      const normalIndex = plan.styles.findIndex(style => style.style_id === "Normal");
      const layoutMutation = textGrid && ops.some(op => (op.group === "section" ||
        (op.group === "font" && normalIndex >= 0 && describe(op, "order")?.style_index === normalIndex)) &&
        !op.same(op.original, op.value));
      const writeTextGrid = textGrid && (saveToDisk || layoutMutation ||
        !matchesBoundTextGrid(originalXml, prepared.wantedGrid) || !textGrid.matchesPitch());
      const knownMutation = Boolean(otherMutation || writeTextGrid);
      if (knownMutation) {
        record = doc.Application?.UndoRecord;
        demand(record && off(record.IsRecordingCustomRecord) && typeof record.StartCustomRecord === "function" &&
          typeof record.EndCustomRecord === "function" && typeof doc.Undo === "function", "WPS_NATIVE_PROPERTY_UNAVAILABLE");
      }
      const startRecord = () => {
        if (recordOpen) return;
        demand(record && off(record.IsRecordingCustomRecord), "WPS_NATIVE_PROPERTY_UNAVAILABLE");
        recordUncertain = true;
        record.StartCustomRecord(recordLabel);
        demand(on(record.IsRecordingCustomRecord), "WPS_NATIVE_PROPERTY_UNAVAILABLE");
        recordOpen = true;
        recordUncertain = false;
        recordWasOpened = true;
        if (interactive || structural || commandWrite) demand(ownsRecord(), "WPS_NATIVE_PROPERTY_UNAVAILABLE", { property_name: "UndoRecord" });
      };
      originalProtected = initialProtected = protectedState(doc, pageBoxes, preserveObjects);
      const projectedProtected = structural && protectedState(doc, pageBoxes, preserveObjects, structural);
      trace("layout_binding", "completed");
      // Originals were captured on the exact UTF-16 ranges. The edit guard or
      // a live snapshot covers preflight yields. Recheck non-text objects
      // independently, and read each font immediately before setting it and
      // again at final verification (including unchanged attributes).
      if (interactive) {
        trace("original_readback", "start");
        let checked = 0, cursor = {};
        for (const op of ops) {
          if (op.commandOnly || Number.isSafeInteger(op.fontStart)) continue;
          // This row was bound and captured above. In the event-guarded
          // path with a second pre-write snapshot, a second pass over the
          // same ParagraphFormat adds no new evidence. The live pre-set
          // check and post-record verification still apply.
          if (documentBatch && editGuard && !needsStructureCheck && op.group === "paragraph" &&
              Number.isSafeInteger(op.visibleParagraph)) continue;
          verifyField(op, "original", cursor);
          const pending = slice(op.visibleParagraph, ++checked, "original_readback");
          if (pending) { await pending; cursor = {}; }
        }
        trace("original_readback", "completed");
      }
      trace("host_generation", "start");
      await check("before_write", true);
      cancelIfRequested();
      trace("host_generation", "completed");
      trace("source_snapshot", "start");
      editable(doc, saveToDisk);
      demand(doc.FullName === path && (!editGuard || unchanged()), "WPS_NATIVE_DOCUMENT_CHANGED");
      if (commandWrite || !editGuard || !needsStructureCheck || localMixedSourceAttempted || localMixedRows.size) {
        const prewriteXml=snapshotXml();
        demand(sameLive(prewriteXml, originalXml), "WPS_NATIVE_DOCUMENT_CHANGED");
        if(localMixedSourceAttempted||localMixedRows.size){
          localSourceOwner();
          demand(prewriteXml===originalXml,"WPS_NATIVE_DOCUMENT_CHANGED");
          let sourceContextOkay=false;
          try{sourceContextOkay=localMixedSourceScope.normal.LanguageIDFarEast===1033&&measuredLiteralFontOptions(doc);}catch(_){}
          if(!sourceContextOkay)localMixedRows.clear();
        }
      }
      if (interactive) demand(protectedState(doc, pageBoxes, preserveObjects) === initialProtected, "WPS_NATIVE_PRESERVATION_MISMATCH");
      else if (documentBatch && originalProof && currentStyleReadback && (!editGuard || !needsStructureCheck) &&
          measuredLiteralFontOptions(doc)) {
        // Exact pre-write snapshot equality already covers these individual
        // original values. Unknown fields, final values and Undo still use
        // the independent original/final verification paths.
        const originalOps = ops.filter(op => !op.commandOnly);
        const selected = originalOps.filter(op => !op.originalXmlProven);
        note("original_readback_reused", { xml_readback_property_count: originalOps.length-selected.length,
          native_readback_property_count: selected.length });
        verify("original", selected);
      } else verify("original",commandWrite?ops.filter(op=>!op.commandOnly):ops);
      trace("source_snapshot", "completed");
      let lazyHeadings = [...prepared.creates.values()].filter(task => task.builtin).length;
      note("preflight_passed", { paragraph_count: plan.paragraphs.length, planned_property_count: ops.length,
        ...(lazyHeadings ? { property_action: "defer_builtin_headings", style_count: lazyHeadings } : {}) });
      phase = "write";
      note("write_started", { write_mode: writeMode });
      cancelIfRequested();
      if (editGuard) editGuard.writing = true;
      if (knownMutation) startRecord();
      if (structural) {
        let expectedCount = collectionCount(doc.Paragraphs), expectedEnd = doc.Content.End;
        const beforeMutation = () => {
          cancelIfRequested();
          demand(ownsRecord() && doc.FullName === path && !editGuard?.changed, "WPS_NATIVE_DOCUMENT_CHANGED");
          attempted = true;
        };
        for (const e of structural.actions) {
          if (e.group) {
            const result = structural.convert(e.group, beforeMutation);
            expectedEnd += result.growth;
            writes += result.writes;
            demand(collectionCount(doc.Paragraphs) === expectedCount && doc.Content.End === expectedEnd,
              "WPS_NATIVE_PRESERVATION_MISMATCH");
            continue;
          }
          const range = structural.marker(e);
          beforeMutation();
          // WPS may return zero after a successful deletion. The exact
          // paragraph and main-story length decrements prove each write.
          range.Delete();
          demand(collectionCount(doc.Paragraphs) === --expectedCount && doc.Content.End === --expectedEnd,
            "WPS_NATIVE_PRESERVATION_MISMATCH", { host_paragraph_index: e.host_index, property_action: "delete_title_blank" });
          writes++;
        }
        demand(expectedEnd === structural.expectedEnd && expectedCount === structural.expectedCount &&
          protectedState(doc, pageBoxes, preserveObjects) === projectedProtected, "WPS_NATIVE_PRESERVATION_MISMATCH");
        structural.verifyRows();
        const bodyAfterEdit = snapshotXml();
        structural.verifyBody(bodyAfterEdit);
        initialProtected = projectedProtected;
        if (editGuard) {
          contentEnd = structural.expectedEnd;
          editGuard.writing = false; // Do not classify input during rebinding as this command's own write.
        }
        plan = structural.projectedPlan;
        prepared = await preflight(doc, plan, hashText, undefined, false, false, animated, null, false, documentBatch);
        await check("after_title_blank_rebind", false);
        demand(ownsRecord() && doc.FullName === path && (!editGuard || unchanged()) &&
          sameLive(snapshotXml(), bodyAfterEdit), "WPS_NATIVE_DOCUMENT_CHANGED");
        if (editGuard) editGuard.writing = true;
        cancelIfRequested();
        ops = prepared.ops;
        fontCursor = prepared.fontCursor;
        execution = phased ? phasePlan(plan, prepared) : null;
        lazyHeadings = [...prepared.creates.values()].filter(task => task.builtin).length;
        if (structural.edits.length) note("title_blank_deleted", { stage: "structures", change_count: structural.edits.length });
        if (structural.inserted) note("numbering_materialized", { stage: "structures", change_count: structural.inserted });
      }
      // Style creation is part of the same native undo unit; the frontend yields only at a completed batch.
      const createPlannedStyles = () => {
        if (!prepared.creates.size) return [];
        const newFields = [], newGallery = [];
        for (const task of prepared.creates.values()) {
          attempted = true; // Style creation can fail after changing the document.
          createStyle(doc, plan, task, newFields, newGallery);
          writes++;
        }
        // Existing standard styles are written first; the new style fields follow
        // before paragraphs bind to those styles. Gallery properties always go last.
        const firstSectionOrParagraph = ops.findIndex((op) => op.group === "section" || !op.group);
        const insertAt = firstSectionOrParagraph < 0 ? ops.length : firstSectionOrParagraph;
        ops = ops.slice(0, insertAt).concat(newFields, ops.slice(insertAt), newGallery);
        const customStyles = prepared.creates.size - lazyHeadings;
        if (customStyles) note("styles_created", { style_count: customStyles });
        return newFields;
      };
      if (!phased) createPlannedStyles();
      const refreshApp = refreshParagraphs && !saveToDisk && knownMutation ? doc.Application : null;
      const progressParagraphs = refreshParagraphs && !saveToDisk
        ? new Set(ops.filter((op) => Number.isSafeInteger(op.visibleParagraph)).map((op) => op.visibleParagraph))
        : null;
      const progressTotal = progressParagraphs?.size || 0;
      let progressCompleted = 0;
      // Presentation is optional. Losing it must not disable per-batch
      // cancellation, document/record ownership checks or final readback.
      let refreshEnabled = false, keepScreenUpdating = false, refreshUnavailableState = "unsupported";
      const refreshIssues = [];
      const disableRefresh = (property_name, property_action, error) => {
        refreshEnabled = false;
        animationRefreshFailed = animated;
        const missing = property_action === "unsupported";
        refreshUnavailableState = missing ? "unsupported" : "api_failed";
        refreshIssues.push({
          property_name, property_action,
          stage: missing ? "screen_refresh_unsupported" : "screen_refresh_failed",
          error_code: missing ? "WPS_NATIVE_SCREEN_REFRESH_UNSUPPORTED" : "WPS_NATIVE_SCREEN_REFRESH_FAILED",
          ...(!missing ? { error_type: error instanceof TypeError ? "TypeError" : "Error" } : {})
        });
      };
      if (refreshApp) {
        let property = "ScreenRefresh";
        try {
          if (typeof refreshApp.ScreenRefresh !== "function") disableRefresh(property, "unsupported");
          else {
            property = "ScreenUpdating";
            keepScreenUpdating = on(refreshApp.ScreenUpdating);
            refreshEnabled = true;
          }
        } catch (error) { disableRefresh(property, "read", error); }
      }
      let refreshCount = 0, traceCount = 0, writeLoopDone = false, totalRefreshMs = 0;
      let activeStage = "", activeLevel = null;
      const phaseFields = () => ({...(activeStage ? {stage:activeStage} : {}),
        ...(activeLevel !== null ? {heading_level:activeLevel} : {})});
      const refreshTrace = [];
      const newStats = () => ({
        paragraph_batch_count: 0, property_op_count: 0, change_count: 0, font_write_count: 0,
        refresh_count: 0, refresh_attempt_count: 0,
        write_duration_ms: 0, refresh_duration_ms: 0, event_loop_yield_ms: 0,
        snapshot_duration_ms: 0, safety_check_ms: 0, host_check_ms: 0, host_check_count: 0,
        total_yield_ms: 0, paragraph_duration_ms: 0, last_refresh_state: "unchanged"
      });
      const animationTotals = { ...newStats(), paragraph_count: 0 };
      const addYield = (stats, timing) => {
        stats.event_loop_yield_ms += timing.event_loop_yield_ms;
        stats.snapshot_duration_ms += timing.snapshot_before_ms + timing.snapshot_after_ms;
        stats.safety_check_ms += timing.safety_check_ms;
        stats.host_check_ms += timing.host_check_ms;
        if (timing.host_check_performed) stats.host_check_count++;
        stats.total_yield_ms += timing.total_yield_ms;
      };
      const refresh = (paragraph, started, changeCount, meta = {}) => {
        if (!refreshEnabled) return refreshUnavailableState;
        const beforeRefresh = now();
        if (!animated && !traceCount && typeof window.setTimeout === "function") {
          window.setTimeout(() => note("paragraph_refresh_completed", {
            stage: "paragraph_refresh_js_turn", state: writeLoopDone ? "after_write_loop" : "during_write_loop",
            observed_delay_ms: now() - beforeRefresh
          }), 0);
        }
        let state = "api_returned", property = "ScreenRefresh";
        try {
          refreshApp.ScreenRefresh();
          property = "ScreenUpdating";
          if ((keepScreenUpdating || animated) && !on(refreshApp.ScreenUpdating)) refreshApp.ScreenUpdating = true;
          refreshCount++;
        } catch (error) {
          disableRefresh(property, "refresh", error);
          state = refreshUnavailableState;
        }
        const afterRefresh = now();
        totalRefreshMs += afterRefresh - beforeRefresh;
        traceCount++;
        // Retain every real refresh. The caller emits diagnostics after the write
        // loop so logging I/O cannot change the measured animation cadence.
        refreshTrace.push({
          ...meta, stage: "paragraph_refresh_trace",
          state, host_paragraph_index: paragraph, block_index: traceCount, change_count: changeCount,
          duration_ms: afterRefresh - startedAt,
          write_duration_ms: meta.write_duration_ms ?? beforeRefresh - started,
          refresh_duration_ms: afterRefresh - beforeRefresh
        });
        return state;
      };
      const reportProgress = (paragraph, changeCount, refreshState) => {
        if (execution && activeStage !== execution.last(paragraph) || !progressParagraphs?.delete(paragraph)) return;
        progressCompleted++;
        try {
          onProgress?.({
            host_paragraph_index: paragraph,
            completed_paragraph_count: progressCompleted,
            total_paragraph_count: progressTotal,
            change_count: changeCount,
            refresh_state: refreshState, ...phaseFields()
          });
        } catch (_) { /* Progress feedback must never interrupt the document transaction. */ }
      };
      // Developer-only exact-build write candidate. The stage snapshot is
      // taken after cleanup, canonical style writes and base/heading writes.
      // Any local mutation invalidates the whole row; shared mutations revoke
      // the complete proof. A proof can only suppress a matching no-op.
      // The paired proxy optimization does not depend on an XML no-op proof.
      // The optional stage candidate also works with hybrid final verification:
      // skipped ops bypass all XML/aggregate proofs and read COM independently.
      // Keep opt-in until a same-route net performance benefit is measured.
      const usePairedSetter = writeFastPath !== false && currentStyleReadback;
      const useWriteFastPath = writeFastPath === true && currentStyleReadback;
      // Exact-build long whole documents use the measured wider paragraph
      // budget. Explicit false keeps a real all-native A/B control.
      const useWideBodyGroups = wideBodyGroups !== false && currentStyleReadback;
      let writeProof = null, writeProofRows = new Set(), writeProofSkipped = 0, writeProofNative = 0;
      const packetPrebound=new Set(),packetPrewrittenParagraphs=new Set();
      let prewroteBodyParagraphs=false;
      const packetPlanRows=new Map(plan.paragraphs.map(r=>[r.host_paragraph_index,r]));
      const packetAuthorized=new Set(Array.isArray(packetAuthorizedRows)?packetAuthorizedRows.filter(x=>uint(x)):[]);
      const packetEnabled=documentBatch&&!animated&&currentStyleReadback&&knownMutation&&!snapshotTrial&&
        typeof compilePackets==="function"&&packetAuthorized.size>0&&(!interactive||!!editGuard)&&!structural&&plan.scope_mode==="whole"&&
        !plan.numbering&&!plan.title_blank_deletions?.length&&prepared.stageBindings.size===0;
      // Explicit developer A/B. The live Ribbon continues to use native reads
      // until a same-route benchmark proves a net reduction and equivalence.
      const paragraphDelta = !animated && !structural && !snapshotTrial && currentStyleReadback &&
        currentReadbackBuild === "12.1.0.30321" && prepared.bodyRows.size &&
        (paragraphDeltaMode === "shadow" || paragraphDeltaMode === "candidate");
      let paragraphProof, paragraphProofMs = 0, paragraphProven = 0, paragraphNative = 0, paragraphDisagreed = 0, paragraphSkipped = 0;
      const ordinaryParagraphRows = new Set();
      const invalidParagraphProofRows = new Set();
      const captureParagraphProof = (batches) => {
        if (!paragraphDelta || !recordOpen) return;
        const started = now();
        try {
          if (doc.FullName === path && !editGuard?.changed && ownsRecord() && collectionCount(doc.Sections) === 1)
            paragraphProof = boundDirectParagraphReadback(nativeBody(snapshotXml(), true), true);
          for (const batch of batches) {
            if (!prepared.bodyRows.has(batch.index)) continue;
            const witness = batch.ops.find(op => op.paragraphReadback)?.paragraphReadback;
            if (!witness) continue;
            // Paragraph XML proof is independent from run/font topology. A
            // row may have mixed character formatting and still have a safe
            // paragraph-property pPr. Font operations remain on the old path.
            if (paragraphProof && paragraphProof(witness, "Alignment") !== READBACK_UNKNOWN)
              ordinaryParagraphRows.add(batch.index);
          }
        } catch (_) { paragraphProof = undefined; } // The native path owns unsupported snapshots.
        paragraphProofMs = now() - started;
      };
      const paragraphBeforeSet = (op, cursor) => {
        if (!paragraphProof || !op.paragraphReadback || op.pinLocal ||
            !ordinaryParagraphRows.has(op.visibleParagraph) || invalidParagraphProofRows.has(op.visibleParagraph))
          return read(op, "before_set", cursor);
        const proof = paragraphProof(op.paragraphReadback, op.key);
        if (proof !== READBACK_UNKNOWN) {
          if (paragraphDeltaMode === "candidate" && op.same(proof, op.value)) {
            paragraphProven++;
            paragraphSkipped++;
            skippedWriteProof.add(op);
            return proof;
          }
          const actual = read(op, "before_set", cursor);
          paragraphNative++;
          if (!op.same(proof, actual)) paragraphDisagreed++;
          else if (op.same(actual, op.value)) paragraphProven++;
          return actual;
        }
        return read(op, "before_set", cursor);
      };
      const beforeSet = (op, cursor) => {
        if (paragraphProof && op.group === "paragraph") return paragraphBeforeSet(op, cursor);
        if (writeProof && op.writeFontReadback && !op.pinLocal && !writeProofRows.has(op.visibleParagraph)) {
          let observed = READBACK_UNKNOWN;
          try { observed = writeProof(op.writeFontReadback, op.key); }
          catch (_) { writeProof = null; } // Optional proof must fail closed to COM.
          if (observed !== READBACK_UNKNOWN && op.same(observed, op.value)) {
            writeProofSkipped++;
            skippedWriteProof.add(op);
            return observed;
          }
          writeProofNative++;
        }
        return read(op, "before_set", cursor);
      };
      const put = (op, actual, members = null, range = null, cursor = null) => {
        if ((attachmentBreaks || !saveToDisk) && !record)
          fail("WPS_NATIVE_READBACK_MISMATCH", describe(op, attachmentBreaks ? "check_attachment_noop" : "check_noop", actual));
        if (!op.set) fail("WPS_NATIVE_READBACK_MISMATCH", describe(op, "check_existing_grid", actual));
        if (record && !recordOpen) startRecord();
        if (op.commandOnly || members?.some(member => member.commandOnly))
          demand(recordWasOpened && recordOpen, "WPS_NATIVE_PROPERTY_UNAVAILABLE", { property_name: "UndoRecord" });
        attempted = true;
        if (members) undo.push(...members);
        else undo.push(op); // A native setter can throw after making a change.
        if(packetByRow.size){
          for(const member of members||[op]){
            if(!Number.isSafeInteger(member.visibleParagraph)){packetByRow.clear();break;}
            packetByRow.delete(member.visibleParagraph);
          }
        }
        if (writeProof) {
          for (const member of members || [op]) {
            if (Number.isSafeInteger(member.visibleParagraph)) writeProofRows.add(member.visibleParagraph);
            else writeProof = null;
          }
        }
        if (paragraphProof) {
          for (const member of members || [op]) {
            if (Number.isSafeInteger(member.visibleParagraph)) invalidParagraphProofRows.add(member.visibleParagraph);
            else paragraphProof = undefined;
          }
        }
        try {
          if (range) range.ParagraphFormat[op.key] = op.value;
          else op.set(op.value, usePairedSetter ? cursor : null);
        } catch (_) { fail("WPS_NATIVE_HOST_FAILURE", describe(op, "set")); }
        writes++;
      };
      // WPS native batch character formatting: settings-derived whole-row character packets.
      // Keep every original/final op and native fallback; never include the paragraph mark.
      const packetDone=new Set(),packetByRow=new Map(),packetStats={considered:0,eligible:0,changedFields:0,calls:0,aggregates:0,unknown:{},fallback:{}};
      const headingPacketRows=new Map();
      let packetStylesShape=null,packetResumedRows=null;
      let packetOriginalIds=null;
      const packetCommittedRows=new Map();
      const directParaIds=ctx=>Array.from(ctx.body.childNodes).filter(el=>readbackChild(el,"p"))
        .map(el=>el.getAttributeNS(TITLE_BLANK_WORD14,"paraId")?.toUpperCase()||null);
      const verifyPacketPreservation=(xml,idAction="verify_packet_paragraph_ids")=>{
        const context=nativeBody(xml,true),rows=Array.from(context.body.childNodes).filter(el=>readbackChild(el,"p"));
        const actualIds=rows.map(el=>el.getAttributeNS(TITLE_BLANK_WORD14,"paraId")?.toUpperCase()||null);
        // A paragraph with no original XML ID may materialize one; every
        // existing ID, including all applied packets, must stay unchanged.
        demand(packetOriginalIds&&actualIds.length===packetOriginalIds.length&&
          packetOriginalIds.every((id,i)=>id===null||id===actualIds[i]),
          "WPS_NATIVE_PRESERVATION_MISMATCH",{property_action:idAction});
        for(const [index,entry] of packetCommittedRows){
          const actual=packetPreservationSignature(rows[index],entry.witness,entry.masks);
          demand(actual!==null&&actual===entry.metadata,"WPS_NATIVE_PRESERVATION_MISMATCH",
            {property_action:"verify_packet_preserved_metadata",host_paragraph_index:entry.hostIndex});
        }
      };

      const rebindPendingPackets=(resumedXml)=>{
        if(!packetByRow.size)return;
        try {
          const ctx=nativeBody(resumedXml,true);
          if(!ctx.styles||exactBodyShape(ctx.styles)!==packetStylesShape){packetByRow.clear();return;}
          // Defer row fingerprint comparison to actual consumption. Scanning
          // every remaining paragraph at every UI yield is quadratic.
          packetResumedRows=Array.from(ctx.body.childNodes).filter(el=>readbackChild(el,"p"));
        } catch (_) {packetByRow.clear();}
      };

      const packetReject=(why)=>{packetStats.fallback[why]=(packetStats.fallback[why]||0)+1;};
      const signatures= (groups,key,start,end) => {
        const common=["rFonts","lang","rtl","cs","rStyle","vertAlign","eastAsianLayout"];
        const extra={NameBi:[],SizeBi:["sz","szCs","position"],BoldBi:["b","bCs","i","iCs"],Spacing:["spacing","kern","position","w"],Color:["color"]};
        if(!own(extra,key)||!groups?.length)return undefined;
        const fields=new Set(key==="Color"?["color"]:[...common,...extra[key]]);let signature;
        for(const g of groups){if(g.end<=start||g.position>=end)continue;if(g.unproven)return undefined;
          const nodes=g.props?Array.from(g.props.childNodes).filter(n=>n.nodeType===1):[];
          if(nodes.some(n=>n.namespaceURI!==TITLE_BLANK_WORD||forcesComplexFont(n)||FONT_AMBIGUITY.has(n.localName)||n.localName==='rStyle'||n.localName==='rPrChange'))return undefined;
          const relevant=nodes.filter(n=>fields.has(n.localName));
          if(relevant.some(n=>Array.from(n.childNodes).some(x=>!readbackWhitespace(x))))return undefined;
          const keyValue=JSON.stringify(relevant.map(n=>[n.localName,Array.from(n.attributes).map(a=>[a.namespaceURI,a.localName,a.value]).sort()]).sort());
          if(signature===undefined)signature=keyValue;else if(signature!==keyValue)return undefined;
        }return signature;
      };
      const prepareWholePackets=async (xml,batches,detailBatches,role="body_base")=>{
        if(!packetEnabled||!record||!measuredLiteralFontOptions(doc))return;
        try {
          if(!off(doc.TrackRevisions)){packetReject("revision_gate");return;}
          const blocked=["Tables","InlineShapes","Lists","Comments","Fields","Revisions","ContentControls"].filter(k=>doc[k]?.Count!==0);
          const bookmarks=doc.Bookmarks;
          if(bookmarks?.Count!==0){
            const only=bookmarks?.Count===1?item(bookmarks,0):null;
            if(!only||only.Name!=="_GoBack"||only.Range?.Start!==only.Range?.End||only.Range?.Text!=="")blocked.push("Bookmarks");
          }
          // The service independently requires the exact paired zero-width
          // internal markup and excludes the paragraph containing it.
          if(blocked.length){for(const k of blocked)packetReject("object_gate_"+k);return;}
        }catch(_){packetReject("object_gate_unknown");return;}
        const context=nativeBody(xml,true),direct=boundNativeFontReadback(context,true,true,PACKET_TEXT),inherited=boundInheritedFontProof(context,true,true,PACKET_TEXT);
        if(!packetOriginalIds)packetOriginalIds=directParaIds(nativeBody(originalXml,true));
        const packetSourceRows=Array.from(context.body.childNodes).filter(el=>readbackChild(el,"p"));
        const later=new Map(detailBatches.map(b=>[b.index,b]));let template=null;const proposals=[], entries=new Map();
        let localStage=null,localStagePending=false;
        const localStageOwner=()=>{
          let ok=false;
          try{const saved=doc.Saved;ok=phase==='write'&&activeStage===role&&doc.FullName===path&&(!editGuard||!editGuard.changed)&&ownsRecord()&&(on(saved)||off(saved))&&(!localStage||on(saved)===localStage.saved);}catch(_){}
          if(!ok){ownershipLost=true;fail("WPS_NATIVE_DOCUMENT_CHANGED",{property_action:"local_mixed_underline_owner"});}
        };
        const openLocalStage=()=>{
          if(localStage)return localStage;
          try{
            if(phase!=="write"||activeStage!==role||doc.FullName!==path||editGuard?.changed){ownershipLost=true;fail("WPS_NATIVE_DOCUMENT_CHANGED");}
            const recording=record.IsRecordingCustomRecord,level=record.CustomRecordLevel,name=record.CustomRecordName,saved=doc.Saved;
            // An unavailable optional ownership capability cannot admit this
            // packet. A positively observed foreign Record is not a fallback.
            if(off(recording)){ownershipLost=true;fail("WPS_NATIVE_DOCUMENT_CHANGED");}
            if(!on(recording)||level==null||level===""||!uint(Number(level))||typeof name!=="string"||!name||!(on(saved)||off(saved)))return null;
            if(Number(level)!==1||name!==recordLabel){ownershipLost=true;fail("WPS_NATIVE_DOCUMENT_CHANGED");}
            const normal=doc.Styles.Item(-1);
            if(normal.LanguageIDFarEast!==2052||!measuredLiteralFontOptions(doc))return null;
            localStage={normal,saved:on(saved)};return localStage;
          }catch(error){if(error instanceof NativeIssue)throw error;return null;}
        };
        const closeLocalStage=()=>{
          if(!localStage||!localStagePending)return;
          localStageOwner();
          if(localStage.normal.LanguageIDFarEast!==2052||!measuredLiteralFontOptions(doc)){
            ownershipLost=true;fail("WPS_NATIVE_DOCUMENT_CHANGED",{property_action:"local_mixed_underline_context"});
          }
        };
        // Limit these proxies to the synchronous candidate scan. Insertion
        // and the compiler resume independently bind the live document.
        let candidateParagraphs, candidateCount;
        const candidateAt = (index) => {
          if (candidateCount === undefined) {
            candidateParagraphs = doc.Paragraphs;
            candidateCount = collectionCount(candidateParagraphs);
          }
          return item(candidateParagraphs, index, candidateCount);
        };
        const bindPacketParagraph=(row,raw,index)=>{
          let p,pr,start,end,text,story,id;
          try{p=candidateAt(index);pr=p.Range;start=pr.Start;end=pr.End;text=pr.Text;story=pr.StoryType;id=p.ParaID;}
          catch(error){if(error instanceof NativeIssue){ownershipLost=true;throw error;}return null;}
          if(story==null||!uint(id)||!id)return null;
          if(start!==row.range_start||end!==row.range_end||text!==raw+'\r'||story!==1){ownershipLost=true;fail("WPS_NATIVE_PARAGRAPH_CHANGED",{property_action:"local_mixed_underline_row"});}
          return {p,pr,id};
        };
        try {
        for(const batch of batches){
          const data=role==="headings"?headingPacketRows.get(batch.index):prepared.bodyRows.get(batch.index);if(!data)continue;
          const {row,raw}=data;
          if(!packetAuthorized.has(row.source_index))continue;
          // Only rows whose already planned non-font operations have actually run.
          if(batch.ops.some(op=>op.binding&&!packetPrebound.has(op)||op.group==='paragraph'&&!packetPrewrittenParagraphs.has(op)||!op.binding&&op.group!=='paragraph'&&op.group!=='font'))continue;
          const tail=later.get(batch.index);if(tail?.ops.some(op=>op.group!=="font"))continue;
          const pending=[...batch.ops.filter(op=>op.group==='font'),...(tail?.ops||[])];if(!pending.length)continue;if(pending.some(op=>op.pinLocal)){packetReject("pin_local");continue;}
          packetStats.considered++;const roleStats=(packetStats.byRole ||= {})[role] ||= {considered:0,eligible:0,calls:0,changed:0};roleStats.considered++;
          if(!PACKET_TEXT.test(raw)||row.protected_attachment_page_break||row.terminal_section_break||row.range_end!==row.range_start+raw.length+1){packetReject('shape');continue;}
          const witness={index:row.source_index,start:row.range_start,text:raw};
          // A packet must retain an independently recoverable source underline.
          // In particular, expanded punctuation rows did not enter the legacy
          // source font boundary lane. Keep source mixed/unknown rows native.
          const originalUnderline=originalProof?.packetUnderlineBoundaries?.({row:witness,start:row.range_start,end:row.range_start+raw.length});
          const localMixed=originalUnderline?.length?localMixedRows.get(row.source_index):null;
          if(originalUnderline==null||originalUnderline.length&&!localMixed){packetReject("source_underline_boundary");continue;}
          const groups=direct.sourceSpans(witness);
          if(!groups||groups.some(g=>g.unproven)){packetReject('source_shape');continue;}
          let localBinding=null,mixedActual=null;
          if(localMixed){
            if(localMixed.hostIndex!==batch.index||!mixedLocalCore.stillBound(localMixed,witness,pending)||!openLocalStage()){
              packetReject('source_underline_boundary');continue;
            }
            localStageOwner();
            localBinding=bindPacketParagraph(row,raw,batch.index);
            if(!localBinding){packetReject('source_underline_boundary');continue;}
            const actualId=packetSourceRows[row.source_index]?.getAttributeNS(TITLE_BLANK_WORD14,"paraId")?.toUpperCase();
            if(localBinding.id!==localMixed.id||!uint(localBinding.id)||localBinding.id.toString(16).padStart(8,"0").toUpperCase()!==actualId||packetOriginalIds[row.source_index]!==actualId){
              ownershipLost=true;fail("WPS_NATIVE_PARAGRAPH_CHANGED",{property_action:"local_mixed_underline_para_id"});
            }
            // These are synchronous, read-only COM operations. Only the
            // original staged readback remains on each atom; the exact native
            // owner is checked before/after this whole bound paragraph.
            const wasWriting=editGuard?.writing;
            if(editGuard)editGuard.writing=false;
            try{mixedActual=mixedLocalCore.stage(localMixed,witness,groups,pending,(a,b)=>{
              localStagePending=true;return localNativeUnderline(witness,a,b);
            });}finally{
              if(editGuard)editGuard.writing=wasWriting;
              localStageOwner();
            }
            if(!mixedActual){packetReject('source_underline_boundary');continue;}
          }
          const records=[],byKey=new Map();let rejected=false;
          for(const op of pending){const e=describe(op,'packet'),start=e?.property_range_start,end=e?.property_range_end;
            if(!uint(start)||!uint(end)||start<row.range_start||end>row.range_start+raw.length||end<=start){rejected=true;break;}
            const range={row:witness,start,end};let value=op.commandOnly?READBACK_UNKNOWN:direct(range,op.key);if(!op.commandOnly&&value===READBACK_UNKNOWN)value=inherited(range,op.key);
            if(mixedActual&&op.key==='Underline'){
              const actual=mixedActual.get(op);
              if(actual===undefined||!validValue(op.key,actual)||value!==READBACK_UNKNOWN&&!op.same(value,actual)){rejected=true;break;}
              value=actual;
            }
            const entry={op,start,end,value};records.push(entry);if(!byKey.has(op.key))byKey.set(op.key,[]);byKey.get(op.key).push(entry);
          }
          if(rejected){packetReject('ranges');continue;}
          // Plan every XML-known value first; only unknown native fields are
          // read in source-homogeneous contiguous groups. No repeat field read
          // is performed for rows admitted to the packet lane.
          const aggregates=[];
          for(const [key,rs] of byKey){const unknown=rs.filter(x=>!x.op.commandOnly&&x.value===READBACK_UNKNOWN).sort((a,b)=>a.start-b.start||a.end-b.end);if(!unknown.length)continue;
            if(key==='Underline'){packetStats.unknown[key]=(packetStats.unknown[key]||0)+1;rejected=true;break;}
            let last;
            for(const x of unknown){const signature=signatures(groups,key,x.start,x.end);
              // An unknown property over an internally mixed merged target
              // range is not a truthful single original. Keep it native.
              if(signature===undefined){const covered=groups.filter(g=>g.end>x.start&&g.position<x.end);
                if(covered.length!==1||covered[0].unproven){rejected=true;break;}}
              if(last&&signature!==undefined&&last.signature===signature&&last.end===x.start&&opSameTarget(last.entries[0].op,x.op)){last.end=x.end;last.entries.push(x);}
              else {last={key,signature,start:x.start,end:x.end,entries:[x]};aggregates.push(last);}
            }
          }
          if(rejected){packetReject('unknown_or_mixed_source');continue;}
          const possible=records.filter(x=>x.value===READBACK_UNKNOWN||x.op.pinLocal||!x.op.same(x.value,x.op.value)).length;
          if(possible<2){packetReject('small_delta');continue;}
          // Reuse the exact binding already acquired for the mixed witness.
          const p=localBinding?.p??candidateAt(batch.index),pr=localBinding?.pr??p.Range;
          demand(pr.Start===row.range_start&&pr.End===row.range_end&&pr.Text===raw+'\r',"WPS_NATIVE_PARAGRAPH_CHANGED");const id=localBinding?.id??p.ParaID;
          if(!uint(id)||!id){packetReject('id');continue;}
          const nativeRange=boundedRange(doc,row.range_start,row.range_start+raw.length,raw);
          if(typeof nativeRange.InsertXML!=="function"){packetReject('method');continue;}
          const fontByRange=new Map();
          for(const a of aggregates){let value;const rangeKey=a.start+":"+a.end;
            try{let font=fontByRange.get(rangeKey);if(!font){const text=raw.slice(a.start-row.range_start,a.end-row.range_start);font=(a.start===row.range_start&&a.end===row.range_start+raw.length?nativeRange:boundedRange(doc,a.start,a.end,text)).Font;fontByRange.set(rangeKey,font);}value=font[a.key];packetStats.aggregates++;const keyStats=(packetStats.aggregateByKey ||= {})[a.key] ||= {getter:0,covered:0};keyStats.getter++;keyStats.covered+=a.entries.length;packetStats.aggregateCovered=(packetStats.aggregateCovered||0)+a.entries.length;}catch(_){rejected=true;break;}
            if(!validValue(a.key,value)){rejected=true;break;}
            for(const x of a.entries)x.value=value;
          }
          if(rejected){packetReject('aggregate_mixed');continue;}
          const changed=records.filter(x=>x.op.pinLocal||!x.op.same(x.value,x.op.value));
          if(changed.length<2){packetReject('small_delta');continue;}
          const bounds=[...new Set([row.range_start,row.range_start+raw.length,...records.flatMap(x=>[x.start,x.end])])].sort((a,b)=>a-b),spans=[],masks=[];
          for(let i=1;i<bounds.length;i++){const start=bounds[i-1],end=bounds[i],change={},targets={};
            for(const x of records){if(x.start>start||x.end<end)continue;const k=x.op.key;if(own(targets,k)&&!x.op.same(targets[k],x.op.value)){rejected=true;break;}targets[k]=x.op.value;if(x.op.pinLocal||!x.op.same(x.value,x.op.value))change[k]=x.op.value;}
            if(rejected)break;if(own(change,'Superscript')||own(change,'Subscript')){if(!own(targets,'Superscript')||!own(targets,'Subscript')){rejected=true;break;}change.Superscript=targets.Superscript;change.Subscript=targets.Subscript;}
            spans.push({start:start-row.range_start,end:end-row.range_start,change});
            masks.push({start:start-row.range_start,end:end-row.range_start,keys:Object.keys(targets)});
          }
          if(rejected){packetReject('overlap');continue;}
          if(!template)template=nativeRange.WordOpenXML;
          const paraId=id.toString(16).padStart(8,"0").toUpperCase(),sourceShape=packetSourceRows[row.source_index]?exactBodyShape(packetSourceRows[row.source_index]):null;
          if(!sourceShape||packetOriginalIds[row.source_index]!==paraId||
              packetSourceRows[row.source_index].getAttributeNS(TITLE_BLANK_WORD14,"paraId")?.toUpperCase()!==paraId){packetReject("source_shape");continue;}
          const metadata=packetPreservationSignature(packetSourceRows[row.source_index],witness,masks);
          if(metadata===null){packetReject("source_metadata");continue;}
          proposals.push({source_index:row.source_index,host_paragraph_index:row.host_paragraph_index,para_id:paraId,text:raw,spans});
          entries.set(row.source_index,{row,raw,id,paraId,pending,changed,role,sourceShape,witness,masks,metadata});
        }
        candidateParagraphs = undefined;
        candidateCount = undefined;
        closeLocalStage();
        if(!proposals.length||!template)return;
        if(!context.styles)return;
        packetStylesShape=exactBodyShape(context.styles);packetResumedRows=null;
        // Compilation awaits the local Control service. No packet may be consumed
        // unless the same live target, UndoRecord and stage snapshot survive.
        cancelIfRequested();
        if(interactive&&(!ownsRecord()||!editGuard||editGuard.changed))fail("WPS_NATIVE_DOCUMENT_CHANGED");
        ownershipLost=true;
        if(editGuard)editGuard.writing=false;
        let reply,compileError;
        try{reply=await compilePackets({wordOpenXml:xml,templateXml:template,rows:proposals,stage:role});}
        catch(error){compileError=error;}
        await check("between_batches",false);
        const resumed=snapshotXml();
        demand(doc.FullName===path&&(!editGuard||!editGuard.changed)&&(!interactive||ownsRecord())&&
          sameLive(resumed,xml)&&(!localStagePending||resumed===xml),"WPS_NATIVE_DOCUMENT_CHANGED");
        if(localStagePending){closeLocalStage();localStagePending=false;}
        ownershipLost=false;
        if(editGuard)editGuard.writing=true;
        cancelIfRequested();
        if(compileError||resumed!==xml||!Array.isArray(reply)){packetReject("compiler");return;}
        const seen=new Set();
        for(const fragment of reply){
          const entry=entries.get(fragment?.index);
          if(!entry||seen.has(fragment.index)||fragment.host_paragraph_index!==entry.row.host_paragraph_index||fragment.para_id!==entry.paraId){
            packetByRow.clear();packetReject("receipt");return;
          }
          seen.add(fragment.index);
          if(typeof fragment.xml==="string"&&!fragment.unsupported){
            packetByRow.set(entry.row.host_paragraph_index,{...entry,xml:fragment.xml});
            packetStats.eligible++;packetStats.byRole[entry.role].eligible++;
          } else packetReject("compiler");
        }
        if(seen.size!==entries.size){packetByRow.clear();packetReject("receipt");}
        } finally {
          if(localStagePending&&!ownershipLost){
            ownershipLost=true;closeLocalStage();
            demand(snapshotXml()===xml,"WPS_NATIVE_DOCUMENT_CHANGED",{property_action:"local_mixed_underline_declined_snapshot"});
            localStagePending=false;ownershipLost=false;
          }
        }
      };
      function opSameTarget(a,b){return a.key===b.key&&a.same(a.value,b.value);}
      const applyWholePacket=(index)=>{
        const entry=packetByRow.get(index);if(!entry)return false;packetByRow.delete(index);
        if(packetResumedRows){
          const current=packetResumedRows[entry.row.source_index];
          if(!current||exactBodyShape(current)!==entry.sourceShape)return false;
        }
        cancelIfRequested();demand(doc.FullName===path&&(!editGuard||!editGuard.changed),"WPS_NATIVE_DOCUMENT_CHANGED");
        const { row, raw, id, pending, changed, xml } = entry;
        const beforeParagraphs = doc.Paragraphs, count = collectionCount(beforeParagraphs);
        demand(item(beforeParagraphs, index, count).ParaID === id, "WPS_NATIVE_PARAGRAPH_CHANGED");
        const end = row.range_start + raw.length;
        const r = boundedRange(doc, row.range_start, end, raw);
        if (typeof r.InsertXML !== "function") return false;
        const limit = doc.Content.End;
        if(fontCursor)fontCursor.owner=fontCursor.font=fontCursor.range=null;
        invalidParagraphProofRows.add(index);
        if(!recordOpen)startRecord();attempted=true;undo.push(...pending);
        try{r.InsertXML(xml);}catch(_){fail("WPS_NATIVE_HOST_FAILURE",{property_action:'mark_free_font_insert',host_paragraph_index:index});}
        // Insertion can invalidate proxies. Bind a fresh collection; the
        // count just verified on it also bounds the identity lookup.
        const afterParagraphs = doc.Paragraphs;
        demand(collectionCount(afterParagraphs) === count && doc.Content.End === limit &&
          item(afterParagraphs, index, count).ParaID === id, "WPS_NATIVE_PARAGRAPH_CHANGED");
        boundedRange(doc, row.range_start, end, raw);
        const changedOps=new Set(changed.filter(x=>!x.op.pinLocal&&!x.op.same(x.value,x.op.value)).map(x=>x.op));
        packetCommittedRows.set(row.source_index,{witness:entry.witness,masks:entry.masks,metadata:entry.metadata,hostIndex:index});
        for(const op of pending){packetDone.add(op);skippedWriteProof.add(op);op.packetWritten=true;op.packetChanged=changedOps.has(op);op.packetParaId=entry.paraId;} // independent final native verification of all packet obligations
        writes+=changed.length;packetStats.changedFields+=changed.length;packetStats.calls++;packetStats.byRole[entry.role].calls++;packetStats.byRole[entry.role].changed+=changed.length;
        return true;
      };
      let lastBatchMetrics = null;
      const writeBatch = (sequence, start, end, present, deferProgress = false, batchMeta) => {
        const paragraph = sequence[start].visibleParagraph;
        const meta = batchMeta ?? (present ? sequence[start].describe?.("plan") : undefined);
        let changed = 0, fontWrites = 0, cursor = {};
        const batchStart = now();
        for (let i = start; i < end; i++) {
          const op=sequence[i];
          if(packetDone.has(op)||op.binding&&packetPrebound.has(op)||op.group==="paragraph"&&packetPrewrittenParagraphs.has(op))continue;
          const actual=op.commandOnly?undefined:beforeSet(op,cursor);
          if (!op.commandOnly&&!op.pinLocal && op.same(actual, op.value)) continue;
          put(op, actual, null, null, cursor);
          cursor = {};
          changed++;
          if (op.group === "font") fontWrites++;
        }
        const writeDurationMs = now() - batchStart;
        let state = "unchanged";
        const previousAttempts = traceCount, previousRefreshMs = totalRefreshMs;
        if (present && paragraph !== undefined) {
          if (changed) {
            state = refresh(paragraph, batchStart, changed, { ...meta, write_duration_ms: writeDurationMs });
          }
          if (!deferProgress) reportProgress(paragraph, changed, state);
        }
        lastBatchMetrics = { paragraph, changed, fontWrites, property_op_count: end - start,
          write_duration_ms: writeDurationMs, refresh_duration_ms: totalRefreshMs - previousRefreshMs,
          refresh_attempted: traceCount > previousAttempts, refresh_state: state, ...meta };
        return changed;
      };

      const HOST_CHECK_POLICY = "every_yield";
      const yieldAfterBatch = async (paragraph, changeCount, meta = {}) => {
        // The old document can still be readable, with the same FullName and
        // UndoRecord, after the user has activated a different document.
        const snapshotBeforeStarted = now();
        // A stage witness must not survive a turn that may admit a foreign edit.
        writeProof = null;
        if (fontCursor) fontCursor.owner = fontCursor.font = fontCursor.range = null;
        if (editGuard) editGuard.writing = false;
        const baseline=editGuard&&!packetEnabled?null:snapshotXml();
        const snapshotBeforeMs=baseline===null?0:now()-snapshotBeforeStarted;
        ownershipLost = true;
        let reason = "event_loop_yield", eventLoopYieldMs = 0, snapshotAfterMs = 0, safetyCheckMs = 0;
        let hostCheckMs = 0, hostCheckPerformed = false;
        try {
          const yieldStarted = now();
          // Give WPS one turn to paint the completed batch, without a fixed delay.
          let schedulingFailed = false;
          try {
            await yieldTurn();
          } catch (_) {
            // A rejected yield may still have admitted an edit. Establish ownership
            // again before allowing normal failure recovery to touch the undo stack.
            schedulingFailed = true;
          }
          eventLoopYieldMs = now() - yieldStarted;
          reason = "active_document_changed";
          const hostCheckStarted = now();
          hostCheckPerformed = true;
          try { await check("between_batches", false); }
          finally { hostCheckMs = now() - hostCheckStarted; }
          reason = "undo_record_changed";
          const recordCheckStarted = now();
          demand(recordOpen && ownsRecord(), "WPS_NATIVE_DOCUMENT_CHANGED");
          reason = "source_changed_between_batches";
          if(editGuard)demand(doc.FullName===path&&unchanged(),"WPS_NATIVE_DOCUMENT_CHANGED");
          // Packet writes need actual before/after snapshots even with edit events.
          // Establish ownership before honoring cancellation or scheduling errors:
          // a direct-format edit may arrive without an event in the same turn.
          if(baseline!==null){
            const snapshotAfterStarted=now();
            const current=snapshotXml();
            snapshotAfterMs=now()-snapshotAfterStarted;
            demand(doc.FullName===path&&sameLive(current,baseline),"WPS_NATIVE_DOCUMENT_CHANGED");
            if(packetByRow.size)rebindPendingPackets(current);
          }
          if(editGuard)editGuard.writing=true;
          safetyCheckMs = now() - recordCheckStarted - snapshotAfterMs;
          ownershipLost = false;
          if (schedulingFailed) {
            reason = "event_loop_yield";
            fail("WPS_NATIVE_BATCH_DISPLAY_UNAVAILABLE", { property_name: scheduler ? "scheduler.yield" :
              yieldMethod === "message_channel" ? "MessageChannel" : "setTimeout" });
          }
          reason = "cancelled";
          cancelIfRequested();
        } catch (error) {
          note("paragraph_batch_stopped", { ...phaseFields(), ...meta, host_paragraph_index: paragraph, reason,
            yield_method: yieldMethod,
            ownership_lost: ownershipLost, change_count: changeCount, snapshot_before_ms: snapshotBeforeMs,
            snapshot_after_ms: snapshotAfterMs, event_loop_yield_ms: eventLoopYieldMs, safety_check_ms: safetyCheckMs,
            host_check_performed: hostCheckPerformed, host_check_ms: hostCheckMs,
            host_check_interval: 0, host_check_policy: HOST_CHECK_POLICY });
          throw error;
        }
        const totalYieldMs = now() - snapshotBeforeStarted;
        note("paragraph_batch_yielded", { ...phaseFields(), ...meta, host_paragraph_index: paragraph,
          change_count: changeCount, yield_mode: "event_loop", yield_method: yieldMethod,
          event_loop_yield_ms: eventLoopYieldMs, total_yield_ms: totalYieldMs,
          snapshot_before_ms: snapshotBeforeMs, snapshot_after_ms: snapshotAfterMs,
          safety_check_ms: safetyCheckMs, host_check_performed: hostCheckPerformed,
          host_check_ms: hostCheckMs, host_check_interval: 0, host_check_policy: HOST_CHECK_POLICY,
          state: "event_loop_resumed" });
        return { event_loop_yield_ms: eventLoopYieldMs, snapshot_before_ms: snapshotBeforeMs,
          snapshot_after_ms: snapshotAfterMs, safety_check_ms: safetyCheckMs, host_check_ms: hostCheckMs,
          host_check_performed: hostCheckPerformed, total_yield_ms: totalYieldMs };
      };

      // phasePlan already groups by physical paragraph within the current stage.
      const writeParagraph = async (sequence, stats) => {
        const started = now();
        cancelIfRequested();
        const changed = writeBatch(sequence, 0, sequence.length, true, true, { batch_kind: "paragraph" });
        const batch = lastBatchMetrics;
        stats.paragraph_batch_count++;
        stats.property_op_count += sequence.length;
        stats.change_count += changed;
        stats.font_write_count += batch.fontWrites;
        stats.write_duration_ms += batch.write_duration_ms;
        if (changed) {
          if (batch.refresh_attempted) stats.refresh_attempt_count++;
          if (batch.refresh_state === "api_returned") stats.refresh_count++;
          stats.refresh_duration_ms += batch.refresh_duration_ms;
          stats.last_refresh_state = batch.refresh_state;
          addYield(stats, await yieldAfterBatch(batch.paragraph, changed, {
            batch_kind: "paragraph", property_op_count: sequence.length, font_write_count: batch.fontWrites,
            write_duration_ms: batch.write_duration_ms, refresh_duration_ms: batch.refresh_duration_ms
          }));
          cancelIfRequested();
        }
        stats.paragraph_duration_ms += now() - started;
      };

      const writeOps = (sequence, present = true) => {
        let index = 0;
        while (index < sequence.length) {
          const start = index++, paragraph = sequence[start].visibleParagraph;
          while (index < sequence.length && sequence[index].visibleParagraph === paragraph) index++;
          writeBatch(sequence, start, index, present);
        }
      };
      let mergedWrites = 0, mergedTargets = 0;
      const writeGroup = ({ items, span }) => {
        // A style assignment may change inherited formatting. Read the live
        // values after binding, and never pin an unchanged neighbouring row.
        for (const {batch} of items) writeOps(batch.ops.filter(op => op.binding), false);
        for (const item of items) item.cursor = {};
        for (let j = 0; j < items[0].fields.length; j++) {
          const changed = [];
          for (const item of items) {
            const op = item.fields[j], actual = op.commandOnly ? undefined : paragraphBeforeSet(op, item.cursor);
            if (op.commandOnly || !op.same(actual, op.value)) changed.push({ op, actual });
          }
          if (!changed.length) continue;
          for (const item of items) item.cursor = {};
          if (changed.length === items.length) {
            put(changed[0].op, changed[0].actual, changed.map(entry => entry.op), span);
            mergedWrites++;
            mergedTargets += changed.length;
          } else for (const {op, actual} of changed) put(op, actual);
        }
        if (!useWideBodyGroups) for (const {batch} of items) writeOps(batch.ops.filter(op => op.group === "font"), false);
      };
      // A work budget, not a delay. A short document never waits for a timer.
      // Resume only after the same host, document and UndoRecord are proven.
      // Only the guarded long-document path uses a wider work budget. Keep
      // every resume's host, UndoRecord and edit checks and the old-host path.
      const writeSliceMs = currentStyleReadback && editGuard ? 200 : 50;
      let sliceBegan = now(), sliceWrites = writes;
      const batchBoundary = (paragraph) => {
        if (!documentBatch || !interactive) return;
        cancelIfRequested();
        if (!recordOpen || now() - sliceBegan < writeSliceMs) return;
        paragraphProof = undefined;
        return yieldAfterBatch(paragraph, writes - sliceWrites, { write_mode: writeMode }).then(() => {
          sliceBegan = now();
          sliceWrites = writes;
        });
      };
      let sharedAlignmentSettled = false;
      const settleSharedAlignment = () => {
        const before = writes;
        writeOps(ops.filter(op => op.key === "Alignment" &&
          describe(op, "order")?.property_origin === "native_style"), false);
        sharedAlignmentSettled ||= writes > before;
      };
      // ScreenRefresh can leave updates off. Enable native painting for the
      // negotiated animation, then restore the setting (including an initial false).
      const enablePainting = knownMutation && animated && refreshEnabled && !keepScreenUpdating;
      try {
        if (enablePainting) {
          try { refreshApp.ScreenUpdating = true; }
          catch (error) { disableRefresh("ScreenUpdating", "enable", error); }
        }
        if (execution) {
          const { stages }=execution;
          if (documentBatch) {
            const started = now(), counts = { paragraph:0, font:0 };
            const stats = prepared.cleanupStats;
            let state = "interrupted", applied = 0, unresolved = prepared.cleanup.length;
            try {
              for (const entry of prepared.cleanup) {
                cancelIfRequested();
                const {span, skip} = cleanupRange(doc, entry);
                let didReset = false;
                for (const kind of ["paragraph", "font"]) {
                  const op = entry[kind];
                  if (!op) continue;
                  if (skip) { stats[skip]++; continue; }
                  let target;
                  try {
                    target = kind === "paragraph" ? span.ParagraphFormat : span.Font;
                    if (typeof target?.Reset !== "function") { stats.unavailable_count++; continue; }
                  } catch (_) { stats.unavailable_count++; continue; }
                  cancelIfRequested();
                  demand(recordOpen && ownsRecord(), "WPS_NATIVE_PROPERTY_UNAVAILABLE", {property_name:"UndoRecord"});
                  // Register before dispatch: Reset can mutate and then throw.
                  attempted = true;
                  undo.push(op);
                  entry.binding.rebound = true;
                  fontCursor.owner = fontCursor.font = fontCursor.range = null;
                  try { target.Reset(); }
                  catch (_) { fail("WPS_NATIVE_HOST_FAILURE", describe(op, "reset_direct_format")); }
                  if (!didReset) { applied++; unresolved--; didReset = true; }
                  counts[kind]++;
                  writes++;
                }
                if (!didReset) unresolved--;
                const pending = batchBoundary(entry.binding.visibleParagraph);
                if (pending) await pending;
              }
              state = counts.paragraph + counts.font ? "completed" : "skipped";
            } finally {
              note("direct_format_cleanup", { state, ...stats, block_count:plan.paragraphs.length, applied_count:applied,
                skipped_count:plan.paragraphs.length-applied-unresolved, unresolved_count:unresolved,
                duration_ms:now()-started, paragraph_count:counts.paragraph,
                font_range_count:counts.font, change_count:counts.paragraph + counts.font });
            }
          }
          const beginStage = name => {
            activeStage = name;
            note("native_stage_started", { stage: name });
            return now();
          };
          const completeStage=(name, before, batches, stageStarted, fontRangeCount=0, fontPropertyOpCount=0) => note("native_stage_completed", {
            stage:name, change_count:writes-before, block_count:batches,
            duration_ms:now()-stageStarted,
            font_range_count:fontRangeCount, font_property_op_count:fontPropertyOpCount,
            ...(documentBatch && name === "body_base" ? {
              merged_write_count: mergedWrites, merged_target_count: mergedTargets
            } : {}),
            state:writes>before?"applied":"unchanged" });
          const fontStageMetrics=(batches) => {
            let rangeCount=0, propertyOps=0;
            for (const batch of batches) {
              let previous;
              for (const op of batch.ops) {
                if (!Number.isSafeInteger(op.fontStart)) continue;
                if (previous !== op.fontStart) rangeCount++;
                previous = op.fontStart;
                propertyOps++;
              }
            }
            return {rangeCount,propertyOps};
          };
          const presentGlobal=async (before, started) => {
            const count=writes-before;
            if (!count) return;
            refresh(undefined, started, count);
            addYield(animationTotals, await yieldAfterBatch(undefined,count));
          };

          // Section geometry and the native text grid are genuinely first;
          // updating shared Normal now would redraw all its paragraphs at once.
          let before=writes, stageStarted=beginStage("page");
          writeOps(stages.page,false);
          if (writeTextGrid) { attempted=true; writes+=textGrid.write(); note("text_grid_written"); }
          if (animated && writes>before) await presentGlobal(before,stageStarted);
          const afterPage = batchBoundary();
          if (afterPage) await afterPage;
          completeStage(activeStage,before,Number(stages.page.length>0 || !!textGrid),stageStarted);

          before = writes;
          stageStarted = beginStage("body_base");
          const createdFields=createPlannedStyles(), temporary=[];
          // New, as-yet unused styles cannot redraw existing paragraphs.
          if (createdFields.length) writeOps(createdFields,false);
          const needsStaging = prepared.stageBindings.size > 0;
          const hasRow=(op)=>Number.isSafeInteger(op.visibleParagraph);
          const isSection=(op)=>op.describe?.("order")?.property_origin==="native_section";
          const canonicalFields=ops.filter((op)=>!hasRow(op) && !isSection(op) && op.group!=="gallery" && op.group!=="table");
          let stageBindings;
          if (needsStaging) {
            attempted=true;
            stageBindings=stagedParagraphs(doc,prepared.stageBindings,ops,recordLabel,temporary,(field)=>{
              if (!field.same(field.original,field.value)) field.set(field.value);
            });
          } else {
            // Without a display interval, use the real definitions immediately:
            // all identical binding/run setters below then naturally skip.
            writeOps(canonicalFields,false);
          }
          const paragraphMetrics = new Map();
          for (const stage of ["body_base","headings","body_detail"]) {
            if (stage !== "body_base") {
              before = writes;
              stageStarted = beginStage(stage);
            }
            const stageFonts=fontStageMetrics(stages[stage]);
            const batches = stages[stage];
            if (stage === "body_base" && (!packetEnabled || needsStaging)) captureParagraphProof(batches);
            if (useWriteFastPath && stage === "body_detail" && knownMutation &&
                batches.some(batch => batch.ops.some(op => op.writeFontReadback))) {
              // This proof is never based on original preflight values after
              // Reset or style mutation. The live stage snapshot is immutable.
              try { writeProof = originalFontProof(doc, plan, snapshotXml(), documentBatch); }
              catch (_) { writeProof = null; } // Optional evidence; keep native before-set.
              writeProofRows = new Set();
              writeProofSkipped = writeProofNative = 0;
            }
            if(packetEnabled&&(stage==="body_base"||stage==="headings")&&!needsStaging){
              if(stage==="body_base"){
                // Complete only already-planned body style
                // bindings before the fresh snapshot, keeping each binding's op in
                // final/Undo obligations and skipping its duplicate write visit.
                for(const batch of batches){
                  const row=prepared.bodyRows.get(batch.index)?.row;
                  if(!row||!packetAuthorized.has(row.source_index))continue;
                  for(const op of batch.ops.filter(op=>op.binding)){
                    writeOps([op],false);packetPrebound.add(op);
                  }
                  const pause=batchBoundary(batch.index);if(pause)await pause;
                }
                // After exact existing style bindings, finish
                // ordinary body paragraph setters before taking font witness.
                // Keep exceptional dual-zero / preservation rows in old order.
                captureParagraphProof(batches);
                if(useWideBodyGroups){
                  const eligible=batch=>{
                    const data=prepared.bodyRows.get(batch.index);
                    return data && packetAuthorized.has(data.row.source_index) && !batch.ops.some(op=>op.indentProof||op.indentCharacterProof) &&
                      !(data.row.format.FirstLineIndent===0&&data.row.format.CharacterUnitFirstLineIndent===0);
                  };
                  for(let i=0;i<batches.length;i++){
                    const batch=batches[i];if(!eligible(batch))continue;
                    const group=bodyGroup(doc,batches,i,prepared.bodyRows,useWideBodyGroups);
                    if(group?.span&&group.items.every(x=>eligible(x.batch))){
                      writeGroup(group);
                      for(const item of group.items)for(const op of item.fields)packetPrewrittenParagraphs.add(op);
                      i+=group.items.length-1;
                    } else {
                      const fields=batch.ops.filter(op=>op.group==="paragraph");
                      writeOps(fields,false);for(const op of fields)packetPrewrittenParagraphs.add(op);
                    }
                    const pause=batchBoundary(batch.index);if(pause)await pause;
                  }
                  prewroteBodyParagraphs=packetPrewrittenParagraphs.size>0;
                }
              }
              if(stage==='headings'){
                // Preserve heading stage, bind only its own existing operations and
                // compile its character package after these bindings are effective.
                for(const batch of batches){
                  const row=packetPlanRows.get(batch.index);if(!row||!packetAuthorized.has(row.source_index)||row.protected_attachment_page_break||row.terminal_section_break||batch.ops.some(op=>op.indentProof||op.indentCharacterProof||!op.binding&&op.group!=='paragraph'&&op.group!=='font'))continue;
                  const p=item(doc.Paragraphs,batch.index),r=p.Range,text=r.Text,raw=typeof text==='string'&&text.endsWith('\r')?text.slice(0,-1):null;
                  if(raw===null||!PACKET_TEXT.test(raw)||raw.length!==row.text_length_utf16||r.Start!==row.range_start||r.End!==row.range_end)continue;
                  for(const op of batch.ops.filter(op=>op.binding)){writeOps([op],false);packetPrebound.add(op);}
                  const paragraphOps=batch.ops.filter(op=>op.group==='paragraph');writeOps(paragraphOps,false);for(const op of paragraphOps)packetPrewrittenParagraphs.add(op);
                  headingPacketRows.set(batch.index,{row,raw});
                  const pause=batchBoundary(batch.index);if(pause)await pause;
                }
              }
              if((stage==="body_base"&&prewroteBodyParagraphs)||(stage==="headings"&&headingPacketRows.size)){
                paragraphProof = undefined;
                try {await prepareWholePackets(snapshotXml(),batches,stage==="body_base"?stages.body_detail:[],stage);}
                catch(error){if(error instanceof NativeIssue||ownershipLost)throw error;packetByRow.clear();packetReject("compiler");}
              }
            }
            try {
              let nextGroup = 0;
              for (let i = 0; i < batches.length; i++) {
                const batch = batches[i];
                activeLevel=batch.level;
                if (documentBatch) {
                  // Without a planned mutation no UndoRecord is opened. Skip
                  // the setter pass only; all final properties are still read.
                  if (!knownMutation) continue;
                  if((stage==="body_base"||stage==="headings")&&applyWholePacket(batch.index)){const pending=batchBoundary(batch.index);if(pending)await pending;continue;}
                  const group = stage === "body_base" && !prewroteBodyParagraphs && i >= nextGroup && bodyGroup(doc, batches, i, prepared.bodyRows, useWideBodyGroups);
                  // A failed broad probe falls back once for the whole candidate.
                  // Do not retry every overlapping suffix on a limited bridge.
                  if (group) nextGroup = i + group.items.length;
                  if (group?.span) {
                    writeGroup(group);
                    if (useWideBodyGroups) {
                      // No grouped paragraph proxy survives a yield. Preserve
                      // exact per-run font boundaries and check the work budget
                      // independently of the larger paragraph aggregation.
                      const afterGroup = batchBoundary(group.items[0].batch.index);
                      if (afterGroup) await afterGroup;
                      for (const {batch: member} of group.items) {
                        const fontOps = member.ops.filter(op => op.group === "font");
                        for (let j = 0; j < fontOps.length; j += 128) {
                          writeBatch(fontOps, j, Math.min(j + 128, fontOps.length), false);
                          const within = batchBoundary(member.index);
                          if (within) await within;
                        }
                      }
                    }
                    i += group.items.length - 1;
                  } else {
                    // Bound a long paragraph as well as a long sequence of short ones.
                    for (let j = 0; j < batch.ops.length; j += 128) {
                      writeBatch(batch.ops, j, Math.min(j + 128, batch.ops.length), false);
                      if (j + 128 < batch.ops.length) {
                        const within = batchBoundary(batch.index);
                        if (within) await within;
                      }
                    }
                  }
                  const pending = batchBoundary(batches[i].index);
                  if (pending) await pending;
                  continue;
                }
                const sequence=stageBindings ? batch.ops.map((op)=>op.binding ? stageBindings.get(batch.index) || op : op) : batch.ops;
                if (animated) {
                  const summary = paragraphMetrics.get(batch.index) || newStats();
                  await writeParagraph(sequence, summary);
                  paragraphMetrics.set(batch.index, summary);
                  if (execution.last(batch.index) === stage) {
                    reportProgress(batch.index, summary.change_count, summary.last_refresh_state);
                    note("paragraph_refresh_completed", { stage: "paragraph_summary",
                      host_paragraph_index: batch.index, write_mode: "paragraph_batch", ...summary });
                    animationTotals.paragraph_count++;
                    for (const [key, value] of Object.entries(summary)) {
                      if (typeof value === "number") animationTotals[key] += value;
                    }
                    paragraphMetrics.delete(batch.index);
                  }
                } else {
                  writeBatch(sequence,0,sequence.length,false);
                }
              }
              activeLevel=null;
              if (stage === "body_base" && paragraphDelta) {
                note("write_before_set_proof", { stage, property_action: "paragraph_delta_" + paragraphDeltaMode,
                  total_duration_ms: paragraphProofMs, eligible_count: ordinaryParagraphRows.size,
                  xml_readback_property_count: paragraphProven,
                  native_readback_property_count: paragraphNative, xml_readback_disagreement_count: paragraphDisagreed,
                  skipped_count: paragraphSkipped });
              }
              if (stage === "body_detail" && useWriteFastPath) {
                note("write_before_set_proof", {stage, property_action:"snapshot_noop",
                  xml_readback_property_count:writeProofSkipped, native_readback_property_count:writeProofNative});
              }
            } finally {
              paragraphProof = undefined;
              writeProof = null;
              packetByRow.clear();packetStylesShape=null;packetResumedRows=null;
              writeProofRows.clear();
            }
            completeStage(stage,before,stages[stage].length,stageStarted,
              stageFonts.rangeCount,stageFonts.propertyOps);
          }

          before=writes;
          const structuresStarted=beginStage("structures");
          for (const [index,job] of stages.structures.entries()) {
            const priorWrites=writes, started=now();
            const restoreAlignment = (textGrid || preserveObjects) && index === stages.structures.length - 1;
            if (job.kind === "page_boxes" && restoreAlignment) settleSharedAlignment();

            if (job.kind==="canonical") {
              if (stageBindings) {
                writeOps(canonicalFields,false);
                // Rebind paragraph styles without replaying character setters.
                writeOps(ops.filter((op)=>hasRow(op) && op.group !== "font"),false);
              }
              writeOps(ops.filter((op)=>op.group==="gallery"),false);
              for (const stageStyle of temporary) stageStyle.Delete();
              // WPS derives pitch from Normal. Only correct native page geometry
              // if the last real definition changed the previously proven pitch.
              if (textGrid && knownMutation && !textGrid.matchesPitch()) {
                attempted=true; writes+=textGrid.write();
                note("text_grid_written",{stage:"page_grid_dependency"});
              }
              if (temporary.length) note("paragraph_refresh_completed",{stage:"canonical_styles",
                style_count:temporary.length,state:"canonical_bindings_restored"});
            } else if (job.kind==="tables") {
              writeOps(ops.filter((op)=>op.group==="table"),false);
            } else {
              attempted=true; pageBoxes.write(); pageBoxes.verify(); writes+=plan.page_boxes.length;
            }
            if (job.kind !== "page_boxes" && restoreAlignment) settleSharedAlignment();
            // Even without direct cell edits, a final shared font changes real
            // pixels in protected stories. Let WPS present that structural batch.
            if (animated && writes>priorWrites) await presentGlobal(priorWrites,started);
            const pending = batchBoundary();
            if (pending) await pending;
          }
          completeStage(activeStage,before,stages.structures.length,structuresStarted);
        } else if (textGrid) {
          const normalIndex=plan.styles.findIndex((style)=>style.style_id==="Normal");
          const early=(op)=>op.group==="section" ||
            op.group==="font" && describe(op,"order")?.style_index===normalIndex;
          writeOps(ops.filter(early));
          if (writeTextGrid) { attempted=true; writes+=textGrid.write(); note("text_grid_written"); }
          writeOps(ops.filter((op)=>!early(op)));
        } else writeOps(ops);
        cancelIfRequested();
      } finally {
        writeLoopDone = true;
        if (enablePainting || keepScreenUpdating) {
          try {
            if (on(refreshApp.ScreenUpdating) !== keepScreenUpdating) refreshApp.ScreenUpdating = keepScreenUpdating;
          } catch (error) { disableRefresh("ScreenUpdating", "restore", error); }
        }
        for (const issue of refreshIssues) note("paragraph_refresh_unavailable", {
          ...issue, refresh_count: refreshCount, refresh_attempt_count: traceCount,
          write_mode: "paragraph_batch", font_range_count: execution?.fontRangeCount ?? 0
        });
        for (const sample of refreshTrace) note("paragraph_refresh_completed", sample);
      }
      if(packetEnabled){
        note("native_packet_summary",{packet_count:packetStats.calls, packet_changed_property_count:packetStats.changedFields,
          packet_eligible_count:packetStats.eligible, paragraph_count:packetStats.considered});
        for(const [reason,count] of Object.entries(packetStats.fallback))
          note("native_packet_fallback",{reason,paragraph_count:count});
      }
      if (animated || traceCount) note("paragraph_refresh_completed", {
        stage: "paragraph_refresh_summary", write_mode: "paragraph_batch",
        paragraph_count: animated ? animationTotals.paragraph_count : progressTotal,
        font_range_count: execution?.fontRangeCount ?? 0,
        font_property_op_count: execution?.fontPropertyOpCount ?? 0,
        refresh_count: refreshCount, refresh_attempt_count: traceCount, refresh_trace_count: refreshTrace.length,
        paragraph_batch_count: animationTotals.paragraph_batch_count,
        font_write_count: animationTotals.font_write_count, property_op_count: animationTotals.property_op_count,
        write_duration_ms: animationTotals.write_duration_ms,
        refresh_duration_ms: totalRefreshMs, paragraph_duration_ms: animationTotals.paragraph_duration_ms,
        event_loop_yield_ms: animationTotals.event_loop_yield_ms,
        snapshot_duration_ms: animationTotals.snapshot_duration_ms,
        safety_check_ms: animationTotals.safety_check_ms,
        host_check_count: animationTotals.host_check_count,
        host_check_ms: animationTotals.host_check_ms,
        total_yield_ms: animationTotals.total_yield_ms
      });
      if (!execution && (textGrid || preserveObjects)) {
        // WPS may also reset a heading to Normal's alignment while binding
        // paragraphs when an existing footer requires preserving the grid.
        settleSharedAlignment();
      }
      if (!execution && pageBoxes) {
        attempted = true;
        pageBoxes.write();
        pageBoxes.verify();
        writes += plan.page_boxes.length;
      }
      // Canonical rebinding, temporary-style deletion and page-grid writes
      // may recompute the shared style indent. Settle only the explicit
      // dual-zero pairs already authorized by the Engine, inside our Undo.
      const styleIndentResets = ops.filter(op => op.styleIndentReset);
      if (attempted && styleIndentResets.length) {
        for(const op of styleIndentResets)packetPrewrittenParagraphs.delete(op);
        writeOps(styleIndentResets, false);
        for (const op of styleIndentResets) verifyField(op, "value");
      }
      // A paragraph may only have inherited the requested alignment during
      // its write batch. Once a late shared alignment actually changed, settle
      // only authorized main-story paragraph alignments before ending Undo.
      if (sharedAlignmentSettled) {
        writeOps(ops.filter(op => op.key === "Alignment" && Number.isSafeInteger(op.visibleParagraph) &&
          describe(op, "order")?.property_origin === "native_paragraph"), false);
      }
      // 30321 cannot always materialize a child style's explicit zero
      // over an untouched nonzero parent using live scalar setters. Recover
      // only the actual remaining conflicts, without touching the parent or
      // a real paragraph. The same style's own detached paragraph bag is
      // the measured write interface; unknown builds retain the old checks.
      if(attempted&&recordOpen&&plan.scope_mode==="whole"){
        let exactBuild;
        for(const [index,def] of plan.styles.entries()){
          const pairs=[["before","LineUnitBefore","SpaceBefore"],["after","LineUnitAfter","SpaceAfter"]]
            .filter(([,line,point])=>def.format?.[line]===0&&def.format?.[point]===0);
          if(!pairs.length)continue;
          const resolve=()=>resolveStyle(doc,def.style_id,def.name).style;
          const style=resolve(), source=style.ParagraphFormat;
          const pending=pairs.filter(([,line,point])=>[line,point].some(key=>{
            const value=source[key];return validValue(key,value)&&value>0;
          }));
          if(!pending.length)continue;
          if(exactBuild===undefined){
            try{exactBuild=doc.Application?.Build==="12.1.0.30321";}catch(_){exactBuild=false;}
          }
          if(!exactBuild)break;
          const fields=ops.filter(op=>op.group==="paragraph"&&describe(op,"order")?.style_index===index);
          if(!fields.length)continue;
          const keys=pending.flatMap(([,line,point])=>[line,point]), sides=pending.map(([side])=>side);
          const wanted=keys.map(key=>fields.filter(op=>op.key===key));
          const loc={property_origin:"native_style",style_index:index,property_group:"paragraph",
            property_name:"ParagraphFormat",property_action:"style_zero_spacing_duplicate"};
          demand(wanted.every(matches=>matches.length===1)&&ownsRecord()&&doc.FullName===path&&
            (!editGuard||unchanged()),"WPS_NATIVE_PROPERTY_UNAVAILABLE",loc);
          const zeroOps=wanted.map(matches=>matches[0]);
          // Even a failing whole-object dispatch may invalidate the old bag.
          // Retain original/expected values but use current owner for Undo.
          for(const op of fields)op.read=()=>resolve().ParagraphFormat[op.key];
          cancelIfRequested();
          const nativeBefore=fields.map(op=>source[op.key]), beforeXml=snapshotXml(), savedBefore=on(doc.Saved);
          const beforeState=styleZeroSpacingState(beforeXml,def.name,sides);
          // A contradictory native/XML witness is not evidence for this repair.
          if(beforeState.zeroSides.length)continue;
          let duplicate;
          try{duplicate=source.Duplicate;}catch(_){fail("WPS_NATIVE_PROPERTY_UNAVAILABLE",loc);}
          demand(duplicate&&typeof duplicate==="object","WPS_NATIVE_PROPERTY_UNAVAILABLE",loc);
          demand(duplicate!==source&&duplicate.Application?.ActiveDocument?.FullName===path&&ownsRecord(),
            "WPS_NATIVE_PRESERVATION_MISMATCH",loc);
          // Journal before touching the clone: a broken implementation could
          // alias the live source or throw after dispatch. Never retry it.
          undo.push(...zeroOps);
          try{
            for(const key of keys)duplicate[key]=0;
          }catch(_){fail("WPS_NATIVE_HOST_FAILURE",loc);}
          const afterDetached=snapshotXml(), fresh=resolve().ParagraphFormat;
          demand(ownsRecord()&&doc.FullName===path&&(!editGuard||unchanged())&&
            on(doc.Saved)===savedBefore&&afterDetached===beforeXml&&
            fields.every((op,i)=>op.same(fresh[op.key],nativeBefore[i])),
            "WPS_NATIVE_PRESERVATION_MISMATCH",loc);
          demand(zeroOps.every(op=>op.same(duplicate[op.key],op.value)),
            "WPS_NATIVE_READBACK_MISMATCH",loc);
          cancelIfRequested();
          try{resolve().ParagraphFormat=duplicate;}catch(_){fail("WPS_NATIVE_HOST_FAILURE",loc);}
          writes++;
          const applied=resolve().ParagraphFormat, actualXml=snapshotXml();
          const observed=styleZeroSpacingState(actualXml,def.name,sides);
          demand(ownsRecord()&&doc.FullName===path&&(!editGuard||unchanged())&&
            observed.packageShape===beforeState.packageShape,
            "WPS_NATIVE_PRESERVATION_MISMATCH",loc);
          demand(observed.zero&&zeroOps.every(op=>op.same(applied[op.key],op.value)),
            "WPS_NATIVE_READBACK_MISMATCH",loc);
          styleZeroSpacingReceipts.push({name:def.name,sides,shape:observed.styleShape,loc});
          note("native_style_zero_spacing_repaired",{...loc,property_op_count:keys.length,change_count:1});
        }
      }
      if (fontCursor) fontCursor.owner = fontCursor.font = fontCursor.range = null;
      if (editGuard || documentBatch) {
        note("write_completed", { change_count: writes, write_mode: writeMode });
      } else {
        // The still-open record has its own current snapshot. Never compare
        // its rows against the later finalized snapshot across EndCustomRecord.
        if (batchProof) note("native_format_readback_started", { stage: "inside_undo_record" });
        const writeXml = batchProof && recordOpen && ops.some(op => op.fontReadback) ? snapshotXml() : undefined;
        const readback = verifyValue(writeXml);
        note("write_readback_passed", { change_count: writes, ...readback });
      }
      if (recordOpen) {
        recordUncertain = true;
        if (interactive || structural || commandWrite) demand(ownsRecord(), "WPS_NATIVE_DOCUMENT_CHANGED");
        record.EndCustomRecord();
        demand(off(record.IsRecordingCustomRecord), "WPS_NATIVE_ROLLBACK_FAILED");
        recordOpen = recordUncertain = false;
      }
      // WPS may finalize objects or font metadata at EndCustomRecord or its
      // first serialization. Bind the finalized snapshot before yielding.
      if (editGuard) editGuard.writing = false;
      if (!editGuard || needsStructureCheck || applicationOnly || commandWrite || batchProof || styleZeroSpacingReceipts.length ||
          (currentStyleReadback && ops.some(op => op.packetWritten || op.key === "Underline" && op.writeFontReadback))) ownedXml = snapshotXml();
      if (!editGuard && recordWasOpened) {
        const next = snapshotXml();
        if (!sameLive(next, ownedXml)) {
          demand(sameLive(snapshotXml(), next), "WPS_NATIVE_DOCUMENT_CHANGED", {
            property_origin: "host_snapshot", property_action: "bind_post_undo_record_snapshot",
            failure_reason: "consecutive_snapshots_differ"
          });
          ownedXml = next;
        }
      }
      for(const receipt of styleZeroSpacingReceipts){
        const state=styleZeroSpacingState(ownedXml,receipt.name,receipt.sides);
        demand(state.zero&&state.styleShape===receipt.shape,"WPS_NATIVE_PRESERVATION_MISMATCH",receipt.loc);
      }
      // Both paths prove the complete set of pre-existing main-row IDs
      // against this same finalized snapshot; packets additionally prove
      // preserved metadata. Keep the no-packet command path independent.
      if(packetCommittedRows.size)verifyPacketPreservation(ownedXml,
        commandWrite&&commandShapes?.size?"verify_command_para_ids":undefined);
      else if(commandWrite&&commandShapes?.size){
        const before=packetOriginalIds??directParaIds(nativeBody(originalXml,true));
        const after=directParaIds(nativeBody(ownedXml,true));
        demand(before.length===after.length&&before.every((id,i)=>id===null||id===after[i]),
          "WPS_NATIVE_PRESERVATION_MISMATCH",{property_action:"verify_command_para_ids"});
      }
      if (needsStructureCheck || applicationOnly || commandWrite) {
        const structureStarted = now();
        phase = "verify_structure";
        note("structure_started", spacingReadback && plan.scope_mode === "selected" ? {
          property_group: "paragraph", property_name: "contextualSpacing", property_action: "verify_scoped_off"
        } : {});
        ownershipLost = true;
        let verified, verifyError;
        const literalRows=new Map(),literalOps=new Map();
        let literalUnits=0;
        // Conservative UTF-16 budget; JSON escaping cannot exceed six bytes
        // per code unit. Leave ample room for the 16 MiB HTTP body and ref.
        if(!applicationOnly&&packetEnabled&&measuredLiteralFontOptions(doc)){
          for(const op of ops){
            if(!op.packetWritten||op.packetChanged||!packetLiteralKeys.has(op.key)||!op.packetParaId)continue;
            const witness=op.packetFontWitness||op.writeFontReadback;if(!witness)continue;
            let row=literalRows.get(witness.row.index);
            if(!row){
              row={source_index:witness.row.index,host_paragraph_index:op.visibleParagraph,para_id:op.packetParaId,text:witness.row.text,checks:[]};
              const rowUnits=JSON.stringify(row).length+2;
              if(literalRows.size>=2048||literalUnits+rowUnits>2*1024*1024)break;
              literalUnits+=rowUnits;literalRows.set(witness.row.index,row);
            }
            const id=literalOps.size;
            const request={id,start:witness.start-witness.row.start,end:witness.end-witness.row.start,key:op.key,expected:op.value};
            const units=JSON.stringify(request).length+1;
            if(id>=100000||literalUnits+units>2*1024*1024)break;
            literalUnits+=units;literalOps.set(id,op);row.checks.push(request);
          }
        }
        try { verified = await verifyStructure({ wordOpenXml: ownedXml,...(literalRows.size?{
          packetLiteralRows:[...literalRows.values()],
          ...(currentReadbackBuild==="12.1.0.30321"?{packetEffectiveBuild:currentReadbackBuild}:{})
        }:{}) }); }
        catch (e) { verifyError = e; }
        await check("before_commit", false);
        demand(doc.FullName === path && (editGuard ? unchanged() : sameLive(snapshotXml(), ownedXml)),
          "WPS_NATIVE_DOCUMENT_CHANGED");
        // An edit guard does not prove that a concurrent format-only edit did
        // not change the actual revision while the structure service was running.
        if(applicationOnly&&editGuard) verifyBoundSnapshot(ownedXml, "consume_structure_receipt");
        ownershipLost = false;
        if (verifyError) throw verifyError;
        demand(verified===true || (literalRows.size>0&&verified?.verified===true), "WPS_NATIVE_PRESERVATION_MISMATCH");
        if(literalRows.size&&verified?.packetLiteralValues&&typeof verified.packetLiteralValues==="object"&&
            !Array.isArray(verified.packetLiteralValues)&&measuredLiteralFontOptions(doc)){
          // A new actual snapshot, independently verified by the server. A guard
          // event alone cannot establish equality after an asynchronous wait.
          ownershipLost=true;
          demand(sameLive(snapshotXml(),ownedXml),"WPS_NATIVE_DOCUMENT_CHANGED");
          ownershipLost=false;
          packetLiteralXml=ownedXml;
          for(const [id,value] of Object.entries(verified.packetLiteralValues)){
            if(!/^(0|[1-9]\d*)$/.test(id))continue;
            const op=literalOps.get(Number(id));if(op&&validValue(op.key,value))packetLiteralValues.set(op,value);
          }
        }
        note("structure_passed", { total_duration_ms: now() - structureStarted });
      }
      if (!saveToDisk) {
        phase = "applied";
        if (applicationOnly) {
          // No final expected-format proof is claimed. Content/objects, the
          // current revision and the actual structural receipt remain required.
          editable(doc, false);
          verifyProtection("value");
          verifyBoundSnapshot(ownedXml, "consume_application_receipt");
          note("live_application_passed", { change_count: writes, save_called: false,
            transaction_integrity_verified: true, format_verification: "not_run" });
          return { applied: true, saved: false, change_count: writes, paragraph_count: plan.paragraphs.length,
            transaction_integrity_verified: true, format_verification: "not_run",
            ...(animationRefreshFailed ? { animation_refresh_unavailable:true } : {}) };
        }
        if (batchProof) note("native_format_readback_started", { stage: "final_native_readback" });
        const readbackStart = now();
        // The explicit control Underline oracle consumes the fresh owned
        // snapshot even on a short document without general batch proof.
        const readback = verifyValue(batchProof || currentStyleReadback || ops.some(op=>op.commandControlUnderline) ? ownedXml : undefined);
        // A title proof is only a successful live readback after every
        // property, protected range and page structure passed verification.
        const elapsed = now() - readbackStart;
        for (const proof of titleReadbacks) note("live_readback_passed", { ...proof, save_called: false });
        note("live_readback_passed", { ...recipientReadback, change_count: writes, save_called: false,
          readback_duration_ms: elapsed, property_op_count: ops.length, ...readback });
        return { applied: true, saved: false, change_count: writes, paragraph_count: plan.paragraphs.length,
          ...(animationRefreshFailed ? { animation_refresh_unavailable:true } : {}) };
      }
      phase = "commit_started";
      ackPending = true;
      const receipt = await beforeSave({ wordOpenXml: ownedXml });
      demand(receipt && receipt.status === "commit_started", "WPS_NATIVE_COMMIT_NOT_ACKNOWLEDGED");
      note("commit_acknowledged");
      phase = "before_save";
      // An asynchronous durable handshake is the only window after mutation. If the user edited or
      // switched documents during it, do not restore over that newer work and do not save.
      ownershipLost = true;
      await check(phase, false);
      demand(doc.FullName === path && sameLive(snapshotXml(), ownedXml), "WPS_NATIVE_DOCUMENT_CHANGED");
      editable(doc);
      verifyValue();
      ownershipLost = false;
      phase = "save";
      note("save_started");
      irreversible = true;
      const saved = doc.Save(); // WPS's synchronous void method. A thrown/ambiguous reply is never replayed.
      demand((saved === undefined || saved === null || on(saved)) && on(doc.Saved), "WPS_NATIVE_SAVE_UNCONFIRMED");
      phase = "after_save";
      // Reacquire all ranges and property bags. A cached COM proxy can keep reporting its
      // old values after WPS rebinds the document internals on save.
      const savedXml = snapshotXml();
      if (textGrid) demand(stableTextGrid(savedXml, textGrid.disabled) === stableTextGrid(ownedXml, textGrid.disabled), "WPS_NATIVE_SAVE_UNCONFIRMED",
        { property_origin: "text_grid", property_action: "after_save_snapshot" });
      if (!on(doc.Saved)) fail("WPS_NATIVE_SAVE_UNCONFIRMED", { property_action: "after_save_snapshot_dirty" });
      const beforeSaveStyles = flatOpcStyles(ownedXml);
      const verifiedStyles = beforeSaveStyles !== null && flatOpcStyles(savedXml) === beforeSaveStyles;
      const afterSave = await preflight(doc, plan, hashText, (location) => {
        if (!on(doc.Saved)) fail("WPS_NATIVE_SAVE_UNCONFIRMED", {
          ...location, property_action: "after_save_properties_dirty", readback_ok: verifiedStyles
        });
      }, verifiedStyles, true);
      ops = afterSave.ops;
      if (!on(doc.Saved)) fail("WPS_NATIVE_SAVE_UNCONFIRMED", { property_action: "after_save_properties_dirty" });
      await check(phase, false);
      if (!on(doc.Saved)) fail("WPS_NATIVE_SAVE_UNCONFIRMED", { property_action: "after_save_flag" });
      if (snapshotXml() !== savedXml) fail("WPS_NATIVE_SAVE_UNCONFIRMED", { property_action: "after_save_snapshot" });
      verifyValue();
      note("saved_readback_passed", { ...recipientReadback, change_count: writes });
      return { saved: true, change_count: writes, paragraph_count: plan.paragraphs.length };
    } catch (e) {
      if (recordOpen && !recordUncertain) {
        try {
          if ((interactive || structural || commandWrite) && !ownsRecord()) recordUncertain = true;
          else {
            record.EndCustomRecord();
            recordUncertain = !off(record.IsRecordingCustomRecord);
          }
        } catch (_) { recordUncertain = true; }
      }
      if (editGuard) {
        editGuard.writing = false;
        if (attempted && editGuard.changed) ownershipLost = true;
      }
      let uncertain = irreversible || ownershipLost || recordUncertain;
      if (attempted && !uncertain) {
        rollback = { rollback_attempted: true, rollback_setter_failed: false };
        if (commandWrite) { rollback.rollback_undo_count = 0; rollback.rollback_single_undo_confirmed = false; }
        const rollbackStart = now();
        const timing = { planned_property_count: rollbackOps.length, snapshot_duration_ms: 0, write_duration_ms: 0 };
        const rollbackXml = () => {
          const start = now();
          try { return snapshotXml(); }
          finally { timing.snapshot_duration_ms += now() - start; }
        };
        note("rollback_started");
        try {
          let beforeUndo;
          demand(doc.FullName === path, "WPS_NATIVE_DOCUMENT_CHANGED");
          // The durable request may have failed after delivery. Only roll back if nobody edited in the meantime.
          if (interactive || structural || ackPending || commandWrite) {
            // Do not call Undo on an application-wide stack after a document
            // switch, failed host lookup or edit during the ownership check.
            const rollbackBaseline = ownedXml ?? rollbackXml();
            ownershipLost = true;
            await check("before_rollback", false);
            beforeUndo = rollbackXml();
            demand(doc.FullName === path && (!editGuard || !editGuard.changed) && sameLive(beforeUndo, rollbackBaseline) &&
              (!(interactive || structural || commandWrite) || off(record.IsRecordingCustomRecord)), "WPS_NATIVE_DOCUMENT_CHANGED");
            ownershipLost = false;
          }
          if (recordWasOpened && !sameLive(beforeUndo ?? rollbackXml(), originalXml)) {
            const start = now();
            try {
              if (commandWrite) rollback.rollback_undo_count++;
              demand(on(doc.Undo(1)), "WPS_NATIVE_ROLLBACK_FAILED");
              if (commandWrite) rollback.rollback_single_undo_confirmed = rollback.rollback_undo_count === 1;
            }
            finally { timing.write_duration_ms = now() - start; }
          }
          // Direct target commands deliberately have no captured original
          // scalar value. They may only be reverted by the owned UndoRecord.
          demand(recordWasOpened || !undo.some(op=>op.commandOnly), "WPS_NATIVE_ROLLBACK_FAILED");
          for (let i = recordWasOpened ? -1 : undo.length - 1; i >= 0; --i) {
            try { undo[i].set(undo[i].original); } catch (_) { rollback.rollback_setter_failed = true; }
          }
          // A style/line-spacing setter can also alter a sibling which originally needed
          // no direct write. Restore those captured fields before checking the full baseline.
          const restore = recordWasOpened ? [] : ops.slice().reverse();
          for (const op of restore.filter((item) => item.group !== "gallery").concat(
            restore.filter((item) => item.group === "gallery")
          )) {
            try {
              if (op.set && !op.same(op.read(), op.original)) op.set(op.original);
            } catch (_) { rollback.rollback_setter_failed = true; }
          }
          // Native grid origins are independent of serialized XML and may
          // stay stale after Undo. Observe them before the first restored
          // export and again after the ordinary property getters.
          rollback.rollback_snapshot_matches = false;
          rollback.rollback_saved_matches = false;
          rollback.rollback_saved_state_stable = false;
          rollback.rollback_property_readback_matches = false;
          rollback.rollback_standard_property_readback_matches = false;
          const savedImmediately = doc.Saved;
          const sampleGrid = () => {
            if (!textGrid) return;
            let result;
            try { result=textGrid.verifyOriginal(); }
            catch (_) { result={drawingFailure:"unavailable",textFailure:"unavailable"}; }
            const drawOK=result.drawingFailure===null, textOK=result.textFailure===null;
            rollback.rollback_drawing_grid_readback_matches =
              rollback.rollback_drawing_grid_readback_matches!==false&&drawOK;
            rollback.rollback_text_grid_readback_matches =
              rollback.rollback_text_grid_readback_matches!==false&&textOK;
            if (!drawOK&&!rollback.rollback_drawing_grid_failed_property)
              rollback.rollback_drawing_grid_failed_property=result.drawingFailure;
            if (!textOK&&!rollback.rollback_text_grid_failed_property)
              rollback.rollback_text_grid_failed_property=result.textFailure;
          };
          sampleGrid();
          const restored = rollbackXml();
          // Only narrow a clean user cancellation after byte-identical restoration.
          // A paragraph binding may affect every inherited field in that row.
          // Shared style setters, host failures and equivalent-only XML need the full check.
          let selected = rollbackOps.filter(op=>!op.commandOnly);
          if (commandWrite && rollbackOps.length > selected.length) {
            rollback.rollback_snapshot_only_property_count = rollbackOps.length-selected.length;
            rollback.rollback_command_fields_verification = "snapshot_only";
          }
          if (interactive && recordWasOpened && e instanceof NativeIssue && e.message === "WPS_NATIVE_FORMAT_CANCELLED" &&
              restored === originalXml && !undo.some(op => !uint(op.visibleParagraph) &&
                (op.group === "font" || op.group === "paragraph"))) {
            const affected = new Set(undo.map(op => op.visibleParagraph));
            selected = selected.filter(op => !uint(op.fontStart) || affected.has(op.visibleParagraph));
          }
          timing.property_op_count = selected.length;
          // A failing setter may have left its pre-Undo COM proxy cached.
          if (rollbackFontCursor) rollbackFontCursor.owner = rollbackFontCursor.font = rollbackFontCursor.range = null;
          const verifyStart = now();
          initialProtected = originalProtected;
          try {
            try {
              verify("original", selected);
              rollback.rollback_standard_property_readback_matches = true;
            } catch (_) { /* Collect the final snapshot; the failed proof stays false. */ }
            demand(doc.FullName===path&&(!editGuard||!editGuard.changed), "WPS_NATIVE_DOCUMENT_CHANGED");
            sampleGrid();
          } finally { timing.safety_check_ms = now() - verifyStart; }
          // A verification getter may itself materialize package metadata.
          // Do not report the earlier pre-getter snapshot as the final state.
          const finalized = rollbackXml();
          const savedFinally = doc.Saved;
          const validSaved = value=>on(value)||off(value);
          rollback.rollback_snapshot_matches = sameLive(restored,originalXml)&&
            sameLive(finalized,originalXml)&&sameLive(restored,finalized);
          rollback.rollback_saved_state_stable = validSaved(savedImmediately)&&validSaved(savedFinally)&&
            on(savedImmediately)===on(savedFinally);
          rollback.rollback_saved_matches = rollback.rollback_saved_state_stable&&on(savedFinally)===initiallySaved;
          const retainedReadbackMatches=rollback.rollback_standard_property_readback_matches&&
            (!textGrid||rollback.rollback_drawing_grid_readback_matches===true&&rollback.rollback_text_grid_readback_matches===true);
          const snapshotOnly = commandWrite && rollback.rollback_snapshot_only_property_count > 0;
          if(snapshotOnly){
            if (!initiallySavedKnown) rollback.rollback_saved_matches = false;
            rollback.rollback_grid_verification = textGrid ? (rollback.rollback_drawing_grid_readback_matches === true &&
              rollback.rollback_text_grid_readback_matches === true ? "verified" : "unconfirmed") : "not_applicable";
            rollback.rollback_retained_property_readback_matches=retainedReadbackMatches;
            rollback.rollback_retained_standard_property_readback_matches=rollback.rollback_standard_property_readback_matches;
            rollback.rollback_property_readback_matches=null;
            rollback.rollback_standard_property_readback_matches=null;
          }else rollback.rollback_property_readback_matches=retainedReadbackMatches;
          // Keep the specifically observed live-only dirty warning: Undo can
          // leave a previously clean document consistently dirty. Never hide
          // a prior dirty edit, an unavailable flag, or a new getter change.
          const stableLiveDirty = !saveToDisk&&initiallySaved&&rollback.rollback_saved_state_stable&&off(savedFinally);
          demand(!rollback.rollback_setter_failed&&rollback.rollback_snapshot_matches&&
            retainedReadbackMatches && (snapshotOnly ? rollback.rollback_saved_matches === true &&
              rollback.rollback_single_undo_confirmed === true : rollback.rollback_saved_matches || stableLiveDirty),
            "WPS_NATIVE_ROLLBACK_FAILED");
          await check("after_rollback", true);
          if (snapshotOnly) {
            // Consume only the same current revision. The awaited ownership
            // check is not evidence that the document remained unchanged.
            ownershipLost = true;
            demand(doc.FullName === path && (!editGuard || !editGuard.changed) &&
              off(record.IsRecordingCustomRecord), "WPS_NATIVE_DOCUMENT_CHANGED");
            const receiptXml = rollbackXml(), savedAtReceipt = doc.Saved;
            rollback.rollback_snapshot_matches = rollback.rollback_snapshot_matches &&
              sameLive(receiptXml, originalXml) && sameLive(receiptXml, finalized);
            rollback.rollback_saved_state_stable = rollback.rollback_saved_state_stable &&
              validSaved(savedAtReceipt) && on(savedAtReceipt) === on(savedFinally);
            rollback.rollback_saved_matches = initiallySavedKnown && rollback.rollback_saved_state_stable &&
              on(savedAtReceipt) === initiallySaved;
            demand(rollback.rollback_snapshot_matches && rollback.rollback_saved_matches &&
              doc.FullName === path && (!editGuard || !editGuard.changed) && off(record.IsRecordingCustomRecord),
              "WPS_NATIVE_ROLLBACK_FAILED");
            ownershipLost = false;
            // Only this exact invocation of the authenticated Host may consume
            // the original-snapshot + retained-native proof. No full native
            // original-value readback is claimed for target-only commands.
            if (commandRollbackBinding && Object.isFrozen(commandRollbackBinding) &&
                commandRollbackBinding.document_identity === plan.document_identity &&
                commandRollbackBinding.document_revision === plan.document_revision &&
                commandRollbackBinding.host_generation === plan.host_generation &&
                typeof commandRollbackBinding.operation_id === "string" && commandRollbackBinding.operation_id &&
                typeof commandRollbackBinding.request_id === "string" && commandRollbackBinding.request_id) {
              rollback.rollback_snapshot_receipt_verified = true;
              commandRollbackReceipt = commandRollbackBinding;
            }
          }
          note("rollback_passed", { ...rollback, ...timing, total_duration_ms: now() - rollbackStart });
        } catch (_) {
          uncertain = true;
          note("rollback_unconfirmed", { ...rollback, ...timing, total_duration_ms: now() - rollbackStart });
          if (typeof onRollbackFailure === "function") {
            try { await onRollbackFailure({ phase }); } catch (_) { /* Recovery must not depend on notification. */ }
          }
        }
      }
      // COM/transport exceptions may contain the user's path or content (even as a single
      // uppercase identifier). Expose only our own codes and the parent's named binding outcomes.
      const detail = e && (e instanceof NativeIssue || ["WPS_DOCUMENT_CHANGED_DURING_FORMAT",
        "WPS_TRANSACTION_RECOVERY_REQUIRED", "WPS_BRIDGE_REQUEST_FAILED", "WEB_CRYPTO_UNAVAILABLE"].includes(e.message)) ? e.message : "WPS_NATIVE_HOST_FAILURE";
      const error = new Error(irreversible ? "WPS_NATIVE_SAVE_UNCONFIRMED" : uncertain ? "WPS_NATIVE_RECOVERY_REQUIRED" : detail);
      error.phase = phase;
      error.unknown = irreversible || ackPending;
      error.recoveryRequired = uncertain || ackPending;
      error.rolledBack = attempted && !uncertain;
      if (error.rolledBack && !error.recoveryRequired && commandRollbackReceipt) {
        error.commandRollbackReceipt = commandRollbackReceipt;
      }
      error.nativeEvidence = { ...(e instanceof NativeIssue ? e.evidence : undefined), ...rollback,
        ...(detail !== error.message ? { failure_reason: detail } : {}),
        change_count: writes, write_attempted: attempted, save_called: irreversible, ownership_lost: ownershipLost };
      throw error;
    } finally {
      if (channel) {
        channel.port1.close();
        channel.port2.close();
      }
    }
  }
  const formatter = Object.freeze({ version: "64", apiVersion: 1, supportsApplicationOnlyReceipt: true, supportsCommandWrite: true, supportsCommandRollbackReceipt: true, supportsSoftBreakFormat: true, supportsTemplateCleanup: true, supportsCleanupWithLayout: true, supportsDirectCleanup: true, supportsDocumentBatch: true, supportsEditGuard: true, supportsAsyncBatches: true, supportsStagedBatches: true,
    supportsFontPackets: true, supportsMixedUnderlinePackets: true, supportsParagraphYield: true, capturePhysicalRows, capturePartialPhysicalRows, captureNumbering, sameSnapshot, apply, prepareNewPageBoxes, normalizeTrialSnapshot });
  const script = window.document?.currentScript;
  if (typeof script?.docxToolRegisterFormatter === "function") script.docxToolRegisterFormatter(formatter);
  else window.DocxToolNativeFormatter = formatter;
})();
