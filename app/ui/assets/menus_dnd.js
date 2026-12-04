/* HTML5 Drag & Drop sắp xếp nhóm và menu cho màn /menus */
(function () {
  if (window.__reconMenusDndInit) return;
  window.__reconMenusDndInit = true;

  let dragInfo = null;
  let armedRow = null;

  function clearDropIndicators() {
    document
      .querySelectorAll(".menus-drop-before, .menus-drop-after, .menus-drop-into")
      .forEach(function (el) {
        el.classList.remove("menus-drop-before", "menus-drop-after", "menus-drop-into");
      });
  }

  function disarmRow() {
    if (armedRow) {
      armedRow.removeAttribute("draggable");
      armedRow.classList.remove("menus-dragging");
      armedRow = null;
    }
  }

  function moveMenuDomInstant(srcTr, dstTr, position) {
    const tbody = srcTr.parentNode;
    if (!tbody || dstTr.parentNode !== tbody) return false;
    if (position === "into") {
      tbody.insertBefore(srcTr, dstTr.nextSibling);
    } else if (position === "before") {
      tbody.insertBefore(srcTr, dstTr);
    } else {
      tbody.insertBefore(srcTr, dstTr.nextSibling);
    }
    srcTr.style.boxShadow = "inset 3px 0 0 var(--mantine-color-violet-6)";
    return true;
  }

  function moveGroupDomInstant(srcGroupCode, dstGroupCode, position) {
    const srcGrpTr = document.querySelector(
      'tr[data-menus-kind="group"][data-menus-code="' + srcGroupCode + '"]'
    );
    const dstGrpTr = document.querySelector(
      'tr[data-menus-kind="group"][data-menus-code="' + dstGroupCode + '"]'
    );
    if (!srcGrpTr || !dstGrpTr || srcGrpTr.parentNode !== dstGrpTr.parentNode) return false;
    const tbody = srcGrpTr.parentNode;

    const srcBlock = [srcGrpTr].concat(
      Array.from(
        tbody.querySelectorAll('tr[data-menus-kind="menu"][data-group-code="' + srcGroupCode + '"]')
      )
    );

    let refNode = null;
    if (position === "before") {
      refNode = dstGrpTr;
    } else {
      const dstMenus = Array.from(
        tbody.querySelectorAll('tr[data-menus-kind="menu"][data-group-code="' + dstGroupCode + '"]')
      );
      const lastDstNode = dstMenus.length > 0 ? dstMenus[dstMenus.length - 1] : dstGrpTr;
      refNode = lastDstNode.nextSibling;
    }

    srcBlock.forEach(function (node) {
      tbody.insertBefore(node, refNode);
    });
    srcGrpTr.style.boxShadow = "inset 3px 0 0 var(--mantine-color-violet-6)";
    return true;
  }

  // Chỉ bật draggable trên <tr> khi bấm vào tay nắm .menus-drag-handle (giữ bôi đen chữ trong TextInput)
  document.addEventListener("mousedown", function (e) {
    const handle = e.target && e.target.closest ? e.target.closest(".menus-drag-handle") : null;
    if (!handle || handle.classList.contains("menus-drag-handle-disabled")) {
      disarmRow();
      return;
    }
    const tr = handle.closest("tr[data-menus-kind]");
    if (!tr || tr.getAttribute("data-menus-disabled") === "true") return;
    disarmRow();
    armedRow = tr;
    tr.setAttribute("draggable", "true");
  });

  document.addEventListener("mouseup", function () {
    if (!dragInfo) disarmRow();
  });

  document.addEventListener("dragstart", function (e) {
    const tr = e.target && e.target.closest ? e.target.closest("tr[data-menus-kind]") : null;
    if (!tr || tr.getAttribute("draggable") !== "true" || tr.getAttribute("data-menus-disabled") === "true") {
      return;
    }
    dragInfo = {
      kind: tr.getAttribute("data-menus-kind"),
      code: tr.getAttribute("data-menus-code"),
      group: tr.getAttribute("data-group-code") || "",
      tr: tr,
    };
    if (e.dataTransfer) {
      e.dataTransfer.effectAllowed = "move";
      e.dataTransfer.setData("text/plain", dragInfo.code || "");
    }
    tr.classList.add("menus-dragging");
  });

  document.addEventListener("dragend", function () {
    clearDropIndicators();
    dragInfo = null;
    disarmRow();
  });

  document.addEventListener("dragover", function (e) {
    if (!dragInfo) return;
    const box = document.getElementById("menus-table-box");
    if (box) {
      const bRect = box.getBoundingClientRect();
      if (e.clientY >= bRect.top && e.clientY <= bRect.bottom) {
        if (e.clientY - bRect.top < 40) box.scrollTop -= 10;
        else if (bRect.bottom - e.clientY < 40) box.scrollTop += 10;
      }
    }

    const tr = e.target && e.target.closest ? e.target.closest("tr[data-menus-kind]") : null;
    if (!tr || tr === dragInfo.tr || tr.getAttribute("data-menus-disabled") === "true") {
      clearDropIndicators();
      return;
    }
    const targetKind = tr.getAttribute("data-menus-kind");
    if (dragInfo.kind === "group" && targetKind !== "group") {
      clearDropIndicators();
      return;
    }

    e.preventDefault();
    if (e.dataTransfer) e.dataTransfer.dropEffect = "move";
    clearDropIndicators();

    if (dragInfo.kind === "menu" && targetKind === "group") {
      tr.classList.add("menus-drop-into");
      return;
    }

    const rect = tr.getBoundingClientRect();
    if (e.clientY < rect.top + rect.height / 2) {
      tr.classList.add("menus-drop-before");
    } else {
      tr.classList.add("menus-drop-after");
    }
  });

  document.addEventListener("drop", function (e) {
    if (!dragInfo) return;
    const tr = e.target && e.target.closest ? e.target.closest("tr[data-menus-kind]") : null;
    if (!tr || tr === dragInfo.tr || tr.getAttribute("data-menus-disabled") === "true") {
      clearDropIndicators();
      return;
    }
    const targetKind = tr.getAttribute("data-menus-kind");
    if (dragInfo.kind === "group" && targetKind !== "group") {
      clearDropIndicators();
      return;
    }

    e.preventDefault();
    let position = "after";
    if (dragInfo.kind === "menu" && targetKind === "group") {
      position = "into";
    } else {
      const rect = tr.getBoundingClientRect();
      position = e.clientY < rect.top + rect.height / 2 ? "before" : "after";
    }

    const targetCode = tr.getAttribute("data-menus-code") || "";
    const targetGroup = tr.getAttribute("data-group-code") || targetCode;
    let movedInDom = false;
    if (dragInfo.kind === "menu" && dragInfo.group === targetGroup) {
      movedInDom = moveMenuDomInstant(dragInfo.tr, tr, position);
    } else if (dragInfo.kind === "group" && dragInfo.code !== targetCode) {
      movedInDom = moveGroupDomInstant(dragInfo.code, targetCode, position);
    }

    const payload = {
      kind: dragInfo.kind,
      code: dragInfo.code,
      target_code: targetCode,
      target_group: targetGroup,
      position: position,
      skip_table: movedInDom,
      ts: Date.now(),
    };

    clearDropIndicators();
    dragInfo = null;
    disarmRow();

    if (window.dash_clientside && typeof window.dash_clientside.set_props === "function") {
      window.dash_clientside.set_props("menus-dnd-store", { data: payload });
    }
  });
})();
