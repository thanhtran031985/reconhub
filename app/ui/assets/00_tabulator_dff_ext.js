/**
 * ReconHub - Shared Column Visibility Picker ('Ẩn/hiện cột (k/N)') & DFF Helper (Task 117 & 119)
 * Đặt tên 00_tabulator_dff_ext.js để Dash luôn nạp trước mọi controller bảng
 * (batches, templates, report_models, report_studio, viewer, report_runs_views).
 *
 * Quy tắc bắt buộc cho mọi màn hình hiện tại và tương lai:
 * 1. Nút 'Ẩn/hiện cột (k/N)' luôn cho phép bật/tắt cả cột chuẩn trong bảng và cột mở rộng (ext__*).
 * 2. Nhóm 'Cột trong bảng' luôn hiển thị & sắp xếp TRƯỚC nhóm 'Cột mở rộng' cả trong menu và trên bảng.
 * 3. Cột 'Mở rộng' (dff_open) và 'Thao tác' (actions) giữ cố định; giữ tối thiểu 1 cột dữ liệu hiển thị.
 */

window.ReconTabulatorDFF = {
    _pickerDocBound: false,
    _registry: {},

    escapeHtml: function(str) {
        if (window.ReconTabulatorShared && window.ReconTabulatorShared.escapeHtml) {
            return window.ReconTabulatorShared.escapeHtml(str);
        }
        return String(str == null ? "" : str)
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#39;");
    },

    _slidersSvg: function(size) {
        var s = size || 14;
        return '<svg xmlns="http://www.w3.org/2000/svg" width="' + s + '" height="' + s + '" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
            '<line x1="4" x2="21" y1="6" y2="6"/><line x1="4" x2="21" y1="12" y2="12"/><line x1="4" x2="21" y1="18" y2="18"/>' +
            '<circle cx="9" cy="6" r="2"/><circle cx="15" cy="12" r="2"/><circle cx="10" cy="18" r="2"/>' +
            '</svg>';
    },

    _columnsSvg: function(size) {
        var s = size || 14;
        return '<svg xmlns="http://www.w3.org/2000/svg" width="' + s + '" height="' + s + '" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
            '<rect width="18" height="18" x="3" y="3" rx="2"/><path d="M9 3v18"/><path d="M15 3v18"/>' +
            '</svg>';
    },

    _defaultHeaderFilter: function(placeholder) {
        return function(cell, onRendered, success) {
            var input = document.createElement("input");
            input.type = "text";
            input.placeholder = placeholder || "Lọc...";
            input.className = "tab-fluent-filter-input";
            input.addEventListener("mousedown", function(e) { e.stopPropagation(); });
            input.addEventListener("click", function(e) { e.stopPropagation(); });
            input.addEventListener("keydown", function(e) { e.stopPropagation(); });
            input.addEventListener("input", function() {
                success(input.value);
            });
            return input;
        };
    },

    _storageKey: function(prefix) {
        return "reconhub_col_vis_" + String(prefix);
    },

    _legacyStorageKey: function(prefix) {
        return "reconhub_dff_vis_" + String(prefix);
    },

    /**
     * Đọc bản đồ ẩn/hiện cột của người dùng theo từng lưới từ localStorage
     * (tự động đọc tương thích ngược khóa cũ reconhub_dff_vis_<prefix>).
     */
    getVisibilityMap: function(prefix) {
        if (!prefix) return {};
        try {
            var raw = localStorage.getItem(this._storageKey(prefix));
            if (!raw) {
                raw = localStorage.getItem(this._legacyStorageKey(prefix));
            }
            if (!raw) return {};
            var parsed = JSON.parse(raw);
            if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
                return parsed;
            }
        } catch (e) {}
        return {};
    },

    setVisibilityMap: function(prefix, visMap) {
        if (!prefix) return;
        try {
            localStorage.setItem(this._storageKey(prefix), JSON.stringify(visMap || {}));
        } catch (e) {}
    },

    /**
     * Xóa override ẩn/hiện cột để quay về mặc định ban đầu (dùng cho nút Khôi phục gốc).
     */
    clearVisibilityOverrides: function(prefix) {
        if (!prefix) return;
        try {
            localStorage.removeItem(this._storageKey(prefix));
            localStorage.removeItem(this._legacyStorageKey(prefix));
        } catch (e) {}
    },

    _normalizeBaseCols: function(baseCols) {
        if (!Array.isArray(baseCols)) return [];
        var seen = {};
        var out = [];
        baseCols.forEach(function(col) {
            if (!col || !col.field) return;
            var f = String(col.field);
            if (f === "actions" || f === "dff_open" || seen[f]) return;
            seen[f] = true;
            out.push({
                field: f,
                label: String(col.label || col.title || col.code || f),
                width: col.width !== undefined ? col.width : null,
                default_visible: col.default_visible !== undefined ? !!col.default_visible : true,
                locked: !!col.locked,
                group: "base"
            });
        });
        return out;
    },

    _normalizeExtCols: function(allExtCols) {
        if (!Array.isArray(allExtCols)) return [];
        var seen = {};
        var out = [];
        allExtCols.forEach(function(col) {
            if (!col || !col.field) return;
            var f = String(col.field);
            if (seen[f]) return;
            seen[f] = true;
            out.push({
                code: col.code,
                field: f,
                label: String(col.label || col.code || f),
                data_type: col.data_type || "TEXT",
                width: col.width || 140,
                default_visible: col.default_visible !== undefined ? !!col.default_visible : true,
                locked: false,
                group: "ext"
            });
        });
        return out;
    },

    /**
     * Lọc danh sách các cột chuẩn trong bảng đang hiển thị (bảo vệ cột locked & tối thiểu 1 cột).
     */
    getVisibleBaseColumns: function(prefix, baseCols) {
        var norm = this._normalizeBaseCols(baseCols);
        if (norm.length === 0) return [];
        var visMap = this.getVisibilityMap(prefix);
        var visible = norm.filter(function(col) {
            if (col.locked) return true;
            if (Object.prototype.hasOwnProperty.call(visMap, col.field)) {
                return !!visMap[col.field];
            }
            return col.default_visible;
        });
        return visible;
    },

    /**
     * Lọc danh sách các cột mở rộng đang được bật hiển thị trên bảng theo prefix + default_visible.
     */
    getVisibleExtColumns: function(prefix, allExtCols) {
        var norm = this._normalizeExtCols(allExtCols);
        if (norm.length === 0) return [];
        var visMap = this.getVisibilityMap(prefix);
        return norm.filter(function(col) {
            if (Object.prototype.hasOwnProperty.call(visMap, col.field)) {
                return !!visMap[col.field];
            }
            return col.default_visible;
        });
    },

    /**
     * Phân giải cặp { base: [...], ext: [...] } đảm bảo nếu có cột chuẩn mà người dùng tắt hết sạch
     * thì vẫn giữ lại ít nhất cột chuẩn đầu tiên để bảng không rơi vào trạng thái 0 cột.
     */
    resolveAllVisibleColumns: function(prefix, baseCols, allExtCols) {
        var normBase = this._normalizeBaseCols(baseCols);
        var visBase = this.getVisibleBaseColumns(prefix, normBase);
        var visExt = this.getVisibleExtColumns(prefix, allExtCols);
        if (normBase.length > 0 && visBase.length === 0 && visExt.length === 0) {
            visBase = [normBase[0]];
        }
        return { base: visBase, ext: visExt };
    },

    /**
     * Chuyển danh sách [{code, field, label, data_type, default_visible}] thành các cột Tabulator an toàn (chống XSS).
     */
    buildExtColumnDefs: function(extCols, createHeaderInputFilter) {
        if (!Array.isArray(extCols) || extCols.length === 0) {
            return [];
        }
        var self = this;
        var filterFn = typeof createHeaderInputFilter === "function"
            ? createHeaderInputFilter
            : function(ph) { return self._defaultHeaderFilter(ph); };

        return extCols
            .filter(function(col) { return col && col.field; })
            .map(function(col) {
                var dtype = String(col.data_type || "TEXT").toUpperCase();
                var align = dtype === "NUMBER" ? "right" : ((dtype === "DATE" || dtype === "BOOL") ? "center" : "left");
                return {
                    title: self.escapeHtml(col.label || col.code || col.field),
                    field: String(col.field),
                    width: 140,
                    minWidth: 80,
                    hozAlign: align,
                    headerHozAlign: "center",
                    headerFilter: filterFn("Lọc..."),
                    headerSort: true,
                    formatter: function(cell) {
                        var val = cell.getValue();
                        if (val === undefined || val === null || String(val).trim() === "") {
                            return '<span class="tab-cell-muted">—</span>';
                        }
                        return '<span>' + self.escapeHtml(val) + '</span>';
                    }
                };
            });
    },

    /**
     * Cột độc lập "Mở rộng" (field: "dff_open") để mở Modal nhập/xem toàn bộ trường DFF của dòng.
     * Tuyệt đối không đặt chung vào cột Thao tác hay menu ba chấm.
     */
    buildDffOpenColumnDef: function(globalControllerExpr) {
        var self = this;
        return {
            title: "Mở rộng",
            field: "dff_open",
            width: 84,
            minWidth: 72,
            hozAlign: "center",
            headerHozAlign: "center",
            headerSort: false,
            resizable: false,
            formatter: function(cell) {
                var data = (cell && typeof cell.getData === "function" ? cell.getData() : null) || {};
                if (!data.has_dff) {
                    return '<span class="tab-cell-muted">—</span>';
                }
                var rowId = (data.dff_record_id !== undefined && data.dff_record_id !== null && data.dff_record_id !== "")
                    ? data.dff_record_id
                    : ((data.id !== undefined && data.id !== null && data.id !== "")
                        ? data.id
                        : (data.action_index || data.code || ""));
                if (rowId === undefined || rowId === null || rowId === "") {
                    return '<span class="tab-cell-muted">—</span>';
                }
                var safeId = self.escapeHtml(rowId);
                return '<div class="tab-actions-group" style="justify-content:center">' +
                    '<button type="button" class="tab-icon-btn tab-action-icon-btn" data-dff-open-btn="1" data-dff-row-id="' + safeId + '" ' +
                    'title="Nhập / xem thông tin mở rộng" aria-label="Nhập / xem thông tin mở rộng" ' +
                    'onclick="event.stopPropagation(); ' + globalControllerExpr + '.triggerRowAction(\'dff\', this.getAttribute(\'data-dff-row-id\'))">' +
                    self._slidersSvg(14) +
                    '</button></div>';
            }
        };
    },

    _reconcileZoneOrder: function(rawFieldsInZone, canonicalCols, visibleCols, widthByField, defaultWidth) {
        var visSet = {};
        var canonicalWidth = {};
        (canonicalCols || []).forEach(function(c) {
            if (c && c.field) {
                canonicalWidth[String(c.field)] = c.width !== undefined ? c.width : defaultWidth;
            }
        });
        (visibleCols || []).forEach(function(c) {
            if (c && c.field) {
                visSet[String(c.field)] = true;
            }
        });

        var ordered = [];
        var inOrdered = {};
        (rawFieldsInZone || []).forEach(function(f) {
            if (visSet[f] && !inOrdered[f]) {
                ordered.push(f);
                inOrdered[f] = true;
            }
        });

        var canonList = (canonicalCols && canonicalCols.length > 0) ? canonicalCols : (visibleCols || []);
        for (var i = 0; i < canonList.length; i++) {
            var f = canonList[i] && canonList[i].field ? String(canonList[i].field) : "";
            if (!f || !visSet[f] || inOrdered[f]) continue;
            var insertIdx = 0;
            for (var p = i - 1; p >= 0; p--) {
                var prevF = canonList[p] && canonList[p].field ? String(canonList[p].field) : "";
                var foundAt = prevF ? ordered.indexOf(prevF) : -1;
                if (foundAt !== -1) {
                    insertIdx = foundAt + 1;
                    break;
                }
            }
            ordered.splice(insertIdx, 0, f);
            inOrdered[f] = true;
        }

        return ordered.map(function(f) {
            var w = Object.prototype.hasOwnProperty.call(widthByField, f)
                ? widthByField[f]
                : (Object.prototype.hasOwnProperty.call(canonicalWidth, f) ? canonicalWidth[f] : defaultWidth);
            return { field: f, width: w };
        });
    },

    /**
     * Hợp nhất layout 4 vùng cố định thứ tự:
     * [Thao tác trái] -> [Cột chuẩn trong bảng đang bật] -> [Cột mở rộng ext__* đang bật] -> [Mở rộng / Thao tác phải].
     * Đảm bảo cột chuẩn trong bảng LUÔN hiện trước cột mở rộng kể cả khi ẩn rồi bật lại.
     */
    mergeLayoutWithAllColumns: function(rawLayout, allBaseCols, visibleBaseCols, visibleExtCols, opts) {
        var options = opts || {};
        var actionsPos = options.actionsPosition || "left";
        var actionsWidth = options.actionsWidth || 110;
        var showDffOpen = !!options.hasDff;

        var normAllBase = this._normalizeBaseCols(allBaseCols);
        var normVisBase = this._normalizeBaseCols(visibleBaseCols);
        var normVisExt = this._normalizeExtCols(visibleExtCols);
        if (normAllBase.length > 0 && normVisBase.length === 0 && normVisExt.length === 0) {
            normVisBase = [normAllBase[0]];
        }

        var baseFieldSet = {};
        normAllBase.forEach(function(c) { baseFieldSet[c.field] = true; });
        normVisBase.forEach(function(c) { baseFieldSet[c.field] = true; });

        var widthByField = {};
        var rawBaseOrder = [];
        var rawExtOrder = [];
        (Array.isArray(rawLayout) ? rawLayout : []).forEach(function(it) {
            var f = typeof it === "string" ? it : (it && it.field ? String(it.field) : "");
            if (!f) return;
            var w = (typeof it === "object" && it && it.width !== undefined) ? it.width : undefined;
            if (w !== undefined) {
                widthByField[f] = w;
            }
            if (f === "actions" || f === "dff_open") return;
            if (f.indexOf("ext__") === 0 && !baseFieldSet[f]) {
                rawExtOrder.push(f);
            } else if (baseFieldSet[f]) {
                rawBaseOrder.push(f);
            }
        });

        var zoneBase = this._reconcileZoneOrder(rawBaseOrder, normAllBase, normVisBase, widthByField, null);
        var zoneExt = this._reconcileZoneOrder(rawExtOrder, normVisExt, normVisExt, widthByField, 140);

        var out = [];
        if (actionsPos === "left") {
            out.push({ field: "actions", width: actionsWidth });
        }
        out = out.concat(zoneBase);
        out = out.concat(zoneExt);
        if (showDffOpen) {
            out.push({ field: "dff_open", width: 84 });
        }
        if (actionsPos === "right") {
            out.push({ field: "actions", width: actionsWidth });
        }
        return out;
    },

    /**
     * Helper DRY dựng baseColumnDefs cho mọi controller Tabulator:
     * Lọc coreColumnDefs theo cột chuẩn đang bật -> nối cột mở rộng đang bật -> cột Mở rộng (dff_open) -> Thao tác phải (nếu có).
     */
    buildVisibleColumnDefs: function(storagePrefix, coreColumnDefs, pickerBaseCols, allExtCols, opts) {
        var options = opts || {};
        var coreList = Array.isArray(coreColumnDefs) ? coreColumnDefs : [];
        var resolved = this.resolveAllVisibleColumns(storagePrefix, pickerBaseCols, allExtCols);
        var visBaseSet = {};
        resolved.base.forEach(function(c) { visBaseSet[c.field] = true; });
        var cols = coreList.filter(function(c) {
            return c && (c.field === "actions" || !!visBaseSet[c.field]);
        });
        if (resolved.ext.length > 0) {
            cols = cols.concat(this.buildExtColumnDefs(resolved.ext, options.filterFn));
        }
        if (options.hasDff && options.globalControllerExpr) {
            cols.push(this.buildDffOpenColumnDef(options.globalControllerExpr));
        }
        if (options.trailingActionDef) {
            cols.push(options.trailingActionDef);
        }
        return cols;
    },

    /**
     * Helper DRY hợp nhất layout cho controller Tabulator theo đúng ưu tiên: cột chuẩn trước, cột mở rộng sau.
     */
    mergeControllerLayout: function(storagePrefix, rawLayout, pickerBaseCols, allExtCols, opts) {
        var resolved = this.resolveAllVisibleColumns(storagePrefix, pickerBaseCols, allExtCols);
        return this.mergeLayoutWithAllColumns(rawLayout, pickerBaseCols, resolved.base, resolved.ext, opts);
    },

    /**
     * Hàm tương thích ngược cho layout chỉ truyền visibleExtCols.
     */
    mergeSavedLayoutWithExt: function(layoutList, visibleExtCols, hasDff) {
        var base = Array.isArray(layoutList) ? layoutList.slice() : [];
        var visList = Array.isArray(visibleExtCols) ? visibleExtCols : [];
        var hasExplicitDffFlag = arguments.length >= 3;
        var showDffOpen = hasExplicitDffFlag ? !!hasDff : false;

        var allowedExt = {};
        visList.forEach(function(col) {
            if (col && col.field) {
                allowedExt[String(col.field)] = true;
            }
        });

        var stdItems = [];
        var extItems = [];
        var leftActions = null;
        var rightActions = null;

        base.forEach(function(item, idx) {
            var f = typeof item === "string" ? item : (item && item.field ? String(item.field) : "");
            if (!f || f === "dff_open") return;
            var normItem = typeof item === "string" ? { field: f, width: null } : item;
            if (f === "actions") {
                if (idx === 0) leftActions = normItem;
                else rightActions = normItem;
                return;
            }
            if (f.indexOf("ext__") === 0) {
                if (allowedExt[f]) extItems.push(normItem);
                return;
            }
            stdItems.push(normItem);
        });

        var existingExt = {};
        extItems.forEach(function(it) { existingExt[it.field] = true; });
        visList.forEach(function(col) {
            if (col && col.field && !existingExt[String(col.field)]) {
                extItems.push({ field: String(col.field), width: 140 });
                existingExt[String(col.field)] = true;
            }
        });

        var result = [];
        if (leftActions) result.push(leftActions);
        result = result.concat(stdItems);
        result = result.concat(extItems);
        if (showDffOpen) result.push({ field: "dff_open", width: 84 });
        if (rightActions) result.push(rightActions);
        return result;
    },

    closeExtColumnPicker: function() {
        var existing = document.getElementById("rh-dff-ext-col-picker-menu");
        if (existing && existing.parentNode) {
            existing.parentNode.removeChild(existing);
        }
    },

    _ensurePickerDocListener: function() {
        if (this._pickerDocBound) return;
        this._pickerDocBound = true;
        var self = this;
        document.addEventListener("click", function(e) {
            var menu = document.getElementById("rh-dff-ext-col-picker-menu");
            if (!menu) return;
            var target = e.target;
            if (target && target.closest) {
                if (target.closest("#rh-dff-ext-col-picker-menu") || target.closest("[data-dff-ext-picker-btn]")) {
                    return;
                }
            }
            self.closeExtColumnPicker();
        });
        document.addEventListener("keydown", function(e) {
            if (e.key === "Escape") {
                self.closeExtColumnPicker();
            }
        });
    },

    refreshColumnPickerLabel: function(prefix) {
        var reg = this._registry[String(prefix)];
        if (!reg) return;
        var lblEl = document.getElementById(String(prefix) + "-ext-cols-label");
        if (!lblEl) return;
        var storePfx = reg.storagePrefix || String(prefix);
        var resolved = this.resolveAllVisibleColumns(storePfx, reg.baseCols, reg.extCols);
        var visCount = resolved.base.length + resolved.ext.length;
        var totalCount = reg.baseCols.length + reg.extCols.length;
        lblEl.textContent = "Ẩn/hiện cột (" + visCount + "/" + totalCount + ")";
    },

    /**
     * Gắn nút "Ẩn/hiện cột (k/N)" vào #<prefix>-ext-cols-slot trên saved_view_toolbar.
     * Nhóm 'Cột trong bảng' luôn hiển thị ở trên cùng, nhóm 'Cột mở rộng' (nếu có) hiển thị phía dưới.
     */
    mountColumnPicker: function(controller, prefix, baseCols, allExtCols, opts) {
        var self = this;
        var options = opts || {};
        var storePrefix = options.storagePrefix ? String(options.storagePrefix) : String(prefix);
        this._ensurePickerDocListener();
        this.closeExtColumnPicker();

        var slot = document.getElementById(String(prefix) + "-ext-cols-slot");
        if (!slot) return;

        var normBase = this._normalizeBaseCols(baseCols);
        var baseSet = {};
        normBase.forEach(function(c) { baseSet[c.field] = true; });
        var normExt = this._normalizeExtCols(allExtCols).filter(function(c) {
            return !baseSet[c.field];
        });
        var totalCount = normBase.length + normExt.length;

        this._registry[String(prefix)] = {
            baseCols: normBase,
            extCols: normExt,
            storagePrefix: storePrefix,
            controller: controller
        };

        if (totalCount === 0) {
            slot.innerHTML = "";
            return;
        }

        var isIconOnly = !!(options.iconOnly || slot.getAttribute("data-icon-only") === "1");

        function currentCountLabel() {
            var resolved = self.resolveAllVisibleColumns(storePrefix, normBase, normExt);
            var visCount = resolved.base.length + resolved.ext.length;
            return "Ẩn/hiện cột (" + visCount + "/" + totalCount + ")";
        }

        function syncTooltipLabel(labelText) {
            if (!isIconOnly) return;
            if (window.dash_clientside && typeof window.dash_clientside.set_props === "function") {
                try {
                    window.dash_clientside.set_props(String(prefix) + "-ext-cols-tooltip", { label: labelText });
                } catch (_err) {}
            }
        }

        function refreshButtonLabel() {
            var labelText = currentCountLabel();
            var lblEl = document.getElementById(String(prefix) + "-ext-cols-label");
            if (lblEl) {
                lblEl.textContent = labelText;
            }
            var btnEl = document.getElementById(String(prefix) + "-ext-cols-btn");
            if (btnEl) {
                btnEl.setAttribute("aria-label", labelText);
                btnEl.setAttribute("data-col-label", labelText);
            }
            syncTooltipLabel(labelText);
        }

        var initialLabel = currentCountLabel();
        var btn = document.createElement("button");
        btn.type = "button";
        btn.id = String(prefix) + "-ext-cols-btn";
        btn.setAttribute("data-dff-ext-picker-btn", String(prefix));
        btn.setAttribute("aria-label", initialLabel);
        btn.setAttribute("data-col-label", initialLabel);
        if (isIconOnly) {
            btn.className = "rh-sv-icon-col-btn";
            btn.innerHTML = this._columnsSvg(18);
            syncTooltipLabel(initialLabel);
        } else {
            btn.className = "rh-hover-border-btn";
            btn.style.cssText = [
                "height:28px",
                "padding:0 10px",
                "font-size:12px",
                "font-weight:500",
                "font-family:inherit",
                "display:inline-flex",
                "align-items:center",
                "gap:6px",
                "border-radius:4px",
                "border:1px solid color-mix(in srgb, var(--mantine-color-default-border) 65%, transparent)",
                "background:var(--mantine-color-body, #FFFFFF)",
                "color:var(--mantine-color-text, inherit)",
                "cursor:pointer"
            ].join(";");
            btn.innerHTML = this._columnsSvg(14) +
                '<span id="' + this.escapeHtml(String(prefix) + "-ext-cols-label") + '">' +
                this.escapeHtml(initialLabel) +
                '</span>';
        }

        btn.addEventListener("click", function(e) {
            e.stopPropagation();
            if (window.ReconTabulatorShared && typeof window.ReconTabulatorShared.closeViewPickerMenu === "function") {
                window.ReconTabulatorShared.closeViewPickerMenu();
            }
            var existing = document.getElementById("rh-dff-ext-col-picker-menu");
            if (existing && existing.getAttribute("data-prefix") === String(prefix)) {
                self.closeExtColumnPicker();
                return;
            }
            self.closeExtColumnPicker();

            var menu = document.createElement("div");
            menu.id = "rh-dff-ext-col-picker-menu";
            menu.className = "tab-floating-menu";
            menu.setAttribute("data-prefix", String(prefix));
            menu.style.cssText = [
                "position:fixed",
                "z-index:9999",
                "min-width:240px",
                "background:var(--mantine-color-body, #FFFFFF)",
                "border:1px solid var(--mantine-color-default-border, #E2E8F0)",
                "border-radius:6px",
                "box-shadow:0 4px 16px rgba(15, 23, 42, 0.16)",
                "padding:4px",
                "display:flex",
                "flex-direction:column",
                "gap:1px"
            ].join(";");
            menu.addEventListener("mousedown", function(ev) { ev.stopPropagation(); });
            menu.addEventListener("click", function(ev) { ev.stopPropagation(); });

            var quickBar = document.createElement("div");
            quickBar.style.cssText = "display:flex;align-items:center;justify-content:space-between;gap:6px;padding:4px 8px 2px 8px;";

            var showAllBtn = document.createElement("button");
            showAllBtn.type = "button";
            showAllBtn.setAttribute("data-dff-vis-all", "show");
            showAllBtn.style.cssText = "background:transparent;border:none;padding:2px 4px;font-size:11px;font-weight:600;color:var(--mantine-color-blue-6, #2563EB);cursor:pointer;font-family:inherit;";
            showAllBtn.textContent = "Hiện tất cả";

            var defaultBtn = document.createElement("button");
            defaultBtn.type = "button";
            defaultBtn.setAttribute("data-dff-vis-all", "default");
            defaultBtn.style.cssText = "background:transparent;border:none;padding:2px 4px;font-size:11px;font-weight:600;color:var(--mantine-color-teal-6, #0CA678);cursor:pointer;font-family:inherit;";
            defaultBtn.textContent = "Mặc định";

            var hideOptBtn = document.createElement("button");
            hideOptBtn.type = "button";
            hideOptBtn.setAttribute("data-dff-vis-all", "hide");
            hideOptBtn.style.cssText = "background:transparent;border:none;padding:2px 4px;font-size:11px;font-weight:600;color:var(--ink-soft, #64748B);cursor:pointer;font-family:inherit;";
            hideOptBtn.textContent = normBase.length > 0 ? "Ẩn cột phụ" : "Ẩn tất cả";

            quickBar.appendChild(showAllBtn);
            quickBar.appendChild(defaultBtn);
            quickBar.appendChild(hideOptBtn);
            menu.appendChild(quickBar);

            var divider = document.createElement("div");
            divider.className = "tab-floating-menu-divider";
            menu.appendChild(divider);

            var listBox = document.createElement("div");
            listBox.style.cssText = "max-height:280px;overflow-y:auto;display:flex;flex-direction:column;gap:1px;";

            function getCurrentVisSet() {
                var resolved = self.resolveAllVisibleColumns(storePrefix, normBase, normExt);
                var vs = {};
                resolved.base.forEach(function(vc) { vs[vc.field] = true; });
                resolved.ext.forEach(function(vc) { vs[vc.field] = true; });
                return vs;
            }

            function syncCheckboxesFromState() {
                var vs = getCurrentVisSet();
                var checkedCount = Object.keys(vs).length;
                var inputs = listBox.querySelectorAll("input[type='checkbox']");
                for (var i = 0; i < inputs.length; i++) {
                    var fk = inputs[i].getAttribute("data-col-field") || "";
                    var isLocked = inputs[i].getAttribute("data-col-locked") === "1";
                    var isChecked = !!vs[fk];
                    inputs[i].checked = isChecked;
                    inputs[i].disabled = isLocked || (normBase.length > 0 && checkedCount <= 1 && isChecked);
                }
            }

            function notifyController() {
                syncCheckboxesFromState();
                refreshButtonLabel();
                if (controller) {
                    if (typeof controller.rebuildColumns === "function") {
                        controller.rebuildColumns();
                    } else if (typeof controller.rebuildExtColumns === "function") {
                        controller.rebuildExtColumns();
                    }
                }
            }

            function appendSectionHeader(titleText) {
                var hdr = document.createElement("div");
                hdr.style.cssText = "padding:4px 10px 2px 10px;font-size:11px;font-weight:700;color:var(--ink-soft, #64748B);user-select:none;";
                hdr.textContent = titleText;
                listBox.appendChild(hdr);
            }

            function appendColRow(col, isExt) {
                var fieldKey = String(col.field);
                var rowLbl = document.createElement("label");
                rowLbl.className = "tab-floating-menu-item";
                rowLbl.style.margin = "0";

                var chk = document.createElement("input");
                chk.type = "checkbox";
                chk.setAttribute("data-col-field", fieldKey);
                if (isExt) {
                    chk.setAttribute("data-ext-field", fieldKey);
                }
                if (col.locked) {
                    chk.setAttribute("data-col-locked", "1");
                }
                chk.style.cssText = "margin:0;cursor:pointer;";

                var textSpan = document.createElement("span");
                textSpan.textContent = String(col.label || fieldKey);

                chk.addEventListener("change", function() {
                    var currentVs = getCurrentVisSet();
                    if (!chk.checked && normBase.length > 0 && Object.keys(currentVs).length <= 1 && currentVs[fieldKey]) {
                        chk.checked = true;
                        return;
                    }
                    var nextMap = {};
                    normBase.forEach(function(bc) {
                        nextMap[bc.field] = bc.field === fieldKey ? !!chk.checked : !!currentVs[bc.field];
                        if (bc.locked) nextMap[bc.field] = true;
                    });
                    normExt.forEach(function(ec) {
                        nextMap[ec.field] = ec.field === fieldKey ? !!chk.checked : !!currentVs[ec.field];
                    });
                    self.setVisibilityMap(storePrefix, nextMap);
                    notifyController();
                });

                rowLbl.appendChild(chk);
                rowLbl.appendChild(textSpan);
                listBox.appendChild(rowLbl);
            }

            if (normBase.length > 0) {
                appendSectionHeader("Cột trong bảng");
                normBase.forEach(function(col) { appendColRow(col, false); });
            }

            if (normExt.length > 0) {
                if (normBase.length > 0) {
                    var secDiv = document.createElement("div");
                    secDiv.className = "tab-floating-menu-divider";
                    listBox.appendChild(secDiv);
                }
                appendSectionHeader("Cột mở rộng");
                normExt.forEach(function(col) { appendColRow(col, true); });
            }

            syncCheckboxesFromState();

            showAllBtn.addEventListener("click", function() {
                var map = {};
                normBase.forEach(function(c) { map[c.field] = true; });
                normExt.forEach(function(c) { map[c.field] = true; });
                self.setVisibilityMap(storePrefix, map);
                notifyController();
            });

            defaultBtn.addEventListener("click", function() {
                self.clearVisibilityOverrides(storePrefix);
                notifyController();
            });

            hideOptBtn.addEventListener("click", function() {
                var map = {};
                if (normBase.length > 0) {
                    var hasAnyLocked = normBase.some(function(c) { return !!c.locked; });
                    normBase.forEach(function(c, idx) {
                        map[c.field] = hasAnyLocked ? !!c.locked : (idx === 0);
                    });
                }
                normExt.forEach(function(c) { map[c.field] = false; });
                self.setVisibilityMap(storePrefix, map);
                notifyController();
            });

            menu.appendChild(listBox);
            document.body.appendChild(menu);
            if (window.ReconTabulatorShared && window.ReconTabulatorShared.positionFloatingMenu) {
                window.ReconTabulatorShared.positionFloatingMenu(menu, btn);
            } else {
                var rect = btn.getBoundingClientRect();
                menu.style.top = (rect.bottom + 4) + "px";
                menu.style.left = rect.left + "px";
            }
        });

        slot.innerHTML = "";
        slot.appendChild(btn);
    },

    /**
     * Alias tương thích ngược: tự động lấy controller.pickerBaseCols nếu có.
     */
    mountExtColumnPicker: function(controller, prefix, allExtCols) {
        var baseCols = (controller && Array.isArray(controller.pickerBaseCols))
            ? controller.pickerBaseCols
            : [];
        return this.mountColumnPicker(controller, prefix, baseCols, allExtCols);
    }
};
