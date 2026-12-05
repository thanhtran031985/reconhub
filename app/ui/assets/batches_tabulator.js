/**
 * ReconHub - Tabulator Controller cho Màn hình Bộ đối soát (/batches)
 * Phong cách Fluent Compact + Oracle APEX Interactive Grid
 */

(function() {
    var S = window.ReconTabulatorShared;
    var STATUS_OPTIONS = [
        { value: "ACTIVE", label: "Hoạt động" },
        { value: "DRAFT", label: "Bản nháp" },
        { value: "ARCHIVED", label: "Đã lưu trữ" }
    ];

    var ctrl = {
        table: null,
        storageKey: "reconhub_batches_views",
        dffPrefix: "batches",
        colPickerPrefix: "batches",
        pickerBaseCols: [],
        coreColumnDefs: null,
        actionsColumnDef: null,
        baseColumnDefs: null,
        activeViewId: "default",
        resizeObserver: null,
        allExtCols: [],
        hasDff: false,
        _filterFn: null,

        escapeHtml: function(str) {
            return S.escapeHtml(str);
        },

        _buildBaseColumns: function() {
            var coreList = Array.isArray(this.coreColumnDefs) ? this.coreColumnDefs : [];
            if (!window.ReconTabulatorDFF) {
                var rawCols = coreList.slice();
                if (this.actionsColumnDef) rawCols.push(this.actionsColumnDef);
                return rawCols;
            }
            return window.ReconTabulatorDFF.buildVisibleColumnDefs(
                "batches",
                coreList,
                this.pickerBaseCols,
                this.allExtCols,
                {
                    filterFn: this._filterFn,
                    hasDff: this.hasDff,
                    globalControllerExpr: "window.batchesTabulator",
                    trailingActionDef: this.actionsColumnDef
                }
            );
        },

        _mergeLayout: function(rawLayout) {
            return window.ReconTabulatorDFF
                ? window.ReconTabulatorDFF.mergeControllerLayout(
                    "batches",
                    rawLayout,
                    this.pickerBaseCols,
                    this.allExtCols,
                    { actionsPosition: "right", actionsWidth: 80, hasDff: this.hasDff }
                )
                : rawLayout;
        },

        getDefaultLayout: function() {
            var base = [
                { field: "code", width: 160 },
                { field: "name", width: null },
                { field: "status", width: 130 },
                { field: "cnt_items", width: 85 },
                { field: "max_parallel_per_ds", width: 110 },
                { field: "actions", width: 80 }
            ];
            return this._mergeLayout(base);
        },

        syncPickerColumnsBeforeApply: function() {
            this.baseColumnDefs = this._buildBaseColumns();
            if (window.ReconTabulatorDFF) {
                window.ReconTabulatorDFF.mountColumnPicker(this, "batches", this.pickerBaseCols, this.allExtCols);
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

        triggerRowAction: function(action, rowId) {
            S.triggerRowAction("bdef-row-action-trigger", null, action, rowId);
        },

        init: function(containerId, rowData, canWrite, extCols) {
            var container = document.getElementById(containerId);
            if (!container || typeof Tabulator === "undefined") return;

            var self = this;
            this.allExtCols = Array.isArray(extCols) ? extCols : [];
            this.hasDff = this.allExtCols.length > 0 || !!(Array.isArray(rowData) && rowData.some(function(r) { return r && r.has_dff; }));

            try {
                localStorage.removeItem("tabulator-reconhub_bdef_tbl-columns");
            } catch (e) {}

            var filterFn = function(ph) { return S.createHeaderInputFilter(ph); };
            this._filterFn = filterFn;

            this.coreColumnDefs = [
                {
                    title: "Mã bộ",
                    field: "code",
                    width: 160,
                    minWidth: 80,
                    headerHozAlign: "center",
                    headerFilter: filterFn("Lọc mã..."),
                    headerSort: true,
                    formatter: function(cell) {
                        var val = cell.getValue() || "";
                        var id = (cell.getData() && cell.getData().id) || "";
                        return '<a href="/batches/' + encodeURIComponent(String(id)) + '" class="rh-code tab-cell-code">' + self.escapeHtml(val) + "</a>";
                    }
                },
                {
                    title: "Tên bộ đối soát",
                    field: "name",
                    minWidth: 80,
                    widthGrow: 3,
                    headerHozAlign: "center",
                    headerFilter: filterFn("Lọc tên..."),
                    headerSort: true,
                    formatter: function(cell) {
                        var val = cell.getValue() || "";
                        var desc = (cell.getData() && cell.getData().description) || "";
                        if (!desc) return '<span class="tab-cell-name">' + self.escapeHtml(val) + "</span>";
                        return '<div class="tab-cell-name-box"><div class="tab-cell-name">' + self.escapeHtml(val) +
                            '</div><div class="tab-cell-desc">' + self.escapeHtml(desc) + "</div></div>";
                    }
                },
                {
                    title: "Trạng thái",
                    field: "status",
                    width: 130,
                    minWidth: 80,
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
                    title: "Số mục",
                    field: "cnt_items",
                    width: 85,
                    minWidth: 60,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerFilter: filterFn("Số..."),
                    headerSort: true
                },
                {
                    title: "Song song/DS",
                    field: "max_parallel_per_ds",
                    width: 110,
                    minWidth: 70,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerFilter: filterFn("Số..."),
                    headerSort: true
                }
            ];

            this.actionsColumnDef = {
                title: "Thao tác",
                field: "actions",
                width: 80,
                minWidth: 80,
                hozAlign: "center",
                headerHozAlign: "center",
                headerSort: false,
                resizable: false,
                formatter: function(cell) {
                    var id = (cell.getData() && cell.getData().id) || "";
                    return '<a href="/batches/' + encodeURIComponent(String(id)) + '" class="tab-icon-btn" title="Mở chi tiết bộ đối soát" aria-label="Mở chi tiết">' +
                        '<svg xmlns="http://www.w3.org/2000/svg" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
                        '<path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"></path>' +
                        '<polyline points="15 3 21 3 21 9"></polyline><line x1="10" y1="14" x2="21" y2="3"></line></svg></a>';
                }
            };

            this.pickerBaseCols = [
                { field: "code", label: "Mã bộ", width: 160 },
                { field: "name", label: "Tên bộ đối soát", width: null },
                { field: "status", label: "Trạng thái", width: 130 },
                { field: "cnt_items", label: "Số mục", width: 85 },
                { field: "max_parallel_per_ds", label: "Song song/DS", width: 110 }
            ];
            this.baseColumnDefs = this._buildBaseColumns();
            if (this.table) {
                try { this.table.destroy(); } catch (e) {}
                this.table = null;
            }
            container.innerHTML = "";

            this.table = new Tabulator("#" + containerId, {
                data: rowData || [],
                columns: this.baseColumnDefs.slice(),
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
                        window.ReconTabulatorDFF.mountColumnPicker(self, "batches", self.pickerBaseCols, self.allExtCols);
                    }
                    var views = self.getViews();
                    var defaultView = views.find(function(v) { return v.isDefault; }) || views[0];
                    if (defaultView && defaultView.layout) {
                        self.activeViewId = defaultView.id;
                        self.applyLayoutDirectly(defaultView.layout);
                    }
                    self.refreshToolbarUI(self.activeViewId);

                    var redrawFn = function() {
                        if (self.table && self.table.element && self.table.element.isConnected && self.table.element.offsetParent !== null) {
                            try {
                                self.table.redraw(true);
                            } catch (e) {}
                        }
                    };
                    S.bindResizeAndSidebarRedraw(self, container, "_rh_tab_bound", redrawFn);
                    setTimeout(redrawFn, 100);
                } catch (err) {
                    console.warn("[batchesTabulator] Lỗi tableBuilt:", err);
                }
            });

            S.bindColumnMoveResizeNotify(this, null);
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
                console.warn("[batchesTabulator] Layout setColumns error:", err);
            }
        },

        resetToDefault: function() {
            if (this.table && this.coreColumnDefs) {
                if (window.ReconTabulatorDFF) {
                    window.ReconTabulatorDFF.clearVisibilityOverrides("batches");
                    window.ReconTabulatorDFF.mountColumnPicker(this, "batches", this.pickerBaseCols, this.allExtCols);
                }
                this.baseColumnDefs = this._buildBaseColumns();
                this.applyLayoutDirectly(this.getDefaultLayout());
                this.showStatusNotification("Đã khôi phục vị trí cột mặc định.");
            }
        }
    };

    Object.assign(ctrl, S.createSavedViewMethods({
        selectId: "batches-view-select",
        notifyId: "batches-grid-notification",
        fallbackViewName: "Template cá nhân"
    }));

    window.batchesTabulator = ctrl;
})();
