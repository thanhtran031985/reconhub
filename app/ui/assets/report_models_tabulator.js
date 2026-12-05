/**
 * ReconHub - Tabulator Controller cho Model Center (/report-models)
 * Phong cách Fluent Compact + Oracle APEX Interactive Grid (task 110).
 */

(function() {
    var S = window.ReconTabulatorShared;
    var MENU_ID = "rm-floating-action-menu";
    var STATUS_OPTIONS = [
        { value: "DRAFT", label: "Bản nháp" },
        { value: "VALIDATED", label: "Đã kiểm tra" },
        { value: "ACTIVE", label: "Đang phát hành" },
        { value: "ARCHIVED", label: "Đã lưu trữ" }
    ];

    function mergeExtLayout(instance, rawLayout) {
        if (window.ReconTabulatorDFF) {
            return window.ReconTabulatorDFF.mergeControllerLayout(
                instance.dffPrefix,
                rawLayout,
                instance.pickerBaseCols,
                instance.allExtCols,
                { actionsPosition: "left", actionsWidth: 110, hasDff: instance.hasDff }
            );
        }
        return rawLayout;
    }

    var savedViewMixin = S.createSavedViewMethods({
        selectId: "rm-view-select",
        notifyId: "rm-grid-notification",
        fallbackViewName: "View cá nhân",
        getInitialDefaultLayout: function(instance) {
            return instance._getBaseDefaultLayout();
        },
        prepareViewLayout: mergeExtLayout
    });

    var ctrl = {
        table: null,
        storageKey: "reconhub_report_models_views",
        dffPrefix: "rm",
        colPickerPrefix: "rm",
        pickerBaseCols: [],
        coreColumnDefs: null,
        baseColumnDefs: null,
        activeViewId: null,
        resizeObserver: null,
        isAdmin: false,
        allExtCols: [],
        extColumns: [],
        hasDff: false,
        _headerFilterFn: null,
        _container: null,
        _docClickBound: false,

        escapeHtml: function(str) {
            return S.escapeHtml(str);
        },

        _getBaseDefaultLayout: function() {
            return [
                { field: "actions", width: 110 },
                { field: "code", width: 155 },
                { field: "name", width: null },
                { field: "counts_label", width: 140 },
                { field: "active_version_label", width: 150 },
                { field: "status", width: 130 },
                { field: "updated_label", width: 130 }
            ];
        },

        getDefaultLayout: function() {
            return mergeExtLayout(this, this._getBaseDefaultLayout());
        },

        _syncBaseColumnDefs: function() {
            var coreList = Array.isArray(this.coreColumnDefs) ? this.coreColumnDefs : [];
            this.baseColumnDefs = window.ReconTabulatorDFF
                ? window.ReconTabulatorDFF.buildVisibleColumnDefs(
                    this.dffPrefix,
                    coreList,
                    this.pickerBaseCols,
                    this.allExtCols,
                    {
                        filterFn: this._headerFilterFn,
                        hasDff: this.hasDff,
                        globalControllerExpr: "window.reportModelsTabulator"
                    }
                )
                : coreList.slice();
        },

        syncPickerColumnsBeforeApply: function() {
            this._syncBaseColumnDefs();
            if (window.ReconTabulatorDFF) {
                window.ReconTabulatorDFF.mountColumnPicker(this, this.dffPrefix, this.pickerBaseCols, this.allExtCols);
            }
        },

        rebuildColumns: function() {
            if (!this.table) return;
            this._syncBaseColumnDefs();
            var currentLayout = this.getCurrentColumnLayout() || this._getBaseDefaultLayout();
            this.applyLayoutDirectly(mergeExtLayout(this, currentLayout));
        },

        rebuildExtColumns: function() {
            this.rebuildColumns();
        },

        closeFloatingMenu: function() {
            S.closeFloatingMenu(MENU_ID);
        },

        triggerRowAction: function(action, rowId) {
            S.triggerRowAction("rm-row-action-trigger", MENU_ID, action, rowId);
        },

        openFloatingMenu: function(btnEl, rowId, rowData) {
            var self = this;
            var isArchived = !!(rowData && rowData.is_archived);
            var items = [
                {
                    action: "clone",
                    label: "Nhân bản",
                    icon: '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="14" height="14" x="8" y="8" rx="2" ry="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/></svg>'
                },
                {
                    action: "impact",
                    label: "Ảnh hưởng",
                    icon: '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="18" cy="18" r="3"/><circle cx="6" cy="6" r="3"/><path d="M13 6h3a2 2 0 0 1 2 2v7"/><path d="M11 18H8a2 2 0 0 1-2-2V9"/></svg>'
                }
            ];
            if (!isArchived) {
                items.push({ divider: true });
                items.push({
                    action: "archive",
                    label: "Lưu trữ",
                    tone: "warn",
                    icon: '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="20" height="5" x="2" y="3" rx="1"/><path d="M4 8v11a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8"/><path d="M10 12h4"/></svg>'
                });
            }
            S.openFloatingMenu(MENU_ID, btnEl, rowId, items, function(action, id) {
                self.triggerRowAction(action, id);
            });
        },

        init: function(containerId, rowData, isAdmin, extColumns) {
            var container = document.getElementById(containerId);
            if (!container || typeof Tabulator === "undefined") return;

            var self = this;
            this.isAdmin = !!isAdmin;
            this.allExtCols = Array.isArray(extColumns) ? extColumns : [];
            this.extColumns = this.allExtCols;
            this.hasDff = this.allExtCols.length > 0 || (Array.isArray(rowData) && rowData.some(function(r) { return !!(r && r.has_dff); }));
            this._container = container;
            this.closeFloatingMenu();
            S.bindFloatingMenuDismiss(this, MENU_ID, "[data-rm-menu-btn]");

            var filterFn = function(ph) { return S.createHeaderInputFilter(ph); };
            this._headerFilterFn = filterFn;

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
                        var id = (cell.getData() && cell.getData().id) || "";
                        return '<div class="tab-actions-group">' +
                            '<a href="/report-models/' + encodeURIComponent(String(id)) + '" class="tab-icon-btn" title="Mở Studio" aria-label="Mở Studio">' +
                            '<svg xmlns="http://www.w3.org/2000/svg" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
                            '<path d="M21 8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16Z"></path>' +
                            '<path d="m3.3 7 8.7 5 8.7-5"></path><path d="M12 22V12"></path></svg></a>' +
                            '<button type="button" class="tab-icon-btn" data-rm-menu-btn="1" data-rm-id="' + self.escapeHtml(id) + '" title="Thao tác khác" aria-label="Thao tác khác">' +
                            '<svg xmlns="http://www.w3.org/2000/svg" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
                            '<circle cx="12" cy="12" r="1"></circle><circle cx="12" cy="5" r="1"></circle><circle cx="12" cy="19" r="1"></circle></svg></button></div>';
                    }
                },
                {
                    title: "Mã mô hình",
                    field: "code",
                    width: 155,
                    minWidth: 80,
                    headerHozAlign: "center",
                    headerFilter: filterFn("Lọc mã..."),
                    headerSort: true,
                    formatter: function(cell) {
                        var data = cell.getData() || {};
                        return '<a href="/report-models/' + encodeURIComponent(String(data.id || "")) + '" class="rh-code tab-cell-code">' +
                            self.escapeHtml(cell.getValue() || "") + "</a>";
                    }
                },
                {
                    title: "Tên mô hình",
                    field: "name",
                    minWidth: 80,
                    widthGrow: 3,
                    headerHozAlign: "center",
                    headerFilter: filterFn("Lọc tên / mô tả..."),
                    headerFilterFunc: function(headerValue, rowValue, rowData) {
                        if (!headerValue) return true;
                        var term = String(headerValue).trim().toLowerCase();
                        if (!term) return true;
                        var name = String((rowData && rowData.name) || rowValue || "").toLowerCase();
                        var desc = String((rowData && rowData.description) || "").toLowerCase();
                        return name.indexOf(term) !== -1 || desc.indexOf(term) !== -1;
                    },
                    headerSort: true,
                    formatter: function(cell) {
                        var data = cell.getData() || {};
                        var html = '<div class="tab-cell-name-box"><div class="tab-cell-name">' + self.escapeHtml(cell.getValue() || "") + "</div>";
                        if (data.description) html += '<div class="tab-cell-desc">' + self.escapeHtml(data.description) + "</div>";
                        return html + "</div>";
                    }
                },
                {
                    title: "Fact / Dim / Rel",
                    field: "counts_label",
                    width: 140,
                    minWidth: 90,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerFilter: filterFn("Số..."),
                    headerSort: true,
                    formatter: function(cell) {
                        return '<span class="tab-cell-code">' + self.escapeHtml(cell.getValue() || "—") + "</span>";
                    }
                },
                {
                    title: "Phiên bản",
                    field: "active_version_label",
                    width: 150,
                    minWidth: 90,
                    headerHozAlign: "center",
                    headerFilter: filterFn("Lọc phiên bản..."),
                    headerSort: true,
                    formatter: function(cell) {
                        var val = String(cell.getValue() || "—");
                        if (!val || val === "—") return '<span class="tab-cell-muted">—</span>';
                        return '<div class="tab-pills-wrap">' + val.split(" · ").map(function(p) {
                            return '<span class="tab-pill tab-pill-outline">' + self.escapeHtml(p) + "</span>";
                        }).join("") + "</div>";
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
                        var data = cell.getData() || {};
                        var val = String(cell.getValue() || "DRAFT").toUpperCase();
                        var cls = val === "ACTIVE" ? "tab-status-active" : (val === "VALIDATED" ? "tab-status-validated" : (val === "ARCHIVED" ? "tab-status-archived" : "tab-status-draft"));
                        return '<span class="tab-status-chip ' + cls + '">● ' + self.escapeHtml(data.status_label || val) + "</span>";
                    }
                },
                {
                    title: "Cập nhật",
                    field: "updated_label",
                    width: 130,
                    minWidth: 90,
                    headerHozAlign: "center",
                    headerFilter: filterFn("Lọc ngày..."),
                    headerSort: true,
                    formatter: function(cell) {
                        return '<span class="tab-cell-muted">' + self.escapeHtml(cell.getValue() || "—") + "</span>";
                    }
                }
            ];

            this.pickerBaseCols = [
                { field: "code", label: "Mã mô hình", width: 155 },
                { field: "name", label: "Tên mô hình", width: null },
                { field: "counts_label", label: "Fact / Dim / Rel", width: 140 },
                { field: "active_version_label", label: "Phiên bản", width: 150 },
                { field: "status", label: "Trạng thái", width: 130 },
                { field: "updated_label", label: "Cập nhật", width: 130 }
            ];
            this._syncBaseColumnDefs();
            if (window.ReconTabulatorDFF) {
                window.ReconTabulatorDFF.mountColumnPicker(this, this.dffPrefix, this.pickerBaseCols, this.allExtCols);
            }

            if (this.table) {
                try { this.table.destroy(); } catch (e) {}
                this.table = null;
            }
            container.innerHTML = "";

            if (!container._rh_actions_bound) {
                container._rh_actions_bound = true;
                container.addEventListener("click", function(e) {
                    var menuBtn = e.target && e.target.closest ? e.target.closest("[data-rm-menu-btn]") : null;
                    if (menuBtn) {
                        e.stopPropagation();
                        var id = menuBtn.getAttribute("data-rm-id");
                        var row = null;
                        if (self.table) {
                            try {
                                var r = self.table.getRow(id);
                                row = r ? r.getData() : null;
                            } catch (err) {}
                        }
                        self.openFloatingMenu(menuBtn, id, row);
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
                    var views = self.getViews();
                    var targetView = self.activeViewId
                        ? views.find(function(v) { return v.id === self.activeViewId; })
                        : null;
                    if (!targetView) {
                        targetView = views.find(function(v) { return v.isDefault; }) || views[0];
                    }
                    if (targetView && targetView.layout) {
                        self.activeViewId = targetView.id;
                        self.applyLayoutDirectly(mergeExtLayout(self, targetView.layout));
                    }
                    if (window.ReconTabulatorDFF) {
                        window.ReconTabulatorDFF.mountColumnPicker(self, self.dffPrefix, self.pickerBaseCols, self.allExtCols);
                    }
                    self.refreshToolbarUI(self.activeViewId);

                    var redrawFn = function() {
                        if (self.table && self.table.element && self.table.element.isConnected && self.table.element.offsetParent !== null) {
                            try {
                                self.table.redraw(true);
                            } catch (e) {}
                        }
                    };
                    S.bindResizeAndSidebarRedraw(self, container, "_rh_rm_tab_bound", redrawFn);
                    setTimeout(redrawFn, 100);
                } catch (err) {
                    console.warn("[reportModelsTabulator] Lỗi tableBuilt:", err);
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
                    window.dash_clientside.set_props("rm-filter-search", { value: searchVal });
                    window.dash_clientside.set_props("rm-filter-status", { value: statusVal });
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
                console.warn("[reportModelsTabulator] Layout setColumns error:", err);
            }
        },

        saveCurrentView: savedViewMixin.saveCurrentView,
        applyView: savedViewMixin.applyView,

        resetToDefault: function() {
            if (window.ReconTabulatorDFF) {
                window.ReconTabulatorDFF.clearVisibilityOverrides(this.dffPrefix);
                window.ReconTabulatorDFF.mountColumnPicker(this, this.dffPrefix, this.pickerBaseCols, this.allExtCols);
            }
            this._syncBaseColumnDefs();
            if (this.table && this.baseColumnDefs) {
                this.applyLayoutDirectly(this.getDefaultLayout());
                this.showStatusNotification("Đã khôi phục vị trí cột mặc định.");
            }
        },

        resetDefault: function() {
            this.resetToDefault();
        }
    };

    Object.assign(ctrl, savedViewMixin);
    window.reportModelsTabulator = ctrl;
})();
