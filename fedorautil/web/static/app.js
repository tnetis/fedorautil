"use strict";

(() => {
  const RISK_LABELS = { low: "bajo", medium: "medio", high: "alto" };
  const BROWSER_KINDS = ["apps", "features", "tweaks"];
  const TABS = [
    { id: "apps", label: "Instalar" },
    { id: "features", label: "Features" },
    { id: "tweaks", label: "Tweaks" },
    { id: "settings", label: "Ajustes" },
  ];
  const ACTION_LABELS = {
    install: "Instalar aplicaciones",
    remove: "Desinstalar aplicaciones",
    apply: "Aplicar tweaks y features",
    revert: "Revertir tweaks y features",
    update: "Actualizar el sistema",
    preset: "Aplicar preset",
    undo: "Deshacer un trabajo",
    cleanup: "Limpieza del sistema",
  };
  const SEARCH_PLACEHOLDER = {
    apps: "Buscar aplicaciones…",
    features: "Buscar features…",
    tweaks: "Buscar tweaks…",
  };
  const ITEM_LABEL = { apps: "Aplicaciones", features: "Features", tweaks: "Tweaks" };

  const app = {
    data: null,
    activeTab: "apps",
    installSource: "auto",
    search: { apps: "", features: "", tweaks: "" },
    selected: { apps: new Set(), features: new Set(), tweaks: new Set() },
    highlight: { apps: null, features: null, tweaks: null },
    haystacks: { apps: {}, features: {}, tweaks: {} },
    panels: {},
    busy: false,
    pendingFlow: null,
    job: null,
    presence: null,
  };

  const els = {};

  // ------------------------------------------------------------------ helpers
  function el(tag, attrs, ...children) {
    const node = document.createElement(tag);
    if (attrs) {
      for (const [key, value] of Object.entries(attrs)) {
        if (value === null || value === undefined || value === false) continue;
        if (key === "class") node.className = value;
        else if (key === "text") node.textContent = value;
        else if (key === "dataset") Object.assign(node.dataset, value);
        else if (key.startsWith("on") && typeof value === "function") node.addEventListener(key.slice(2), value);
        else if (value === true) node.setAttribute(key, "");
        else node.setAttribute(key, String(value));
      }
    }
    for (const child of children.flat()) {
      if (child === null || child === undefined || child === false) continue;
      node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
    return node;
  }

  function chip(text, tone) {
    return el("span", { class: "badge" + (tone ? " " + tone : ""), text });
  }

  async function api(path, options = {}) {
    const opts = { method: "GET", credentials: "same-origin", headers: {}, ...options };
    if (opts.body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(opts.body);
    }
    if (opts.method !== "GET") opts.headers["X-FAU"] = "1";
    let res;
    try {
      res = await fetch(path, opts);
    } catch (err) {
      throw new Error("No se pudo conectar con el servidor local de Fedorautil.");
    }
    let data = null;
    try {
      data = await res.json();
    } catch (err) {
      data = null;
    }
    if (!res.ok) {
      const error = new Error((data && data.error) || `Error HTTP ${res.status}`);
      error.status = res.status;
      error.kind = data && data.kind;
      throw error;
    }
    return data;
  }

  let toastTimer = null;
  function showToast(text) {
    els.toast.textContent = text;
    els.toast.hidden = false;
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => {
      els.toast.hidden = true;
    }, 3200);
  }

  function openDialog(dialog) {
    if (!dialog.open) dialog.showModal();
  }

  function closeDialog(dialog) {
    if (dialog.open) dialog.close();
  }

  // -------------------------------------------------------------------- datos
  function allItems(kind) {
    if (!app.data) return [];
    if (kind === "apps") return app.data.apps;
    const section = kind === "features" ? "features" : "tweaks";
    return app.data.tweaks.filter((t) => t.section === section);
  }

  function appMethodAvailable(item) {
    return app.installSource !== "dnf" || Boolean(item.dnf_ok);
  }

  function appIsInstalled(item) {
    return app.installSource === "dnf" ? Boolean(item.installed_dnf) : Boolean(item.installed);
  }

  function itemAvailable(kind, item) {
    if (kind === "apps") return item.desktop_ok !== false && appMethodAvailable(item);
    return item.available !== false;
  }

  function syncMethodSwitch() {
    for (const btn of els.main.querySelectorAll(".method-btn")) {
      const active = btn.dataset.method === app.installSource;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-pressed", String(active));
    }
  }

  function setInstallSource(value) {
    if (value !== "auto" && value !== "dnf") return;
    if (app.installSource === value) return;
    app.installSource = value;
    for (const kind of BROWSER_KINDS) {
      if (kind !== "apps") continue;
      const valid = new Set(allItems(kind).filter((item) => itemAvailable(kind, item)).map((item) => item.id));
      for (const id of [...app.selected.apps]) {
        if (!valid.has(id)) app.selected.apps.delete(id);
      }
    }
    syncMethodSwitch();
    if (app.data) renderList("apps");
    updateActionBar();
  }

  function buildMethodSwitch() {
    const wrap = el("div", {
      class: "method-switch",
      role: "group",
      "aria-label": "Método de instalación",
    });
    for (const [value, label] of [["auto", "Catálogo"], ["dnf", "DNF confiable"]]) {
      const btn = el("button", {
        class: "method-btn",
        type: "button",
        text: label,
        "data-method": value,
      });
      btn.addEventListener("click", () => setInstallSource(value));
      wrap.append(btn);
    }
    return wrap;
  }

  function haystack(kind, item) {
    const parts = [
      item.id,
      item.name || item.title || "",
      item.summary || "",
      item.category || "",
      item.package || "",
      item.source || "",
      item.dnf_package || "",
      (item.requires || []).join(" "),
      (item.dnf_requires || []).join(" "),
    ];
    return parts.join(" ").toLowerCase();
  }

  function rebuildHaystacks() {
    for (const kind of BROWSER_KINDS) {
      const map = {};
      for (const item of allItems(kind)) map[item.id] = haystack(kind, item);
      app.haystacks[kind] = map;
    }
  }

  function filteredItems(kind) {
    const tokens = app.search[kind].split(/\s+/).filter(Boolean);
    const items = allItems(kind);
    if (!tokens.length) return items.slice();
    return items.filter((item) => {
      const hay = app.haystacks[kind][item.id] || "";
      return tokens.every((tok) => hay.includes(tok));
    });
  }

  function itemById(kind, id) {
    return allItems(kind).find((item) => item.id === id) || null;
  }

  // ------------------------------------------------------------------ cabecera
  function renderHeader() {
    const d = app.data.distro;
    els.distroLine.textContent = `${d.os_name} · ${d.desktop_label}`;
    els.version.textContent = `v${app.data.version}`;
  }

  function renderBanner() {
    const d = app.data.distro;
    if (d.supported) {
      els.banner.hidden = true;
      els.banner.textContent = "";
      els.banner.className = "banner";
    } else {
      els.banner.hidden = false;
      els.banner.className = "banner";
      els.banner.textContent = `⚠ Sistema no soportado — ${d.reason} Las acciones están deshabilitadas.`;
    }
  }

  function renderFatalBanner(message) {
    els.banner.hidden = false;
    els.banner.className = "banner error";
    els.banner.textContent = message;
  }

  // --------------------------------------------------------------------- tabs
  function buildTabs() {
    for (const tab of TABS) {
      const button = el("button", {
        class: "tab",
        type: "button",
        role: "tab",
        id: `tab-${tab.id}`,
        "data-tab": tab.id,
        "aria-controls": `panel-${tab.id}`,
        "aria-selected": String(tab.id === app.activeTab),
        tabindex: tab.id === app.activeTab ? "0" : "-1",
        text: tab.label,
        onclick: () => setActiveTab(tab.id),
      });
      els.tabs.append(button);
    }
  }

  function setActiveTab(tabId) {
    if (!TABS.some((t) => t.id === tabId)) return;
    app.activeTab = tabId;
    for (const tab of TABS) {
      const btn = els.tabs.querySelector(`[data-tab="${tab.id}"]`);
      if (!btn) continue;
      const selected = tab.id === tabId;
      btn.setAttribute("aria-selected", String(selected));
      btn.tabIndex = selected ? 0 : -1;
    }
    for (const kind of [...BROWSER_KINDS, "settings"]) {
      const panel = app.panels[kind];
      if (panel) panel.panel.hidden = kind !== tabId;
    }
    if (tabId === "settings") renderSettings();
    else renderList(tabId);
    updateActionBar();
  }

  // ------------------------------------------------------------------ paneles
  function buildPanels() {
    for (const kind of BROWSER_KINDS) {
      const input = el("input", {
        class: "search",
        id: `search-${kind}`,
        type: "search",
        placeholder: `${SEARCH_PLACEHOLDER[kind]}  (/)`,
        "aria-label": `Buscar ${ITEM_LABEL[kind].toLowerCase()}`,
        autocomplete: "off",
        spellcheck: "false",
      });
      input.addEventListener("input", () => {
        app.search[kind] = input.value.trim().toLowerCase();
        renderList(kind);
      });
      input.addEventListener("keydown", (event) => {
        if (event.key === "Escape") {
          input.value = "";
          app.search[kind] = "";
          renderList(kind);
        } else if (event.key === "ArrowDown") {
          event.preventDefault();
          const first = app.panels[kind].list.querySelector("input.pick:not(:disabled)");
          if (first) first.focus();
        }
      });

      const list = el("ul", {
        class: "items",
        id: `list-${kind}`,
        role: "listbox",
        "aria-multiselectable": "true",
        "aria-label": ITEM_LABEL[kind],
      });
      bindListEvents(kind, list);

      const details = el("aside", {
        class: "details",
        id: `details-${kind}`,
        "aria-live": "polite",
        "aria-label": "Detalles",
      });
      const count = el("span", { class: "muted small", id: `count-${kind}` });

      const methodRow = kind === "apps" ? el("div", { class: "method-row" }, buildMethodSwitch()) : null;
      const panel = el(
        "section",
        {
          class: "panel",
          id: `panel-${kind}`,
          role: "tabpanel",
          "aria-labelledby": `tab-${kind}`,
          hidden: kind !== app.activeTab,
        },
        el(
          "div",
          { class: "browser" },
          el(
            "div",
            { class: "list-col" },
            methodRow,
            el("div", { class: "toolbar" }, input, count),
            list
          ),
          details
        )
      );
      els.main.append(panel);
      app.panels[kind] = { panel, input, list, details, count };
    }

    const settingsRoot = el("div", { class: "settings", id: "settings-root" });
    const settingsPanel = el(
      "section",
      {
        class: "panel",
        id: "panel-settings",
        role: "tabpanel",
        "aria-labelledby": "tab-settings",
        hidden: true,
      },
      settingsRoot
    );
    els.main.append(settingsPanel);
    app.panels.settings = { panel: settingsPanel, root: settingsRoot };
  }

  // ------------------------------------------------------------------- listas
  function bindListEvents(kind, list) {
    list.addEventListener("change", (event) => {
      const cb = event.target.closest("input.pick");
      if (!cb) return;
      const row = cb.closest(".item");
      if (!row) return;
      toggleSelection(kind, row.dataset.id, cb.checked);
    });
    list.addEventListener("click", (event) => {
      const row = event.target.closest(".item");
      if (!row || row.classList.contains("unavailable")) return;
      const cb = row.querySelector("input.pick");
      if (!cb || cb.disabled) return;
      if (event.target === cb) return;
      cb.checked = !cb.checked;
      cb.focus();
      toggleSelection(kind, row.dataset.id, cb.checked);
    });
    list.addEventListener("focusin", (event) => {
      const row = event.target.closest(".item");
      if (!row) return;
      setHighlight(kind, row.dataset.id);
    });
    list.addEventListener("keydown", (event) => {
      const row = event.target.closest(".item");
      if (!row) return;
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        moveHighlight(kind, row.dataset.id, event.key === "ArrowDown" ? 1 : -1);
      }
    });
  }

  function toggleSelection(kind, id, checked) {
    if (!itemById(kind, id)) return;
    if (checked) app.selected[kind].add(id);
    else app.selected[kind].delete(id);
    const row = app.panels[kind].list.querySelector(`.item[data-id="${CSS.escape(id)}"]`);
    if (row) row.setAttribute("aria-selected", String(checked));
    updateActionBar();
  }

  function setHighlight(kind, id) {
    if (app.highlight[kind] === id) return;
    app.highlight[kind] = id;
    const list = app.panels[kind].list;
    for (const row of list.querySelectorAll(".item.highlighted")) row.classList.remove("highlighted");
    const row = list.querySelector(`.item[data-id="${CSS.escape(id)}"]`);
    if (row) row.classList.add("highlighted");
    renderDetail(kind);
  }

  function moveHighlight(kind, fromId, delta) {
    const items = filteredItems(kind);
    const index = items.findIndex((item) => item.id === fromId);
    const next = items[index + delta];
    if (!next) return;
    const row = app.panels[kind].list.querySelector(`.item[data-id="${CSS.escape(next.id)}"]`);
    if (!row) return;
    const cb = row.querySelector("input.pick");
    if (cb && !cb.disabled) cb.focus();
    else {
      setHighlight(kind, next.id);
      moveHighlight(kind, next.id, delta);
    }
  }

  function renderRow(kind, item) {
    const available = itemAvailable(kind, item);
    const selected = app.selected[kind].has(item.id);
    const highlighted = app.highlight[kind] === item.id;
    const cb = el("input", {
      class: "pick",
      type: "checkbox",
      "aria-label": `Seleccionar ${item.name || item.title}`,
    });
    cb.checked = selected;
    cb.disabled = !available;

    const title = el("span", { class: "item-name", text: item.name || item.title });
    const titleRow = el("div", { class: "item-title" }, title);
    const subParts = [];

    if (kind === "apps") {
      const labels = (app.data && app.data.labels) || { categories: {}, desktops: {} };
      const category = (labels.categories && labels.categories[item.category]) || item.category;
      subParts.push(category, item.source);
      if (app.installSource === "dnf" && item.dnf_ok) subParts.push("DNF confiable");
      if (appIsInstalled(item)) {
        titleRow.append(chip(app.installSource === "dnf" ? "✓ instalado (DNF)" : "✓ instalado", "ok"));
      }
      if (!available) {
        if (item.desktop_ok === false) titleRow.append(chip("no disponible aquí", "warn"));
        else titleRow.append(chip("sin DNF confiable", "warn"));
      }
    } else {
      subParts.push(item.category, kind === "features" ? "feature" : "tweak");
      if (item.applied) titleRow.append(chip("✓ aplicado", "ok"));
      if (item.desktops && item.desktops.length && !available) {
        const labels = (app.data && app.data.labels) || { desktops: {} };
        const names = item.desktops.map((d) => (labels.desktops && labels.desktops[d]) || d).join(" / ");
        titleRow.append(chip(`solo ${names}`, "warn"));
      }
    }
    if (item.risk && item.risk !== "low") {
      titleRow.append(chip(`riesgo ${RISK_LABELS[item.risk] || item.risk}`, item.risk === "high" ? "danger" : "warn"));
    }

    return el(
      "li",
      {
        class: "item" + (available ? "" : " unavailable") + (highlighted ? " highlighted" : ""),
        "data-id": item.id,
        role: "option",
        "aria-selected": String(selected),
      },
      cb,
      el(
        "div",
        { class: "item-main" },
        titleRow,
        el("div", { class: "item-sub muted", text: subParts.join(" · ") })
      )
    );
  }

  function renderList(kind) {
    const panel = app.panels[kind];
    if (!panel) return;
    const items = filteredItems(kind);
    panel.list.replaceChildren();
    if (!app.data) return;
    if (!items.length) {
      panel.list.append(el("li", { class: "item unavailable" }, el("span", { class: "muted small", text: "Sin resultados." })));
      panel.count.textContent = `0 de ${allItems(kind).length}`;
      renderDetail(kind);
      return;
    }
    if (!items.some((item) => item.id === app.highlight[kind])) app.highlight[kind] = items[0].id;
    for (const item of items) panel.list.append(renderRow(kind, item));
    panel.count.textContent = `${items.length} de ${allItems(kind).length}`;
    renderDetail(kind);
  }

  // ---------------------------------------------------------------- detalles
  function renderDetail(kind) {
    const panel = app.panels[kind];
    if (!panel) return;
    panel.details.replaceChildren();
    const item = itemById(kind, app.highlight[kind]);
    if (!item || !app.data) {
      panel.details.append(el("p", { class: "muted", text: "Selecciona un elemento para ver sus detalles." }));
      return;
    }
    const labels = app.data.labels || { categories: {}, desktops: {} };
    const impactLabels = app.data.impact_labels || {};
    const dl = el("dl");
    const addRow = (name, value) => {
      dl.append(el("dt", { text: name }), el("dd", { text: value }));
    };

    if (kind === "apps") {
      const category = (labels.categories && labels.categories[item.category]) || item.category;
      const installed = appIsInstalled(item);
      let estado;
      if (item.desktop_ok === false) estado = "No disponible en este escritorio";
      else if (app.installSource === "dnf" && !item.dnf_ok) estado = "Sin paquete DNF confiable";
      else if (installed) estado = app.installSource === "dnf" ? "Instalado (DNF)" : "Instalado";
      else estado = app.installSource === "dnf" ? "No instalado (DNF)" : "No instalado";
      const packageName = app.installSource === "dnf" && item.dnf_ok ? item.dnf_package : item.package;
      panel.details.append(
        el("h3", { text: item.name }),
        el("div", { class: "id", text: `${item.id} · ${app.installSource === "dnf" ? "dnf" : item.source} · ${packageName}` }),
        el("p", { class: "summary", text: item.summary })
      );
      addRow("Estado", estado);
      addRow("Método", app.installSource === "dnf" ? "DNF confiable (Fedora/RPM Fusion)" : "Catálogo");
      addRow("Categoría", category);
      addRow("Riesgo", RISK_LABELS[item.risk] || item.risk || "bajo");
      const impact = (item.impact || ["packages"]).map((i) => (impactLabels[i] || i).toLowerCase()).join(", ");
      addRow("Toca", impact);
      const reqs = app.installSource === "dnf" ? (item.dnf_requires || []) : (item.requires || []);
      addRow("Requiere", reqs.join(", ") || "—");
      if (item.dnf_ok) addRow("Paquete DNF", item.dnf_package);
      else addRow("DNF", "No disponible (solo Flatpak)");
      if (item.detect_error) addRow("Aviso", item.detect_error);
    } else {
      panel.details.append(
        el("h3", { text: item.title }),
        el("div", { class: "id", text: `${item.id} · ${item.category} · ${kind === "features" ? "feature" : "tweak"}` }),
        el("p", { class: "summary", text: item.summary })
      );
      const available = itemAvailable(kind, item);
      let state = item.applied ? "Aplicado" : "No aplicado";
      if (!available) state += " · no disponible en este escritorio";
      addRow("Estado", state);
      addRow("Nivel", item.root ? "root (pide autenticación)" : "usuario (sin contraseña)");
      addRow("Riesgo", RISK_LABELS[item.risk] || item.risk || "bajo");
      const impact = (item.impact || []).map((i) => (impactLabels[i] || i).toLowerCase()).join(", ");
      addRow("Toca", impact || "—");
      if (item.desktops && item.desktops.length) {
        addRow("Escritorio", item.desktops.map((d) => (labels.desktops && labels.desktops[d]) || d).join(" / "));
      }
      addRow("Requiere", (item.requires || []).join(", ") || "—");
      if (item.relogin) addRow("Sesión", "Hay que cerrar sesión y volver a entrar");
      if (item.reboot) addRow("Reinicio", "Hay que reiniciar el sistema");
      addRow("Reversible", item.revertible === false ? "No automáticamente" : "Sí");
      if (item.detect_error) addRow("Aviso", item.detect_error);
      panel.details.append(dl);
      if (item.revertible === false && item.revert_hint) {
        panel.details.append(el("p", { class: "hint", text: item.revert_hint }));
      }
      return;
    }
    panel.details.append(dl);
  }

  // ----------------------------------------------------------------- ajustes
  function renderSettings() {
    const root = app.panels.settings.root;
    if (!app.data) return;
    const data = app.data;
    const d = data.distro;
    const supported = d.supported;
    const labels = data.labels || { desktops: {} };
    root.replaceChildren();

    // Sistema
    const info = el("dl", { class: "info-grid" });
    const infoRow = (k, v) => info.append(el("dt", { text: k }), el("dd", { text: v }));
    infoRow("Versión", `Fedorautil ${data.version}`);
    infoRow("Sistema", d.os_name);
    infoRow("Edición", d.variant_id || "—");
    infoRow("Escritorio", d.desktop_label);
    infoRow("DNF", d.dnf || "no encontrado");
    infoRow("Flatpak", d.has_flatpak ? "instalado" : "no instalado");
    infoRow("Atómica", d.is_atomic ? "sí" : "no");
    infoRow("Soporte", supported ? "sí" : `no — ${d.reason}`);
    root.append(el("div", { class: "card" }, el("h2", { text: "Sistema" }), info));

    // Presets
    const presetsCard = el("div", { class: "card" }, el("h2", { text: "Presets" }));
    if (!data.presets.length) presetsCard.append(el("p", { class: "muted", text: "No hay presets definidos." }));
    for (const preset of data.presets) {
      const appsCount = preset.apps.length;
      const tweaksCount = preset.tweak_ids ? preset.tweak_ids.length : 0;
      const btn = el("button", {
        class: "btn primary",
        type: "button",
        text: "Aplicar preset",
        disabled: app.busy || !supported,
        onclick: () => startFlow("preset", [preset.id]),
      });
      presetsCard.append(
        el(
          "div",
          { class: "preset" },
          el("h3", { text: preset.name }),
          el("p", { text: preset.summary }),
          el(
            "div",
            { class: "row" },
            el(
              "span",
              null,
              chip(`${appsCount} app${appsCount === 1 ? "" : "s"}`, ""),
              " ",
              chip(`${tweaksCount} ajuste${tweaksCount === 1 ? "" : "s"}`, ""),
              " ",
              chip(`id: ${preset.id}`, "accent")
            ),
            btn
          )
        )
      );
    }
    root.append(presetsCard);

    // Mantenimiento
    const maint = el("div", { class: "card" }, el("h2", { text: "Mantenimiento" }));
    const disabled = app.busy || !supported;
    const actions = [
      ["Actualizar paquetes del sistema (DNF)", "update", ["dnf"]],
      ["Actualizar aplicaciones Flatpak", "update", ["flatpak"]],
      ["Actualizar todo (DNF + Flatpak)", "update", []],
      ["Limpiar el sistema", "cleanup", []],
    ];
    const stack = el("div", { class: "stack" });
    for (const [label, action, ids] of actions) {
      stack.append(
        el("button", {
          class: "btn",
          type: "button",
          text: label,
          disabled,
          onclick: () => startFlow(action, ids),
        })
      );
    }
    if (data.cleanup) {
      stack.append(el("p", { class: "muted small", text: data.cleanup.summary }));
    }
    if (data.can_undo) {
      stack.append(
        el("button", {
          class: "btn",
          type: "button",
          text: "Deshacer el último cambio",
          disabled,
          onclick: () => startFlow("undo", []),
        })
      );
    }
    maint.append(stack);
    root.append(maint);

    // Historial
    const historyCard = el("div", { class: "card" }, el("h2", { text: "Historial reciente" }));
    if (!data.history || !data.history.length) {
      historyCard.append(el("p", { class: "muted", text: "Sin trabajos en el historial todavía." }));
    } else {
      const ul = el("ul", { class: "history" });
      for (const rec of data.history.slice(0, 8)) {
        const mark = rec.status === "ok" ? "✓" : "✗";
        const ids = (rec.ids || []).join(", ") || "—";
        const li = el(
          "li",
          null,
          el("div", null, `${mark} ${ACTION_LABELS[rec.action] || rec.action} · ${ids}`),
          el("div", { class: "when", text: `${rec.ts || ""} · ${rec.job_id || ""}` }),
          rec.error ? el("div", { class: "result-fail", text: rec.error }) : null
        );
        ul.append(li);
      }
      historyCard.append(ul);
    }
    root.append(historyCard);
  }

  // ------------------------------------------------------------ barra inferior
  function updateActionBar() {
    const data = app.data;
    const supported = Boolean(data && data.distro.supported);
    els.undoBtn.hidden = !(data && data.can_undo);
    els.undoBtn.disabled = app.busy || !supported;

    if (BROWSER_KINDS.includes(app.activeTab)) {
      const kind = app.activeTab;
      const count = app.selected[kind].size;
      const total = allItems(kind).length;
      els.applyBtn.hidden = false;
      els.applyBtn.textContent = kind === "apps"
        ? (app.installSource === "dnf" ? "Instalar con DNF" : "Instalar seleccionados")
        : "Aplicar seleccionados";
      els.applyBtn.disabled = app.busy || !supported || count === 0;
      const method = kind === "apps"
        ? (app.installSource === "dnf" ? "DNF confiable (Fedora/RPM Fusion) · " : "Catálogo · ")
        : "";
      els.status.textContent = supported
        ? `${method}${count} de ${total} seleccionados`
        : `Sistema no soportado: ${data ? data.distro.reason : "cargando…"}`;
    } else {
      els.applyBtn.hidden = true;
      els.status.textContent = supported
        ? "Presets, mantenimiento e historial"
        : `Sistema no soportado: ${data ? data.distro.reason : "cargando…"}`;
    }
  }

  // ------------------------------------------------------------- carga estado
  async function loadState() {
    try {
      const data = await api("/api/state");
      app.data = data;
      for (const kind of BROWSER_KINDS) {
        const valid = new Set(allItems(kind).filter((item) => itemAvailable(kind, item)).map((item) => item.id));
        for (const id of [...app.selected[kind]]) {
          if (!valid.has(id)) app.selected[kind].delete(id);
        }
      }
      syncMethodSwitch();
      rebuildHaystacks();
      renderHeader();
      renderBanner();
      for (const kind of BROWSER_KINDS) renderList(kind);
      if (app.activeTab === "settings") renderSettings();
      updateActionBar();
    } catch (err) {
      renderFatalBanner(`No se pudo cargar el estado: ${err.message}`);
      els.status.textContent = "Error al cargar el estado";
      const loading = els.main.querySelector(".loading");
      if (loading) loading.textContent = "No se pudo cargar el estado del sistema.";
    }
  }

  // ---------------------------------------------------------- flujo de trabajos
  function noopText(plan) {
    const lines = ["El sistema ya está en el estado deseado."];
    for (const step of plan.steps || []) {
      lines.push(`· ${step.title}${step.skip_reason ? " — " + step.skip_reason : ""}`);
    }
    return lines.join("\n");
  }

  async function startFlow(action, ids, source = "auto") {
    if (app.busy) return;
    if (!app.data || !app.data.distro.supported) {
      openMessage("Sistema no soportado", (app.data && app.data.distro.reason) || "Sistema no soportado.");
      return;
    }
    app.busy = true;
    updateActionBar();
    try {
      const plan = await api("/api/plan", { method: "POST", body: { action, ids, source } });
      const pending = plan.steps.filter((step) => !step.skip).length;
      if (!pending) {
        app.busy = false;
        updateActionBar();
        openMessage("Nada que hacer", noopText(plan));
        return;
      }
      showConfirm(plan);
    } catch (err) {
      app.busy = false;
      updateActionBar();
      openMessage("No se puede continuar", err.message);
    }
  }

  function showConfirm(plan) {
    const pending = plan.steps.filter((step) => !step.skip);
    const skipped = plan.steps.length - pending.length;
    els.confirmSubtitle.textContent = `${ACTION_LABELS[plan.action] || plan.action} · ${pending.length} paso(s) a ejecutar${skipped ? `, ${skipped} omitido(s)` : ""}`;
    const body = els.confirmBody;
    body.replaceChildren();
    const impactLabels = (app.data && app.data.impact_labels) || {};

    const ol = el("ol", { class: "plan-steps" });
    plan.steps.forEach((step, index) => {
      const li = el("li", { class: "plan-step" + (step.skip ? " skipped" : "") });
      const head = el(
        "div",
        { class: "step-head" },
        el("span", { class: "step-num", text: `${index + 1}.` }),
        el("span", { text: step.title })
      );
      if (step.skip) {
        head.append(chip("omitido: " + (step.skip_reason || ""), ""));
      } else {
        if (step.root) head.append(chip("root", "accent"));
        if (step.risk && step.risk !== "low") {
          head.append(chip(`riesgo ${RISK_LABELS[step.risk] || step.risk}`, step.risk === "high" ? "danger" : "warn"));
        }
        if (step.relogin) head.append(chip("cerrar sesión", "warn"));
        if (step.reboot) head.append(chip("reiniciar", "warn"));
        if (step.impact && step.impact.length) {
          const impact = step.impact.map((i) => (impactLabels[i] || i).toLowerCase()).join(", ");
          head.append(chip(`toca: ${impact}`, ""));
        }
      }
      li.append(head);
      if (!step.skip && step.detail) {
        const isCommand = step.op.startsWith("app.") || step.op.startsWith("update.");
        li.append(el("div", { class: "step-detail" + (isCommand ? " mono" : ""), text: step.detail }));
      }
      ol.append(li);
    });
    body.append(ol);

    if (plan.notes && plan.notes.length) {
      const ul = el("ul", { class: "plan-notes" });
      for (const note of plan.notes) ul.append(el("li", { text: note }));
      body.append(ul);
    }
    if (plan.warnings && plan.warnings.length) {
      const ul = el("ul", { class: "plan-warnings" });
      for (const warning of plan.warnings) ul.append(el("li", { text: `⚠ ${warning}` }));
      body.append(ul);
    }
    if (pending.length) {
      const notices = [];
      notices.push(plan.needs_root
        ? "Se pedirá autenticación de administrador (polkit) una sola vez para los pasos root."
        : "Todos los pasos se ejecutan con tu usuario; no hace falta contraseña.");
      if (plan.relogin) notices.push("Al terminar tendrás que cerrar sesión y volver a entrar.");
      if (plan.reboot) notices.push("Al terminar tendrás que reiniciar el sistema.");
      for (const notice of notices) body.append(el("div", { class: "plan-notice", text: notice }));
    }

    app.pendingFlow = { action: plan.action, ids: plan.ids, source: plan.source || "auto" };
    els.confirmAccept.disabled = false;
    els.confirmAccept.focus();
    openDialog(els.confirmDialog);
  }

  function cancelFlow() {
    closeDialog(els.confirmDialog);
    app.pendingFlow = null;
    app.busy = false;
    updateActionBar();
  }

  async function acceptFlow() {
    if (!app.pendingFlow) return;
    const { action, ids, source } = app.pendingFlow;
    app.pendingFlow = null;
    els.confirmAccept.disabled = true;
    closeDialog(els.confirmDialog);
    try {
      const res = await api("/api/jobs", { method: "POST", body: { action, ids, source } });
      if (res.noop) {
        app.busy = false;
        updateActionBar();
        openMessage("Nada que hacer", noopText(res.plan));
        return;
      }
      openJobDialog(res.plan);
      watchJob(res.job_id);
    } catch (err) {
      app.busy = false;
      updateActionBar();
      openMessage("No se pudo iniciar el trabajo", err.message);
    }
  }

  function openJobDialog(plan) {
    els.jobTitle.textContent = ACTION_LABELS[plan.action] || "Ejecutando…";
    els.jobStatus.textContent = "Iniciando…";
    els.jobLog.replaceChildren();
    app.job = { total: plan.pending_count || 0, started: 0, finished: false, es: null };
    openDialog(els.jobDialog);
  }

  function appendLog(text, cls) {
    els.jobLog.append(el("div", { class: "log-line" + (cls ? " " + cls : ""), text: text === "" ? " " : text }));
    while (els.jobLog.childElementCount > 2500) els.jobLog.firstElementChild.remove();
    els.jobLog.scrollTop = els.jobLog.scrollHeight;
  }

  function watchJob(jobId) {
    const es = new EventSource(`/api/jobs/${encodeURIComponent(jobId)}/events`);
    app.job.es = es;
    es.onmessage = (ev) => {
      let event;
      try {
        event = JSON.parse(ev.data);
      } catch (err) {
        return;
      }
      handleJobEvent(event, es);
    };
    es.onerror = () => {
      if (!app.job || app.job.finished) return;
      failJob("Se perdió la conexión con el servidor mientras se ejecutaba el trabajo. Revisa «fedorautil history» en una terminal.");
    };
  }

  function handleJobEvent(event, es) {
    const job = app.job;
    if (!job || job.finished) return;
    if (event.type === "step_started") {
      job.started += 1;
      els.jobStatus.textContent = `Paso ${job.started}/${job.total}: ${event.title || ""}`;
      appendLog(`→ ${event.title || ""}`, "log-step");
    } else if (event.type === "log") {
      for (const line of String(event.message || "").split("\n")) {
        appendLog(line, line.startsWith("$ ") ? "log-cmd" : "");
      }
    } else if (event.type === "step_finished") {
      if (event.ok) appendLog("  ✓ listo", "log-ok");
      else appendLog(`  ✗ ${event.error || "error"}`, "log-error");
      appendLog("", "");
    } else if (event.type === "finished") {
      job.finished = true;
      els.jobStatus.textContent = event.ok ? "Terminado." : "Terminado con errores.";
      try {
        es.close();
      } catch (err) {
        /* ignorar */
      }
      onJobFinished(event.record);
    }
  }

  async function onJobFinished(record) {
    closeDialog(els.jobDialog);
    app.job = null;
    app.busy = false;
    for (const kind of BROWSER_KINDS) app.selected[kind].clear();
    updateActionBar();
    openResult(record);
    await loadState();
  }

  function failJob(message) {
    if (app.job && app.job.es) {
      try {
        app.job.es.close();
      } catch (err) {
        /* ignorar */
      }
    }
    app.job = null;
    closeDialog(els.jobDialog);
    app.busy = false;
    updateActionBar();
    openMessage("Conexión perdida", message);
    loadState();
  }

  function openResult(record) {
    const ok = record.status === "ok";
    const body = els.resultBody;
    body.replaceChildren();
    body.append(
      el("p", {
        class: ok ? "result-ok" : "result-fail",
        text: ok
          ? `✓ Completado con éxito · trabajo ${record.job_id || ""}`
          : `✗ Fallido: ${record.error || "error desconocido"} · trabajo ${record.job_id || ""}`,
      })
    );
    const ul = el("ul", { class: "result-steps" });
    for (const step of record.steps || []) {
      const mark = el("span", { class: "mark " + (step.ok ? "ok" : "fail"), text: step.ok ? "✓" : "✗" });
      const text = step.ok ? step.title || step.id : `${step.title || step.id} — ${step.error || "error"}`;
      ul.append(el("li", null, mark, el("span", { text })));
    }
    body.append(ul);
    if (ok && record.relogin) {
      body.append(el("div", { class: "result-hint", text: "Cierra sesión y vuelve a entrar para aplicar los cambios de grupos." }));
    }
    if (ok && record.reboot) {
      body.append(el("div", { class: "result-hint", text: "Reinicia el sistema para terminar." }));
    }
    if (record.log_file) {
      body.append(el("div", { class: "result-log", text: `Log completo: ${record.log_file}` }));
    }
    openDialog(els.resultDialog);
    els.resultClose.focus();
  }

  function openMessage(title, text) {
    els.messageTitle.textContent = title;
    els.messageBody.replaceChildren(el("p", { class: "message-text", text: String(text) }));
    openDialog(els.messageDialog);
    els.messageClose.focus();
  }

  // -------------------------------------------------------------- eventos UI
  function bindGlobalEvents() {
    els.applyBtn.addEventListener("click", () => {
      const kind = app.activeTab;
      if (!BROWSER_KINDS.includes(kind)) return;
      const ids = [...app.selected[kind]];
      if (!ids.length) {
        showToast("Marca al menos un elemento primero.");
        return;
      }
      startFlow(kind === "apps" ? "install" : "apply", ids, kind === "apps" ? app.installSource : "auto");
    });

    els.undoBtn.addEventListener("click", () => startFlow("undo", []));
    els.refreshBtn.addEventListener("click", () => {
      if (!app.busy) loadState();
    });

    els.confirmCancel.addEventListener("click", cancelFlow);
    els.confirmAccept.addEventListener("click", acceptFlow);
    els.confirmDialog.addEventListener("cancel", (event) => {
      event.preventDefault();
      cancelFlow();
    });

    els.resultClose.addEventListener("click", () => closeDialog(els.resultDialog));
    els.messageClose.addEventListener("click", () => closeDialog(els.messageDialog));
    els.messageDialog.addEventListener("close", () => {
      app.pendingFlow = null;
    });

    // No permitir cerrar con Esc el diálogo del trabajo en curso.
    els.jobDialog.addEventListener("cancel", (event) => event.preventDefault());

    document.addEventListener("keydown", (event) => {
      if (app.busy || document.querySelector("dialog[open]")) return;
      const target = event.target;
      const typing = target instanceof HTMLElement && (target.tagName === "INPUT" || target.tagName === "TEXTAREA");
      if (event.key === "/" && !typing && BROWSER_KINDS.includes(app.activeTab)) {
        event.preventDefault();
        const input = app.panels[app.activeTab].input;
        input.focus();
        input.select();
      }
    });
  }

  function openPresence() {
    // Stream SSE vacío: mantiene viva la página y permite que el servidor se
    // apague solo cuando se cierra la pestaña.
    try {
      app.presence = new EventSource("/api/events");
    } catch (err) {
      app.presence = null;
    }
  }

  function init() {
    els.tabs = document.getElementById("tabs");
    els.main = document.getElementById("main");
    els.banner = document.getElementById("banner");
    els.distroLine = document.getElementById("distro-line");
    els.version = document.getElementById("version");
    els.refreshBtn = document.getElementById("refresh-btn");
    els.status = document.getElementById("status");
    els.applyBtn = document.getElementById("apply-btn");
    els.undoBtn = document.getElementById("undo-btn");
    els.toast = document.getElementById("toast");
    els.confirmDialog = document.getElementById("confirm-dialog");
    els.confirmTitle = document.getElementById("confirm-title");
    els.confirmSubtitle = document.getElementById("confirm-subtitle");
    els.confirmBody = document.getElementById("confirm-body");
    els.confirmCancel = document.getElementById("confirm-cancel");
    els.confirmAccept = document.getElementById("confirm-accept");
    els.jobDialog = document.getElementById("job-dialog");
    els.jobTitle = document.getElementById("job-title");
    els.jobStatus = document.getElementById("job-status");
    els.jobLog = document.getElementById("job-log");
    els.resultDialog = document.getElementById("result-dialog");
    els.resultBody = document.getElementById("result-body");
    els.resultClose = document.getElementById("result-close");
    els.messageDialog = document.getElementById("message-dialog");
    els.messageTitle = document.getElementById("message-title");
    els.messageBody = document.getElementById("message-body");
    els.messageClose = document.getElementById("message-close");

    buildTabs();
    buildPanels();
    syncMethodSwitch();
    bindGlobalEvents();
    openPresence();
    loadState();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
