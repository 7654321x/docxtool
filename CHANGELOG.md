# Changelog

## 5.8.9 - 2026-08-26

- Consolidated thesis header, footer, and page-number controls into the page-settings editor, with grouped responsive layout and refreshed WPS static resources.

## 5.8.8 - 2026-08-26

- Reworked the paper format editor into a category-based style-node table with explicit per-node overrides.
- Separated physical page-length validation from paragraph units and clarified paper profile save, apply, restore, and active-template behavior.

## 5.8.7 - 2026-08-26

- Tightened paper profile editing to preserve system-template structure and reject invalid or immutable settings.
- Refined paper formatting settings, header school-name binding, profile selection semantics, and DOCX output regressions.

## 5.8.6 - 2026-08-25

- Fixed Xizheng continuation page-number rules so descriptive rules such as “续前节小写罗马” and “续前节阿拉伯” continue the preceding section instead of restarting numbering.

## 5.8.5 - 2026-08-25

- Fixed paper documents whose top-level table-of-contents content controls were omitted or reordered during analysis.
- Preserved supported paper node types and added the initial Xizheng paper flow rules without changing the public-document recognition chain.
- Updated paper field refresh handling in WPS, with a Chinese manual-update warning when the host cannot refresh fields, and strengthened recursive paper-log redaction.

## 5.8.4 - 2026-08-25

- Added the independent `apps/paper/` thesis-formatting domain and WPS TaskPane / Control integration, with shared transaction and preview plumbing.
- Preserved unknown paper-content nodes in the paper model instead of flattening them into body text, so diagnostics stay visible.
- Kept the paper technical design aligned with the `apps/paper/` and `apps/reader/` parallel module layout.

## 5.8.3 - 2026-08-23

- Completed the main-title lifecycle for title-continuation starts, so any completed title block remains closed to later main-title or continuation candidates.
- Reported disk free-space probe I/O failures as storage measurement failures instead of incorrectly presenting them as exhausted capacity.
- Recognized native numbered parent headings that introduce an immediate lower-level heading, then rebuilt recognized WPS headings as editable manual numbering without retaining native list numbering.

## 5.8.2 - 2026-08-23

- Closed the main-title lifecycle so a completed title block cannot reopen from later title-continuation candidates, and removed the synthetic body fallback that could hide invalid title paths.
- Distinguished continuous section breaks from real page breaks in the internal document-structure model, preserving attachment boundaries only when page-break evidence exists.
- Made managed-storage capacity measurement fail closed on filesystem I/O errors, preventing uploads or processing from bypassing configured capacity protection.

## 5.8.1 - 2026-08-23

- Added an internal full-document structure tree with source-order conservation, heading hierarchy, safe diagnostics, and no change to existing rendering behavior.
- Included the current WPS, Web, Reader, document-processing, capacity, authorization, and diagnostics reliability improvements in the release bundle.

## 5.8.0 - 2026-08-21

- Unified the production logging protocol across document processing, rendering, Web task results, Reader, and WPS Control boundaries, with structured lifecycle events, safe context, and actionable failures.
- Replaced WPS TaskPane, Reader, format-settings, and Host user-facing internal error codes with Chinese guidance; local-service failures now instruct users to close and reopen WPS, while public-service failures direct users to check their network.
- Kept stable error codes available to protocols, logs, and diagnostics, and added focused regression coverage for the revised WPS user messages.

## 5.7.3 - 2026-08-21

- Release-only version increment; no runtime behavior changed.

## 5.7.2 - 2026-08-21

- Made the WPS Host enforce the user-visible status bar after startup and after preview, formatting, document reopen, or command failure, with readback confirmation and focused runtime coverage.

## 5.7.1 - 2026-08-20

- Corrected WPS preview ranges when grouped host characters do not match JavaScript Unicode ordinals, while preserving fail-fast handling for invalid UTF-16 boundaries.
- Limited standalone-addressing soft-break segmentation to the local structural boundary so adjacent ordinary body lines remain one logical paragraph with inline tokens preserved.
- Simplified the local GitHub publishing workflow and changed-path validation while retaining scope, security, and deployment-package gates.

## 5.7.0 - 2026-08-20

- Made the main-title lifecycle single-start, preserved later body subheadings, and strengthened front-matter role-name recognition across blank semantic neighbors.
- Split standalone addressing after soft line breaks while preserving ordinary soft breaks, and prevented glossary explanations from splitting on remote historical bold formatting.
- Corrected ordinary date and role-name layout, including bold KaiTi dates with zero paragraph spacing and the confirmed centered role-name spacing contract.
- Added stable WPS preview diagnostics and Chinese structure labels for user-facing review, and documented the complete document structure, type mapping, and formatting specification.
- Expanded focused Recognition, segmentation, rendering, WPS runtime, and source-locator regression coverage; synchronized the Ubuntu deployment package.

## 5.6.4 - 2026-08-19

- Added the latest Recognition front-role and boundary refinements with focused regression coverage.
- Preserved the existing Recognition lifecycle and diagnostic contracts while tightening front-matter decisions.

## 5.6.3 - 2026-08-19

- Finalized the v1.0 Recognition diagnostic contract by preserving legacy limited/pre-veto fields and adding explicit competitive metrics.
- Removed the duplicated hard-coded current-version fact from AGENTS.md.
- Added regression coverage for diagnostic stage semantics, confidence, margins, quality metrics, and schema serialization.

## 5.6.2 - 2026-08-19

- Closed the Recognition candidate lifecycle so global veto precedes candidate limiting, hard priority, and beam expansion.
- Kept raw candidate audit data while basing Review confidence, margins, and candidate quality on the actual competitive set.
- Added regressions for veto-before-limit behavior, vetoed-candidate diagnostics, and hard-candidate priority.

## 5.6.1 - 2026-08-18

- Restricted annual-review inline heading segmentation to report documents.
- Restored report front-matter short-title and glossary recognition, including numbered glossary items without colons.
- Removed the obsolete legacy mode scorer path and its dedicated scorers.

## 5.6.0 - 2026-08-18

- Made WPS executable builds use Python 3.8 and a Windows 7-compatible JSON Schema dependency set, while retaining schema validation.
- Corrected outside page-number spacing by overriding inherited body first-line indentation, preserving exactly one inner-page character on even and odd pages.
- Added focused regression coverage for the Windows 7 build contract and inherited footer indentation, and synchronized the deployment package.

## 5.5.5 - 2026-08-17

- Removed WPS's manual IPv4 resolver so the public gateway can use the system's IPv4/IPv6 selection.
- Added one production HTTP gateway check for all business routes, preserving only direct `/health` and `/ready` checks.
- Corrected IPv6 client-IP precedence, made Nginx defer upload sizing to `MAX_UPLOAD_SIZE_MB`, and synchronized the server deployment package at 5.5.5.
- Unified the Ubuntu production reverse-proxy path on Nginx and removed the obsolete Caddy deployment configuration.
- Made the Linux installer configure the DocxTool Nginx site and obtain and renew the Let's Encrypt certificate through Certbot's Nginx integration.
- Documented the IPv4-only Origin (`origin.toolpp.cn` → `43.130.232.115`), loopback-only Python service (`127.0.0.1:9527`), and the requirement to expose only ports 80 and 443 publicly.
- Added focused deployment-contract coverage to prevent the Nginx, Origin, TLS, and loopback security facts from drifting.

## 5.5.0 - 2026-08-16

- Fixed CI fresh-interpreter imports by installing the current package before Python tests, while retaining the locked dependency install.
- Made WPS result reporting omit invalid optional document names before they reach the durable outbox, so metadata cannot block later core formatting results.
- Corrected failed Web-task duration reporting, retained internal tracebacks in server logs without changing the sanitized external error, and accurately named the hashed import-log field as `source_path_hash`.
- Made task-log route coverage use platform-native temporary paths so the same path-safety behavior is verified on Linux CI and Windows.

## 5.4.4 - 2026-08-16

- Consolidated production traffic behind Cloudflare Pages, Access, and Tunnel while keeping the Python service loopback-only and removing the obsolete public Nginx path.
- Reorganized the administrator workspace into overview, web-business, and WPS-plugin modules with persistent secondary navigation and WPS task, device, and account views.
- Added a path-free WPS document filename to completed formatting-task records, preserved it through the durable result outbox, and displayed it only in the authenticated administrator task table.

## 5.4.3 - 2026-08-15

- Made ordinary GitHub publishing lightweight by reserving full test, package, and remote-SHA gates for explicitly requested `-Verify` releases.
- Made failed pre-commit validation clear only the staging created by the publish script.

## 5.4.2 - 2026-08-15

- Repaired the local Git baseline and completed the tracked release set for document configuration, diagnostics, shared errors, WPS Control helpers, account-scoped format profiles, TaskPane icons, tests, and design documentation.
- Changed GitHub publishing to create the allowlisted commit in the current local repository before pushing `main` through SSH, with local/remote baseline and remote commit verification.
- Kept local Windows compatibility and trial executables outside the public repository.

## 5.4.1 - 2026-08-15

- Added account-scoped local SQLite format profiles and a WPS format-settings dialog with named template creation, selection, editing, and deletion while preserving the immutable system default.
- Made preview and one-click formatting read the same active template configuration, and added focused UI, runtime, persistence, and account-isolation regression coverage.
- Fixed Reader book restoration, viewport-based navigation, line-by-line playback, visibility pause/resume, and persisted progress behavior without storing complete book text in SQLite.
- Updated WPS packaging resources, regression rules, and the GitHub publish allowlist for the format-settings and Reader changes.

## 5.4 - 2026-08-14

- Consolidated project documentation to eleven current root files, moved WPS UI designs into `docs/design`, folded architecture, SDK binding, release, validation, and recognition gates into their owned documents, and removed obsolete login, outbox, version, EXE, and duplicate-document descriptions without changing runtime behavior.
- Added a fully local TXT Reader domain under `apps/reader`, with UTF-8/UTF-8 BOM/GB18030 import, chapter indexing, per-book progress, local settings, and SQLite metadata that never stores complete book text.
- Added WPS Reader TaskPane mode with raw TXT loopback import, bounded content blocks, chapter/block navigation, elapsed-time `requestAnimationFrame` scrolling, focused keyboard shortcuts, style controls, and internal collapse/reveal.
- Kept Reader outside the public account, formatting authorization, HostBridge, CommandMonitor, Core, Recognition, Normalization, and Engine chains while reusing existing loopback credential and Origin protection.
- Added Reader privacy, architecture, transaction-consistency, WPS adapter, TaskPane mode, and playback regression coverage; updated frozen-package resources and GitHub publish allowlists.
- Split document configuration, diagnostics, and shared errors into owned modules while keeping `style_config.py` as a compatibility facade; retired the old PyQt5 configuration UI without changing the PySide2 WPS client.
- Removed the SDK model/validator import-time cycle through a lazy validation boundary and extracted pure WPS transaction and Control transport helpers; public schemas, JSON fields, and compatibility imports remain unchanged.

## 5.3 - 2026-08-13

- Added a WPS “添加版头” flow that directly generates or transactionally replaces a single-agency letterhead in the current document without recognition, one-click formatting, or public authorization.
- Added source-letterhead field extraction, page-width-adaptive red agency marks, straight/star separators, exact two-body-line title spacing, and explicit rejection of unsupported joint source letterheads.
- Kept legacy `.doc/.wps` letterhead inspection non-publishing while allowing a confirmed add operation to produce the same-name `.docx` with rollback protection.
- Made Recognition the final authority for semantic paragraph types; heading-family sibling evidence is now resolved by the existing context, candidates, and Beam decoder instead of post-recognition normalization.
- Built the final `DocumentStructure` only after normalization, tail ordering, and diagnostics consistency synchronization so structure, paragraph order, and final types share one state.
- Added the internal `NORMALIZE`, `PRESERVE_LAYOUT`, and `PRESERVE_OBJECT` layout policies, inferred once from final structure and physical document facts.
- Preserved Tab, repeated spaces, full-width spaces, and NBSP in repeated manual-column rows on real attachment pages while still applying the final attachment font, size, line spacing, and paragraph style.
- Made structural paragraph rendering fail fast with `ExportError` instead of silently degrading titles, headings, signatures, or attachment structures into body text.
- Added anonymous generated-DOCX regressions for attachment manual columns, ordinary attachment text, body key-value lines, all processing modes, protected objects, semantic-type finality, and final tail structure ordering.

## 5.2.2 - 2026-08-13

- Recognized Word/WPS native automatic-numbering headings across levels one through four without requiring bold formatting, while preserving numbering definitions and source locators for safe output decisions.
- Made WPS one-click formatting remove native heading numbering and rebuild editable text numbering with the configured heading font, size, and weight; ordinary automatic body lists remain preserved.
- Removed terminal Chinese full stops from standalone headings at all four levels while retaining punctuation that separates an inline heading from body text.
- Added a PySide2 custom title bar, shared D branding for login, settings, taskbar, Alt+Tab, and system tray, plus remember-password, auto-login, startup, and account-recovery controls.
- Hardened WPS account rejection, durable result outbox cleanup, bounded `panel_ready` completion, launcher resource cleanup, loopback disconnect handling, and Chinese offline feedback.
- Extended WPS sessions to seven days, bounded WPS Argon2 concurrency to two operations, moved password rehashing outside SQLite write locks, and raised the WPS per-IP login limit without weakening password parameters.

## 5.2.1 - 2026-08-12

- Rebuilt the WPS login/register experience with PySide2 Qt Widgets and QSS, adding DPAPI-backed remember-password preferences, user-selected auto-login, and corruption recovery while keeping manual login as the default.
- Extended newly issued WPS sessions to seven days without migrating existing expiries, while keeping heartbeat non-renewing.
- Bounded WPS Argon2 work to two concurrent operations per process, moved password rehash computation outside the SQLite write transaction, and raised only the WPS per-IP login limit to 300 requests per 10 minutes.
- Hardened the WPS loopback credential boundary with same-origin runtime configuration and exact browser-origin validation.
- Fixed late `panel_ready` completion, failed TaskPane reopen recovery, Web task lifecycle handling, and DOCX download response validation.
- Added local-account corruption recovery and a durable SQLite format-result outbox.
- Added Windows WPS/EXE release gates and corrected privacy-sensitive WPS log fields and lifecycle event names.

## 5.2 - 2026-08-12

- Added an independent WPS account service with user registration and login, device and session lifecycle management, heartbeat, controlled formatting authorization, result reporting, and dedicated SQLite storage.
- Added a unified administrator workspace for Web runtime status, WPS users, devices, online activity, and account or device enable/disable actions.
- Added WPS client login and account persistence, runtime session refresh, authorization-aware formatting, pending result delivery, and explicit network or account-state feedback.
- Strengthened transactional handling for `.doc` and `.wps` conversion, document replacement, rollback, and host-side formatting while preserving single-thread WPS document access.
- Added reproducible WPS executable build inputs, public API and server contracts, deployment guidance, and focused Python and JavaScript regression coverage.
- Improved front-matter role/name recognition using document-wide title, date, salutation, style, alignment, and name-shape evidence without person or organization allowlists.

## 5.1 - 2026-08-10

- Replaced high-frequency PluginStorage command polling with a single-slot HostBridge long-request transport while keeping all WPS document objects on the Host thread and Core work serialized by the existing monitor.
- Stabilized the background launcher with a fixed `127.0.0.1:3889` add-in origin, explicit port-conflict failure, no automatic WPS launch, and safe Ribbon UI ownership across Bootstrap reloads.
- Completed the first-open TaskPane layout path with one `panel_ready` native workspace recalculation, versioned pane replacement, bounded geometry diagnostics, sentence-case display states, and the WPS-style TaskPane icon.
- Expanded stage-specific, document-scoped WPS diagnostics and split normal console logs to stdout while reserving stderr for warnings and errors without changing file-log content.
- Preserved native Word/WPS automatic-list heading evidence when a bold heading sentence and ordinary body share one physical paragraph, with source locator continuity and no split for ordinary list prose.
- Added HostBridge, launcher, Ribbon, TaskPane, logging, segmentation, SDK locator, privacy, and release-manifest regression coverage without changing the public SDK schema or DocxTool Engine boundary.

## 5.0 - 2026-08-10

- Stabilized the WPS bootstrap, Host Runtime, TaskPane, Control Server, and single-thread command-monitor chain with stage-specific privacy-safe diagnostics.
- Expanded recognition preview coverage to confirmed and review-only bindings while preserving Range preconditions, rollback, and unresolved-item safety.
- Routed WPS one-click formatting through the authoritative DocxTool importer, recognition, normalization, and Engine pipeline with numbering and safe punctuation enabled by default.
- Preserved native WPS list-heading hierarchy when parent-child structure supports a visible first-level heading.
- Added transactional silent `.doc/.wps` upgrades before preview or formatting, with one WPS conversion, same-name collision protection, content verification, recovery, and permanent `.docx` publication.
- Added WPS Python and JavaScript runtime regression gates, updated the public release manifest, and retained the existing SDK and Core architecture boundaries.

## 4.0 - 2026-08-04

- Released the recognition-first wheel contract for WPS, Office.js, VSTO, and other local hosts while keeping formatting writes inside each host adapter.
- Stabilized `RecognitionRequest`, `RecognitionPlan`, `HostSnapshot`, and `RecognitionBinding` with JSON Schema validation, UTF-16 source locators, privacy-safe defaults, stable IDs, and write preconditions.
- Fixed exporter compatibility so an internal `TypeError` is never hidden by a second export attempt, and preserved inspectable legacy exporter signatures with one call only.
- Removed Web and document-layer reverse dependencies by moving shared letterhead, punctuation, structure analysis, and models to neutral modules while retaining public compatibility facades.
- Added the complete Chinese project file tree, updated the GitHub publish allowlist, and retained Python 3.8 through 3.10 compatibility.
- Verified 1269 Python tests on Python 3.8 and 3.10, 10 Node tests, Ruff, independent imports, 55 documents across three processing modes, 50+5 structural regression documents, and 239 rendered review pages.

## 3.0 - 2026-08-03

- Hardened four-character front-matter name detection with strong/weak name shapes and complete structural context, while preserving compact role-name forms without name or organization allowlists.
- Unified semantic-colon label start/end offsets across recognition and rendering so prefixed time, ratio, and version expressions remain normal weight.
- Reclassified strict and normalize comparison findings only when the processing-mode contract and normalized character conservation both prove the differences are expected.
- Bound the formal 2.9 commit, tree, and clean wheel in the public Phase B manifest, including normalized wheel-content comparison evidence.
- Verified 1246 Python tests on Python 3.8 and 3.10, 10 Node tests, wheel-only SDK behavior, all three 50+5 processing modes, and targeted role/colon visual rendering.

## 2.9 - 2026-08-03

- Tightened front-matter role/name parsing so role expressions must end at the person-name boundary and remain supported by title, date, or salutation structure.
- Made numeric-colon detection whitespace-aware across spaces, tabs, NBSP, full-width spaces, and other Unicode whitespace while preserving original offsets.
- Limited colon-label bolding to the true semantic label range when a numeric time or ratio precedes a later label.
- Removed private fixture metadata from public Phase B reports and added release-time metadata scanning.
- Verified Python 3.8 and 3.10 with 1206 tests each, 11 Node tests, wheel-only SDK behavior, all three 50+5 processing modes, relationship integrity, and targeted visual rendering.

## 2.8 - 2026-08-03

- Hardened front-matter role/name recognition with structural title, date, and salutation anchors while rejecting document-shaped title and body false positives.
- Unified semantic-colon detection across recognition and rendering so numeric ratios and times are not treated as labels or bolding boundaries.
- Stabilized partial SDK locator ordering, overlap handling, segment counts, JSON round-trips, and host binding without changing published field names.
- Added reproducible 2.2/2.6/2.7/current manifests and clustered the former 60 P1 findings to one shared attachment-pagination regression plus comparison-attribution cascades.
- Verified 1164 Python tests, 11 Node tests, Ruff, compile checks, wheel-only SDK installation, and all 50 standard plus 5 special DOCX fixtures.

## 2.7 - 2026-08-02

- Completed the remaining Phase A-3 mechanical module boundaries for recognition, Web, and document export while retaining the established compatibility facades and behavior.
- Prevented front-matter role/date metadata from being overwritten by title continuation or colon-body candidates.
- Fixed attachment pagination when a new attachment marker follows a title without body content, and preserved same-line signature/date source ranges during tail restructuring.
- Ordered SDK segment metadata by original UTF-16 source spans after tail normalization so verified host ranges are not reported as overlapping.
- Regenerated all 50 standard and 5 special regression documents; full Python tests, Ruff, compile checks, structural audits, and targeted page renders passed.

## 2.6 - 2026-08-02

- Completed Phase A-3 Module 1 by reducing `DocxImporter.load` to a compatibility facade and moving the unchanged document call chain into focused pipeline modules.
- Extracted processing options, paragraph materialization, Legacy stream orchestration, and Core classifier adaptation while preserving old imports and monkeypatch paths.
- Verified 202 directly related tests and 18 strict, structural, and normalize migration snapshots with no structural, recognition, package, or relationship differences.

## 2.5 - 2026-08-02

- Completed the Phase A mechanical importing and segmentation responsibility boundaries while preserving the existing importer and pipeline compatibility facades.
- Added focused physical-format extraction, source-span partitioning, and segmentation conservation modules.
- Verified strict, structural, and normalize equivalence with no package, relationship, document-structure, recognition-input, or source-span conservation differences.

## 2.4 - 2026-08-02

- Completed Phase A document-chain extraction by separating source reading, recognition helper boundaries, segmentation, and normalization orchestration while preserving the existing public importer facade.
- Added focused regression coverage for the extracted document-chain modules and a reusable equivalence snapshot tool for before/after migration verification.
- Verified that the Phase A refactor preserves strict, structural, and normalize processing behavior across the standard and special DOCX regression sets.

## 2.3 - 2026-08-01

- Split Web request lifecycle, authorization, upload, monitor, page, health, and task-queue orchestration into focused modules while keeping `web/app.py` as the compatibility facade.
- Moved Web worker queue consumption and in-memory processing-state updates behind the task worker facade.
- Moved spawned subprocess timeout handling and child-result collection into the task worker boundary.
- Moved subprocess entry result writing and fallback error shaping into the task worker boundary.
- Moved one-time worker thread startup state handling into the task worker boundary.
- Added an application-layer uploaded DOCX task processor facade so Web app code no longer owns the import/export result orchestration body.
- Moved legacy importer scoring context models under `document/recognition/legacy` while preserving importer re-exports.
- Moved image/caption physical facts and inline token extraction helpers under `document/importing`.
- Moved section property and header/footer relationship collection helpers under `document/importing`.
- Moved literal numbering-prefix extraction under `document/importing` while preserving importer compatibility wrappers.
- Fixed authoritative recognition ownership so tail normalization no longer reclassifies body paragraphs after recognition.
- Weakened legacy importer influence so it cannot hard-veto front metadata, headings, signature dates, or attachment decisions.
- Made Beam Search diagnostics come from the final winning path instead of a temporary best prefix.
- Replaced the fixed 12-paragraph front scan stop with a soft threshold and stronger post-threshold evidence requirements.
- Updated DOCX regression paths for the current `test_docx/tset1` and `test_docx/test2` layout.

## 2.2 - 2026-08-01

- Added shared colon-structure evidence for recipients, salutations, body labels, key-value fields, and explanatory prose.
- Strengthened front-matter/body boundaries and heading-family consistency checks for duplicate, reversed, skipped, or orphaned numbering.
- Separated likely heading application from review certainty so conflicted numbered headings can still be applied while surfacing `HEADING_SEQUENCE_CONFLICT`.
- Added regression coverage for generalized colon structures, inline salutation/body splits, organization labels, structural key-value fields, and heading-sequence review.
- Updated recognition architecture docs, collaboration rules, and GitHub publish allowlist for the new recognition module.

## 2.1 - 2026-08-01

- Centralized runtime package version reporting so Web `/version`, SDK manifest, CLI, and wheel metadata stay aligned.
- Added a Web and SDK architecture DAG document for queue, worker, subprocess, recognition-plan, host-snapshot, and binding boundaries.
- Added regression tests for version consistency and architecture documentation coverage.
- Updated the GitHub publish allowlist to include the new runtime version module and DAG documentation.

## 2.0 - 2026-08-01

- Added `integration-contract-v1` for host-neutral recognition and binding integration.
- Added SDK manifest capability negotiation, `RecognitionRequest`, stable plan/block/snapshot/binding IDs, JSON Schema files, JSON validation helpers, and structured SDK errors.
- Hardened SDK protocol validation with `ValidationReport`, strict JSON boolean handling, `HostSnapshotSummary`, schema-name loading, cross-field semantic checks, binding state invariants, and safer error detail allowlists.
- Added the `docxtool-sdk` CLI with `manifest`, `recognize`, `bind`, and `validate` commands while keeping `docxtool-recognize` compatible.
- Extended host binding output with `RecognitionBinding` preconditions so WPS, Microsoft Word, and other hosts can verify real editor ranges before applying formatting.
- Documented that this release prepares the wheel/SDK contract only; WPS and Microsoft Word host adapters remain separate future work.

## 1.9 - 2026-07-31

- Simplified GitHub publishing to one default command covering the allowlist, sensitive-file scan, commit, push, and remote-head verification.
- Made dry-run and full test verification optional through `-DryRun` and `-Verify`, while retaining the clean temporary clone and no-force-push protections.

## 1.8 - 2026-07-31

- Reworked DOCX regression comparison with heading-content alignment, source/output/template attribution, character-based indent comparison, and protected-caption provenance checks.
- Recognized malformed Chinese first-level prefixes such as `二.标题` without confusing `一是/二是` prose, and rebuilt them through the existing numbering option.
- Kept the configured gap for opening salutations while removing inherited before/after spacing from repeated salutations after the speech body has started.

## 1.7 - 2026-07-31

- Added conservative multi-boundary logical segment candidates and complete segment-group source locators.
- Added effective run formatting resolution across direct properties, styles, inheritance, document defaults and theme fonts, including East Asian font and coverage diagnostics.
- Extended host binding with canonical host offsets and fragment UTF-16 length, plus a shared host-text-v1 gold contract for WPS integrations.

## 1.6 - 2026-07-31

- Made recognition-plan host binding locally ambiguity-aware so unresolved repeated text does not invalidate unrelated physical paragraphs.
- Added run-intersection formatting facts for logical fragments, the `host-text-v1` canonical text contract, and complete logical-segment counts.

## 1.5 - 2026-07-31

- Added source-range based logical fragment locators, including raw and canonical UTF-16 coordinate definitions.
- Added SDK v2 locator fields, explicit text opt-ins, and a host-neutral recognition-plan binding API with ambiguity rejection.
- Added regression coverage for mixed physical paragraphs, duplicate text, host paragraph shifts, canonical normalization, Unicode surrogate pairs, and CLI binding output.

## 1.4 - 2026-07-30

- Added a reusable Chinese official-document formatting and recognition specification for WPS and third-party AI integrations.

## 1.3 - 2026-07-29

- Added a stable, local-only `docxtool.sdk` recognition API for third-party integrations.
- Added the `docxtool-recognize` command for writing redacted JSON recognition plans from DOCX snapshots.
- Kept the existing web service, recognition rules, formatting engine, and DOCX export flow unchanged.

## 1.2 - 2026-07-29

- Added Python 3.8 compatibility for Windows 7 while retaining Python 3.10 support.
- Rebuilt production and development dependency locks from Python 3.8.
- Added dual-version CI and Windows startup compatibility checks.
- Completed authoritative structured document recognition with document-head analysis, global context, heading families, constrained decoding, diagnostics, and review signals.
- Clarified strict, structural, and normalize processing boundaries; structural mode now repairs only reliable document boundaries while preserving visible text by default.
- Improved letterhead, title, heading, numbering, punctuation, signature, attachment, page-number, table, section, and DOCX relationship handling.
- Added protected user authentication, private template/task ownership, deployment hardening, and Cloudflare Pages proxy coverage.
- Added batch DOCX regression comparison, deterministic visual rendering checks, and reusable recognition benchmarks.

## 1.1 - 2026-07-29

- Added account authentication, session isolation, anonymous-resource migration, and protected template ownership.
- Upgraded document recognition with structured candidates, context-aware decoding, diagnostics, and review signals.
- Improved official-document formatting for letterheads, headings, signatures, attachments, numbering, punctuation, and layout preservation.
- Added production deployment materials, dependency locks, security hardening, automated regression tooling, and batch document validation.
- Improved the administrator workspace, frontend authentication experience, and Cloudflare Pages proxy integration.
