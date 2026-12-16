/**
 * Cozy Orders — client-side controller (zero dependencies).
 */
(() => {
  "use strict";

  const STORAGE_NAME_KEY = "cozy_orders_user_name";
  const STORAGE_THEME_KEY = "cozy_orders_color_scheme";
  const POLL_INTERVAL_MS = 8000;

  const state = {
    userName: "",
    orders: [],
    selectedDate: null,
    currentOrder: null,
    filterUserKey: null, // null = tutti
    editingMeta: false,
    busy: false,
  };

  // DOM refs
  const $ = (id) => document.getElementById(id);
  const elUserBar = document.querySelector(".user-bar");
  const elUserName = $("user-name-input");
  const elDatesList = $("dates-list");
  const elNoOrder = $("no-order-state");
  const elActiveOrder = $("active-order-view");
  const elDateBadge = $("order-date-badge");
  const elStatusBadge = $("order-status-badge");
  const elTitleDisplay = $("order-title-display");
  const elTitleText = $("order-title-text");
  const elMenuDisplay = $("order-menu-display");
  const elMetaForm = $("order-meta-form");
  const elEditTitle = $("edit-title-input");
  const elEditMenu = $("edit-menu-input");
  const elTotalPill = $("order-total-pill");
  const elParticipantsChips = $("participants-chips");
  const elAddForm = $("add-item-form");
  const elProductInput = $("product-input");
  const elPriceInput = $("price-input");
  const elQtyInput = $("qty-input");
  const elClosedBanner = $("closed-banner");
  const elFilterBanner = $("filter-banner");
  const elFilterBannerText = $("filter-banner-text");
  const elItemsList = $("items-list");
  const elActivityCount = $("activity-count");
  const elActivityList = $("activity-list");
  const elToggleClosed = $("btn-toggle-closed");
  const elViewSummary = $("btn-view-summary");
  const elDialog = $("new-order-dialog");
  const elNewOrderForm = $("new-order-form");
  const elNewOrderDate = $("new-order-date");
  const elNewOrderTitle = $("new-order-title");
  const elNewOrderMenu = $("new-order-menu");
  const elToast = $("toast");

  let toastTimer = null;

  // --- Helpers ---
  function normalizeKey(str) {
    return (str || "").trim().replace(/\s+/g, " ").toLowerCase();
  }

  function formatEur(cents, hasUnpriced = false) {
    const formatted = `€ ${(cents / 100).toFixed(2).replace(".", ",")}`;
    return hasUnpriced ? `${formatted}+` : formatted;
  }

  function todayIso() {
    const now = new Date();
    const y = now.getFullYear();
    const m = String(now.getMonth() + 1).padStart(2, "0");
    const d = String(now.getDate()).padStart(2, "0");
    return `${y}-${m}-${d}`;
  }

  function formatDateIt(isoDate) {
    if (!isoDate) return "";
    const [y, m, d] = isoDate.split("-").map(Number);
    const dt = new Date(y, m - 1, d);
    return new Intl.DateTimeFormat("it-IT", {
      weekday: "short",
      day: "2-digit",
      month: "short",
      year: "numeric",
    }).format(dt);
  }

  function formatTimeIt(isoUtc) {
    if (!isoUtc) return "";
    const dt = new Date(isoUtc);
    return new Intl.DateTimeFormat("it-IT", {
      hour: "2-digit",
      minute: "2-digit",
    }).format(dt);
  }

  function showToast(message, isError = false) {
    elToast.textContent = message;
    elToast.classList.toggle("is-error", isError);
    elToast.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      elToast.hidden = true;
    }, 3200);
  }

  function requireUserName() {
    const cleaned = elUserName.value.trim().replace(/\s+/g, " ");
    if (!cleaned) {
      elUserBar.classList.remove("needs-name");
      void elUserBar.offsetWidth;
      elUserBar.classList.add("needs-name");
      elUserName.focus();
      showToast("Inserisci prima il tuo nome in alto", true);
      return null;
    }
    state.userName = cleaned;
    try {
      localStorage.setItem(STORAGE_NAME_KEY, cleaned);
    } catch (_) {}
    elUserBar.classList.remove("needs-name");
    return cleaned;
  }

  async function api(url, options = {}) {
    const resp = await fetch(url, {
      headers: { "Content-Type": "application/json" },
      ...options,
    });
    let data = null;
    try {
      data = await resp.json();
    } catch (_) {}
    if (!resp.ok) {
      const msg = data?.detail || `Errore ${resp.status}`;
      throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
    }
    return data;
  }

  // --- Theme toggle (Modern Web Guidance two-state override) ---
  function initThemeToggle() {
    const meta = document.querySelector('meta[name="color-scheme"]');
    const btn = $("theme-toggle");

    function applyScheme(scheme) {
      if (scheme === "light" || scheme === "dark") {
        meta.content = scheme;
        document.documentElement.setAttribute("data-theme", scheme);
      } else {
        meta.content = "light dark";
        document.documentElement.removeAttribute("data-theme");
      }
    }

    btn.addEventListener("click", () => {
      const systemDark = window.matchMedia("(prefers-color-scheme: dark)").matches;
      let stored = null;
      try {
        stored = localStorage.getItem(STORAGE_THEME_KEY);
      } catch (_) {}
      const currentlyDark = stored ? stored === "dark" : systemDark;
      const target = currentlyDark ? "light" : "dark";
      const systemScheme = systemDark ? "dark" : "light";

      try {
        if (target === systemScheme) {
          localStorage.removeItem(STORAGE_THEME_KEY);
          applyScheme(null);
        } else {
          localStorage.setItem(STORAGE_THEME_KEY, target);
          applyScheme(target);
        }
      } catch (_) {
        applyScheme(target);
      }
    });

    window.addEventListener("storage", (e) => {
      if (e.key === STORAGE_THEME_KEY) {
        applyScheme(e.newValue);
      }
    });
  }

  // --- Modern Web Guidance: ARIA sync for :user-invalid ---
  function initFormAriaSync() {
    const syncAria = (el) => {
      if (!el.matches?.("input")) return;
      const invalid = el.matches(":user-invalid");
      el.setAttribute("aria-invalid", invalid ? "true" : "false");
      const errId = el.dataset.error;
      if (errId) {
        if (invalid) el.setAttribute("aria-describedby", errId);
        else el.removeAttribute("aria-describedby");
      }
    };
    elAddForm.querySelectorAll("input").forEach((el) => el.setAttribute("aria-invalid", "false"));
    elAddForm.addEventListener("blur", (e) => syncAria(e.target), true);
    elAddForm.addEventListener("input", (e) => syncAria(e.target));
    elAddForm.addEventListener("invalid", (e) => syncAria(e.target), true);
  }

  // --- Rendering ---
  function renderDatesList() {
    elDatesList.textContent = "";
    if (!state.orders.length) {
      const p = document.createElement("p");
      p.className = "empty-muted";
      p.textContent = "Nessun ordine ancora. Crea il primo!";
      elDatesList.appendChild(p);
      return;
    }

    for (const order of state.orders) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "date-item" + (order.order_date === state.selectedDate ? " active" : "");
      btn.setAttribute("role", "listitem");

      const top = document.createElement("div");
      top.className = "date-item-top";
      const dateSpan = document.createElement("span");
      dateSpan.textContent = formatDateIt(order.order_date);
      top.appendChild(dateSpan);

      if (order.is_closed) {
        const lock = document.createElement("span");
        lock.textContent = "🔒";
        lock.title = "Ordine chiuso";
        top.appendChild(lock);
      }

      const titleDiv = document.createElement("div");
      titleDiv.className = "date-item-title";
      titleDiv.textContent = order.title || "Ordine senza titolo";

      const metaDiv = document.createElement("div");
      metaDiv.className = "date-item-meta";
      const ppl = order.participant_count === 1 ? "1 persona" : `${order.participant_count} persone`;
      const eurPart = order.total_cents > 0 ? ` · ${formatEur(order.total_cents, order.has_unpriced_items)}` : "";
      metaDiv.textContent = `${ppl} · ${order.total_quantity} pz${eurPart}`;

      btn.append(top, titleDiv, metaDiv);
      btn.addEventListener("click", () => selectOrder(order.order_date));
      elDatesList.appendChild(btn);
    }
  }

  function renderOrderDetail() {
    const order = state.currentOrder;
    if (!order) {
      elNoOrder.hidden = false;
      elActiveOrder.hidden = true;
      return;
    }

    elNoOrder.hidden = false;
    elNoOrder.hidden = true;
    elActiveOrder.hidden = false;

    elDateBadge.textContent = `📅 ${formatDateIt(order.order_date)}`;
    elStatusBadge.textContent = order.is_closed ? "🔒 Chiuso" : "🟢 Aperto";
    elStatusBadge.className = `chip chip-status ${order.is_closed ? "closed" : "open"}`;

    elTitleText.textContent = order.title || "Ordine senza titolo";

    // Menu URL / note
    elMenuDisplay.textContent = "";
    if (order.menu_url) {
      elMenuDisplay.hidden = false;
      const prefix = document.createTextNode("📖 Menu / Info: ");
      elMenuDisplay.appendChild(prefix);
      if (/^https?:\/\//i.test(order.menu_url)) {
        const a = document.createElement("a");
        a.href = order.menu_url;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        a.textContent = order.menu_url;
        elMenuDisplay.appendChild(a);
      } else {
        elMenuDisplay.appendChild(document.createTextNode(order.menu_url));
      }
    } else {
      elMenuDisplay.hidden = true;
    }

    elTitleDisplay.hidden = state.editingMeta;
    elMetaForm.hidden = !state.editingMeta;

    elToggleClosed.textContent = order.is_closed ? "🔓 Riapri ordine" : "🔒 Chiudi ordine";
    elViewSummary.href = `/orders/${encodeURIComponent(order.order_date)}/riepilogo`;
    elAddForm.hidden = order.is_closed;
    elClosedBanner.hidden = !order.is_closed;

    const totalEur = order.total_cents > 0
      ? ` · ${formatEur(order.total_cents, order.has_unpriced_items)}`
      : "";
    elTotalPill.textContent = `${order.total_quantity} pz totali${totalEur}`;

    // Clear filter if filtered user no longer exists in this order
    if (
      state.filterUserKey &&
      !order.participants.some((p) => p.user_key === state.filterUserKey)
    ) {
      state.filterUserKey = null;
    }

    // Participants chips (Quick filter)
    elParticipantsChips.textContent = "";
    const allChip = document.createElement("button");
    allChip.type = "button";
    allChip.className = "filter-chip" + (state.filterUserKey === null ? " active" : "");
    allChip.innerHTML = `Tutti <span class="filter-chip-qty">(${order.total_quantity})</span>`;
    allChip.addEventListener("click", () => {
      state.filterUserKey = null;
      renderOrderDetail();
    });
    elParticipantsChips.appendChild(allChip);

    for (const p of order.participants) {
      const chip = document.createElement("button");
      chip.type = "button";
      const isSelected = state.filterUserKey === p.user_key;
      chip.className = "filter-chip" + (isSelected ? " active" : "");
      chip.appendChild(document.createTextNode(p.user_name + " "));
      const qtySpan = document.createElement("span");
      qtySpan.className = "filter-chip-qty";
      const pEur = p.total_cents > 0 ? ` · ${formatEur(p.total_cents, p.has_unpriced_items)}` : "";
      qtySpan.textContent = `(${p.total_quantity}${pEur})`;
      chip.appendChild(qtySpan);

      chip.addEventListener("click", () => {
        state.filterUserKey = isSelected ? null : p.user_key;
        renderOrderDetail();
      });
      elParticipantsChips.appendChild(chip);
    }

    // Filter banner
    if (state.filterUserKey) {
      const filteredP = order.participants.find((p) => p.user_key === state.filterUserKey);
      elFilterBanner.hidden = false;
      const fEur = filteredP?.total_cents > 0
        ? ` · ${formatEur(filteredP.total_cents, filteredP.has_unpriced_items)}`
        : "";
      elFilterBannerText.textContent = `Filtro attivo: stai vedendo solo gli ordini di ${filteredP?.user_name || ""} (${filteredP?.total_quantity || 0} pz${fEur})`;
    } else {
      elFilterBanner.hidden = true;
    }

    // Items list
    renderItemsList(order);

    // Activity log
    elActivityCount.textContent = `${order.recent_activity.length} eventi`;
    elActivityList.textContent = "";
    for (const ev of order.recent_activity) {
      const li = document.createElement("li");
      const desc = document.createElement("span");
      desc.textContent = formatActivity(ev);
      const time = document.createElement("span");
      time.textContent = formatTimeIt(ev.created_at);
      li.append(desc, time);
      elActivityList.appendChild(li);
    }
  }

  function formatActivity(ev) {
    switch (ev.action) {
      case "create_order":
        return `${ev.user_name} ha creato l'ordine`;
      case "update_title":
        return `${ev.user_name} ha cambiato titolo in "${ev.product_label}"`;
      case "close_order":
        return `${ev.user_name} ha chiuso l'ordine`;
      case "reopen_order":
        return `${ev.user_name} ha riaperto l'ordine`;
      case "add_item":
        return `${ev.user_name} ha aggiunto +${ev.delta} × ${ev.product_label}`;
      case "increment":
        return `${ev.user_name} ha aggiunto +1 × ${ev.product_label}`;
      case "decrement":
        return `${ev.user_name} ha tolto -1 × ${ev.product_label}`;
      case "update_price":
        return ev.delta >= 0
          ? `${ev.user_name} ha impostato prezzo ${formatEur(ev.delta)} su ${ev.product_label}`
          : `${ev.user_name} ha rimosso il prezzo da ${ev.product_label}`;
      default:
        return `${ev.user_name}: ${ev.action} (${ev.product_label})`;
    }
  }

  function renderItemsList(order) {
    elItemsList.textContent = "";
    const myKey = normalizeKey(state.userName);

    const visibleItems = state.filterUserKey
      ? order.items.filter((item) =>
          item.allocations.some((a) => a.user_key === state.filterUserKey)
        )
      : order.items;

    if (!visibleItems.length) {
      const empty = document.createElement("div");
      empty.className = "items-empty";
      empty.textContent = state.filterUserKey
        ? "Nessun prodotto per questa persona."
        : "Nessun prodotto ancora inserito. Aggiungi il primo qui sopra!";
      elItemsList.appendChild(empty);
      return;
    }

    for (const item of visibleItems) {
      const row = document.createElement("div");
      row.className = "item-row";
      row.setAttribute("role", "listitem");

      const info = document.createElement("div");
      info.className = "item-info";

      const allocsToShow = state.filterUserKey
        ? item.allocations.filter((a) => a.user_key === state.filterUserKey)
        : item.allocations;

      const labelRow = document.createElement("div");
      labelRow.className = "item-label-row";

      const label = document.createElement("div");
      label.className = "item-label";
      label.textContent = item.product_label;
      labelRow.appendChild(label);

      const displayedQty = state.filterUserKey
        ? allocsToShow.reduce((sum, a) => sum + a.quantity, 0)
        : item.total_quantity;

      if (item.unit_price_cents !== null && item.unit_price_cents !== undefined) {
        const priceBtn = document.createElement("button");
        priceBtn.type = "button";
        priceBtn.className = "price-chip has-price";
        const subCents = item.unit_price_cents * displayedQty;
        priceBtn.textContent =
          displayedQty > 1
            ? `${formatEur(item.unit_price_cents)} cad · ${formatEur(subCents)}`
            : formatEur(item.unit_price_cents);
        priceBtn.disabled = order.is_closed;
        priceBtn.title = order.is_closed ? "Ordine chiuso" : "Clicca per modificare il prezzo unitario";
        priceBtn.addEventListener("click", () => handleEditPrice(item));
        labelRow.appendChild(priceBtn);
      } else if (!order.is_closed) {
        const addPriceBtn = document.createElement("button");
        addPriceBtn.type = "button";
        addPriceBtn.className = "price-chip";
        addPriceBtn.textContent = "+ €";
        addPriceBtn.title = "Aggiungi prezzo unitario";
        addPriceBtn.addEventListener("click", () => handleEditPrice(item));
        labelRow.appendChild(addPriceBtn);
      }

      const allocsDiv = document.createElement("div");
      allocsDiv.className = "item-allocations";
      for (const a of allocsToShow) {
        const badge = document.createElement("span");
        badge.className = "alloc-badge" + (myKey && a.user_key === myKey ? " is-me" : "");
        badge.textContent = `${a.user_name}: ${a.quantity}`;
        allocsDiv.appendChild(badge);
      }

      info.append(labelRow, allocsDiv);

      // Stepper
      const myAlloc = item.allocations.find((a) => a.user_key === myKey);
      const myQty = myAlloc ? myAlloc.quantity : 0;

      const stepper = document.createElement("div");
      stepper.className = "item-stepper";

      const btnMinus = document.createElement("button");
      btnMinus.type = "button";
      btnMinus.className = "stepper-btn btn-minus";
      btnMinus.textContent = "−";
      btnMinus.setAttribute("aria-label", `Togli 1 da ${item.product_label}`);
      if (order.is_closed) {
        btnMinus.disabled = true;
        btnMinus.title = "Ordine chiuso";
      } else if (!myKey) {
        btnMinus.disabled = false;
        btnMinus.title = "Inserisci il tuo nome per modificare";
      } else if (myQty <= 0) {
        btnMinus.disabled = true;
        btnMinus.title = "Puoi diminuire solo le quantità inserite da te";
      } else {
        btnMinus.title = `Togli 1 (ne hai inseriti ${myQty})`;
      }
      btnMinus.addEventListener("click", () => handleDelta(item.id, "decrement"));

      const qtySpan = document.createElement("span");
      qtySpan.className = "stepper-qty";
      qtySpan.textContent = String(displayedQty);

      const btnPlus = document.createElement("button");
      btnPlus.type = "button";
      btnPlus.className = "stepper-btn btn-plus";
      btnPlus.textContent = "+";
      btnPlus.setAttribute("aria-label", `Aggiungi 1 a ${item.product_label}`);
      btnPlus.disabled = order.is_closed;
      btnPlus.title = order.is_closed ? "Ordine chiuso" : "Aggiungi 1 unità";
      btnPlus.addEventListener("click", () => handleDelta(item.id, "increment"));

      stepper.append(btnMinus, qtySpan, btnPlus);
      row.append(info, stepper);
      elItemsList.appendChild(row);
    }
  }

  // --- Data fetching & mutations ---
  async function loadOrders(keepSelection = true) {
    try {
      const list = await api("/api/orders");
      state.orders = list;
      renderDatesList();

      if (!keepSelection || !state.selectedDate) {
        const hashDate = window.location.hash.replace(/^#/, "");
        if (hashDate && list.some((o) => o.order_date === hashDate)) {
          await selectOrder(hashDate);
        } else if (list.length > 0) {
          await selectOrder(list[0].order_date);
        } else {
          state.selectedDate = null;
          state.currentOrder = null;
          renderOrderDetail();
        }
      }
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function selectOrder(orderDate) {
    state.selectedDate = orderDate;
    state.filterUserKey = null;
    state.editingMeta = false;
    window.history.replaceState(null, "", `#${orderDate}`);
    renderDatesList();
    try {
      state.currentOrder = await api(`/api/orders/${encodeURIComponent(orderDate)}`);
      renderOrderDetail();
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function refreshCurrentSilently() {
    if (document.visibilityState === "hidden" || state.editingMeta || state.busy) return;
    try {
      const list = await api("/api/orders");
      state.orders = list;
      renderDatesList();
      if (state.selectedDate && list.some((o) => o.order_date === state.selectedDate)) {
        state.currentOrder = await api(
          `/api/orders/${encodeURIComponent(state.selectedDate)}`
        );
        renderOrderDetail();
      }
    } catch (_) {
      // Silent polling error ignored
    }
  }

  async function handleDelta(itemId, direction) {
    const userName = requireUserName();
    if (!userName || !state.selectedDate) return;
    state.busy = true;
    try {
      const updated = await api(
        `/api/orders/${encodeURIComponent(state.selectedDate)}/items/${itemId}/${direction}`,
        {
          method: "POST",
          body: JSON.stringify({ user_name: userName }),
        }
      );
      state.currentOrder = updated;
      renderOrderDetail();
      await loadOrders(true);
    } catch (err) {
      showToast(err.message, true);
    } finally {
      state.busy = false;
    }
  }

  async function handleEditPrice(item) {
    const userName = requireUserName();
    if (!userName || !state.selectedDate) return;
    const current =
      item.unit_price_cents !== null && item.unit_price_cents !== undefined
        ? (item.unit_price_cents / 100).toFixed(2).replace(".", ",")
        : "";
    const input = window.prompt(
      `Prezzo unitario in € per "${item.product_label}" (lascia vuoto per rimuovere):`,
      current
    );
    if (input === null) return;
    state.busy = true;
    try {
      const updated = await api(
        `/api/orders/${encodeURIComponent(state.selectedDate)}/items/${item.id}/price`,
        {
          method: "PATCH",
          body: JSON.stringify({
            unit_price: input.trim() === "" ? null : input.trim(),
            user_name: userName,
          }),
        }
      );
      state.currentOrder = updated;
      renderOrderDetail();
      await loadOrders(true);
      showToast("Prezzo aggiornato");
    } catch (err) {
      showToast(err.message, true);
    } finally {
      state.busy = false;
    }
  }

  async function handleAddItem(e) {
    e.preventDefault();
    const userName = requireUserName();
    if (!userName) return;
    if (!state.selectedDate) {
      showToast("Crea o seleziona prima una data ordine", true);
      return;
    }

    const product = elProductInput.value.trim();
    const rawPrice = elPriceInput.value.trim();
    const quantity = parseInt(elQtyInput.value, 10);
    if (!product || !Number.isInteger(quantity) || quantity < 1) {
      elAddForm.reportValidity();
      return;
    }

    state.busy = true;
    try {
      const payload = {
        product,
        quantity,
        user_name: userName,
      };
      if (rawPrice !== "") {
        payload.unit_price = rawPrice;
      }
      const updated = await api(
        `/api/orders/${encodeURIComponent(state.selectedDate)}/items`,
        {
          method: "POST",
          body: JSON.stringify(payload),
        }
      );
      state.currentOrder = updated;
      // Clear inputs and refocus for fast multi-item entry
      elProductInput.value = "";
      elPriceInput.value = "";
      elQtyInput.value = "1";
      elProductInput.focus();
      renderOrderDetail();
      await loadOrders(true);
      showToast(`Aggiunto: ${product} (×${quantity})`);
    } catch (err) {
      showToast(err.message, true);
    } finally {
      state.busy = false;
    }
  }

  function openNewOrderDialog(defaultDate = todayIso()) {
    const userName = requireUserName();
    if (!userName) return;
    elNewOrderDate.value = defaultDate;
    elNewOrderTitle.value = "";
    elNewOrderMenu.value = "";
    elDialog.showModal();
    elNewOrderTitle.focus();
  }

  async function handleCreateOrder(e) {
    e.preventDefault();
    const userName = requireUserName();
    if (!userName) return;

    const orderDate = elNewOrderDate.value;
    if (!orderDate) return;

    state.busy = true;
    try {
      const created = await api("/api/orders", {
        method: "POST",
        body: JSON.stringify({
          order_date: orderDate,
          title: elNewOrderTitle.value.trim(),
          menu_url: elNewOrderMenu.value.trim(),
          user_name: userName,
        }),
      });
      elDialog.close();
      state.selectedDate = created.order_date;
      state.currentOrder = created;
      state.filterUserKey = null;
      window.history.replaceState(null, "", `#${created.order_date}`);
      await loadOrders(true);
      renderOrderDetail();
      elProductInput.focus();
      showToast("Ordine creato!");
    } catch (err) {
      // If order for that date already exists, jump to it gracefully
      if (err.message.includes("Esiste già")) {
        elDialog.close();
        await selectOrder(orderDate);
        showToast("Ordine già esistente per questa data: aperto!");
      } else {
        showToast(err.message, true);
      }
    } finally {
      state.busy = false;
    }
  }

  async function handleSaveMeta(e) {
    e.preventDefault();
    const userName = requireUserName();
    if (!userName) return;
    if (!state.selectedDate) {
      showToast("Crea o seleziona prima una data ordine", true);
      return;
    }

    state.busy = true;
    try {
      const updated = await api(
        `/api/orders/${encodeURIComponent(state.selectedDate)}`,
        {
          method: "PATCH",
          body: JSON.stringify({
            title: elEditTitle.value.trim(),
            menu_url: elEditMenu.value.trim(),
            user_name: userName,
          }),
        }
      );
      state.currentOrder = updated;
      state.editingMeta = false;
      renderOrderDetail();
      await loadOrders(true);
      showToast("Dettagli ordine aggiornati");
    } catch (err) {
      showToast(err.message, true);
    } finally {
      state.busy = false;
    }
  }

  async function handleToggleClosed() {
    const userName = requireUserName();
    if (!userName || !state.currentOrder) return;

    const nextClosed = !state.currentOrder.is_closed;
    state.busy = true;
    try {
      const updated = await api(
        `/api/orders/${encodeURIComponent(state.selectedDate)}`,
        {
          method: "PATCH",
          body: JSON.stringify({
            is_closed: nextClosed,
            user_name: userName,
          }),
        }
      );
      state.currentOrder = updated;
      renderOrderDetail();
      await loadOrders(true);
      showToast(nextClosed ? "Ordine chiuso 🔒" : "Ordine riaperto 🔓");
    } catch (err) {
      showToast(err.message, true);
    } finally {
      state.busy = false;
    }
  }

  // --- Init ---
  function init() {
    initThemeToggle();
    initFormAriaSync();

    try {
      const savedName = localStorage.getItem(STORAGE_NAME_KEY);
      if (savedName) {
        state.userName = savedName;
        elUserName.value = savedName;
      }
    } catch (_) {}

    elUserName.addEventListener("input", () => {
      state.userName = elUserName.value.trim().replace(/\s+/g, " ");
      try {
        if (state.userName) localStorage.setItem(STORAGE_NAME_KEY, state.userName);
        else localStorage.removeItem(STORAGE_NAME_KEY);
      } catch (_) {}
      if (state.currentOrder) renderItemsList(state.currentOrder);
    });

    elAddForm.addEventListener("submit", handleAddItem);
    $("btn-new-order").addEventListener("click", () => openNewOrderDialog(todayIso()));
    $("btn-start-today").addEventListener("click", () => openNewOrderDialog(todayIso()));
    $("btn-close-dialog").addEventListener("click", () => elDialog.close());
    $("btn-cancel-dialog").addEventListener("click", () => elDialog.close());
    elNewOrderForm.addEventListener("submit", handleCreateOrder);

    $("btn-edit-meta").addEventListener("click", () => {
      if (!state.currentOrder) return;
      state.editingMeta = true;
      elEditTitle.value = state.currentOrder.title || "";
      elEditMenu.value = state.currentOrder.menu_url || "";
      renderOrderDetail();
      elEditTitle.focus();
    });
    $("btn-cancel-meta").addEventListener("click", () => {
      state.editingMeta = false;
      renderOrderDetail();
    });
    elMetaForm.addEventListener("submit", handleSaveMeta);

    elToggleClosed.addEventListener("click", handleToggleClosed);
    $("btn-clear-filter").addEventListener("click", () => {
      state.filterUserKey = null;
      renderOrderDetail();
    });

    loadOrders(false);
    setInterval(refreshCurrentSilently, POLL_INTERVAL_MS);
  }

  document.addEventListener("DOMContentLoaded", init);
})();
