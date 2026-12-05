/* HTML5 Drag & Drop + Mantine Select renderOption cho Form Designer (/form-designer) */
window.dashMantineFunctions = window.dashMantineFunctions || {};
window.dashMantineFunctions.renderEntityPkOption = function (payload) {
  var opt = (payload && payload.option) || {};
  var checked = !!(payload && payload.checked);
  var label = opt.label != null ? String(opt.label) : String(opt.value || "");
  var isPk = !!opt.is_pk;
  var R = window.React;
  if (!R || typeof R.createElement !== "function") {
    return label;
  }
  var children = [
    R.createElement(
      "span",
      {
        key: "col-label",
        style: {
          fontFamily: "var(--font-mono, Consolas, monospace)",
          fontSize: "12px",
          fontWeight: checked || isPk ? 600 : 400,
          color: "var(--ink, #242424)",
          minWidth: 0,
          overflow: "hidden",
          textOverflow: "ellipsis",
          whiteSpace: "nowrap",
        },
      },
      label
    ),
  ];
  if (isPk) {
    children.push(
      R.createElement(
        "span",
        {
          key: "pk-badge",
          "data-pk-badge": "true",
          style: {
            display: "inline-flex",
            alignItems: "center",
            padding: "1px 6px",
            borderRadius: "4px",
            fontSize: "10px",
            fontWeight: 700,
            letterSpacing: "0.03em",
            lineHeight: 1.4,
            flexShrink: 0,
            color: "var(--primary, #0F6CBD)",
            backgroundColor: "color-mix(in srgb, var(--primary, #0F6CBD) 14%, transparent)",
            border: "1px solid color-mix(in srgb, var(--primary, #0F6CBD) 35%, transparent)",
          },
        },
        "PK"
      )
    );
  }
  return R.createElement(
    "div",
    {
      style: {
        display: "flex",
        alignItems: "center",
        justifyContent: "space-between",
        gap: "8px",
        width: "100%",
      },
    },
    children
  );
};

(function () {
  if (window.__reconFormDesignerDndInit) return;
  window.__reconFormDesignerDndInit = true;

  let dragField = null;

  document.addEventListener("dragstart", function (e) {
    const el = e.target && e.target.closest ? e.target.closest("[data-fd-field]") : null;
    if (!el) return;
    dragField = el.getAttribute("data-fd-field");
    if (e.dataTransfer) {
      e.dataTransfer.effectAllowed = "move";
      e.dataTransfer.setData("text/plain", dragField || "");
    }
    el.style.opacity = "0.55";
  });

  document.addEventListener("dragend", function (e) {
    const el = e.target && e.target.closest ? e.target.closest("[data-fd-field]") : null;
    if (el) el.style.opacity = "";
    document.querySelectorAll(".fd-drop-over").forEach((n) => n.classList.remove("fd-drop-over"));
  });

  document.addEventListener("dragover", function (e) {
    const zone = e.target && e.target.closest ? e.target.closest("[data-fd-drop]") : null;
    if (!zone) return;
    e.preventDefault();
    zone.classList.add("fd-drop-over");
  });

  document.addEventListener("dragleave", function (e) {
    const zone = e.target && e.target.closest ? e.target.closest("[data-fd-drop]") : null;
    if (zone) zone.classList.remove("fd-drop-over");
  });

  document.addEventListener("drop", function (e) {
    const zone = e.target && e.target.closest ? e.target.closest("[data-fd-drop]") : null;
    if (!zone || !dragField) return;
    e.preventDefault();
    zone.classList.remove("fd-drop-over");

    const payload = {
      field: dragField,
      kind: zone.getAttribute("data-fd-drop"),
      tab: Number(zone.getAttribute("data-fd-tab") || 0),
      sec: Number(zone.getAttribute("data-fd-sec") || 0),
      row: zone.hasAttribute("data-fd-row") ? Number(zone.getAttribute("data-fd-row")) : null,
      col: zone.hasAttribute("data-fd-col") ? Number(zone.getAttribute("data-fd-col")) : null,
      ts: Date.now(),
    };
    dragField = null;

    if (window.dash_clientside && typeof window.dash_clientside.set_props === "function") {
      window.dash_clientside.set_props("fd-dnd-event", { data: payload });
    }
  });
})();
