/**
 * ReconHub - Tabulator Controller cho Report Studio Center (/report-studio)
 * Phong cách Fluent Compact + Oracle APEX Interactive Grid (task 110).
 * Theo đúng mẫu app/ui/assets/templates_tabulator.js (ids prefix "rs-").
 */

window.reportStudioTabulator = {
    table: null,
    storageKey: "reconhub_report_studio_views",
    dffPrefix: "rs",
    coreColumnDefs: null,
    baseColumnDefs: null,
    activeViewId: null,
    resizeObserver: null,
    isAdmin: false,
    modelOptions: [],
    allExtCols: [],
    extColumns: [],
    hasDff: false,
    _headerFilterFn: null,
    _container: null,
    _docClickBound: false,

    escapeHtml: function(str) {
        return String(str == null ? "" : str)
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#39;");
    },

    _getBaseDefaultLayout: function() {
        return [
            { field: "actions", width: 110 },
            { field: "code", width: 155 },
            { field: "name", width: null },
            { field: "model_code", width: 150 },
            { field: "version_label", width: 90 },
            { field: "visual_count", width: 80 },
            { field: "status", width: 130 }
        ];
    },

    getDefaultLayout: function() {
        var base = this._getBaseDefaultLayout();
        if (window.ReconTabulatorDFF) {
            var visCols = window.ReconTabulatorDFF.getVisibleExtColumns(this.dffPrefix, this.allExtCols);
            return window.ReconTabulatorDFF.mergeSavedLayoutWithExt(base, visCols, this.hasDff);
        }
        return base;
    },

    _syncBaseColumnDefs: function() {
        var cols = Array.isArray(this.coreColumnDefs) ? this.coreColumnDefs.slice() : [];
        var dffHelper = window.ReconTabulatorDFF || null;
        if (dffHelper) {
            var visCols = dffHelper.getVisibleExtColumns(this.dffPrefix, this.allExtCols);
            if (visCols.length > 0) {
                cols = cols.concat(dffHelper.buildExtColumnDefs(visCols, this._headerFilterFn));
            }
            if (this.hasDff) {
                cols.push(dffHelper.buildDffOpenColumnDef("window.reportStudioTabulator"));
            }
        }
        this.baseColumnDefs = cols;
    },

    rebuildExtColumns: function() {
        if (!this.table) return;
        this._syncBaseColumnDefs();
        var currentLayout = this.getCurrentColumnLayout() || this._getBaseDefaultLayout();
        if (window.ReconTabulatorDFF) {
            var visCols = window.ReconTabulatorDFF.getVisibleExtColumns(this.dffPrefix, this.allExtCols);
            currentLayout = window.ReconTabulatorDFF.mergeSavedLayoutWithExt(currentLayout, visCols, this.hasDff);
        }
        this.applyLayoutDirectly(currentLayout);
    },

    closeFloatingMenu: function() {
        var existing = document.getElementById("rs-floating-action-menu");
        if (existing && existing.parentNode) {
            existing.parentNode.removeChild(existing);
        }
    },

    triggerRowAction: function(action, rowId) {
        this.closeFloatingMenu();
        if (!action || rowId === undefined || rowId === null || rowId === "") return;
        if (window.dash_clientside && typeof window.dash_clientside.set_props === "function") {
            try {
                window.dash_clientside.set_props("rs-row-action-trigger", {
                    data: {
                        action: String(action),
                        id: rowId,
                        ts: Date.now()
                    }
                });
            } catch (err) {
                console.warn("[reportStudioTabulator] Lỗi triggerRowAction:", err);
            }
        }
    },

    openFloatingMenu: function(btnEl, rowId, rowData) {
        var self = this;
        var existing = document.getElementById("rs-floating-action-menu");
        if (existing && existing.getAttribute("data-row-id") === String(rowId)) {
            this.closeFloatingMenu();
            return;
        }
        this.closeFloatingMenu();

        var isArchived = !!(rowData && rowData.is_archived);
        var canPublish = !!(rowData && rowData.can_publish);
        var items = [
            {
                action: "view",
                label: "Xem",
                icon: '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2.062 12.348a1 1 0 0 1 0-.696 10.75 10.75 0 0 1 19.876 0 1 1 0 0 1 0 .696 10.75 10.75 0 0 1-19.876 0"/><circle cx="12" cy="12" r="3"/></svg>'
            },
            {
                action: "clone",
                label: "Nhân bản",
                icon: '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="14" height="14" x="8" y="8" rx="2" ry="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/></svg>'
            }
        ];
        if (canPublish) {
            items.push({
                action: "publish",
                label: "Phát hành",
                icon: '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 14.899A7 7 0 1 1 15.71 8h1.79a4.5 4.5 0 0 1 2.5 8.242"/><path d="M12 12v9"/><path d="m16 16-4-4-4 4"/></svg>'
            });
        }
        items.push({
            action: "impact",
            label: "Ảnh hưởng",
            icon: '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="18" cy="18" r="3"/><circle cx="6" cy="6" r="3"/><path d="M13 6h3a2 2 0 0 1 2 2v7"/><path d="M11 18H8a2 2 0 0 1-2-2V9"/></svg>'
        });
        if (!isArchived) {
            items.push({ divider: true });
            items.push({
                action: "archive",
                label: "Lưu trữ",
                tone: "warn",
                icon: '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="20" height="5" x="2" y="3" rx="1"/><path d="M4 8v11a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8"/><path d="M10 12h4"/></svg>'
            });
        }

        var menu = document.createElement("div");
        menu.id = "rs-floating-action-menu";
        menu.className = "tab-floating-menu";
        menu.setAttribute("data-row-id", String(rowId));

        items.forEach(function(item) {
            if (item.divider) {
                var div = document.createElement("div");
                div.className = "tab-floating-menu-divider";
                menu.appendChild(div);
                return;
            }
            var btn = document.createElement("button");
            btn.type = "button";
            btn.className = "tab-floating-menu-item" + (item.tone ? " is-" + item.tone : "");
            btn.innerHTML = item.icon + "<span>" + self.escapeHtml(item.label) + "</span>";
            btn.addEventListener("click", function(e) {
                e.stopPropagation();
                self.triggerRowAction(item.action, rowId);
            });
            menu.appendChild(btn);
        });

        document.body.appendChild(menu);

        var rect = btnEl.getBoundingClientRect();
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
    },

    /**
     * Khởi tạo bảng Tabulator cho /report-studio
     * modelOptions: [{label, value}] cho header filter cột Semantic Model.
     */
    init: function(containerId, rowData, isAdmin, modelOptions, extColumns) {
        var container = document.getElementById(containerId);
        if (!container) return;

        if (typeof Tabulator === "undefined") {
            console.error("[reportStudioTabulator] Thư viện Tabulator chưa sẵn sàng.");
            return;
        }

        var self = this;
        var dffHelper = window.ReconTabulatorDFF || null;
        this.isAdmin = !!isAdmin;
        this.modelOptions = Array.isArray(modelOptions) ? modelOptions : [];
        this.allExtCols = Array.isArray(extColumns) ? extColumns : [];
        this.extColumns = this.allExtCols;
        this.hasDff = this.allExtCols.length > 0 || (Array.isArray(rowData) && rowData.some(function(r) { return !!(r && r.has_dff); }));
        this._container = container;
        this.closeFloatingMenu();

        if (!this._docClickBound) {
            this._docClickBound = true;
            document.addEventListener("click", function(e) {
                var menu = document.getElementById("rs-floating-action-menu");
                if (!menu) return;
                if (menu.contains(e.target)) return;
                if (e.target && e.target.closest && e.target.closest("[data-rs-menu-btn]")) return;
                self.closeFloatingMenu();
            });
            document.addEventListener("keydown", function(e) {
                if (e.key === "Escape") {
                    self.closeFloatingMenu();
                }
            });
        }

        function createHeaderInputFilter(placeholder) {
            return function(cell, onRendered, success, cancel, editorParams) {
                var input = document.createElement("input");
                input.type = "text";
                input.placeholder = placeholder || "Tìm...";
                input.className = "tab-fluent-filter-input";

                input.addEventListener("mousedown", function(e) { e.stopPropagation(); });
                input.addEventListener("click", function(e) { e.stopPropagation(); });
                input.addEventListener("keydown", function(e) { e.stopPropagation(); });

                input.addEventListener("input", function() {
                    success(input.value);
                });
                return input;
            };
        }

        this._headerFilterFn = createHeaderInputFilter;

        this.coreColumnDefs = [
            {
                title: "Thao tác",
                field: "actions",
                width: 110,
                minWidth: 85,
                hozAlign: "center",
                headerHozAlign: "center",
                headerSort: false,
                resizable: false,
                formatter: function(cell) {
                    var data = cell.getData() || {};
                    var id = data.id || "";
                    var openHref = "/report-studio/" + encodeURIComponent(String(id));

                    var html = '<div class="tab-actions-group">';
                    html += '<a href="' + openHref + '" class="tab-icon-btn" title="Thiết kế" aria-label="Thiết kế">' +
                        '<svg xmlns="http://www.w3.org/2000/svg" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
                        '<path d="M12 20h9"></path>' +
                        '<path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"></path>' +
                        '</svg></a>';
                    html += '<button type="button" class="tab-icon-btn" data-rs-menu-btn="1" data-rs-id="' +
                        self.escapeHtml(id) + '" title="Thao tác khác" aria-label="Thao tác khác">' +
                        '<svg xmlns="http://www.w3.org/2000/svg" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
                        '<circle cx="12" cy="12" r="1"></circle><circle cx="12" cy="5" r="1"></circle><circle cx="12" cy="19" r="1"></circle>' +
                        '</svg></button>';
                    html += '</div>';
                    return html;
                }
            },
            {
                title: "Mã báo cáo",
                field: "code",
                width: 155,
                minWidth: 80,
                headerHozAlign: "center",
                headerFilter: createHeaderInputFilter("Lọc mã..."),
                headerSort: true,
                formatter: function(cell) {
                    var data = cell.getData() || {};
                    var val = cell.getValue() || "";
                    var openHref = "/report-studio/" + encodeURIComponent(String(data.id || ""));
                    return '<a href="' + openHref + '" class="rh-code tab-cell-code">' + self.escapeHtml(val) + '</a>';
                }
            },
            {
                title: "Tên báo cáo",
                field: "name",
                minWidth: 80,
                widthGrow: 3,
                headerHozAlign: "center",
                headerFilter: createHeaderInputFilter("Lọc tên..."),
                headerSort: true,
                formatter: function(cell) {
                    var val = cell.getValue() || "";
                    return '<div class="tab-cell-name-box">' +
                        '<div class="tab-cell-name">' + self.escapeHtml(val) + '</div>' +
                        '</div>';
                }
            },
            {
                title: "Semantic Model",
                field: "model_code",
                width: 150,
                minWidth: 90,
                headerHozAlign: "center",
                headerFilter: function(cell, onRendered, success, cancel, editorParams) {
                    var select = document.createElement("select");
                    select.className = "tab-fluent-filter-select";
                    var opts = '<option value="">Tất cả</option>';
                    self.modelOptions.forEach(function(o) {
                        opts += '<option value="' + self.escapeHtml(o.value) + '">' +
                            self.escapeHtml(o.label) + '</option>';
                    });
                    select.innerHTML = opts;

                    select.addEventListener("mousedown", function(e) { e.stopPropagation(); });
                    select.addEventListener("click", function(e) { e.stopPropagation(); });
                    select.addEventListener("change", function() {
                        success(select.value);
                    });
                    return select;
                },
                headerFilterFunc: function(headerValue, rowValue) {
                    if (!headerValue) return true;
                    return String(rowValue) === String(headerValue);
                },
                headerSort: true,
                formatter: function(cell) {
                    return '<span class="tab-cell-code">' + self.escapeHtml(cell.getValue() || "—") + '</span>';
                }
            },
            {
                title: "Phiên bản",
                field: "version_label",
                width: 90,
                minWidth: 70,
                hozAlign: "center",
                headerHozAlign: "center",
                headerFilter: createHeaderInputFilter("Ver..."),
                headerSort: true,
                formatter: function(cell) {
                    return '<span class="tab-pill tab-pill-outline">' + self.escapeHtml(cell.getValue() || "—") + '</span>';
                }
            },
            {
                title: "Visual",
                field: "visual_count",
                width: 80,
                minWidth: 70,
                hozAlign: "center",
                headerHozAlign: "center",
                headerFilter: createHeaderInputFilter("Số..."),
                headerSort: true,
                formatter: function(cell) {
                    var n = Number(cell.getValue() || 0);
                    var cls = n > 0 ? "tab-pill tab-pill-blue" : "tab-pill tab-pill-gray";
                    return '<span class="' + cls + '">' + n + ' visual</span>';
                }
            },
            {
                title: "Trạng thái",
                field: "status",
                width: 130,
                minWidth: 85,
                hozAlign: "center",
                headerHozAlign: "center",
                headerFilter: function(cell, onRendered, success, cancel, editorParams) {
                    var select = document.createElement("select");
                    select.className = "tab-fluent-filter-select";
                    select.innerHTML = '<option value="">Tất cả</option>' +
                        '<option value="DRAFT">Bản nháp</option>' +
                        '<option value="DRY_RUN_OK">Đã kiểm tra</option>' +
                        '<option value="ACTIVE">Đang phát hành</option>' +
                        '<option value="ARCHIVED">Đã lưu trữ</option>';

                    select.addEventListener("mousedown", function(e) { e.stopPropagation(); });
                    select.addEventListener("click", function(e) { e.stopPropagation(); });
                    select.addEventListener("change", function() {
                        success(select.value);
                    });
                    return select;
                },
                headerFilterFunc: function(headerValue, rowValue) {
                    if (!headerValue) return true;
                    return String(rowValue).toUpperCase() === String(headerValue).toUpperCase();
                },
                headerSort: true,
                formatter: function(cell) {
                    var data = cell.getData() || {};
                    var val = String(cell.getValue() || "DRAFT").toUpperCase();
                    var label = data.status_label || val;
                    var cls = "tab-status-draft";
                    if (val === "ACTIVE") cls = "tab-status-active";
                    else if (val === "DRY_RUN_OK") cls = "tab-status-validated";
                    else if (val === "ARCHIVED") cls = "tab-status-archived";
                    return '<span class="tab-status-chip ' + cls + '">● ' + self.escapeHtml(label) + '</span>';
                }
            }
        ];
        this._syncBaseColumnDefs();
        if (dffHelper) {
            dffHelper.mountExtColumnPicker(this, this.dffPrefix, this.allExtCols);
        }

        if (this.table) {
            try {
                this.table.destroy();
            } catch (e) {}
            this.table = null;
        }
        container.innerHTML = "";

        if (!container._rh_actions_bound) {
            container._rh_actions_bound = true;
            container.addEventListener("click", function(e) {
                var menuBtn = e.target && e.target.closest ? e.target.closest("[data-rs-menu-btn]") : null;
                if (menuBtn) {
                    e.stopPropagation();
                    var id = menuBtn.getAttribute("data-rs-id");
                    var row = null;
                    if (self.table) {
                        try {
                            row = self.table.getRow(id);
                            row = row ? row.getData() : null;
                        } catch (err) {}
                    }
                    self.openFloatingMenu(menuBtn, id, row);
                }
            });
        }

        var initialColumns = this.baseColumnDefs.slice();

        this.table = new Tabulator("#" + containerId, {
            data: rowData || [],
            columns: initialColumns,
            height: "100%",
            layout: "fitColumns",
            movableColumns: true,
            resizableColumnFit: true,
            resizableColumnGuide: true,
            headerFilterLiveFilter: true,
            placeholder: "Không có dữ liệu phù hợp",
            pagination: true,
            paginationSize: 20,
            paginationSizeSelector: [10, 20, 50, 100],
            persistence: false
        });

        this.table.on("tableBuilt", function() {
            try {
                var views = self.getViews();
                var targetView = null;
                if (self.activeViewId) {
                    targetView = views.find(function(v) { return v.id === self.activeViewId; });
                }
                if (!targetView) {
                    targetView = views.find(function(v) { return v.isDefault; }) || views[0];
                }
                if (targetView && targetView.layout) {
                    self.activeViewId = targetView.id;
                    var mergedLayout = targetView.layout;
                    if (window.ReconTabulatorDFF) {
                        var visCols = window.ReconTabulatorDFF.getVisibleExtColumns(self.dffPrefix, self.allExtCols);
                        mergedLayout = window.ReconTabulatorDFF.mergeSavedLayoutWithExt(targetView.layout, visCols, self.hasDff);
                    }
                    self.applyLayoutDirectly(mergedLayout);
                }
                if (window.ReconTabulatorDFF) {
                    window.ReconTabulatorDFF.mountExtColumnPicker(self, self.dffPrefix, self.allExtCols);
                }
                self.refreshToolbarUI(self.activeViewId);

                if (window.ResizeObserver) {
                    if (self.resizeObserver) {
                        self.resizeObserver.disconnect();
                    }
                    self.resizeObserver = new ResizeObserver(function() {
                        if (self.table && self.table.element && self.table.element.isConnected) {
                            self.table.redraw(true);
                        }
                    });
                    self.resizeObserver.observe(container);
                }

                var toggleBtn = document.getElementById("app-sidebar-toggle-btn");
                if (toggleBtn && !toggleBtn._rh_rs_tab_bound) {
                    toggleBtn._rh_rs_tab_bound = true;
                    toggleBtn.addEventListener("click", function() {
                        setTimeout(function() { if (self.table && self.table.element && self.table.element.isConnected) self.table.redraw(true); }, 50);
                        setTimeout(function() { if (self.table && self.table.element && self.table.element.isConnected) self.table.redraw(true); }, 150);
                        setTimeout(function() { if (self.table && self.table.element && self.table.element.isConnected) self.table.redraw(true); }, 350);
                    });
                }

                setTimeout(function() {
                    if (self.table && self.table.element && self.table.element.isConnected) self.table.redraw(true);
                }, 100);
            } catch (err) {
                console.warn("[reportStudioTabulator] Lỗi tableBuilt:", err);
            }
        });

        this.table.on("dataFiltered", function(filters) {
            if (!window.dash_clientside || typeof window.dash_clientside.set_props !== "function") return;
            try {
                var searchVal = "";
                var statusVal = "";
                var modelVal = "";
                (filters || []).forEach(function(f) {
                    if (f.field === "status" && f.value) {
                        statusVal = String(f.value);
                    } else if (f.field === "model_code" && f.value) {
                        modelVal = String(f.value);
                    } else if ((f.field === "name" || f.field === "code") && f.value && !searchVal) {
                        searchVal = String(f.value);
                    }
                });
                window.dash_clientside.set_props("rs-filter-search", { value: searchVal });
                window.dash_clientside.set_props("rs-filter-status", { value: statusVal });
                window.dash_clientside.set_props("rs-filter-model", { value: modelVal });
            } catch (e) {}
        });

        this.table.on("columnMoved", function(col, allColumns) {
            try {
                self.closeFloatingMenu();
                self.showStatusNotification("Đã đổi vị trí cột. Bấm 'Lưu vị trí cột' để cập nhật template.");
            } catch (err) {
                console.warn("[reportStudioTabulator] Lỗi columnMoved:", err);
            }
        });

        this.table.on("columnResized", function(col) {
            try {
                self.closeFloatingMenu();
                self.showStatusNotification("Đã chỉnh độ rộng cột. Bấm 'Lưu vị trí cột' để lưu.");
            } catch (err) {
                console.warn("[reportStudioTabulator] Lỗi columnResized:", err);
            }
        });
    },

    getCurrentColumnLayout: function() {
        if (!this.table) return null;
        try {
            var cols = this.table.getColumns();
            return cols.map(function(c) {
                return {
                    field: c.getField(),
                    width: Math.round(c.getWidth())
                };
            }).filter(function(item) {
                return !!item.field;
            });
        } catch (err) {
            return null;
        }
    },

    applyLayoutDirectly: function(layout) {
        if (!this.table || !layout || !this.baseColumnDefs) return;
        var self = this;

        try {
            var items = [];
            if (Array.isArray(layout)) {
                items = layout.map(function(item) {
                    if (typeof item === "string") {
                        return { field: item, width: null };
                    }
                    return item;
                }).filter(function(it) {
                    return it && it.field;
                });
            }

            if (items.length > 0) {
                var colMap = {};
                this.baseColumnDefs.forEach(function(c) {
                    if (c.field) {
                        colMap[c.field] = Object.assign({}, c);
                    }
                });

                var reordered = [];
                items.forEach(function(it) {
                    var f = it.field;
                    if (colMap[f]) {
                        var col = colMap[f];
                        if (f === "name") {
                            col.minWidth = 80;
                            delete col.width;
                            col.widthGrow = 3;
                        } else if (f !== "actions" && f !== "dff_open") {
                            if (it.width && it.width > 30) {
                                col.width = it.width;
                            }
                        }
                        reordered.push(col);
                        delete colMap[f];
                    }
                });

                for (var k in colMap) {
                    var remCol = colMap[k];
                    if (k === "name") {
                        remCol.minWidth = 80;
                        delete remCol.width;
                        remCol.widthGrow = 3;
                    }
                    reordered.push(remCol);
                }

                this.table.setColumns(reordered);
                setTimeout(function() {
                    if (self.table && self.table.element && self.table.element.isConnected) self.table.redraw(true);
                }, 50);
                setTimeout(function() {
                    if (self.table && self.table.element && self.table.element.isConnected) self.table.redraw(true);
                }, 150);
            }
        } catch (err) {
            console.warn("[reportStudioTabulator] Layout setColumns error:", err);
        }
    },

    getViews: function() {
        try {
            var raw = localStorage.getItem(this.storageKey);
            if (raw) {
                var parsed = JSON.parse(raw);
                if (Array.isArray(parsed) && parsed.length > 0) {
                    return parsed;
                }
            }
        } catch (e) {}

        var initViews = [
            {
                id: "default",
                name: "Mặc định hệ thống",
                isDefault: true,
                layout: this._getBaseDefaultLayout()
            }
        ];
        this.saveViews(initViews);
        return initViews;
    },

    saveViews: function(views) {
        try {
            localStorage.setItem(this.storageKey, JSON.stringify(views));
        } catch (e) {}
    },

    saveCurrentView: function() {
        if (!this.table) return;
        var layout = this.getCurrentColumnLayout();
        if (!layout || layout.length === 0) return;

        var views = this.getViews();
        var activeId = this.activeViewId || "default";

        var target = views.find(function(v) { return v.id === activeId; });
        if (target) {
            target.layout = layout;
            this.saveViews(views);
            this.showStatusNotification("Đã lưu vị trí và độ rộng cột vào View: '" + target.name + "'");
        } else {
            this.saveNewView("View cá nhân", true);
        }
    },

    saveNewView: function(viewName, setAsDefault) {
        if (!this.table) return;
        var name = (viewName || "").trim();
        if (!name) return;

        var layout = this.getCurrentColumnLayout();
        var views = this.getViews();
        var newId = "view_" + Date.now();

        if (setAsDefault) {
            views.forEach(function(v) { v.isDefault = false; });
        }

        views.push({
            id: newId,
            name: name,
            isDefault: !!setAsDefault,
            layout: layout || this.getDefaultLayout()
        });

        this.saveViews(views);
        this.activeViewId = newId;
        this.refreshToolbarUI(newId);
        this.showStatusNotification("Đã tạo Template mới: '" + name + "'");
    },

    applyView: function(viewId) {
        if (!this.table || !viewId) return;
        if (viewId === this.activeViewId) return;

        this.activeViewId = viewId;
        var views = this.getViews();
        var target = views.find(function(v) { return v.id === viewId; });

        if (target && target.layout) {
            var mergedViewLayout = target.layout;
            if (window.ReconTabulatorDFF) {
                var visCols = window.ReconTabulatorDFF.getVisibleExtColumns(this.dffPrefix, this.allExtCols);
                mergedViewLayout = window.ReconTabulatorDFF.mergeSavedLayoutWithExt(target.layout, visCols, this.hasDff);
            }
            this.applyLayoutDirectly(mergedViewLayout);
            this.showStatusNotification("Đã chuyển sang View: '" + target.name + "'");
        }
    },

    setDefaultView: function(viewId) {
        var targetId = viewId || this.activeViewId || "default";
        var views = this.getViews();
        views.forEach(function(v) {
            v.isDefault = (v.id === targetId);
        });
        this.saveViews(views);
        this.refreshToolbarUI(targetId);
        this.showStatusNotification("Đã đặt View làm mặc định khi mở trang.");
    },

    deleteView: function(viewId) {
        if (!viewId || viewId === "default") {
            this.showStatusNotification("Không thể xóa View mặc định hệ thống.");
            return;
        }

        var views = this.getViews().filter(function(v) { return v.id !== viewId; });
        this.saveViews(views);
        this.activeViewId = "default";
        var defaultView = views.find(function(v) { return v.id === "default"; }) || views[0];
        if (defaultView && defaultView.layout) {
            this.activeViewId = defaultView.id;
            var defLayout = defaultView.layout;
            if (window.ReconTabulatorDFF) {
                var visCols = window.ReconTabulatorDFF.getVisibleExtColumns(this.dffPrefix, this.allExtCols);
                defLayout = window.ReconTabulatorDFF.mergeSavedLayoutWithExt(defaultView.layout, visCols, this.hasDff);
            }
            this.applyLayoutDirectly(defLayout);
        }
        this.refreshToolbarUI(this.activeViewId);
        this.showStatusNotification("Đã xóa Template thành công.");
    },

    resetToDefault: function() {
        if (window.ReconTabulatorDFF) {
            window.ReconTabulatorDFF.clearVisibilityOverrides(this.dffPrefix);
            window.ReconTabulatorDFF.mountExtColumnPicker(this, this.dffPrefix, this.allExtCols);
        }
        this._syncBaseColumnDefs();
        if (this.table && this.baseColumnDefs) {
            this.applyLayoutDirectly(this.getDefaultLayout());
            this.showStatusNotification("Đã khôi phục vị trí cột mặc định.");
        }
    },

    resetDefault: function() {
        this.resetToDefault();
    },

    refreshToolbarUI: function(selectValue) {
        var views = this.getViews();
        var selectData = views.map(function(v) {
            return {
                label: v.name + (v.isDefault ? " (Mặc định)" : ""),
                value: v.id
            };
        });

        if (window.dash_clientside && typeof window.dash_clientside.set_props === "function") {
            try {
                var props = { data: selectData };
                if (selectValue) {
                    props.value = selectValue;
                }
                window.dash_clientside.set_props("rs-view-select", props);
            } catch (e) {}
        }
    },

    showStatusNotification: function(msg) {
        var notifyEl = document.getElementById("rs-grid-notification");
        if (!notifyEl) return;
        notifyEl.textContent = msg;
        notifyEl.style.opacity = "1";
        setTimeout(function() {
            if (notifyEl) {
                notifyEl.style.opacity = "0";
            }
        }, 3000);
    }
};
