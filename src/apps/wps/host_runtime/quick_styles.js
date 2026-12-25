/* WPS native Normal/Heading1-4 style definitions and gallery presentation.
 * Never replace built-in styles with tool-specific custom styles or write global templates.
 */
(function () {
  "use strict";

  const definitions = [
    { builtin: -1, names: ["正文", "Normal"], index: 5 },
    { builtin: -2, names: ["标题 1", "heading 1", "Heading1"], index: 1 },
    { builtin: -3, names: ["标题 2", "heading 2", "Heading2"], index: 2 },
    { builtin: -4, names: ["标题 3", "heading 3", "Heading3"], index: 3 },
    { builtin: -5, names: ["标题 4", "heading 4", "Heading4"], index: 4 },
  ];
  const alignments = { "左对齐": 0, "居中": 1, "右对齐": 2, "两端对齐": 3 };
  const pointSizes = {
    "初号": 42, "小初": 36, "一号": 26, "小一": 24, "二号": 22,
    "小二": 18, "三号": 16, "小三": 15, "四号": 14, "小四": 12,
    "五号": 10.5, "小五": 9, "六号": 7.5, "小六": 6.5, "七号": 5.5, "八号": 5,
  };

  function fail(code) { throw new Error(code); }

  function fingerprint(config) {
    if (!config || !Array.isArray(config.styles) || !config.page) fail("WPS_QUICK_STYLES_CONFIG_INVALID");
    return JSON.stringify({
      styles: [1, 2, 3, 4, 5].map((index) => {
        const rule = config.styles[index] || {};
        const fields = ["font", "size", "bold", "align", "indent", "left_indent", "right_indent", "spacing_before", "spacing_after", "line_spacing_pt"];
        if (index !== 5) fields.push("page_break_before");
        return fields.map((key) => rule[key] ?? null);
      }),
      line_spacing_pt: config.page.line_spacing_pt,
      western_font: config.styles[7]?.font || config.styles[6]?.font || "Times New Roman",
    });
  }

  function number(value, fallback) {
    if (value === undefined || value === null || value === "") return fallback;
    const result = Number(value);
    return Number.isFinite(result) ? result : fail("WPS_QUICK_STYLES_CONFIG_INVALID");
  }

  const styleKeys = ["body", "heading1", "heading2", "heading3", "heading4"];
  const characterIndents = [
    { key: "CharacterUnitFirstLineIndent", ruleKey: "indent", pointKey: "FirstLineIndent" },
    { key: "CharacterUnitLeftIndent", ruleKey: "left_indent", pointKey: "LeftIndent" },
    { key: "CharacterUnitRightIndent", ruleKey: "right_indent", pointKey: "RightIndent" },
  ];
  const characterTolerance = 0.005;

  function styleAt(document, definition, emit, styleKey) {
    const collection = document && document.Styles;
    if (!collection || typeof collection.Item !== "function") {
      emit("quick_styles.style.failed", { style_key: styleKey, failure_reason: "collection_unavailable", error_code: "WPS_QUICK_STYLES_UNAVAILABLE" });
      fail("WPS_QUICK_STYLES_UNAVAILABLE");
    }
    // Negative WdBuiltinStyle IDs are language-independent, unlike names.
    // Never fall back to a custom style that merely has a similar display name.
    for (const [index, key] of [definition.builtin, ...definition.names].entries()) {
      const lookupMode = index === 0 ? "builtin_id" : index === 1 ? "chinese_name" : "english_name";
      try {
        const item = collection.Item(key);
        const builtIn = item ? item.BuiltIn : null;
        const accepted = Boolean(item) && builtIn !== false && builtIn !== 0;
        emit("quick_styles.style.lookup", {
          style_key: styleKey, lookup_mode: lookupMode, builtin_id: definition.builtin,
          lookup_success: accepted, builtin_confirmed: builtIn === true || builtIn === -1 || builtIn === 1,
          style_name_kind: definition.names.includes(readStyleName(item)) ? "expected_builtin_name" : "other_or_unavailable",
        });
        if (accepted) return item;
      } catch (error) {
        emit("quick_styles.style.lookup", {
          style_key: styleKey, lookup_mode: lookupMode, builtin_id: definition.builtin,
          lookup_success: false, failure_reason: "lookup_exception",
          error_type: error && error.name ? error.name : "Error",
        });
      }
    }
    emit("quick_styles.style.failed", { style_key: styleKey, failure_reason: "not_found", error_code: "WPS_QUICK_STYLES_UNAVAILABLE" });
    fail("WPS_QUICK_STYLES_UNAVAILABLE");
  }

  function readStyleName(item) {
    try { return item && typeof item.NameLocal === "string" ? item.NameLocal : ""; }
    catch (_) { return ""; }
  }

  function fontSize(rule) {
    const size = String(rule.size ?? "").trim();
    const result = pointSizes[size] ?? Number(size.replace(/(pt|磅)$/, ""));
    if (!Number.isFinite(result) || result < 1 || result > 72) fail("WPS_QUICK_STYLES_CONFIG_INVALID");
    return result;
  }

  function nativeFlag(value) {
    if (value === true || value === -1 || value === 1) return true;
    if (value === false || value === 0) return false;
    return null; // Missing, unreadable or wdUndefined is not a Boolean.
  }

  function profileFlag(value) {
    if (typeof value === "string") {
      const label = value.trim().toLowerCase();
      if (["1", "true", "yes", "on", "启用", "是"].includes(label)) return true;
      if (["0", "false", "no", "off", "禁用", "否"].includes(label)) return false;
    }
    return nativeFlag(value) ?? fail("WPS_QUICK_STYLES_CONFIG_INVALID");
  }

  // Always returns a Promise. checkCurrent must throw WPS_QUICK_STYLES_CANCELLED
  // when the caller no longer owns this document/Host. Cancellation stops all
  // writes; ordinary failures retain transactional rollback while still current.
  async function update(document, config, diagnostic, { checkCurrent = () => {}, validateHost = async () => {} } = {}) {
    const updateStartedAt = Date.now();
    // Log only style metadata, never paragraph text, document paths or IDs.
    function emit(event, fields) {
      if (typeof diagnostic !== "function") return;
      try { diagnostic(event, fields); } catch (_) { /* Diagnostics cannot affect formatting. */ }
    }
    let sliceStartedAt = Date.now();
    let sliceWork = 0;
    let cancellationLogged = false;
    function cancelled(error) { return error && error.message === "WPS_QUICK_STYLES_CANCELLED"; }
    function reportCancellation(error) {
      if (cancelled(error) && !cancellationLogged) {
        cancellationLogged = true;
        emit("quick_styles.apply.cancelled", {
          reason: error.reason || "context_changed", error_code: "WPS_QUICK_STYLES_CANCELLED",
          duration_ms: Date.now() - updateStartedAt,
        });
      }
    }
    function check() {
      try { checkCurrent(); } catch (error) {
        reportCancellation(error);
        throw error;
      }
    }
    function cooperate(force = false) {
      sliceWork += 1;
      if (!force && sliceWork < 8 && Date.now() - sliceStartedAt < 16) return null;
      check();
      return new Promise((resolve) => setTimeout(resolve, 0)).then(async () => {
        try { await validateHost(); } catch (error) {
          reportCancellation(error);
          throw error;
        }
        check();
        sliceWork = 0;
        sliceStartedAt = Date.now();
      });
    }
    await cooperate(true);
    function read(target, key) {
      try {
        const value = target && target[key];
        if (typeof value === "string") return value.slice(0, 64).replace(/[\r\n]/g, " ");
        return ["number", "boolean"].includes(typeof value) ? value : null;
      } catch (_) { return null; }
    }
    function collectionRead(stage, fieldName, action) {
      const startedAt = Date.now();
      emit("quick_styles.collection.read.start", { stage, field_name: fieldName });
      try {
        const result = action();
        emit("quick_styles.collection.read.completed", {
          stage, field_name: fieldName, duration_ms: Date.now() - startedAt,
        });
        return result;
      } catch (error) {
        emit("quick_styles.collection.read.failed", {
          stage, field_name: fieldName, duration_ms: Date.now() - startedAt,
          error_type: error && error.name ? error.name : "Error",
        });
        throw error;
      }
    }
    fingerprint(config);
    emit("quick_styles.apply.begin", {
      profile_style_count: config.styles.length,
      line_spacing_pt: number(config.page.line_spacing_pt, 28),
      active_document_present: Boolean(document),
      document_read_only: document ? read(document, "ReadOnly") === true : false,
    });
    if (!document) fail("WPS_ACTIVE_DOCUMENT_MISSING");
    if (document.ReadOnly === true || (typeof document.ProtectionType === "number" && document.ProtectionType !== -1)) {
      fail("WPS_QUICK_STYLES_DOCUMENT_PROTECTED");
    }
    const jobs = definitions.map((definition, index) => {
      const styleKey = styleKeys[index];
      let rule = config.styles[definition.index];
      if (["奇右偶左", "奇右|偶左"].includes(rule?.align)) {
        // Stored WPS profiles may reach manual sync without opening the editor.
        rule = { ...rule, align: "左对齐" };
        emit("quick_styles.alignment.normalized", { style_key: styleKey, field_name: "Alignment", expected_alignment: alignments[rule.align] });
      }
      if (!rule || !rule.font || !Object.prototype.hasOwnProperty.call(alignments, rule.align)) fail("WPS_QUICK_STYLES_CONFIG_INVALID");
      const style = styleAt(document, definition, emit, styleKey);
      if (!style.Font || !style.ParagraphFormat) {
        emit("quick_styles.style.failed", { style_key: styleKey, failure_reason: "missing_style_properties", error_code: "WPS_QUICK_STYLES_UNAVAILABLE" });
        fail("WPS_QUICK_STYLES_UNAVAILABLE");
      }
      // WPS Word Font.Name is a generic/UI name and can still read Calibri
      // when the actual Western font is set separately. NameAscii is the
      // documented Western channel; verify it exists before any style write.
      let previousAscii;
      try { previousAscii = style.Font.NameAscii; } catch (error) {
        emit("quick_styles.field.failed", {
          style_key: styleKey, field_name: "NameAscii", failure_reason: "read_before_failed",
          error_type: error && error.name ? error.name : "Error"
        });
        fail("WPS_QUICK_STYLES_UNAVAILABLE");
      }
      if (typeof previousAscii !== "string") {
        emit("quick_styles.field.failed", {
          style_key: styleKey, field_name: "NameAscii", failure_reason: "property_unavailable"
        });
        fail("WPS_QUICK_STYLES_UNAVAILABLE");
      }
      const indents = characterIndents.map((definition) => {
        const value = number(rule[definition.ruleKey], 0);
        let previous;
        try { previous = style.ParagraphFormat[definition.key]; } catch (error) {
          emit("quick_styles.field.failed", {
            style_key: styleKey, field_name: definition.key, unit: "characters",
            failure_reason: "read_before_failed", error_type: error && error.name ? error.name : "Error"
          });
          fail("WPS_QUICK_STYLES_UNAVAILABLE");
        }
        if (typeof previous !== "number" || !Number.isFinite(previous)) {
          emit("quick_styles.field.failed", {
            style_key: styleKey, field_name: definition.key, unit: "characters",
            failure_reason: "property_unavailable", expected_value: value
          });
          fail("WPS_QUICK_STYLES_UNAVAILABLE");
        }
        return { ...definition, value, previous };
      });
      let pageBreak;
      // Normal is also the base for unrelated user, title and attachment styles.
      // Only the Engine knows which paragraphs really are ordinary body text.
      if (definition.index === 5 && rule.page_break_before != null) {
        emit("quick_styles.pagination.deferred", {
          style_key: styleKey, field_name: "PageBreakBefore", write_mode: "direct_paragraph",
          expected_value: profileFlag(rule.page_break_before)
        });
      } else if (rule.page_break_before != null) {
        const value = profileFlag(rule.page_break_before);
        const previous = read(style.ParagraphFormat, "PageBreakBefore");
        if (nativeFlag(previous) === null) {
          emit("quick_styles.field.failed", {
            style_key: styleKey, field_name: "PageBreakBefore", failure_reason: "property_unavailable",
            expected_value: value
          });
          fail("WPS_QUICK_STYLES_UNAVAILABLE");
        }
        pageBreak = { value, previous };
      }
      return { style, rule, pt: fontSize(rule), styleKey, indents, pageBreak };
    });
    const westernFont = config.styles[7]?.font || config.styles[6]?.font || "Times New Roman";
    const line = number(config.page.line_spacing_pt, 28);
    if (line < 1 || line > 200 || Math.abs(line * 20 - Math.round(line * 20)) > 1e-7) fail("WPS_QUICK_STYLES_CONFIG_INVALID");
    for (const job of jobs) {
      const styleLine = number(job.rule.line_spacing_pt, line);
      if (styleLine < 1 || styleLine > 200 || Math.abs(styleLine * 20 - Math.round(styleLine * 20)) > 1e-7) fail("WPS_QUICK_STYLES_CONFIG_INVALID");
      job.lineSpacing = styleLine;
    }
    const undo = [];
    let changes = 0;
    const galleryWarnings = [];
    let failingStyle = "";
    let failingField = "";
    let scannedParagraphCount = 0;
    let migratedParagraphCount = 0;
    let galleryStage = "";

    function confirmedBuiltin(style) {
      return style && [true, -1, 1].includes(style.BuiltIn);
    }

    async function legacyParagraphJobs() {
      const startedAt = Date.now();
      emit("quick_styles.paragraphs.scan.start", {});
      const planned = [];
      const aliases = new Map([
        ["docxtool body", 0], ["dct-body", 0],
        ...[1, 2, 3, 4].flatMap((level) => [
          [`docxtool heading ${level}`, level], [`dct-heading${level}`, level],
        ]),
      ]);
      let index = 0;
      try {
        const paragraphs = collectionRead("paragraph_scan", "Paragraphs", () => document.Paragraphs);
        const count = Number(collectionRead("paragraph_scan", "Count", () => paragraphs && paragraphs.Count));
        if (!paragraphs || typeof paragraphs.Item !== "function" || !Number.isSafeInteger(count) || count < 0) {
          throw new Error("PARAGRAPHS_UNAVAILABLE");
        }
        for (index = 1; index <= count; index += 1) {
          const pending = cooperate();
          if (pending) await pending;
          if ((index - 1) % 100 === 0) emit("quick_styles.paragraphs.scan.progress", {
            host_paragraph_index: index - 1, paragraph_count: count,
            scanned_paragraph_count: scannedParagraphCount, matched_paragraph_count: planned.length,
          });
          const paragraph = paragraphs.Item(index);
          const previous = paragraph.Style;
          const style = ["string", "number"].includes(typeof previous)
            ? document.Styles.Item(previous) : previous;
          if (!style) throw new Error("PARAGRAPH_STYLE_UNAVAILABLE");
          scannedParagraphCount += 1;
          if (style.BuiltIn !== false && style.BuiltIn !== 0) continue;
          const name = style.NameLocal;
          const targetIndex = typeof name === "string" ? aliases.get(name.toLowerCase()) : undefined;
          if (targetIndex === undefined) continue;
          const target = jobs[targetIndex];
          if (!confirmedBuiltin(target.style) || !readStyleName(target.style)) throw new Error("BUILTIN_IDENTITY_UNAVAILABLE");
          planned.push({ paragraph, previous, target, index });
        }
      } catch (error) {
        if (cancelled(error)) throw error;
        emit("quick_styles.paragraph.failed", {
          host_paragraph_index: index - 1, field_name: "Style", failure_reason: "read_before_failed",
          duration_ms: Date.now() - startedAt,
          error_type: error && error.name ? error.name : "Error"
        });
        fail("WPS_QUICK_STYLES_UNAVAILABLE");
      }
      emit("quick_styles.paragraphs.planned", {
        scanned_paragraph_count: scannedParagraphCount, matched_paragraph_count: planned.length,
        duration_ms: Date.now() - startedAt,
      });
      return planned;
    }

    // Read every original binding before the first style/paragraph mutation.
    // No selection changes, text writes, save calls or semantic re-recognition.
    const paragraphJobs = await legacyParagraphJobs();

    async function migrateParagraphStyles() {
      const startedAt = Date.now();
      emit("quick_styles.paragraphs.migrate.start", { matched_paragraph_count: paragraphJobs.length });
      for (const { paragraph, previous, target, index } of paragraphJobs) {
        const pending = cooperate();
        if (pending) await pending;
        failingStyle = target.styleKey;
        failingField = "Style";
        undo.push({ target: paragraph, key: "Style", previous });
        try {
          paragraph.Style = target.style;
          const actual = paragraph.Style;
          const resolved = ["string", "number"].includes(typeof actual) ? document.Styles.Item(actual) : actual;
          if (!confirmedBuiltin(resolved) || readStyleName(resolved) !== readStyleName(target.style)) {
            throw new Error("PARAGRAPH_STYLE_READBACK_MISMATCH");
          }
          migratedParagraphCount += 1;
          changes += 1;
        } catch (error) {
          emit("quick_styles.paragraph.failed", {
            style_key: failingStyle, host_paragraph_index: index - 1, field_name: "Style",
            failure_reason: error && error.message === "PARAGRAPH_STYLE_READBACK_MISMATCH" ? "readback_mismatch" : "write_or_readback_failed",
            error_type: error && error.name ? error.name : "Error"
          });
          fail("WPS_QUICK_STYLES_WRITE_FAILED");
        }
      }
      emit("quick_styles.paragraphs.migrate.completed", {
        migrated_paragraph_count: migratedParagraphCount, duration_ms: Date.now() - startedAt,
      });
    }

    function assign(target, key, value, snapshot) {
      failingField = key;
      const indent = snapshot?.pointKey ? snapshot : null;
      let previous;
      let current;
      try {
        current = target[key];
        previous = snapshot ? snapshot.previous : current;
      } catch (error) {
        emit("quick_styles.field.failed", {
          style_key: failingStyle, field_name: key, failure_reason: "read_before_failed",
          error_type: error && error.name ? error.name : "Error"
        });
        fail("WPS_QUICK_STYLES_WRITE_FAILED");
      }
      const changed = typeof value === "boolean" ? nativeFlag(current) !== value : current !== value;
      if (!changed && !snapshot) return;
      if (changed) undo.push({ target, key, previous });
      try {
        if (changed) target[key] = value;
        const actual = target[key];
        // WPS may report Boolean True as -1 or 1.
        const matches = indent
          ? typeof actual === "number" && Number.isFinite(actual) && Math.abs(actual - value) <= characterTolerance
          : typeof value === "boolean"
          ? nativeFlag(actual) === value
          : typeof value === "number"
            ? Number.isFinite(Number(actual)) && Math.abs(Number(actual) - value) < (key === "LineSpacing" ? 0.005 : 0.02)
            : String(actual) === String(value);
        if (key === "PageBreakBefore") {
          emit("quick_styles.pagination.checked", {
            style_key: failingStyle, field_name: key, expected_value: value,
            observed_value: nativeFlag(actual), readback_ok: matches
          });
        }
        if (indent) {
          emit("quick_styles.indent.checked", {
            style_key: failingStyle, field_name: key, unit: "characters",
            expected_value: value, observed_value: read(target, key),
            observed_indent_pt: read(target, indent.pointKey), readback_ok: matches
          });
        }
        if (!matches) {
          emit("quick_styles.field.failed", {
            style_key: failingStyle, field_name: key, failure_reason: "readback_mismatch",
            expected_value: read({ value }, "value"), observed_value: read(target, key)
          });
          fail("WPS_QUICK_STYLES_WRITE_FAILED");
        }
        if (changed) changes += 1;
      } catch (error) {
        if (error && error.message !== "WPS_QUICK_STYLES_WRITE_FAILED") {
          emit("quick_styles.field.failed", {
            style_key: failingStyle, field_name: key, failure_reason: "write_or_readback_exception",
            expected_value: read({ value }, "value"), observed_value: read(target, key),
            error_type: error && error.name ? error.name : "Error"
          });
        }
        fail("WPS_QUICK_STYLES_WRITE_FAILED");
      }
    }

    // Gallery flags are supported by recent WPS Style APIs. If an older
    // release omits one, preserve its formatting changes but return a PARTIAL
    // result instead of pretending the visible toolbar was refreshed.
    async function galleryAssign(style, key, value, context) {
      const pending = cooperate();
      if (pending) await pending;
      const startedAt = Date.now();
      failingStyle = context;
      failingField = key;
      function checkpoint(stage) {
        galleryStage = stage;
        emit("quick_styles.gallery.operation.start", {
          style_key: context, field_name: key, stage,
        });
      }
      function failed(reason, observed = null, rollbackFailed = false, errorType = undefined) {
        galleryWarnings.push(context + ":" + key);
        emit("quick_styles.gallery.failed", {
          style_key: context, field_name: key, failure_reason: reason,
          expected_value: value, observed_value: observed, readback_ok: false,
          rollback_failed: rollbackFailed,
          stage: galleryStage, duration_ms: Date.now() - startedAt, error_type: errorType,
        });
        return false;
      }
      let previous;
      checkpoint("property_read");
      try { previous = style[key]; } catch (error) {
        return failed("read_failed", null, false, error && error.name ? error.name : "Error");
      }
      if (previous === undefined || previous === null) {
        return failed("property_unavailable");
      }
      let actual = previous;
      let failureReason = "write_failed";
      try {
        if (previous !== value) {
          checkpoint("property_write");
          style[key] = value;
        }
        failureReason = "readback_failed";
        // An unchanged property was just read from WPS; readback is only
        // necessary after an actual write, not a second expensive native call.
        if (previous !== value) {
          actual = null;
          checkpoint("property_readback");
          actual = style[key];
        }
        const available = typeof actual === "number" || typeof actual === "boolean";
        const equals = available && (typeof value === "number" ? Number(actual) === value : Boolean(actual) === value);
        failureReason = "readback_mismatch";
        emit("quick_styles.gallery.checked", {
          style_key: context, field_name: key, expected_value: value,
          observed_value: available ? actual : null, readback_ok: equals,
          duration_ms: Date.now() - startedAt,
        });
        if (!equals) throw new Error("gallery property did not update");
        if (previous !== value) {
          undo.push({ target: style, key, previous });
          changes += 1;
        }
        return true;
      } catch (error) {
        const failedStage = galleryStage;
        let rollbackFailed = false;
        if (previous !== value) {
          checkpoint("property_rollback");
          try { style[key] = previous; } catch (_) { rollbackFailed = true; }
        }
        galleryStage = failedStage;
        return failed(failureReason, ["number", "boolean"].includes(typeof actual) ? actual : null,
          rollbackFailed, error && error.name ? error.name : "Error");
      }
    }

    try {
      for (const { style, rule, pt, styleKey, indents, pageBreak, lineSpacing: styleLine } of jobs) {
        const pending = cooperate();
        if (pending) await pending;
        failingStyle = styleKey;
        emit("quick_styles.style.before", {
          style_key: styleKey, expected_font: rule.font.slice(0, 64),
          observed_font: read(style.Font, "NameFarEast"),
          expected_size_pt: pt, observed_size_pt: read(style.Font, "Size"),
          expected_bold: Boolean(rule.bold), observed_bold: read(style.Font, "Bold"),
          expected_color_index: 1, observed_color_index: read(style.Font, "ColorIndex"),
          expected_alignment: alignments[rule.align],
          observed_alignment: read(style.ParagraphFormat, "Alignment")
        });
        assign(style.Font, "NameFarEast", rule.font);
        assign(style.Font, "NameAscii", westernFont);
        assign(style.Font, "Size", pt);
        assign(style.Font, "Bold", Boolean(rule.bold));
        assign(style.Font, "ColorIndex", 1); // WdColorIndex.wdBlack; never theme/automatic.
        const paragraph = style.ParagraphFormat;
        assign(paragraph, "Alignment", alignments[rule.align]);
        // The profile uses characters; WPS owns the derived point conversion.
        indents.forEach((indent) => assign(paragraph, indent.key, indent.value, indent));
        assign(paragraph, "SpaceBefore", number(rule.spacing_before, 0) * line);
        assign(paragraph, "SpaceAfter", number(rule.spacing_after, 0) * line);
        assign(paragraph, "LineSpacingRule", 4); // wdLineSpaceExactly
        assign(paragraph, "LineSpacing", styleLine);
        if (pageBreak) assign(paragraph, "PageBreakBefore", pageBreak.value, pageBreak);
        // Enforce both font channels again after the other setters: WPS can
        // normalize font fields as a side effect of a later style update.
        for (const [fontKey, targetName] of [["NameFarEast", rule.font], ["NameAscii", westernFont]]) {
          failingField = fontKey;
          let observed;
          try { observed = style.Font[fontKey]; } catch (error) {
            emit("quick_styles.field.failed", {
              style_key: styleKey, field_name: fontKey, failure_reason: "readback_exception",
              error_type: error && error.name ? error.name : "Error"
            });
            fail("WPS_QUICK_STYLES_WRITE_FAILED");
          }
          if (observed !== targetName) {
            emit("quick_styles.field.failed", {
              style_key: styleKey, field_name: fontKey, failure_reason: "readback_mismatch",
              expected_value: targetName, observed_value: read({ value: observed }, "value")
            });
            fail("WPS_QUICK_STYLES_WRITE_FAILED");
          }
        }
        const fontMatches = read(style.Font, "NameFarEast") === rule.font
          && read(style.Font, "NameAscii") === westernFont;
        const sizeMatches = Number(read(style.Font, "Size")) === pt;
        const boldMatches = Boolean(read(style.Font, "Bold")) === Boolean(rule.bold);
        const alignmentMatches = Number(read(paragraph, "Alignment")) === alignments[rule.align];
        const colorMatches = read(style.Font, "ColorIndex") !== null && Number(read(style.Font, "ColorIndex")) === 1;
        emit("quick_styles.style.after", {
          style_key: styleKey, observed_font: read(style.Font, "NameFarEast"),
          observed_size_pt: read(style.Font, "Size"),
          observed_bold: read(style.Font, "Bold"),
          observed_color_index: read(style.Font, "ColorIndex"),
          observed_alignment: read(paragraph, "Alignment"),
          readback_ok: fontMatches && sizeMatches && boldMatches && alignmentMatches && colorMatches,
        });
      }
      await migrateParagraphStyles();
      for (const [index, { style }] of jobs.entries()) {
        const context = styleKeys[index];
        await galleryAssign(style, "QuickStyle", true, context);
        await galleryAssign(style, "Visibility", true, context);
        await galleryAssign(style, "UnhideWhenUsed", true, context);
        await galleryAssign(style, "Priority", index + 1, context);
      }
      check();
    } catch (error) {
      if (cancelled(error)) throw error;
      check();
      let rollbackFailed = false;
      const rollbackStartedAt = Date.now();
      emit("quick_styles.rollback.start", {
        rollback_count: undo.length, stage: galleryStage || "style_write",
        field_name: failingField || undefined, error_type: error && error.name ? error.name : "Error",
      });
      for (let i = undo.length - 1; i >= 0; i -= 1) {
        const pending = cooperate();
        if (pending) await pending;
        const { target, key, previous } = undo[i];
        try {
          target[key] = previous;
          if (key === "PageBreakBefore" && nativeFlag(target[key]) !== nativeFlag(previous)) rollbackFailed = true;
        } catch (_) { rollbackFailed = true; }
      }
      emit("quick_styles.rollback.completed", {
        rollback_count: undo.length, rollback_failed: rollbackFailed, duration_ms: Date.now() - rollbackStartedAt,
      });
      emit("quick_styles.apply.failed", {
        style_key: failingStyle, field_name: failingField || undefined,
        failure_reason: "write_failed", rollback_count: undo.length,
        rollback_failed: rollbackFailed,
        stage: galleryStage || "style_write", duration_ms: Date.now() - updateStartedAt,
        error_code: rollbackFailed ? "WPS_QUICK_STYLES_ROLLBACK_FAILED" : "WPS_QUICK_STYLES_WRITE_FAILED"
      });
      fail(rollbackFailed ? "WPS_QUICK_STYLES_ROLLBACK_FAILED" : "WPS_QUICK_STYLES_WRITE_FAILED");
    }
    emit("quick_styles.apply.completed", {
      style_count: jobs.length, change_count: changes, gallery_warning_count: galleryWarnings.length,
      matched_style_count: 0, hidden_style_count: 0,
      failed_style_count: 0, readback_ok: galleryWarnings.length === 0,
      duration_ms: Date.now() - updateStartedAt,
      scanned_paragraph_count: scannedParagraphCount, migrated_paragraph_count: migratedParagraphCount
    });
    return {
      style_count: jobs.length, change_count: changes,
      // Retained for Host result consumers; custom styles are no longer scanned.
      hidden_style_count: 0,
      matched_style_count: 0,
      failed_style_count: 0,
      scanned_paragraph_count: scannedParagraphCount,
      migrated_paragraph_count: migratedParagraphCount,
      gallery_complete: galleryWarnings.length === 0,
      gallery_warning_count: galleryWarnings.length,
    };
  }

  window.DocxToolQuickStyles = Object.freeze({ fingerprint, update });
})();
