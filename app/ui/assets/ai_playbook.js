/**
 * ReconHub — Tabulator & Clipboard Controller cho AI Engineering Playbook (/ai-playbook)
 * Tuân thủ:
 * - Chỉ dùng document.createElement và textContent (không dùng HTML string hay innerHTML).
 * - Tái sử dụng window.ReconTabulatorShared.bindResizeAndSidebarRedraw.
 * - Không hardcode mã màu hex, không emoji, không dấu chấm than trong chuỗi hiển thị.
 */

(function () {
    "use strict";

    var TIER_META = {
        UNIVERSAL: { label: "Chung", cls: "kb-badge-universal" },
        STACK_PACK: { label: "Stack", cls: "kb-badge-stack" },
        PROJECT_LOCAL: { label: "Riêng", cls: "kb-badge-local" }
    };

    var state = {
        masterCtrl: { table: null, retryTimer: null, lastRowsRef: null },
        copyTimers: {}
    };

    function getShared() {
        return window.ReconTabulatorShared || null;
    }

    function setDashProp(componentId, props) {
        if (window.dash_clientside && typeof window.dash_clientside.set_props === "function") {
            try {
                window.dash_clientside.set_props(componentId, props);
            } catch (err) {
                console.warn("[AiPlaybook] set_props error:", componentId, err);
            }
        }
    }

    function scheduleRetry(ctrl, fn, attempt) {
        var nextAttempt = (attempt || 0) + 1;
        if (nextAttempt > 30) return;
        if (
            typeof window.Tabulator === "undefined" &&
            window.reconLazy &&
            typeof window.reconLazy.ensureTabulator === "function"
        ) {
            window.reconLazy.ensureTabulator().catch(function (err) {
                console.warn("[AiPlaybook] ensureTabulator error:", err);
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

    function ensureTabulatorLoaded(ctrl, fn, attempt) {
        if (typeof window.Tabulator !== "undefined") {
            fn();
            return;
        }
        if (window.reconLazy && typeof window.reconLazy.ensureTabulator === "function") {
            window.reconLazy.ensureTabulator().then(function () {
                fn();
            }).catch(function (err) {
                console.error("[AiPlaybook] Không tải được Tabulator:", err);
            });
            return;
        }
        scheduleRetry(ctrl, function (nextAttempt) {
            ensureTabulatorLoaded(ctrl, fn, nextAttempt);
        }, attempt);
    }

    function createPillEl(text, cls, title) {
        var span = document.createElement("span");
        span.className = "kb-badge-pill " + (cls || "kb-badge-off");
        span.textContent = text == null ? "" : String(text);
        if (title) {
            span.title = String(title);
        }
        return span;
    }

    function createTextEl(text, cls, title) {
        var span = document.createElement("span");
        if (cls) {
            span.className = cls;
        }
        span.textContent = text == null ? "" : String(text);
        if (title) {
            span.title = String(title);
        }
        return span;
    }

    function highlightSelectedRow(table, selectedId) {
        if (!table) return;
        try {
            table.getRows().forEach(function (row) {
                var el = row.getElement();
                var d = row.getData();
                if (!el || !d) return;
                if (selectedId != null && String(d.id) === String(selectedId)) {
                    el.classList.add("kb-row-selected");
                } else {
                    el.classList.remove("kb-row-selected");
                }
            });
        } catch (err) {
            // Bỏ qua lỗi timing khi bảng đang vẽ lại
        }
    }

    function bindSharedRedraw(ctrl, container, flagName) {
        var S = getShared();
        if (S && typeof S.bindResizeAndSidebarRedraw === "function") {
            S.bindResizeAndSidebarRedraw(ctrl, container, flagName);
        }
    }

    function renderMasterGrid(rows, selectedItemId, attempt) {
        var container = document.getElementById("kb-master-grid");
        if (!container) {
            scheduleRetry(state.masterCtrl, function (nextAttempt) {
                renderMasterGrid(rows, selectedItemId, nextAttempt);
            }, attempt);
            return window.dash_clientside ? window.dash_clientside.no_update : "";
        }
        if (typeof window.Tabulator === "undefined") {
            ensureTabulatorLoaded(state.masterCtrl, function () {
                renderMasterGrid(rows, selectedItemId, (attempt || 0) + 1);
            }, attempt);
            return window.dash_clientside ? window.dash_clientside.no_update : "";
        }

        var data = Array.isArray(rows) ? rows : [];

        if (state.masterCtrl.table && state.masterCtrl.table.element === container) {
            if (state.masterCtrl.lastRowsRef === rows) {
                highlightSelectedRow(state.masterCtrl.table, selectedItemId);
                return "";
            }
            state.masterCtrl.lastRowsRef = rows;
            var holder = container.querySelector(".tabulator-tableholder");
            var prevTop = holder ? holder.scrollTop : 0;
            var prevLeft = holder ? holder.scrollLeft : 0;
            state.masterCtrl.table.replaceData(data).then(function () {
                highlightSelectedRow(state.masterCtrl.table, selectedItemId);
                if (holder) {
                    holder.scrollTop = prevTop;
                    holder.scrollLeft = prevLeft;
                }
            });
            return "";
        }

        if (state.masterCtrl.table) {
            try {
                state.masterCtrl.table.destroy();
            } catch (e) {}
            state.masterCtrl.table = null;
            state.masterCtrl.lastRowsRef = null;
        }

        state.masterCtrl.lastRowsRef = rows;
        state.masterCtrl.table = new window.Tabulator(container, {
            data: data,
            layout: "fitColumns",
            height: "100%",
            placeholder: "Không tìm thấy mục tri thức nào khớp bộ lọc.",
            index: "id",
            columns: [
                {
                    title: "Mã",
                    field: "code",
                    width: 96,
                    minWidth: 74,
                    formatter: function (cell) {
                        var val = String(cell.getValue() || "");
                        return createTextEl(val, "kb-cell-mono kb-cell-ellipsis", val);
                    }
                },
                {
                    title: "Tiêu đề",
                    field: "title",
                    minWidth: 110,
                    widthGrow: 3,
                    formatter: function (cell) {
                        var d = cell.getRow().getData() || {};
                        var title = String(d.title || "");
                        var sub = String(d.summary || "");
                        var tip = sub ? (title + " — " + sub) : title;
                        return createTextEl(title, "kb-cell-bold kb-cell-ellipsis", tip);
                    }
                },
                {
                    title: "Tầng",
                    field: "scope_tier",
                    width: 54,
                    minWidth: 50,
                    hozAlign: "center",
                    formatter: function (cell) {
                        var tier = String(cell.getValue() || "PROJECT_LOCAL").toUpperCase();
                        var meta = TIER_META[tier] || { label: tier, cls: "kb-badge-off" };
                        return createPillEl(meta.label, meta.cls, tier);
                    }
                },
                {
                    title: "Danh mục",
                    field: "category_label",
                    width: 88,
                    minWidth: 70,
                    formatter: function (cell) {
                        var val = String(cell.getValue() || "");
                        return createTextEl(val, "kb-cell-soft kb-cell-ellipsis", val);
                    }
                },
                {
                    title: "Dự án",
                    field: "project_code",
                    width: 66,
                    minWidth: 58,
                    hozAlign: "center",
                    formatter: function (cell) {
                        var val = String(cell.getValue() || "");
                        return createPillEl(val, "kb-badge-project", val);
                    }
                },
                {
                    title: "Cảnh báo",
                    field: "pitfall_count",
                    width: 58,
                    minWidth: 54,
                    hozAlign: "center",
                    sorter: "number",
                    formatter: function (cell) {
                        var cnt = Number(cell.getValue() || 0);
                        var d = cell.getRow().getData() || {};
                        var biz = Number(d.business_pitfall_count || 0);
                        var tech = Number(d.tech_pitfall_count || 0);
                        var cls = cnt > 0 ? "kb-badge-warn" : "kb-badge-off";
                        var tip = "Nghiệp vụ: " + biz + " · Kỹ thuật: " + tech;
                        return createPillEl(String(cnt), cls, tip);
                    }
                },
                {
                    title: "Phiên bản",
                    field: "item_version",
                    width: 60,
                    minWidth: 56,
                    hozAlign: "center",
                    sorter: "number",
                    formatter: function (cell) {
                        var ver = Number(cell.getValue() || 1);
                        return createTextEl("v" + ver, "kb-cell-mono", "Phiên bản v" + ver);
                    }
                }
            ]
        });

        state.masterCtrl.table.on("rowClick", function (_e, row) {
            var d = row.getData();
            if (!d || d.id == null) return;
            highlightSelectedRow(state.masterCtrl.table, d.id);
            setDashProp("kb-selected-item-id", { data: d.id });
        });

        state.masterCtrl.table.on("tableBuilt", function () {
            highlightSelectedRow(state.masterCtrl.table, selectedItemId);
        });

        bindSharedRedraw(state.masterCtrl, container, "_kbMasterBound");
        return "";
    }

    function fallbackCopyText(text) {
        try {
            var ta = document.createElement("textarea");
            ta.value = text;
            ta.setAttribute("readonly", "");
            ta.style.position = "fixed";
            ta.style.opacity = "0";
            ta.style.pointerEvents = "none";
            document.body.appendChild(ta);
            ta.select();
            var ok = document.execCommand("copy");
            document.body.removeChild(ta);
            return Boolean(ok);
        } catch (err) {
            return false;
        }
    }

    function setCopyStatusBadge(statusElId, text, isOk) {
        var el = document.getElementById(statusElId);
        if (!el) return;
        el.textContent = text;
        el.className = isOk ? "kb-copy-feedback is-ok" : "kb-copy-feedback is-err";
        if (state.copyTimers[statusElId]) {
            clearTimeout(state.copyTimers[statusElId]);
        }
        state.copyTimers[statusElId] = setTimeout(function () {
            var cur = document.getElementById(statusElId);
            if (cur) {
                cur.textContent = "";
                cur.className = "kb-copy-feedback";
            }
            state.copyTimers[statusElId] = null;
        }, 2200);
    }

    function copyTextFromPre(preId, statusElId) {
        var el = document.getElementById(preId);
        var text = el ? (el.textContent || "") : "";
        if (!text.trim()) {
            setCopyStatusBadge(statusElId, "Không có nội dung để sao chép", false);
            return "";
        }
        if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
            navigator.clipboard.writeText(text).then(function () {
                setCopyStatusBadge(statusElId, "Đã sao chép", true);
            }).catch(function () {
                var ok = fallbackCopyText(text);
                setCopyStatusBadge(statusElId, ok ? "Đã sao chép" : "Không thể sao chép", ok);
            });
        } else {
            var ok = fallbackCopyText(text);
            setCopyStatusBadge(statusElId, ok ? "Đã sao chép" : "Không thể sao chép", ok);
        }
        return "";
    }

    window.ReconAiPlaybook = {
        renderMasterGrid: renderMasterGrid,
        copyTextFromPre: copyTextFromPre
    };

    window.dash_clientside = window.dash_clientside || {};
    window.dash_clientside.kb_playbook = {
        renderMasterGrid: function (rows, selectedItemId) {
            return renderMasterGrid(rows, selectedItemId);
        },
        copyPrompt: function (nClicks) {
            if (!nClicks) {
                return window.dash_clientside ? window.dash_clientside.no_update : "";
            }
            return copyTextFromPre("kb-prompt-output", "kb-copy-prompt-status");
        },
        copyAiPreview: function (nClicks) {
            if (!nClicks) {
                return window.dash_clientside ? window.dash_clientside.no_update : "";
            }
            return copyTextFromPre("kb-ai-preview-code", "kb-copy-ai-status");
        }
    };
})();
