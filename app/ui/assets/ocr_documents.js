/**
 * ReconHub — Tabulator & Side-by-Side Controller cho OCR Document Studio (/ocr-documents)
 * Tuân thủ:
 * - Không dùng innerHTML với dữ liệu từ server/user (chỉ document.createElement + textContent).
 * - Tái sử dụng window.ReconTabulatorShared.bindResizeAndSidebarRedraw.
 * - Đồng bộ 0ms bảng Line Items sang dcc.Store ("ocr-lines-draft-store") (UI-011).
 */

(function () {
    "use strict";

    var STATUS_META = {
        AUTO_OK: { label: "Tự động khớp", cls: "ocr-badge-ok" },
        APPROVED: { label: "Đã duyệt", cls: "ocr-badge-ok" },
        NEEDS_REVIEW: { label: "Cần duyệt", cls: "ocr-badge-warn" },
        PROCESSING: { label: "Đang quét", cls: "ocr-badge-warn" },
        PENDING: { label: "Chờ quét", cls: "ocr-badge-info" },
        REJECTED: { label: "Từ chối", cls: "ocr-badge-crit" },
        FAILED: { label: "Lỗi quét", cls: "ocr-badge-crit" }
    };

    var SOURCE_CHANNEL_META = {
        WEB_UI: { label: "Web UI", cls: "ocr-badge-off" },
        WATCH_FOLDER: { label: "Watch Folder", cls: "ocr-badge-info" },
        HTTP_API: { label: "Web API", cls: "ocr-badge-ok" }
    };

    var STANDARD_LINE_FIELDS = {
        line_no: true,
        item_code: true,
        item_name: true,
        unit: true,
        qty: true,
        unit_price: true,
        discount: true,
        tax_rate: true,
        line_amount: true
    };

    var state = {
        docsCtrl: { table: null, retryTimer: null, checkedIds: {}, headerChk: null },
        linesCtrl: { table: null, docId: null, schemaSig: "", extraSpecs: [], retryTimer: null },
        hintsCtrl: { table: null, retryTimer: null },
        progressListenersBound: false
    };

    function showProcessingBar(message) {
        var bar = document.getElementById("ocr-processing-bar");
        if (bar) {
            bar.classList.remove("ocr-hidden");
        }
        var lbl = document.getElementById("ocr-processing-label");
        if (lbl && message) {
            lbl.textContent = message;
        }
        var reprocBtn = document.getElementById("ocr-btn-reprocess-doc");
        if (reprocBtn) {
            reprocBtn.setAttribute("data-ocr-busy", "1");
        }
    }

    function hideProcessingBar() {
        var bar = document.getElementById("ocr-processing-bar");
        if (bar) {
            bar.classList.add("ocr-hidden");
        }
        var reprocBtn = document.getElementById("ocr-btn-reprocess-doc");
        if (reprocBtn) {
            reprocBtn.removeAttribute("data-ocr-busy");
        }
    }

    function bindInstantProgressListeners() {
        if (state.progressListenersBound) return;
        state.progressListenersBound = true;
        document.addEventListener("change", function (ev) {
            var target = ev.target;
            if (!target || target.tagName !== "INPUT" || target.type !== "file") return;
            var uploadWrap = target.closest("#ocr-upload-files");
            if (!uploadWrap) return;
            var count = target.files ? target.files.length : 0;
            if (count > 0) {
                var msg = count === 1
                    ? "Đang tải lên và chạy OCR xử lý tệp \"" + target.files[0].name + "\"..."
                    : "Đang tải lên và chạy OCR xử lý " + count + " tệp chứng từ...";
                showProcessingBar(msg);
            }
        }, true);
        document.addEventListener("click", function (ev) {
            var target = ev.target;
            if (!target || !target.closest) return;
            if (target.closest("#ocr-btn-reprocess-doc")) {
                showProcessingBar("Đang chạy lại OCR và trích xuất dữ liệu chứng từ...");
            } else if (target.closest("#ocr-btn-ollama-sync-models")) {
                showProcessingBar("Đang kết nối Ollama Local và đồng bộ danh sách model...");
            } else if (target.closest("#ocr-btn-ollama-unload")) {
                showProcessingBar("Đang gửi lệnh giải phóng RAM cho Ollama Local...");
            } else if (target.closest("#ocr-btn-ping-provider")) {
                showProcessingBar("Đang kiểm tra kết nối tới LLM Provider...");
            } else if (target.closest("#ocr-btn-scan-channel-now")) {
                showProcessingBar("Đang quét thư mục Watch Folder và xử lý chứng từ mới...");
            }
        }, true);
    }

    bindInstantProgressListeners();

    function scheduleRetry(ctrl, fn, attempt) {
        var nextAttempt = (attempt || 0) + 1;
        if (nextAttempt > 30) return;
        if (
            typeof window.Tabulator === "undefined" &&
            window.reconLazy &&
            typeof window.reconLazy.ensureTabulator === "function"
        ) {
            window.reconLazy.ensureTabulator().catch(function (err) {
                console.warn("[OcrStudio] ensureTabulator error:", err);
            });
        }
        if (ctrl.retryTimer) {
            clearTimeout(ctrl.retryTimer);
        }
        ctrl.retryTimer = setTimeout(function () {
            ctrl.retryTimer = null;
            fn(nextAttempt);
        }, 120);
    }

    function getShared() {
        return window.ReconTabulatorShared || null;
    }

    function setDashProp(componentId, props) {
        if (window.dash_clientside && typeof window.dash_clientside.set_props === "function") {
            try {
                window.dash_clientside.set_props(componentId, props);
            } catch (err) {
                console.warn("[OcrStudio] set_props error:", componentId, err);
            }
        }
    }

    function createPillEl(text, cls) {
        var span = document.createElement("span");
        span.className = "ocr-badge-pill " + (cls || "ocr-badge-off");
        span.textContent = text;
        return span;
    }

    function createTextEl(text, cls, title) {
        var span = document.createElement("span");
        if (cls) span.className = cls;
        span.textContent = text == null ? "" : String(text);
        if (title) span.title = String(title);
        return span;
    }

    function bindSharedRedraw(ctrl, container, flagName) {
        var S = getShared();
        if (S && typeof S.bindResizeAndSidebarRedraw === "function") {
            S.bindResizeAndSidebarRedraw(ctrl, container, flagName);
        }
    }

    function highlightSelectedRow(table, selectedId) {
        if (!table) return;
        try {
            table.getRows().forEach(function (row) {
                var el = row.getElement();
                var d = row.getData();
                if (!el || !d) return;
                if (selectedId != null && String(d.id) === String(selectedId)) {
                    el.classList.add("ocr-row-selected");
                } else {
                    el.classList.remove("ocr-row-selected");
                }
            });
        } catch (err) {
            // ignore redraw timing error
        }
    }

    // -----------------------------------------------------------------------
    // 1. Danh sách chứng từ (Master Tabulator)
    // -----------------------------------------------------------------------

    function ensureTabulatorLoaded(ctrl, fn, attempt) {
        if (typeof window.Tabulator !== "undefined") {
            fn();
            return;
        }
        if (window.reconLazy && typeof window.reconLazy.ensureTabulator === "function") {
            window.reconLazy.ensureTabulator().then(function () {
                fn();
            }).catch(function (err) {
                console.error("[OcrStudio] Không tải được Tabulator:", err);
            });
            return;
        }
        scheduleRetry(ctrl, function (nextAttempt) {
            ensureTabulatorLoaded(ctrl, fn, nextAttempt);
        }, attempt);
    }

    function getValidCheckedDocIds() {
        var ids = [];
        if (!state.docsCtrl.table) return ids;
        var rows = state.docsCtrl.table.getData() || [];
        var seen = {};
        rows.forEach(function (r) {
            if (!r || r.id == null) return;
            var key = String(r.id);
            if (state.docsCtrl.checkedIds[key] && !seen[key]) {
                seen[key] = true;
                var num = Number(r.id);
                if (!isNaN(num) && num > 0) {
                    ids.push(num);
                }
            }
        });
        return ids;
    }

    function updateBulkHeaderCheckbox() {
        var hdr = state.docsCtrl.headerChk;
        if (!hdr || !state.docsCtrl.table) return;
        var rows = state.docsCtrl.table.getData() || [];
        var total = rows.length;
        var checkedCount = getValidCheckedDocIds().length;
        hdr.checked = total > 0 && checkedCount === total;
        hdr.indeterminate = checkedCount > 0 && checkedCount < total;
    }

    function pushCheckedDocIdsToDash() {
        updateBulkHeaderCheckbox();
        setDashProp("ocr-checked-doc-ids", { data: getValidCheckedDocIds() });
    }

    function syncCheckedDocCheckboxes(checkedIds) {
        var nextMap = {};
        if (Array.isArray(checkedIds)) {
            checkedIds.forEach(function (id) {
                if (id != null && id !== "") {
                    nextMap[String(id)] = true;
                }
            });
        }
        state.docsCtrl.checkedIds = nextMap;
        if (state.docsCtrl.table) {
            try {
                state.docsCtrl.table.getRows().forEach(function (row) {
                    var d = row.getData();
                    var el = row.getElement();
                    if (!d || !el) return;
                    var inp = el.querySelector("input.ocr-bulk-row-chk");
                    if (inp) {
                        inp.checked = Boolean(nextMap[String(d.id)]);
                    }
                });
            } catch (err) {
                // ignore redraw timing error
            }
            updateBulkHeaderCheckbox();
        }
        return "";
    }

    function renderDocList(rows, selectedDocId, attempt) {
        var container = document.getElementById("ocr-doc-list-grid");
        if (!container) {
            scheduleRetry(state.docsCtrl, function (nextAttempt) {
                renderDocList(rows, selectedDocId, nextAttempt);
            }, attempt);
            return window.dash_clientside ? window.dash_clientside.no_update : "";
        }
        if (typeof window.Tabulator === "undefined") {
            ensureTabulatorLoaded(state.docsCtrl, function () {
                renderDocList(rows, selectedDocId, (attempt || 0) + 1);
            }, attempt);
            return window.dash_clientside ? window.dash_clientside.no_update : "";
        }
        var data = Array.isArray(rows) ? rows : [];

        if (state.docsCtrl.table && state.docsCtrl.table.element === container) {
            state.docsCtrl.table.replaceData(data).then(function () {
                highlightSelectedRow(state.docsCtrl.table, selectedDocId);
                updateBulkHeaderCheckbox();
            });
            return "";
        }

        if (state.docsCtrl.table) {
            try {
                state.docsCtrl.table.destroy();
            } catch (e) {}
            state.docsCtrl.table = null;
        }

        state.docsCtrl.table = new window.Tabulator(container, {
            data: data,
            layout: "fitColumns",
            height: "100%",
            placeholder: "Chưa có chứng từ nào khớp bộ lọc.",
            index: "id",
            columns: [
                {
                    field: "_bulk_select",
                    width: 32,
                    minWidth: 32,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerSort: false,
                    resizable: false,
                    cssClass: "ocr-bulk-chk-cell",
                    titleFormatter: function () {
                        var chk = document.createElement("input");
                        chk.type = "checkbox";
                        chk.className = "ocr-bulk-hdr-chk";
                        chk.setAttribute("aria-label", "Chọn tất cả chứng từ");
                        chk.addEventListener("click", function (ev) {
                            ev.stopPropagation();
                        });
                        chk.addEventListener("change", function (ev) {
                            ev.stopPropagation();
                            var checkAll = Boolean(chk.checked);
                            var nextMap = {};
                            if (checkAll && state.docsCtrl.table) {
                                (state.docsCtrl.table.getData() || []).forEach(function (r) {
                                    if (r && r.id != null) {
                                        nextMap[String(r.id)] = true;
                                    }
                                });
                            }
                            state.docsCtrl.checkedIds = nextMap;
                            if (state.docsCtrl.table) {
                                state.docsCtrl.table.getRows().forEach(function (row) {
                                    var d = row.getData();
                                    var el = row.getElement();
                                    if (!d || !el) return;
                                    var rowInp = el.querySelector("input.ocr-bulk-row-chk");
                                    if (rowInp) {
                                        rowInp.checked = Boolean(nextMap[String(d.id)]);
                                    }
                                });
                            }
                            pushCheckedDocIdsToDash();
                        });
                        state.docsCtrl.headerChk = chk;
                        return chk;
                    },
                    formatter: function (cell) {
                        var d = cell.getRow().getData() || {};
                        var key = d.id != null ? String(d.id) : "";
                        var chk = document.createElement("input");
                        chk.type = "checkbox";
                        chk.className = "ocr-bulk-row-chk";
                        chk.setAttribute("aria-label", "Chọn chứng từ " + key);
                        chk.checked = Boolean(key && state.docsCtrl.checkedIds[key]);
                        chk.addEventListener("click", function (ev) {
                            ev.stopPropagation();
                        });
                        chk.addEventListener("change", function (ev) {
                            ev.stopPropagation();
                            if (!key) return;
                            if (chk.checked) {
                                state.docsCtrl.checkedIds[key] = true;
                            } else {
                                delete state.docsCtrl.checkedIds[key];
                            }
                            pushCheckedDocIdsToDash();
                        });
                        return chk;
                    },
                    cellClick: function (ev) {
                        if (ev && ev.stopPropagation) {
                            ev.stopPropagation();
                        }
                    }
                },
                {
                    title: "Chứng từ · Thời gian chạy",
                    field: "file_name",
                    minWidth: 140,
                    widthGrow: 3,
                    formatter: function (cell) {
                        var d = cell.getRow().getData() || {};
                        var wrap = document.createElement("div");
                        wrap.style.display = "flex";
                        wrap.style.flexDirection = "column";
                        wrap.style.gap = "2px";
                        wrap.style.minWidth = "0";
                        var fname = String(d.file_name || "");
                        wrap.appendChild(createTextEl(fname, "ocr-cell-bold ocr-cell-ellipsis", fname));
                        var metaParts = [];
                        metaParts.push(d.doc_no ? ("Số: " + d.doc_no) : ("#" + d.id + " · " + (d.source_kind || "")));
                        if (d.created_at_vn) {
                            metaParts.push(String(d.created_at_vn));
                        }
                        var sub = metaParts.join(" · ");
                        wrap.appendChild(createTextEl(sub, "ocr-cell-mono ocr-cell-ellipsis", sub));
                        return wrap;
                    }
                },
                {
                    title: "Loại / Nguồn",
                    field: "source_channel",
                    width: 96,
                    hozAlign: "center",
                    formatter: function (cell) {
                        var d = cell.getRow().getData() || {};
                        var wrap = document.createElement("div");
                        wrap.style.display = "flex";
                        wrap.style.flexDirection = "column";
                        wrap.style.alignItems = "center";
                        wrap.style.gap = "3px";
                        wrap.appendChild(createPillEl(String(d.doc_type_code || "—"), "ocr-badge-info"));
                        var sc = String(d.source_channel || "WEB_UI").toUpperCase();
                        var meta = SOURCE_CHANNEL_META[sc] || { label: sc, cls: "ocr-badge-off" };
                        var pill = createPillEl(meta.label, meta.cls);
                        if (d.channel_code) {
                            pill.title = meta.label + " · " + String(d.channel_code);
                        }
                        wrap.appendChild(pill);
                        return wrap;
                    }
                },
                {
                    title: "Trạng thái",
                    field: "review_status",
                    width: 102,
                    hozAlign: "center",
                    formatter: function (cell) {
                        var d = cell.getRow().getData() || {};
                        var st = String(cell.getValue() || "PENDING").toUpperCase();
                        if (st === "PENDING" && d.is_processing) {
                            st = "PROCESSING";
                        }
                        var meta = STATUS_META[st] || { label: st, cls: "ocr-badge-off" };
                        return createPillEl("● " + meta.label, meta.cls);
                    }
                }
            ]
        });

        state.docsCtrl.table.on("rowClick", function (e, row) {
            if (e && e.target && e.target.closest && e.target.closest(".ocr-bulk-chk-cell")) {
                return;
            }
            var d = row.getData();
            if (!d || d.id == null) return;
            highlightSelectedRow(state.docsCtrl.table, d.id);
            setDashProp("ocr-selected-doc-id", { data: d.id });
        });

        state.docsCtrl.table.on("tableBuilt", function () {
            highlightSelectedRow(state.docsCtrl.table, selectedDocId);
            updateBulkHeaderCheckbox();
        });

        bindSharedRedraw(state.docsCtrl, container, "_ocrDocsBound");
        return "";
    }

    // -----------------------------------------------------------------------
    // 2. Bảng chi tiết dòng hàng hóa Editable (0ms sync sang ocr-lines-draft-store)
    // -----------------------------------------------------------------------

    function getExtraLineSpecs(lineSchema) {
        if (!Array.isArray(lineSchema)) return [];
        var specs = [];
        lineSchema.forEach(function (spec) {
            if (!spec || !spec.name) return;
            var key = String(spec.name).trim();
            if (!key || STANDARD_LINE_FIELDS[key]) return;
            specs.push({
                name: key,
                label: String(spec.label || key),
                data_type: String(spec.data_type || "string")
            });
        });
        return specs;
    }

    function normalizeLineRow(r, idx, extraSpecs) {
        var extraObj = (r && typeof r.extra === "object" && r.extra !== null) ? Object.assign({}, r.extra) : {};
        var rowObj = {
            line_no: Number(r.line_no || idx + 1),
            item_code: r.item_code == null ? "" : String(r.item_code),
            item_name: r.item_name == null ? "" : String(r.item_name),
            unit: r.unit == null ? "" : String(r.unit),
            qty: r.qty == null ? "" : String(r.qty),
            unit_price: r.unit_price == null ? "" : String(r.unit_price),
            discount: r.discount == null ? "0" : String(r.discount),
            tax_rate: r.tax_rate == null ? "" : String(r.tax_rate),
            line_amount: r.line_amount == null ? "" : String(r.line_amount),
            needs_review: Boolean(r.needs_review)
        };
        (extraSpecs || []).forEach(function (sp) {
            var flatKey = "extra__" + sp.name;
            var val = r[flatKey] !== undefined ? r[flatKey] : extraObj[sp.name];
            var strVal = val == null ? "" : String(val);
            rowObj[flatKey] = strVal;
            if (strVal !== "") {
                extraObj[sp.name] = strVal;
            } else {
                delete extraObj[sp.name];
            }
        });
        rowObj.extra = extraObj;
        return rowObj;
    }

    function syncLinesDraftToStore() {
        if (!state.linesCtrl.table) return;
        try {
            var raw = state.linesCtrl.table.getData() || [];
            var extraSpecs = state.linesCtrl.extraSpecs || [];
            var normalized = raw.map(function (r, idx) {
                var item = normalizeLineRow(r, idx, extraSpecs);
                // Xóa các key phẳng extra__ trước khi đẩy lên Pydantic OcrLineDTO (giữ sạch trong extra)
                extraSpecs.forEach(function (sp) {
                    delete item["extra__" + sp.name];
                });
                return item;
            });
            setDashProp("ocr-lines-draft-store", { data: normalized });
        } catch (err) {
            console.warn("[OcrStudio] syncLinesDraftToStore error:", err);
        }
    }

    function buildLinesColumns(extraSpecs) {
        var cols = [
            {
                formatter: "rowSelection",
                titleFormatter: "rowSelection",
                hozAlign: "center",
                headerSort: false,
                width: 34
            },
            { title: "STT", field: "line_no", width: 52, hozAlign: "center", editor: "input" },
            { title: "Mã hàng", field: "item_code", width: 96, editor: "input" },
            { title: "Tên hàng hóa / dịch vụ", field: "item_name", minWidth: 160, widthGrow: 2, editor: "input" },
            { title: "ĐVT", field: "unit", width: 64, editor: "input" },
            { title: "SL", field: "qty", width: 72, hozAlign: "right", editor: "input" },
            { title: "Đơn giá", field: "unit_price", width: 96, hozAlign: "right", editor: "input" },
            { title: "Chiết khấu", field: "discount", width: 82, hozAlign: "right", editor: "input" },
            { title: "Thuế %", field: "tax_rate", width: 68, hozAlign: "right", editor: "input" },
            { title: "Thành tiền", field: "line_amount", width: 108, hozAlign: "right", editor: "input" }
        ];
        (extraSpecs || []).forEach(function (sp) {
            cols.push({
                title: sp.label,
                field: "extra__" + sp.name,
                width: 112,
                hozAlign: sp.data_type === "decimal" || sp.data_type === "integer" ? "right" : "left",
                editor: "input"
            });
        });
        return cols;
    }

    function renderLinesGrid(lines, lineSchema, docId, attempt) {
        var container = document.getElementById("ocr-lines-grid");
        if (!container) {
            scheduleRetry(state.linesCtrl, function (nextAttempt) {
                renderLinesGrid(lines, lineSchema, docId, nextAttempt);
            }, attempt);
            return window.dash_clientside ? window.dash_clientside.no_update : "";
        }
        if (typeof window.Tabulator === "undefined") {
            ensureTabulatorLoaded(state.linesCtrl, function () {
                renderLinesGrid(lines, lineSchema, docId, (attempt || 0) + 1);
            }, attempt);
            return window.dash_clientside ? window.dash_clientside.no_update : "";
        }
        var extraSpecs = getExtraLineSpecs(lineSchema);
        var schemaSig = extraSpecs.map(function (s) { return s.name + ":" + s.label; }).join("|");
        var data = (Array.isArray(lines) ? lines : []).map(function (r, idx) {
            return normalizeLineRow(r, idx, extraSpecs);
        });
        state.linesCtrl.docId = docId;
        state.linesCtrl.extraSpecs = extraSpecs;

        if (state.linesCtrl.table && state.linesCtrl.table.element === container && state.linesCtrl.schemaSig === schemaSig) {
            state.linesCtrl.table.replaceData(data).then(function () {
                try {
                    state.linesCtrl.table.redraw(true);
                } catch (e) {}
                syncLinesDraftToStore();
            });
            return "";
        }

        if (state.linesCtrl.table) {
            try {
                state.linesCtrl.table.destroy();
            } catch (e) {}
            state.linesCtrl.table = null;
        }
        state.linesCtrl.schemaSig = schemaSig;

        state.linesCtrl.table = new window.Tabulator(container, {
            data: data,
            layout: "fitDataStretch",
            height: 240,
            placeholder: "Chưa có dòng hàng hóa. Bấm Thêm dòng để bổ sung.",
            selectableRows: true,
            rowFormatter: function (row) {
                var d = row.getData() || {};
                var el = row.getElement();
                if (!el) return;
                if (d.needs_review) {
                    el.classList.add("ocr-line-flagged");
                } else {
                    el.classList.remove("ocr-line-flagged");
                }
            },
            columns: buildLinesColumns(extraSpecs)
        });

        state.linesCtrl.table.on("cellEdited", function () {
            syncLinesDraftToStore();
        });
        state.linesCtrl.table.on("rowAdded", function () {
            syncLinesDraftToStore();
        });
        state.linesCtrl.table.on("rowDeleted", function () {
            syncLinesDraftToStore();
        });
        state.linesCtrl.table.on("tableBuilt", function () {
            syncLinesDraftToStore();
        });

        bindSharedRedraw(state.linesCtrl, container, "_ocrLinesBound");
        return "";
    }

    function addLineRow() {
        if (!state.linesCtrl.table) return;
        var current = state.linesCtrl.table.getData() || [];
        var nextNo = current.length + 1;
        state.linesCtrl.table.addRow(
            {
                line_no: nextNo,
                item_code: "",
                item_name: "",
                unit: "",
                qty: "1",
                unit_price: "0",
                discount: "0",
                tax_rate: "",
                line_amount: "0",
                needs_review: false
            },
            false
        ).then(function () {
            syncLinesDraftToStore();
        });
    }

    function deleteSelectedLines() {
        if (!state.linesCtrl.table) return;
        var selected = state.linesCtrl.table.getSelectedRows();
        if (!selected || !selected.length) return;
        selected.forEach(function (r) {
            r.delete();
        });
        // Đánh lại STT sau khi xóa
        var remaining = state.linesCtrl.table.getData() || [];
        remaining.forEach(function (item, idx) {
            item.line_no = idx + 1;
        });
        state.linesCtrl.table.replaceData(remaining).then(function () {
            syncLinesDraftToStore();
        });
    }

    // -----------------------------------------------------------------------
    // 3. Bảng Quy tắc đối tác (Partner Hints Tabulator)
    // -----------------------------------------------------------------------

    function renderHintsGrid(hints, selectedHintId, attempt) {
        var container = document.getElementById("ocr-hints-grid");
        if (!container || container.offsetWidth === 0) {
            return window.dash_clientside ? window.dash_clientside.no_update : "";
        }
        if (typeof window.Tabulator === "undefined") {
            ensureTabulatorLoaded(state.hintsCtrl, function () {
                renderHintsGrid(hints, selectedHintId, (attempt || 0) + 1);
            }, attempt);
            return window.dash_clientside ? window.dash_clientside.no_update : "";
        }
        var data = Array.isArray(hints) ? hints : [];

        if (state.hintsCtrl.table && state.hintsCtrl.table.element === container) {
            state.hintsCtrl.table.replaceData(data).then(function () {
                try {
                    state.hintsCtrl.table.redraw(true);
                } catch (e) {}
                highlightSelectedRow(state.hintsCtrl.table, selectedHintId);
            });
            return "";
        }

        if (state.hintsCtrl.table) {
            try {
                state.hintsCtrl.table.destroy();
            } catch (e) {}
            state.hintsCtrl.table = null;
        }

        state.hintsCtrl.table = new window.Tabulator(container, {
            data: data,
            layout: "fitColumns",
            height: 220,
            placeholder: "Chưa có quy tắc đối tác nào cho loại chứng từ này.",
            index: "id",
            columns: [
                {
                    title: "Loại CT",
                    field: "doc_type_code",
                    width: 90,
                    formatter: function (cell) {
                        return createPillEl(String(cell.getValue() || "—"), "ocr-badge-info");
                    }
                },
                {
                    title: "Mã / MST đối tác",
                    field: "partner_key",
                    width: 130,
                    formatter: function (cell) {
                        return createTextEl(cell.getValue(), "ocr-cell-mono ocr-cell-bold");
                    }
                },
                {
                    title: "Tên đối tác",
                    field: "partner_name",
                    width: 150,
                    formatter: function (cell) {
                        var v = cell.getValue() || "—";
                        return createTextEl(v, "ocr-cell-ellipsis", v);
                    }
                },
                {
                    title: "Nội dung quy tắc",
                    field: "hint_text",
                    minWidth: 180,
                    widthGrow: 2,
                    formatter: function (cell) {
                        var v = cell.getValue() || "";
                        return createTextEl(v, "ocr-cell-ellipsis", v);
                    }
                },
                {
                    title: "Trạng thái",
                    field: "is_active",
                    width: 92,
                    hozAlign: "center",
                    formatter: function (cell) {
                        var active = Boolean(cell.getValue());
                        return createPillEl(active ? "Đang bật" : "Đã tắt", active ? "ocr-badge-ok" : "ocr-badge-off");
                    }
                }
            ]
        });

        state.hintsCtrl.table.on("rowClick", function (e, row) {
            var d = row.getData();
            if (!d || d.id == null) return;
            highlightSelectedRow(state.hintsCtrl.table, d.id);
            setDashProp("ocr-selected-hint-id", { data: d.id });
        });

        state.hintsCtrl.table.on("tableBuilt", function () {
            highlightSelectedRow(state.hintsCtrl.table, selectedHintId);
        });

        bindSharedRedraw(state.hintsCtrl, container, "_ocrHintsBound");
        return "";
    }

    window.ReconOcrStudio = {
        renderDocList: renderDocList,
        syncCheckedDocCheckboxes: syncCheckedDocCheckboxes,
        renderLinesGrid: renderLinesGrid,
        addLineRow: addLineRow,
        deleteSelectedLines: deleteSelectedLines,
        renderHintsGrid: renderHintsGrid,
        syncLinesDraftToStore: syncLinesDraftToStore,
        showProcessingBar: showProcessingBar,
        hideProcessingBar: hideProcessingBar
    };

    window.dash_clientside = window.dash_clientside || {};
    window.dash_clientside.ocr_studio = {
        renderDocList: function (rows, selectedDocId) {
            return renderDocList(rows, selectedDocId);
        },
        syncCheckedDocCheckboxes: function (checkedIds) {
            return syncCheckedDocCheckboxes(checkedIds);
        },
        renderLinesGrid: function (lines, lineSchema, docId) {
            return renderLinesGrid(lines, lineSchema, docId);
        },
        handleLineButtons: function (addClicks, delClicks) {
            var ctx = window.dash_clientside && window.dash_clientside.callback_context;
            var trig = ctx && ctx.triggered && ctx.triggered.length ? ctx.triggered[0].prop_id : "";
            if (trig.indexOf("ocr-btn-add-line") === 0 && addClicks) {
                addLineRow();
            } else if (trig.indexOf("ocr-btn-del-line") === 0 && delClicks) {
                deleteSelectedLines();
            }
            return "";
        },
        renderHintsGrid: function (hints, selectedHintId, activeTab) {
            if (activeTab && activeTab !== "doctypes") {
                return window.dash_clientside ? window.dash_clientside.no_update : "";
            }
            return renderHintsGrid(hints, selectedHintId);
        },
        syncProcessingBar: function (_seq, _notifications) {
            hideProcessingBar();
            return "";
        }
    };
})();
