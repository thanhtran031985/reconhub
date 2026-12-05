/**
 * ReconHub - Tabulator Controller cho Màn hình Danh sách Template (/templates)
 * Phong cách Fluent Compact + Oracle APEX Interactive Grid
 */

(function() {
    var S = window.ReconTabulatorShared;
    var MENU_ID = "tmpl-floating-action-menu";
    var STATUS_OPTIONS = [
        { value: "ACTIVE", label: "Hoạt động" },
        { value: "DRAFT", label: "Bản nháp" },
        { value: "ARCHIVED", label: "Đã lưu trữ" }
    ];

    var ctrl = {
        table: null,
        storageKey: "reconhub_templates_views",
        dffPrefix: "tmpl",
        colPickerPrefix: "tmpl",
        pickerBaseCols: [],
        coreColumnDefs: null,
        baseColumnDefs: null,
        activeViewId: null,
        resizeObserver: null,
        isAdmin: false,
        allExtCols: [],
        hasDff: false,
        _filterFn: null,
        _container: null,
        _docClickBound: false,

        escapeHtml: function(str) {
            return S.escapeHtml(str);
        },

        _buildBaseColumns: function() {
            var coreList = Array.isArray(this.coreColumnDefs) ? this.coreColumnDefs : [];
            return window.ReconTabulatorDFF
                ? window.ReconTabulatorDFF.buildVisibleColumnDefs(
                    "tmpl",
                    coreList,
                    this.pickerBaseCols,
                    this.allExtCols,
                    {
                        filterFn: this._filterFn,
                        hasDff: this.hasDff,
                        globalControllerExpr: "window.templatesTabulator"
                    }
                )
                : coreList.slice();
        },

        _mergeLayout: function(rawLayout) {
            return window.ReconTabulatorDFF
                ? window.ReconTabulatorDFF.mergeControllerLayout(
                    "tmpl",
                    rawLayout,
                    this.pickerBaseCols,
                    this.allExtCols,
                    { actionsPosition: "left", actionsWidth: 110, hasDff: this.hasDff }
                )
                : rawLayout;
        },

        getDefaultLayout: function() {
            var base = [
                { field: "actions", width: 110 },
                { field: "code", width: 155 },
                { field: "name", width: null },
                { field: "field_count", width: 105 },
                { field: "profiles_text", width: 170 },
                { field: "current_version", width: 100 },
                { field: "owner", width: 110 },
                { field: "status", width: 130 },
                { field: "last_run_text", width: 145 }
            ];
            return this._mergeLayout(base);
        },

        syncPickerColumnsBeforeApply: function() {
            this.baseColumnDefs = this._buildBaseColumns();
            if (window.ReconTabulatorDFF) {
                window.ReconTabulatorDFF.mountColumnPicker(this, "tmpl", this.pickerBaseCols, this.allExtCols);
            }
        },

        rebuildColumns: function() {
            if (!this.table || !this.coreColumnDefs) return;
            this.baseColumnDefs = this._buildBaseColumns();
            var currentLayout = this.getCurrentColumnLayout() || this.getDefaultLayout();
            this.applyLayoutDirectly(this._mergeLayout(currentLayout));
        },

        rebuildExtColumns: function() {
            this.rebuildColumns();
        },

        closeFloatingMenu: function() {
            S.closeFloatingMenu(MENU_ID);
        },

        triggerRowAction: function(action, rowId) {
            S.triggerRowAction("tmpl-row-action-trigger", MENU_ID, action, rowId);
        },

        openFloatingMenu: function(btnEl, rowId) {
            var self = this;
            var items = [
                {
                    action: "clone",
                    label: "Nhân bản",
                    icon: '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="14" height="14" x="8" y="8" rx="2" ry="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/></svg>'
                },
                {
                    action: "export",
                    label: "Export JSON",
                    icon: '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" x2="12" y1="15" y2="3"/></svg>'
                },
                {
                    action: "sample",
                    label: "Tải file mẫu Excel",
                    icon: '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/><path d="M8 13h2"/><path d="M14 13h2"/><path d="M8 17h2"/><path d="M14 17h2"/></svg>'
                },
                { divider: true },
                {
                    action: "archive",
                    label: "Lưu trữ",
                    tone: "warn",
                    icon: '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="20" height="5" x="2" y="3" rx="1"/><path d="M4 8v11a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8"/><path d="M10 12h4"/></svg>'
                }
            ];
            if (this.isAdmin) {
                items.push({ divider: true });
                items.push({
                    action: "delete",
                    label: "Xóa template",
                    tone: "danger",
                    icon: '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18"/><path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6"/><path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2"/></svg>'
                });
            }
            S.openFloatingMenu(MENU_ID, btnEl, rowId, items, function(action, id) {
                self.triggerRowAction(action, id);
            });
        },

        init: function(containerId, rowData, isAdmin, extCols) {
            var container = document.getElementById(containerId);
            if (!container || typeof Tabulator === "undefined") return;

            var self = this;
            this.isAdmin = !!isAdmin;
            this.allExtCols = Array.isArray(extCols) ? extCols : [];
            this.hasDff = this.allExtCols.length > 0 || !!(Array.isArray(rowData) && rowData.some(function(r) { return r && r.has_dff; }));
            this._container = container;
            this.closeFloatingMenu();
            S.bindFloatingMenuDismiss(this, MENU_ID, "[data-tmpl-menu-btn]");

            var filterFn = function(ph) { return S.createHeaderInputFilter(ph); };
            this._filterFn = filterFn;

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
                        var tid = data.code || data.template_id || data.id || "";
                        var actionId = data.action_index || data.id || tid;
                        var editHref = "/templates/" + encodeURIComponent(String(tid)) + "/edit";

                        var html = '<div class="tab-actions-group">';
                        html += '<a href="' + editHref + '" class="tab-icon-btn" title="Sửa template" aria-label="Sửa template">' +
                            '<svg xmlns="http://www.w3.org/2000/svg" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
                            '<path d="M12 20h9"></path><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"></path></svg></a>';
                        if (self.isAdmin) {
                            html += '<button type="button" class="tab-icon-btn tab-icon-btn-danger" data-tmpl-action="delete" data-tmpl-id="' +
                                self.escapeHtml(actionId) + '" title="Xóa template" aria-label="Xóa template">' +
                                '<svg xmlns="http://www.w3.org/2000/svg" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
                                '<path d="M3 6h18"></path><path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6"></path><path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2"></path></svg></button>';
                        }
                        html += '<button type="button" class="tab-icon-btn" data-tmpl-menu-btn="1" data-tmpl-id="' +
                            self.escapeHtml(actionId) + '" title="Thao tác khác" aria-label="Thao tác khác">' +
                            '<svg xmlns="http://www.w3.org/2000/svg" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
                            '<circle cx="12" cy="12" r="1"></circle><circle cx="12" cy="5" r="1"></circle><circle cx="12" cy="19" r="1"></circle></svg></button></div>';
                        return html;
                    }
                },
                {
                    title: "Mã template",
                    field: "code",
                    width: 155,
                    minWidth: 80,
                    headerHozAlign: "center",
                    headerFilter: filterFn("Lọc mã..."),
                    headerSort: true,
                    formatter: function(cell) {
                        var data = cell.getData() || {};
                        var val = cell.getValue() || data.template_id || "";
                        return '<a href="/templates/' + encodeURIComponent(String(val)) + '/edit" class="rh-code tab-cell-code">' + self.escapeHtml(val) + "</a>";
                    }
                },
                {
                    title: "Tên & Nhận diện file",
                    field: "name",
                    minWidth: 80,
                    widthGrow: 3,
                    headerHozAlign: "center",
                    headerFilter: filterFn("Lọc tên / file..."),
                    headerFilterFunc: function(headerValue, rowValue, rowData) {
                        if (!headerValue) return true;
                        var term = String(headerValue).trim().toLowerCase();
                        if (!term) return true;
                        var name = String((rowData && rowData.name) || rowValue || "").toLowerCase();
                        var pattern = String((rowData && rowData.file_pattern) || "").toLowerCase();
                        var sheet = String((rowData && rowData.sheet) || "").toLowerCase();
                        return name.indexOf(term) !== -1 || pattern.indexOf(term) !== -1 || sheet.indexOf(term) !== -1;
                    },
                    headerSort: true,
                    formatter: function(cell) {
                        var data = cell.getData() || {};
                        var val = cell.getValue() || "";
                        var pattern = data.file_pattern || "—";
                        var fileSvg = '<svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="flex-shrink:0"><path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/></svg>';
                        return '<div class="tab-cell-name-box"><div class="tab-cell-name">' + self.escapeHtml(val) +
                            '</div><div class="tab-cell-desc tab-cell-file">' + fileSvg + '<span class="rh-code">' + self.escapeHtml(pattern) + "</span></div></div>";
                    }
                },
                {
                    title: "Số trường",
                    field: "field_count",
                    width: 105,
                    minWidth: 70,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerFilter: filterFn("Số..."),
                    headerSort: true,
                    formatter: function(cell) {
                        var n = Number(cell.getValue() || 0);
                        return '<span class="' + (n > 0 ? "tab-pill tab-pill-blue" : "tab-pill tab-pill-gray") + '">' + n + " trường</span>";
                    }
                },
                {
                    title: "Profiles",
                    field: "profiles_text",
                    width: 170,
                    minWidth: 90,
                    headerHozAlign: "center",
                    headerFilter: filterFn("Lọc profile..."),
                    headerSort: true,
                    formatter: function(cell) {
                        var profiles = (cell.getData() && cell.getData().profiles) || [];
                        if (!profiles.length) return '<span class="tab-cell-muted">—</span>';
                        var keySvg = '<svg xmlns="http://www.w3.org/2000/svg" width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="7.5" cy="15.5" r="5.5"/><path d="m21 2-9.6 9.6"/><path d="m15.5 7.5 3 3L22 7l-3-3"/></svg>';
                        return '<div class="tab-pills-wrap">' + profiles.map(function(p) {
                            var pname = p.name || p.profile_id || p.code || "";
                            return p.is_default
                                ? '<span class="tab-pill tab-pill-primary">' + keySvg + " " + self.escapeHtml(pname) + "</span>"
                                : '<span class="tab-pill tab-pill-gray">' + self.escapeHtml(pname) + "</span>";
                        }).join("") + "</div>";
                    }
                },
                {
                    title: "Phiên bản",
                    field: "current_version",
                    width: 100,
                    minWidth: 70,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerFilter: filterFn("Ver..."),
                    headerSort: true,
                    formatter: function(cell) {
                        return '<span class="tab-pill tab-pill-outline">v' + self.escapeHtml(cell.getValue() || 1) + "</span>";
                    }
                },
                {
                    title: "Chủ sở hữu",
                    field: "owner",
                    width: 110,
                    minWidth: 75,
                    headerHozAlign: "center",
                    headerFilter: filterFn("Lọc user..."),
                    headerSort: true,
                    formatter: function(cell) {
                        return '<span class="tab-cell-muted">@' + self.escapeHtml(cell.getValue() || "—") + "</span>";
                    }
                },
                {
                    title: "Trạng thái",
                    field: "status",
                    width: 130,
                    minWidth: 85,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerFilter: S.createSelectHeaderFilter(STATUS_OPTIONS),
                    headerFilterFunc: S.caseInsensitiveFilterFunc,
                    headerSort: true,
                    formatter: function(cell) {
                        var val = String(cell.getValue() || "DRAFT").toUpperCase();
                        if (val === "ACTIVE") return '<span class="tab-status-chip tab-status-active">● Hoạt động</span>';
                        if (val === "ARCHIVED") return '<span class="tab-status-chip tab-status-archived">● Đã lưu trữ</span>';
                        return '<span class="tab-status-chip tab-status-draft">● Bản nháp</span>';
                    }
                },
                {
                    title: "Run gần nhất",
                    field: "last_run_text",
                    width: 145,
                    minWidth: 90,
                    headerHozAlign: "center",
                    headerFilter: filterFn("Lọc run..."),
                    headerSort: true,
                    formatter: function(cell) {
                        var lr = cell.getData() && cell.getData().last_run;
                        if (!lr) return '<span class="tab-cell-muted">Chưa chạy</span>';
                        var st = String(lr.status || "");
                        var toneCls = st === "DONE" ? "tab-pill-teal" : (st === "FAILED" ? "tab-pill-red" : "tab-pill-blue");
                        return '<div class="tab-cell-name-box"><a href="/runs/' + encodeURIComponent(String(lr.id || 0)) +
                            '" class="tab-pill ' + toneCls + '">#' + self.escapeHtml(lr.id) + " · " + self.escapeHtml(st) +
                            '</a><div class="tab-cell-desc">' + self.escapeHtml(lr.finished_at || "") + "</div></div>";
                    }
                }
            ];

            this.pickerBaseCols = [
                { field: "code", label: "Mã template", width: 155 },
                { field: "name", label: "Tên & Nhận diện file", width: null },
                { field: "field_count", label: "Số trường", width: 105 },
                { field: "profiles_text", label: "Profiles", width: 170 },
                { field: "current_version", label: "Phiên bản", width: 100 },
                { field: "owner", label: "Chủ sở hữu", width: 110 },
                { field: "status", label: "Trạng thái", width: 130 },
                { field: "last_run_text", label: "Run gần nhất", width: 145 }
            ];
            this.baseColumnDefs = this._buildBaseColumns();
            if (this.table) {
                try { this.table.destroy(); } catch (e) {}
                this.table = null;
            }
            container.innerHTML = "";

            if (!container._rh_actions_bound) {
                container._rh_actions_bound = true;
                container.addEventListener("click", function(e) {
                    var delBtn = e.target && e.target.closest ? e.target.closest("[data-tmpl-action]") : null;
                    if (delBtn) {
                        e.stopPropagation();
                        self.triggerRowAction(delBtn.getAttribute("data-tmpl-action"), delBtn.getAttribute("data-tmpl-id"));
                        return;
                    }
                    var menuBtn = e.target && e.target.closest ? e.target.closest("[data-tmpl-menu-btn]") : null;
                    if (menuBtn) {
                        e.stopPropagation();
                        self.openFloatingMenu(menuBtn, menuBtn.getAttribute("data-tmpl-id"));
                    }
                });
            }

            this.table = new Tabulator("#" + containerId, {
                data: rowData || [],
                columns: this.baseColumnDefs.slice(),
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
                    if (window.ReconTabulatorDFF) {
                        window.ReconTabulatorDFF.mountColumnPicker(self, "tmpl", self.pickerBaseCols, self.allExtCols);
                    }
                    var views = self.getViews();
                    var targetView = self.activeViewId
                        ? views.find(function(v) { return v.id === self.activeViewId; })
                        : null;
                    if (!targetView) {
                        targetView = views.find(function(v) { return v.isDefault; }) || views[0];
                    }
                    if (targetView && targetView.layout) {
                        self.activeViewId = targetView.id;
                        self.applyLayoutDirectly(targetView.layout);
                    }
                    self.refreshToolbarUI(self.activeViewId);

                    var redrawFn = function() {
                        if (self.table && self.table.element && self.table.element.isConnected && self.table.element.offsetParent !== null) {
                            try {
                                self.table.redraw(true);
                            } catch (e) {}
                        }
                    };
                    S.bindResizeAndSidebarRedraw(self, container, "_rh_tmpl_tab_bound", redrawFn);
                    setTimeout(redrawFn, 100);
                } catch (err) {
                    console.warn("[templatesTabulator] Lỗi tableBuilt:", err);
                }
            });

            this.table.on("dataFiltered", function(filters) {
                if (!window.dash_clientside || typeof window.dash_clientside.set_props !== "function") return;
                try {
                    var searchVal = "";
                    var statusVal = "";
                    (filters || []).forEach(function(f) {
                        if (f.field === "status" && f.value) statusVal = String(f.value);
                        else if ((f.field === "name" || f.field === "code") && f.value && !searchVal) searchVal = String(f.value);
                    });
                    window.dash_clientside.set_props("tmpl-filter-search", { value: searchVal });
                    window.dash_clientside.set_props("tmpl-filter-status", { value: statusVal });
                } catch (e) {}
            });

            S.bindColumnMoveResizeNotify(this, MENU_ID);
        },

        getCurrentColumnLayout: function() {
            return S.getCurrentColumnLayout(this.table);
        },

        applyLayoutDirectly: function(layout) {
            if (!this.table || !layout || !this.baseColumnDefs) return;
            var self = this;
            try {
                var items = S.normalizeLayoutItems(layout);
                items = self._mergeLayout(items);
                if (!items.length) return;

                var reordered = S.reconcileColumns(this.baseColumnDefs, items, {
                    growField: "name",
                    canRestoreWidth: function(f) { return f !== "actions" && f !== "dff_open"; }
                });
                this.table.setColumns(reordered);
                var redraw = function() {
                    if (self.table && self.table.element && self.table.element.isConnected && self.table.element.offsetParent !== null) {
                        try {
                            self.table.redraw(true);
                        } catch (e) {}
                    }
                };
                setTimeout(redraw, 50);
                setTimeout(redraw, 150);
            } catch (err) {
                console.warn("[templatesTabulator] Layout setColumns error:", err);
            }
        },

        resetToDefault: function() {
            if (this.table && this.coreColumnDefs) {
                if (window.ReconTabulatorDFF) {
                    window.ReconTabulatorDFF.clearVisibilityOverrides("tmpl");
                    window.ReconTabulatorDFF.mountColumnPicker(this, "tmpl", this.pickerBaseCols, this.allExtCols);
                }
                this.baseColumnDefs = this._buildBaseColumns();
                this.applyLayoutDirectly(this.getDefaultLayout());
                this.showStatusNotification("Đã khôi phục vị trí cột mặc định.");
            }
        }
    };

    Object.assign(ctrl, S.createSavedViewMethods({
        selectId: "tmpl-view-select",
        notifyId: "tmpl-grid-notification",
        fallbackViewName: "Template cá nhân"
    }));

    window.templatesTabulator = ctrl;
})();
