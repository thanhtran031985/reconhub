/**
 * ReconHub - Shared Tabulator DFF (Descriptive Flexfield) Helper (Task 117)
 * Đặt tên 00_tabulator_dff_ext.js để Dash luôn nạp trước batches_tabulator.js,
 * report_models_tabulator.js, report_studio_tabulator.js và templates_tabulator.js.
 */

window.ReconTabulatorDFF = {
    _pickerDocBound: false,

    escapeHtml: function(str) {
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

    /**
     * Đọc bản đồ ẩn/hiện cột mở rộng của người dùng theo từng lưới từ localStorage.
     */
    getVisibilityMap: function(prefix) {
        if (!prefix) return {};
        try {
            var raw = localStorage.getItem("reconhub_dff_vis_" + String(prefix));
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
            localStorage.setItem("reconhub_dff_vis_" + String(prefix), JSON.stringify(visMap || {}));
        } catch (e) {}
    },

    /**
     * Xóa override ẩn/hiện cột mở rộng để quay về default_visible của Form Designer (dùng cho Khôi phục gốc).
     */
    clearVisibilityOverrides: function(prefix) {
        if (!prefix) return;
        try {
            localStorage.removeItem("reconhub_dff_vis_" + String(prefix));
        } catch (e) {}
    },

    /**
     * Lọc danh sách các cột mở rộng đang được bật hiển thị trên bảng theo prefix + default_visible.
     */
    getVisibleExtColumns: function(prefix, allExtCols) {
        if (!Array.isArray(allExtCols) || allExtCols.length === 0) {
            return [];
        }
        var visMap = this.getVisibilityMap(prefix);
        return allExtCols.filter(function(col) {
            if (!col || !col.field) return false;
            var key = String(col.field);
            if (Object.prototype.hasOwnProperty.call(visMap, key)) {
                return !!visMap[key];
            }
            return col.default_visible !== undefined ? !!col.default_visible : true;
        });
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

    /**
     * Đồng bộ layout Saved View với danh sách cột mở rộng đang bật (visibleExtCols) và cột "dff_open" (khi hasDff=true).
     * Loại bỏ các cột ext__* đang bị ẩn (và dff_open nếu truyền hasDff=false).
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

        var filtered = base.filter(function(item) {
            var f = typeof item === "string" ? item : (item && item.field ? String(item.field) : "");
            if (!f) return false;
            if (f.indexOf("ext__") === 0) {
                return !!allowedExt[f];
            }
            if (f === "dff_open" && hasExplicitDffFlag && !showDffOpen) {
                return false;
            }
            return true;
        });

        var existingFields = {};
        filtered.forEach(function(item) {
            var f = typeof item === "string" ? item : String(item.field);
            existingFields[f] = true;
        });

        var extToAdd = [];
        visList.forEach(function(col) {
            if (col && col.field && !existingFields[String(col.field)]) {
                extToAdd.push({ field: String(col.field), width: 140 });
                existingFields[String(col.field)] = true;
            }
        });

        var dffOpenToAdd = [];
        if (showDffOpen && !existingFields["dff_open"]) {
            dffOpenToAdd.push({ field: "dff_open", width: 84 });
            existingFields["dff_open"] = true;
        }

        if (extToAdd.length === 0 && dffOpenToAdd.length === 0) {
            return filtered;
        }

        function getFieldAt(arr, idx) {
            if (idx < 0 || idx >= arr.length) return "";
            var it = arr[idx];
            return typeof it === "string" ? it : (it && it.field ? String(it.field) : "");
        }

        if (extToAdd.length > 0) {
            var extInsertAt = filtered.length;
            if (extInsertAt > 1 && getFieldAt(filtered, extInsertAt - 1) === "actions") {
                extInsertAt -= 1;
            }
            if (extInsertAt > 1 && getFieldAt(filtered, extInsertAt - 1) === "dff_open") {
                extInsertAt -= 1;
            }
            Array.prototype.splice.apply(filtered, [extInsertAt, 0].concat(extToAdd));
        }

        if (dffOpenToAdd.length > 0) {
            var dffInsertAt = filtered.length;
            if (dffInsertAt > 1 && getFieldAt(filtered, dffInsertAt - 1) === "actions") {
                dffInsertAt -= 1;
            }
            Array.prototype.splice.apply(filtered, [dffInsertAt, 0].concat(dffOpenToAdd));
        }

        return filtered;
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
    },

    /**
     * Gắn nút "Cột mở rộng (k/N)" vào #<prefix>-ext-cols-slot trên saved_view_toolbar.
     * Khi người dùng bật/tắt checkbox, cập nhật localStorage + nhãn (k/N) + gọi controller.rebuildExtColumns().
     */
    mountExtColumnPicker: function(controller, prefix, allExtCols) {
        var self = this;
        this._ensurePickerDocListener();
        this.closeExtColumnPicker();

        var slot = document.getElementById(String(prefix) + "-ext-cols-slot");
        if (!slot) return;

        var cols = Array.isArray(allExtCols)
            ? allExtCols.filter(function(c) { return c && c.field; })
            : [];
        if (cols.length === 0) {
            slot.innerHTML = "";
            return;
        }

        function currentCountLabel() {
            var visCount = self.getVisibleExtColumns(prefix, cols).length;
            return "Cột mở rộng (" + visCount + "/" + cols.length + ")";
        }

        function refreshButtonLabel() {
            var lblEl = document.getElementById(String(prefix) + "-ext-cols-label");
            if (lblEl) {
                lblEl.textContent = currentCountLabel();
            }
        }

        var btn = document.createElement("button");
        btn.type = "button";
        btn.id = String(prefix) + "-ext-cols-btn";
        btn.setAttribute("data-dff-ext-picker-btn", String(prefix));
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
            this.escapeHtml(currentCountLabel()) +
            '</span>';

        btn.addEventListener("click", function(e) {
            e.stopPropagation();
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
            menu.style.minWidth = "225px";
            menu.addEventListener("mousedown", function(ev) { ev.stopPropagation(); });
            menu.addEventListener("click", function(ev) { ev.stopPropagation(); });

            var quickBar = document.createElement("div");
            quickBar.style.cssText = "display:flex;align-items:center;justify-content:space-between;gap:6px;padding:4px 8px 2px 8px;";

            var showAllBtn = document.createElement("button");
            showAllBtn.type = "button";
            showAllBtn.setAttribute("data-dff-vis-all", "show");
            showAllBtn.style.cssText = "background:transparent;border:none;padding:2px 4px;font-size:11px;font-weight:600;color:var(--mantine-color-blue-6, #2563EB);cursor:pointer;font-family:inherit;";
            showAllBtn.textContent = "Hiện tất cả";

            var hideAllBtn = document.createElement("button");
            hideAllBtn.type = "button";
            hideAllBtn.setAttribute("data-dff-vis-all", "hide");
            hideAllBtn.style.cssText = "background:transparent;border:none;padding:2px 4px;font-size:11px;font-weight:600;color:var(--ink-soft, #64748B);cursor:pointer;font-family:inherit;";
            hideAllBtn.textContent = "Ẩn tất cả";

            quickBar.appendChild(showAllBtn);
            quickBar.appendChild(hideAllBtn);
            menu.appendChild(quickBar);

            var divider = document.createElement("div");
            divider.className = "tab-floating-menu-divider";
            menu.appendChild(divider);

            var listBox = document.createElement("div");
            listBox.style.cssText = "max-height:260px;overflow-y:auto;display:flex;flex-direction:column;gap:1px;";

            var visSet = {};
            self.getVisibleExtColumns(prefix, cols).forEach(function(vc) {
                visSet[String(vc.field)] = true;
            });

            function notifyController() {
                refreshButtonLabel();
                if (controller && typeof controller.rebuildExtColumns === "function") {
                    controller.rebuildExtColumns();
                }
            }

            cols.forEach(function(col) {
                var fieldKey = String(col.field);
                var rowLbl = document.createElement("label");
                rowLbl.className = "tab-floating-menu-item";
                rowLbl.style.margin = "0";

                var chk = document.createElement("input");
                chk.type = "checkbox";
                chk.checked = !!visSet[fieldKey];
                chk.setAttribute("data-ext-field", fieldKey);
                chk.style.cssText = "margin:0;cursor:pointer;";

                var textSpan = document.createElement("span");
                textSpan.textContent = String(col.label || col.code || fieldKey);

                chk.addEventListener("change", function() {
                    var map = self.getVisibilityMap(prefix);
                    map[fieldKey] = !!chk.checked;
                    self.setVisibilityMap(prefix, map);
                    notifyController();
                });

                rowLbl.appendChild(chk);
                rowLbl.appendChild(textSpan);
                listBox.appendChild(rowLbl);
            });

            showAllBtn.addEventListener("click", function() {
                var map = self.getVisibilityMap(prefix);
                cols.forEach(function(c) { map[String(c.field)] = true; });
                self.setVisibilityMap(prefix, map);
                var inputs = listBox.querySelectorAll("input[type='checkbox']");
                for (var i = 0; i < inputs.length; i++) {
                    inputs[i].checked = true;
                }
                notifyController();
            });

            hideAllBtn.addEventListener("click", function() {
                var map = self.getVisibilityMap(prefix);
                cols.forEach(function(c) { map[String(c.field)] = false; });
                self.setVisibilityMap(prefix, map);
                var inputs = listBox.querySelectorAll("input[type='checkbox']");
                for (var i = 0; i < inputs.length; i++) {
                    inputs[i].checked = false;
                }
                notifyController();
            });

            menu.appendChild(listBox);
            document.body.appendChild(menu);

            var rect = btn.getBoundingClientRect();
            var menuRect = menu.getBoundingClientRect();
            var top = rect.bottom + 4;
            var left = rect.left;
            if (top + menuRect.height > window.innerHeight - 8) {
                top = Math.max(8, rect.top - menuRect.height - 4);
            }
            if (left + menuRect.width > window.innerWidth - 8) {
                left = Math.max(8, window.innerWidth - menuRect.width - 8);
            }
            menu.style.top = top + "px";
            menu.style.left = left + "px";
        });

        slot.innerHTML = "";
        slot.appendChild(btn);
    },

    /**
     * Giữ tương thích ngược cho các lời gọi cũ (không dùng trong cột Thao tác mới).
     */
    dffActionButtonHtml: function(globalControllerExpr, rowId, hasDff) {
        if (!hasDff || rowId === undefined || rowId === null || rowId === "") {
            return "";
        }
        var safeId = this.escapeHtml(rowId);
        return '<button type="button" class="tab-icon-btn tab-action-icon-btn" data-dff-row-id="' + safeId + '" ' +
            'title="Nhập / xem thông tin mở rộng" aria-label="Nhập / xem thông tin mở rộng" ' +
            'onclick="event.stopPropagation(); ' + globalControllerExpr + '.triggerRowAction(\'dff\', this.getAttribute(\'data-dff-row-id\'))">' +
            this._slidersSvg(14) + '</button>';
    },

    dffMenuItem: function(hasDff) {
        if (!hasDff) {
            return null;
        }
        return {
            action: "dff",
            label: "Thông tin mở rộng",
            icon: this._slidersSvg(14)
        };
    }
};
