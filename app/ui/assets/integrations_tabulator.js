/**
 * ReconHub - Tabulator Controller cho Luồng tích hợp (/integrations)
 * Kế thừa window.ReconTabulatorShared, hỗ trợ 6 bảng trên 4 Tab & 4 Sub-tabs:
 * - dynamic_rows: #ig-dataset-tabulator, #ig-dryrun-tabulator
 * - executions: #ig-execs-tabulator
 * - request_logs: #ig-reqlogs-tabulator
 * - inbound_inbox: #ig-inbox-tabulator
 * - outbound_outbox: #ig-outbox-tabulator
 */

(function() {
    var ACTION_STORE_ID = "ig-grid-action-store";

    var WRITE_MODE_OPTIONS = [
        { value: "APPEND", label: "APPEND" },
        { value: "UPSERT", label: "UPSERT" },
        { value: "REPLACE_RANGE", label: "REPLACE_RANGE" },
        { value: "TRUNCATE_LOAD", label: "TRUNCATE_LOAD" }
    ];

    var EXEC_STATUS_OPTIONS = [
        { value: "DONE", label: "Hoàn tất" },
        { value: "PROCESSING", label: "Đang chạy" },
        { value: "FAILED", label: "Thất bại" },
        { value: "ROLLED_BACK", label: "Đã hoàn tác" }
    ];

    var INBOX_STATUS_OPTIONS = [
        { value: "PROCESSED", label: "Đã xử lý" },
        { value: "PENDING", label: "Chờ xử lý" },
        { value: "PROCESSING", label: "Đang xử lý" },
        { value: "FAILED", label: "Thất bại" },
        { value: "DUPLICATE", label: "Trùng lặp" }
    ];

    var OUTBOX_STATUS_OPTIONS = [
        { value: "DELIVERED", label: "Đã gửi" },
        { value: "PENDING", label: "Chờ gửi" },
        { value: "SENDING", label: "Đang gửi" },
        { value: "DEAD_LETTER", label: "Dead-letter" }
    ];

    var HTTP_METHOD_FILTER_OPTIONS = [
        { value: "GET", label: "GET" },
        { value: "POST", label: "POST" }
    ];

    function getShared() {
        return window.ReconTabulatorShared || null;
    }

    function substringFilterFunc(headerValue, rowValue) {
        if (headerValue === undefined || headerValue === null || headerValue === "") return true;
        var needle = String(headerValue).trim().toLowerCase();
        if (!needle) return true;
        var hay = String(rowValue === undefined || rowValue === null ? "" : rowValue).toLowerCase();
        return hay.indexOf(needle) !== -1;
    }

    function safeRedrawInstance(inst) {
        if (inst && inst.table && inst.table.element && inst.table.element.isConnected && inst.table.element.offsetParent !== null) {
            try {
                inst.table.redraw(true);
            } catch (e) {}
        }
    }

    function renderWriteModePill(S, rawMode) {
        var wm = String(rawMode || "APPEND").toUpperCase();
        var cls = "tab-pill-gray";
        if (wm === "APPEND") cls = "tab-pill-teal";
        else if (wm === "UPSERT") cls = "tab-pill-blue";
        else if (wm === "REPLACE_RANGE") cls = "tab-status-archived";
        else if (wm === "TRUNCATE_LOAD") cls = "tab-pill-outline";
        return '<span class="tab-pill ' + cls + '">' + S.escapeHtml(wm) + "</span>";
    }

    function renderExecStatusChip(S, rawStatus, customLabel) {
        var st = String(rawStatus || "").toUpperCase();
        var cls = "tab-status-draft";
        var label = customLabel || st || "—";
        if (st === "DONE" || st === "COMPLETED") {
            cls = "tab-status-active";
            label = customLabel || "Hoàn tất";
        } else if (st === "PROCESSING" || st === "RUNNING") {
            cls = "tab-status-validated";
            label = customLabel || "Đang chạy";
        } else if (st === "FAILED") {
            cls = "tab-pill-red";
            label = customLabel || "Thất bại";
        } else if (st === "ROLLED_BACK") {
            cls = "tab-status-archived";
            label = customLabel || "Đã hoàn tác";
        }
        return '<span class="tab-status-chip ' + cls + '">● ' + S.escapeHtml(label) + "</span>";
    }

    function renderInboxStatusChip(S, rawStatus) {
        var st = String(rawStatus || "").toUpperCase();
        var cls = "tab-status-draft";
        var label = st || "—";
        if (st === "PROCESSED") {
            cls = "tab-status-active";
            label = "Đã xử lý";
        } else if (st === "PENDING") {
            cls = "tab-status-archived";
            label = "Chờ xử lý";
        } else if (st === "PROCESSING") {
            cls = "tab-status-validated";
            label = "Đang xử lý";
        } else if (st === "FAILED") {
            cls = "tab-pill-red";
            label = "Thất bại";
        } else if (st === "DUPLICATE") {
            cls = "tab-status-archived";
            label = "Trùng lặp";
        }
        return '<span class="tab-status-chip ' + cls + '">● ' + S.escapeHtml(label) + "</span>";
    }

    function renderOutboxStatusChip(S, rawStatus) {
        var st = String(rawStatus || "").toUpperCase();
        var cls = "tab-status-draft";
        var label = st || "—";
        if (st === "DELIVERED") {
            cls = "tab-status-active";
            label = "Đã gửi";
        } else if (st === "PENDING") {
            cls = "tab-status-archived";
            label = "Chờ gửi";
        } else if (st === "SENDING") {
            cls = "tab-status-validated";
            label = "Đang gửi";
        } else if (st === "DEAD_LETTER" || st === "FAILED") {
            cls = "tab-pill-red";
            label = st === "DEAD_LETTER" ? "Dead-letter" : "Thất bại";
        }
        return '<span class="tab-status-chip ' + cls + '">● ' + S.escapeHtml(label) + "</span>";
    }

    function renderHttpBadge(S, val) {
        if (val === undefined || val === null || val === "" || val === "—") {
            return '<span class="tab-cell-muted">—</span>';
        }
        var num = Number(val);
        if (!isNaN(num) && num > 0) {
            var cls = (num >= 200 && num < 300) ? "tab-pill-teal" : (num >= 400 ? "tab-pill-red" : "tab-pill-gray");
            return '<span class="tab-pill ' + cls + ' ig-mono">' + S.escapeHtml(String(num)) + "</span>";
        }
        return '<span class="tab-pill tab-pill-gray ig-mono">' + S.escapeHtml(String(val)) + "</span>";
    }

    function renderErrorCell(S, rawErr) {
        var txt = String(rawErr === undefined || rawErr === null ? "" : rawErr).trim();
        if (!txt || txt === "-") {
            return '<span class="tab-cell-muted">—</span>';
        }
        return '<span class="ig-cell-error ig-cell-ellipsis" title="' + S.escapeHtml(txt) + '">' + S.escapeHtml(txt) + "</span>";
    }

    function renderMonoEllipsis(S, rawVal, fallback) {
        var txt = String(rawVal === undefined || rawVal === null ? "" : rawVal).trim();
        if (!txt) {
            return '<span class="tab-cell-muted">' + S.escapeHtml(fallback || "—") + "</span>";
        }
        return '<span class="ig-mono ig-cell-ellipsis" title="' + S.escapeHtml(txt) + '">' + S.escapeHtml(txt) + "</span>";
    }

    function isLikelyCodeField(fieldName, colMeta) {
        if (colMeta && (colMeta.is_business_key || colMeta.is_code)) return true;
        var f = String(fieldName || "");
        return /^(id|__id|__batch_id|code|.*_id|.*_code|.*_no|txn_id|doc_no|invoice_no)$/i.test(f);
    }

    function isLikelyNumericField(colMeta, sampleRows, fieldName) {
        if (colMeta) {
            var dt = String(colMeta.data_type || "").toUpperCase();
            if (dt === "NUMBER" || dt === "INTEGER" || dt === "DECIMAL" || dt === "FLOAT" || colMeta.is_numeric) {
                return true;
            }
            if (dt === "STRING" || dt === "DATE" || dt === "DATETIME" || dt === "BOOLEAN") {
                return false;
            }
        }
        if (String(fieldName || "") === "__ROW_NO") return true;
        var checked = 0;
        var numericCount = 0;
        var list = Array.isArray(sampleRows) ? sampleRows : [];
        for (var i = 0; i < list.length && checked < 10; i++) {
            var v = list[i] ? list[i][fieldName] : null;
            if (v === undefined || v === null || v === "") continue;
            checked++;
            if (typeof v === "number") {
                numericCount++;
            }
        }
        return checked > 0 && numericCount === checked;
    }

    function buildDynamicColumns(S, payload) {
        var rawCols = Array.isArray(payload.columns) ? payload.columns : [];
        var rows = Array.isArray(payload.rows) ? payload.rows : [];
        var normalized = [];

        if (rawCols.length > 0) {
            rawCols.forEach(function(c) {
                if (typeof c === "string") {
                    normalized.push({ field: c, title: c, meta: null });
                } else if (c && (c.field || c.col_name)) {
                    var fld = String(c.field || c.col_name);
                    var ttl = String(c.title || c.col_name || c.label || fld);
                    normalized.push({ field: fld, title: ttl, meta: c });
                }
            });
        } else if (rows.length > 0 && rows[0] && typeof rows[0] === "object") {
            Object.keys(rows[0]).forEach(function(k) {
                normalized.push({ field: k, title: k, meta: null });
            });
        }

        return normalized.map(function(col) {
            var field = col.field;
            var isNum = isLikelyNumericField(col.meta, rows, field);
            var isCode = !isNum && isLikelyCodeField(field, col.meta);
            var isSysShort = (field === "__ID" || field === "__BATCH_ID" || field === "__ROW_NO");

            var def = {
                title: S.escapeHtml(col.title),
                field: field,
                minWidth: 95,
                headerHozAlign: "center",
                headerSort: true,
                headerFilter: S.createHeaderInputFilter("Lọc..."),
                headerFilterFunc: substringFilterFunc
            };

            if (isSysShort) {
                def.width = 98;
                def.hozAlign = isNum ? "right" : "center";
            } else if (isNum) {
                def.hozAlign = "right";
                def.widthGrow = 1;
            } else if (isCode) {
                def.hozAlign = "left";
                def.widthGrow = 1;
            } else {
                def.hozAlign = "left";
                def.widthGrow = 2;
            }

            def.formatter = function(cell) {
                var val = cell.getValue();
                if (val === undefined || val === null || val === "") {
                    return '<span class="tab-cell-muted">—</span>';
                }
                var sVal = String(val);
                if (isCode) {
                    return '<span class="tab-cell-code ig-cell-ellipsis" title="' + S.escapeHtml(sVal) + '">' + S.escapeHtml(sVal) + "</span>";
                }
                if (isNum) {
                    return '<span class="ig-mono">' + S.escapeHtml(sVal) + "</span>";
                }
                return '<span class="ig-cell-ellipsis" title="' + S.escapeHtml(sVal) + '">' + S.escapeHtml(sVal) + "</span>";
            };
            return def;
        });
    }

    function buildExecutionsColumns(S) {
        var filterFn = function(ph) { return S.createHeaderInputFilter(ph); };
        return [
            {
                title: "Mã lô",
                field: "id",
                width: 82,
                minWidth: 72,
                hozAlign: "center",
                headerHozAlign: "center",
                headerFilter: filterFn("Mã..."),
                headerFilterFunc: substringFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    var v = cell.getValue();
                    return '<span class="tab-cell-code">#' + S.escapeHtml(v) + "</span>";
                }
            },
            {
                title: "Luồng",
                field: "flow_code",
                width: 150,
                minWidth: 110,
                headerHozAlign: "center",
                headerFilter: filterFn("Lọc luồng..."),
                headerFilterFunc: substringFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    var v = cell.getValue() || "—";
                    return '<span class="tab-cell-code ig-cell-ellipsis" title="' + S.escapeHtml(v) + '">' + S.escapeHtml(v) + "</span>";
                }
            },
            {
                title: "Chế độ ghi",
                field: "write_mode",
                width: 125,
                minWidth: 102,
                hozAlign: "center",
                headerHozAlign: "center",
                headerFilter: S.createSelectHeaderFilter(WRITE_MODE_OPTIONS),
                headerFilterFunc: S.caseInsensitiveFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    return renderWriteModePill(S, cell.getValue());
                }
            },
            {
                title: "Trạng thái",
                field: "status",
                width: 124,
                minWidth: 100,
                hozAlign: "center",
                headerHozAlign: "center",
                headerFilter: S.createSelectHeaderFilter(EXEC_STATUS_OPTIONS),
                headerFilterFunc: S.caseInsensitiveFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    var data = cell.getData() || {};
                    return renderExecStatusChip(S, cell.getValue(), data.status_label);
                }
            },
            {
                title: "Bắt đầu",
                field: "started_label",
                width: 142,
                minWidth: 115,
                hozAlign: "center",
                headerHozAlign: "center",
                headerFilter: filterFn("Bắt đầu..."),
                headerFilterFunc: substringFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    return '<span class="ig-mono tab-cell-muted">' + S.escapeHtml(cell.getValue() || "—") + "</span>";
                }
            },
            {
                title: "Kết thúc",
                field: "finished_label",
                width: 142,
                minWidth: 115,
                hozAlign: "center",
                headerHozAlign: "center",
                headerFilter: filterFn("Kết thúc..."),
                headerFilterFunc: substringFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    return '<span class="ig-mono tab-cell-muted">' + S.escapeHtml(cell.getValue() || "—") + "</span>";
                }
            },
            {
                title: "Thời lượng",
                field: "duration_label",
                width: 96,
                minWidth: 82,
                hozAlign: "right",
                headerHozAlign: "center",
                headerFilter: filterFn("Lọc..."),
                headerFilterFunc: substringFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    return '<span class="ig-mono">' + S.escapeHtml(cell.getValue() || "—") + "</span>";
                }
            },
            {
                title: "Số trang",
                field: "pages_label",
                width: 108,
                minWidth: 90,
                hozAlign: "center",
                headerHozAlign: "center",
                headerFilter: filterFn("Trang..."),
                headerFilterFunc: substringFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    return '<span class="tab-cell-code">' + S.escapeHtml(cell.getValue() || "—") + "</span>";
                }
            },
            {
                title: "Đã nạp / Tổng",
                field: "rows_label",
                width: 128,
                minWidth: 102,
                hozAlign: "right",
                headerHozAlign: "center",
                headerFilter: filterFn("Dòng..."),
                headerFilterFunc: substringFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    return '<span class="ig-mono">' + S.escapeHtml(cell.getValue() || "0 / 0") + "</span>";
                }
            },
            {
                title: "JSON Body truyền vào",
                field: "request_body_summary",
                minWidth: 175,
                widthGrow: 2,
                headerHozAlign: "center",
                headerFilter: filterFn("Lọc JSON..."),
                headerFilterFunc: substringFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    return renderMonoEllipsis(S, cell.getValue(), "—");
                }
            },
            {
                title: "Chi tiết lỗi",
                field: "error_message",
                minWidth: 170,
                widthGrow: 2,
                headerHozAlign: "center",
                headerFilter: filterFn("Lọc lỗi..."),
                headerFilterFunc: substringFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    return renderErrorCell(S, cell.getValue());
                }
            }
        ];
    }

    function buildRequestLogsColumns(S) {
        var filterFn = function(ph) { return S.createHeaderInputFilter(ph); };
        return [
            {
                title: "#",
                field: "seq_no",
                width: 65,
                minWidth: 55,
                hozAlign: "center",
                headerHozAlign: "center",
                headerSort: true,
                formatter: function(cell) {
                    return '<span class="ig-mono tab-cell-muted">' + S.escapeHtml(cell.getValue() || "") + "</span>";
                }
            },
            {
                title: "Trang / Lượt gọi",
                field: "page_label",
                width: 132,
                minWidth: 105,
                hozAlign: "center",
                headerHozAlign: "center",
                headerFilter: filterFn("Trang..."),
                headerFilterFunc: substringFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    return '<span class="tab-cell-code">' + S.escapeHtml(cell.getValue() || "—") + "</span>";
                }
            },
            {
                title: "Phương thức",
                field: "http_method",
                width: 84,
                minWidth: 74,
                hozAlign: "center",
                headerHozAlign: "center",
                headerFilter: S.createSelectHeaderFilter(HTTP_METHOD_FILTER_OPTIONS),
                headerFilterFunc: S.caseInsensitiveFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    var m = String(cell.getValue() || "GET").toUpperCase();
                    var cls = m === "POST" ? "tab-pill-blue" : "tab-pill-gray";
                    return '<span class="tab-pill ' + cls + ' ig-mono">' + S.escapeHtml(m) + "</span>";
                }
            },
            {
                title: "Đường dẫn",
                field: "request_url",
                minWidth: 165,
                widthGrow: 2,
                headerHozAlign: "center",
                headerFilter: filterFn("Lọc đường dẫn..."),
                headerFilterFunc: substringFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    return renderMonoEllipsis(S, cell.getValue(), "/");
                }
            },
            {
                title: "Nội dung gửi",
                field: "request_body_json",
                minWidth: 180,
                widthGrow: 2,
                headerHozAlign: "center",
                headerFilter: filterFn("Lọc nội dung..."),
                headerFilterFunc: substringFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    return renderMonoEllipsis(S, cell.getValue(), "—");
                }
            },
            {
                title: "Mã HTTP",
                field: "http_status",
                width: 84,
                minWidth: 74,
                hozAlign: "center",
                headerHozAlign: "center",
                headerFilter: filterFn("HTTP..."),
                headerFilterFunc: substringFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    return renderHttpBadge(S, cell.getValue());
                }
            },
            {
                title: "Lần thử",
                field: "attempt_label",
                width: 82,
                minWidth: 72,
                hozAlign: "center",
                headerHozAlign: "center",
                headerFilter: filterFn("Lần..."),
                headerFilterFunc: substringFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    var data = cell.getData() || {};
                    var cnt = Number(data.attempt_count != null ? data.attempt_count : 1);
                    var lbl = String(cell.getValue() || (cnt > 0 ? cnt : 1));
                    if (cnt > 1) {
                        return '<span class="tab-pill tab-status-archived ig-mono">' + S.escapeHtml(lbl) + "</span>";
                    }
                    return '<span class="ig-mono">' + S.escapeHtml(lbl) + "</span>";
                }
            },
            {
                title: "Số dòng",
                field: "rows_returned",
                width: 92,
                minWidth: 78,
                hozAlign: "right",
                headerHozAlign: "center",
                headerSort: true,
                formatter: function(cell) {
                    var v = cell.getValue();
                    return '<span class="ig-mono">' + S.escapeHtml(v == null ? 0 : v) + "</span>";
                }
            },
            {
                title: "Phản hồi (ms)",
                field: "elapsed_ms",
                width: 106,
                minWidth: 88,
                hozAlign: "right",
                headerHozAlign: "center",
                headerSort: true,
                formatter: function(cell) {
                    var v = cell.getValue();
                    return '<span class="ig-mono">' + S.escapeHtml(v == null ? 0 : v) + "</span>";
                }
            },
            {
                title: "Trạng thái / Điều kiện dừng",
                field: "stop_reason",
                width: 155,
                minWidth: 115,
                headerHozAlign: "center",
                headerFilter: filterFn("Lọc điều kiện..."),
                headerFilterFunc: substringFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    var v = String(cell.getValue() || "").trim();
                    if (!v) return '<span class="tab-cell-muted">—</span>';
                    return '<span class="ig-cell-ellipsis" title="' + S.escapeHtml(v) + '">' + S.escapeHtml(v) + "</span>";
                }
            },
            {
                title: "Chi tiết lỗi",
                field: "error_message",
                minWidth: 175,
                widthGrow: 2,
                headerHozAlign: "center",
                headerFilter: filterFn("Lọc trang lỗi..."),
                headerFilterFunc: substringFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    return renderErrorCell(S, cell.getValue());
                }
            }
        ];
    }

    function buildInboundInboxColumns(S, canAction) {
        var filterFn = function(ph) { return S.createHeaderInputFilter(ph); };
        return [
            {
                title: "Thao tác",
                field: "actions",
                width: 98,
                minWidth: 88,
                hozAlign: "center",
                headerHozAlign: "center",
                headerSort: false,
                resizable: false,
                formatter: function(cell) {
                    var data = cell.getData() || {};
                    var st = String(data.status || "").toUpperCase();
                    if (st !== "FAILED") {
                        return '<span class="tab-cell-muted">—</span>';
                    }
                    if (!canAction) {
                        return '<button type="button" class="tab-btn-detail" disabled title="Không đủ quyền">Phát lại</button>';
                    }
                    return '<button type="button" class="tab-btn-detail" data-ig-action="replay_inbox" data-ig-id="' +
                        S.escapeHtml(data.id) + '">Phát lại</button>';
                }
            },
            {
                title: "#ID",
                field: "id",
                width: 82,
                minWidth: 72,
                hozAlign: "center",
                headerHozAlign: "center",
                headerFilter: filterFn("ID..."),
                headerFilterFunc: substringFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    return '<span class="tab-cell-code">#' + S.escapeHtml(cell.getValue()) + "</span>";
                }
            },
            {
                title: "Endpoint",
                field: "endpoint_code",
                width: 155,
                minWidth: 110,
                headerHozAlign: "center",
                headerFilter: filterFn("Lọc cổng..."),
                headerFilterFunc: substringFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    return '<span class="tab-cell-code">' + S.escapeHtml(cell.getValue() || "—") + "</span>";
                }
            },
            {
                title: "Idempotency Key",
                field: "event_uid",
                minWidth: 155,
                widthGrow: 1,
                headerHozAlign: "center",
                headerFilter: filterFn("Lọc khóa..."),
                headerFilterFunc: substringFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    return renderMonoEllipsis(S, cell.getValue(), "—");
                }
            },
            {
                title: "Trạng thái",
                field: "status",
                width: 126,
                minWidth: 102,
                hozAlign: "center",
                headerHozAlign: "center",
                headerFilter: S.createSelectHeaderFilter(INBOX_STATUS_OPTIONS),
                headerFilterFunc: S.caseInsensitiveFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    return renderInboxStatusChip(S, cell.getValue());
                }
            },
            {
                title: "Lô nạp",
                field: "batch_label",
                width: 92,
                minWidth: 80,
                hozAlign: "center",
                headerHozAlign: "center",
                headerFilter: filterFn("Lô..."),
                headerFilterFunc: substringFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    var v = String(cell.getValue() || "—");
                    if (v === "—" || v === "-") return '<span class="tab-cell-muted">—</span>';
                    return '<span class="tab-cell-code">' + S.escapeHtml(v) + "</span>";
                }
            },
            {
                title: "Ghi chú / Lỗi",
                field: "error_message",
                minWidth: 185,
                widthGrow: 2,
                headerHozAlign: "center",
                headerFilter: filterFn("Lọc lỗi..."),
                headerFilterFunc: substringFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    var data = cell.getData() || {};
                    if (String(data.status || "").toUpperCase() === "FAILED") {
                        return renderErrorCell(S, cell.getValue());
                    }
                    var txt = String(cell.getValue() || "").trim();
                    if (!txt || txt === "-") return '<span class="tab-cell-muted">—</span>';
                    return '<span class="ig-cell-ellipsis" title="' + S.escapeHtml(txt) + '">' + S.escapeHtml(txt) + "</span>";
                }
            },
            {
                title: "Nhận lúc",
                field: "received_label",
                width: 148,
                minWidth: 120,
                hozAlign: "center",
                headerHozAlign: "center",
                headerFilter: filterFn("Ngày giờ..."),
                headerFilterFunc: substringFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    return '<span class="ig-mono tab-cell-muted">' + S.escapeHtml(cell.getValue() || "—") + "</span>";
                }
            }
        ];
    }

    function buildOutboundOutboxColumns(S, canAction) {
        var filterFn = function(ph) { return S.createHeaderInputFilter(ph); };
        return [
            {
                title: "Thao tác",
                field: "actions",
                width: 98,
                minWidth: 88,
                hozAlign: "center",
                headerHozAlign: "center",
                headerSort: false,
                resizable: false,
                formatter: function(cell) {
                    var data = cell.getData() || {};
                    var st = String(data.status || "").toUpperCase();
                    if (st !== "DEAD_LETTER" && st !== "PENDING") {
                        return '<span class="tab-cell-muted">—</span>';
                    }
                    if (!canAction) {
                        return '<button type="button" class="tab-btn-detail" disabled title="Chỉ ADMIN được gửi lại">Gửi lại</button>';
                    }
                    return '<button type="button" class="tab-btn-detail" data-ig-action="retry_outbox" data-ig-id="' +
                        S.escapeHtml(data.id) + '">Gửi lại</button>';
                }
            },
            {
                title: "#ID",
                field: "id",
                width: 82,
                minWidth: 72,
                hozAlign: "center",
                headerHozAlign: "center",
                headerFilter: filterFn("ID..."),
                headerFilterFunc: substringFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    return '<span class="tab-cell-code">#' + S.escapeHtml(cell.getValue()) + "</span>";
                }
            },
            {
                title: "Đăng ký",
                field: "subscription_code",
                width: 155,
                minWidth: 110,
                headerHozAlign: "center",
                headerFilter: filterFn("Lọc đăng ký..."),
                headerFilterFunc: substringFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    return '<span class="tab-cell-code">' + S.escapeHtml(cell.getValue() || "—") + "</span>";
                }
            },
            {
                title: "Sự kiện",
                field: "event_type",
                width: 185,
                minWidth: 135,
                hozAlign: "center",
                headerHozAlign: "center",
                headerFilter: filterFn("Lọc sự kiện..."),
                headerFilterFunc: substringFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    var v = cell.getValue() || "—";
                    return '<span class="tab-pill tab-pill-outline ig-mono">' + S.escapeHtml(v) + "</span>";
                }
            },
            {
                title: "Trạng thái",
                field: "status",
                width: 126,
                minWidth: 102,
                hozAlign: "center",
                headerHozAlign: "center",
                headerFilter: S.createSelectHeaderFilter(OUTBOX_STATUS_OPTIONS),
                headerFilterFunc: S.caseInsensitiveFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    return renderOutboxStatusChip(S, cell.getValue());
                }
            },
            {
                title: "HTTP",
                field: "last_http_status",
                width: 86,
                minWidth: 75,
                hozAlign: "center",
                headerHozAlign: "center",
                headerFilter: filterFn("HTTP..."),
                headerFilterFunc: substringFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    return renderHttpBadge(S, cell.getValue());
                }
            },
            {
                title: "Lần thử",
                field: "attempt_count",
                width: 86,
                minWidth: 74,
                hozAlign: "right",
                headerHozAlign: "center",
                headerSort: true,
                formatter: function(cell) {
                    var v = cell.getValue();
                    return '<span class="ig-mono">' + S.escapeHtml(v == null ? 0 : v) + "</span>";
                }
            },
            {
                title: "Lỗi gần nhất",
                field: "last_error",
                minWidth: 185,
                widthGrow: 2,
                headerHozAlign: "center",
                headerFilter: filterFn("Lọc lỗi..."),
                headerFilterFunc: substringFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    return renderErrorCell(S, cell.getValue());
                }
            }
        ];
    }

    function buildRunningJobsColumns(S, canAction) {
        var filterFn = function(ph) { return S.createHeaderInputFilter(ph); };
        var jobStateOptions = [
            { value: "RUNNING", label: "Đang chạy thực tế" },
            { value: "ORPHANED", label: "Treo / Mất tiến trình" }
        ];
        return [
            {
                title: "Thao tác",
                field: "actions",
                width: 106,
                minWidth: 94,
                hozAlign: "center",
                headerHozAlign: "center",
                headerSort: false,
                resizable: false,
                formatter: function(cell) {
                    var data = cell.getData() || {};
                    if (!canAction) {
                        return '<button type="button" class="tab-btn-danger" disabled title="Không có quyền dừng tiến trình">Dừng</button>';
                    }
                    return '<button type="button" class="tab-btn-danger" data-ig-action="kill_job" data-ig-id="' +
                        S.escapeHtml(data.job_key || "") + '">Dừng (Kill)</button>';
                }
            },
            {
                title: "Mã lô",
                field: "batch_label",
                width: 84,
                minWidth: 72,
                hozAlign: "center",
                headerHozAlign: "center",
                headerFilter: filterFn("Mã..."),
                headerFilterFunc: substringFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    return '<span class="tab-cell-code">' + S.escapeHtml(cell.getValue() || "—") + "</span>";
                }
            },
            {
                title: "Mã luồng",
                field: "flow_code",
                width: 175,
                minWidth: 120,
                headerHozAlign: "center",
                headerFilter: filterFn("Lọc mã luồng..."),
                headerFilterFunc: substringFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    var v = cell.getValue() || "—";
                    return '<span class="tab-cell-code ig-cell-ellipsis" title="' + S.escapeHtml(v) + '">' + S.escapeHtml(v) + "</span>";
                }
            },
            {
                title: "Tên luồng",
                field: "flow_name",
                minWidth: 160,
                widthGrow: 2,
                headerHozAlign: "center",
                headerFilter: filterFn("Lọc tên luồng..."),
                headerFilterFunc: substringFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    var v = cell.getValue() || "—";
                    return '<span class="ig-cell-ellipsis" title="' + S.escapeHtml(v) + '">' + S.escapeHtml(v) + "</span>";
                }
            },
            {
                title: "Dataset đích",
                field: "dataset_code",
                width: 155,
                minWidth: 110,
                headerHozAlign: "center",
                headerFilter: filterFn("Dataset..."),
                headerFilterFunc: substringFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    var v = cell.getValue() || "—";
                    return '<span class="tab-cell-code ig-cell-ellipsis" title="' + S.escapeHtml(v) + '">' + S.escapeHtml(v) + "</span>";
                }
            },
            {
                title: "Chế độ ghi",
                field: "write_mode",
                width: 124,
                minWidth: 100,
                hozAlign: "center",
                headerHozAlign: "center",
                headerFilter: S.createSelectHeaderFilter(WRITE_MODE_OPTIONS),
                headerFilterFunc: S.caseInsensitiveFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    return renderWriteModePill(S, cell.getValue());
                }
            },
            {
                title: "Tình trạng",
                field: "job_state",
                width: 162,
                minWidth: 130,
                hozAlign: "center",
                headerHozAlign: "center",
                headerFilter: S.createSelectHeaderFilter(jobStateOptions),
                headerFilterFunc: S.caseInsensitiveFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    var data = cell.getData() || {};
                    var st = String(cell.getValue() || "RUNNING").toUpperCase();
                    var cls = st === "RUNNING" ? "tab-status-validated" : "tab-pill-red";
                    var lbl = data.job_state_label || (st === "RUNNING" ? "Đang chạy thực tế" : "Treo / Mất tiến trình");
                    return '<span class="tab-status-chip ' + cls + '">● ' + S.escapeHtml(lbl) + "</span>";
                }
            },
            {
                title: "Tiến độ trang",
                field: "pages_label",
                width: 118,
                minWidth: 96,
                hozAlign: "center",
                headerHozAlign: "center",
                headerSort: true,
                formatter: function(cell) {
                    return '<span class="tab-cell-code">' + S.escapeHtml(cell.getValue() || "—") + "</span>";
                }
            },
            {
                title: "Dòng đã tải",
                field: "rows_label",
                width: 126,
                minWidth: 100,
                hozAlign: "right",
                headerHozAlign: "center",
                headerSort: true,
                formatter: function(cell) {
                    return '<span class="ig-mono">' + S.escapeHtml(cell.getValue() || "0") + "</span>";
                }
            },
            {
                title: "Người chạy / Khóa",
                field: "locked_by",
                width: 155,
                minWidth: 115,
                headerHozAlign: "center",
                headerFilter: filterFn("Người chạy..."),
                headerFilterFunc: substringFilterFunc,
                headerSort: true,
                formatter: function(cell) {
                    return renderMonoEllipsis(S, cell.getValue(), "—");
                }
            },
            {
                title: "Bắt đầu lúc",
                field: "started_label",
                width: 145,
                minWidth: 120,
                hozAlign: "center",
                headerHozAlign: "center",
                headerSort: true,
                formatter: function(cell) {
                    return '<span class="ig-mono tab-cell-muted">' + S.escapeHtml(cell.getValue() || "—") + "</span>";
                }
            },
            {
                title: "Thời gian chạy",
                field: "duration_label",
                width: 115,
                minWidth: 95,
                hozAlign: "right",
                headerHozAlign: "center",
                headerSort: true,
                formatter: function(cell) {
                    return '<span class="ig-mono">' + S.escapeHtml(cell.getValue() || "—") + "</span>";
                }
            }
        ];
    }

    function computeSchemaSignature(gridType, payload) {
        if (gridType === "dynamic_rows") {
            var cols = Array.isArray(payload.columns) ? payload.columns : [];
            if (cols.length > 0) {
                return gridType + ":" + cols.map(function(c) {
                    if (typeof c === "string") return c;
                    return String((c && (c.field || c.col_name)) || "") + "|" + String((c && c.data_type) || "");
                }).join(",");
            }
            var r0 = (Array.isArray(payload.rows) && payload.rows[0]) ? Object.keys(payload.rows[0]).join(",") : "";
            return gridType + ":keys:" + r0;
        }
        return gridType + ":" + String(Boolean(payload.canAction));
    }

    function applySelectedRowHighlight(inst) {
        if (!inst || !inst.table || inst.gridType !== "executions") return;
        try {
            var selId = inst.selectedBatchId != null ? Number(inst.selectedBatchId) : null;
            var rows = inst.table.getRows();
            rows.forEach(function(r) {
                var el = r.getElement();
                var d = r.getData() || {};
                if (!el) return;
                if (selId !== null && Number(d.id) === selId) {
                    el.classList.add("ig-exec-row-selected");
                } else {
                    el.classList.remove("ig-exec-row-selected");
                }
            });
        } catch (e) {}
    }

    var controller = {
        instances: {},

        redrawAllVisible: function() {
            var map = this.instances || {};
            Object.keys(map).forEach(function(cid) {
                safeRedrawInstance(map[cid]);
            });
        },

        _mountNow: function(containerId, payload, attempt) {
            var S = getShared();
            var container = document.getElementById(containerId);
            if (!container) {
                if ((attempt || 0) < 8) {
                    var selfRetry = this;
                    setTimeout(function() {
                        selfRetry._mountNow(containerId, payload, (attempt || 0) + 1);
                    }, 60);
                }
                return;
            }
            if (!S || typeof Tabulator === "undefined") return;

            var gridType = String((payload && payload.gridType) || "dynamic_rows");
            var rows = Array.isArray(payload && payload.rows) ? payload.rows : [];
            var schemaSig = computeSchemaSignature(gridType, payload || {});
            var existing = this.instances[containerId];

            if (existing && existing.container === container && container.isConnected && existing.table && existing.schemaSig === schemaSig) {
                existing.selectedBatchId = payload ? payload.selectedBatchId : null;
                existing.canAction = Boolean(payload && payload.canAction);
                if (!existing._built) {
                    existing._pendingPayload = payload;
                    return;
                }
                try {
                    existing.table.replaceData(rows).then(function() {
                        applySelectedRowHighlight(existing);
                        safeRedrawInstance(existing);
                    }).catch(function() {});
                } catch (err) {
                    try {
                        existing.table.setData(rows);
                        applySelectedRowHighlight(existing);
                    } catch (e2) {}
                }
                return;
            }

            if (existing) {
                if (existing.resizeObserver) {
                    try { existing.resizeObserver.disconnect(); } catch (e) {}
                }
                if (existing.table) {
                    try { existing.table.destroy(); } catch (e) {}
                }
            }
            container.innerHTML = "";

            var columns = [];
            if (gridType === "executions") {
                columns = buildExecutionsColumns(S);
            } else if (gridType === "running_jobs") {
                columns = buildRunningJobsColumns(S, Boolean(payload && payload.canAction));
            } else if (gridType === "request_logs") {
                columns = buildRequestLogsColumns(S);
            } else if (gridType === "inbound_inbox") {
                columns = buildInboundInboxColumns(S, Boolean(payload && payload.canAction));
            } else if (gridType === "outbound_outbox") {
                columns = buildOutboundOutboxColumns(S, Boolean(payload && payload.canAction));
            } else {
                columns = buildDynamicColumns(S, payload || {});
            }

            if (!container._rh_ig_click_bound) {
                container._rh_ig_click_bound = true;
                container.addEventListener("click", function(e) {
                    var btn = e.target && e.target.closest ? e.target.closest("[data-ig-action]") : null;
                    if (!btn || btn.disabled) return;
                    e.stopPropagation();
                    var act = btn.getAttribute("data-ig-action");
                    var rowId = btn.getAttribute("data-ig-id");
                    var numId = Number(rowId);
                    S.triggerRowAction(ACTION_STORE_ID, null, act, isNaN(numId) ? rowId : numId);
                });
            }

            var inst = {
                container: container,
                gridType: gridType,
                schemaSig: schemaSig,
                selectedBatchId: payload ? payload.selectedBatchId : null,
                canAction: Boolean(payload && payload.canAction),
                resizeObserver: null,
                table: null,
                _built: false,
                _pendingPayload: null
            };
            this.instances[containerId] = inst;

            var pageSize = (payload && payload.paginationSize) ? Number(payload.paginationSize) : 20;
            var tabOpts = {
                data: rows,
                columns: columns,
                height: (payload && payload.height) || "100%",
                layout: "fitColumns",
                movableColumns: true,
                resizableColumnFit: true,
                resizableColumnGuide: true,
                headerFilterLiveFilter: true,
                pagination: true,
                paginationSize: pageSize,
                paginationSizeSelector: [10, 20, 50, 100, 200],
                placeholder: "Không có dữ liệu phù hợp",
                persistence: false
            };

            if (gridType === "dynamic_rows") {
                tabOpts.nestedFieldSeparator = false;
            }
            if (gridType === "executions") {
                tabOpts.rowFormatter = function(row) {
                    var d = row.getData() || {};
                    var el = row.getElement();
                    if (!el) return;
                    el.classList.add("ig-clickable-row");
                    if (inst.selectedBatchId != null && Number(d.id) === Number(inst.selectedBatchId)) {
                        el.classList.add("ig-exec-row-selected");
                    } else {
                        el.classList.remove("ig-exec-row-selected");
                    }
                };
            }

            inst.table = new Tabulator(container, tabOpts);

            if (gridType === "executions") {
                inst.table.on("rowClick", function(e, row) {
                    if (e && e.target && e.target.closest && e.target.closest("[data-ig-action]")) return;
                    var d = row ? row.getData() : null;
                    if (d && d.id != null) {
                        inst.selectedBatchId = Number(d.id);
                        applySelectedRowHighlight(inst);
                        S.triggerRowAction(ACTION_STORE_ID, null, "select_batch", Number(d.id));
                    }
                });
            }

            inst.table.on("tableBuilt", function() {
                inst._built = true;
                if (inst._pendingPayload) {
                    var latest = inst._pendingPayload;
                    inst._pendingPayload = null;
                    inst.selectedBatchId = latest.selectedBatchId != null ? latest.selectedBatchId : inst.selectedBatchId;
                    try {
                        inst.table.replaceData(Array.isArray(latest.rows) ? latest.rows : []);
                    } catch (e) {}
                }
                applySelectedRowHighlight(inst);
                var redrawFn = function() {
                    safeRedrawInstance(inst);
                };
                S.bindResizeAndSidebarRedraw(inst, container, "_rh_ig_sb_" + containerId, redrawFn);
                setTimeout(redrawFn, 60);
            });
        },

        mount: function(containerId, payload) {
            if (!containerId || !payload) return;
            var self = this;
            var run = function() {
                self._mountNow(containerId, payload, 0);
            };
            if (window.reconLazy && typeof window.reconLazy.ensureTabulator === "function") {
                window.reconLazy.ensureTabulator().then(run).catch(function(err) {
                    console.error("[integrationsTabulator] Không tải được Tabulator:", err);
                });
            } else {
                run();
            }
        }
    };

    window.integrationsTabulator = controller;
})();
