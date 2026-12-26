(() => {
  const ALLERGENS = ["peanut", "tree_nut", "dairy", "gluten", "egg", "soy", "shellfish"];
  const ORDER_STEPS = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];

  const state = {
    token: localStorage.getItem("twiggy_token") || "",
    user: null,
    cities: [],
    config: { confirm_threshold: 2000 },
    authMode: "login",
    pendingConfirmationId: null,
    ttsEnabled: false,
    activeStream: null,
    activeGroupCode: null,
    inFlight: false,
    lastSubmitAt: 0,
  };

  const $ = (id) => document.getElementById(id);

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function renderMdLite(text) {
    return esc(text)
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/`([^`]+)`/g, "<code>$1</code>");
  }

  async function api(path, opts = {}) {
    const headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
    if (state.token) headers["Authorization"] = `Bearer ${state.token}`;
    const res = await fetch(path, { ...opts, headers });
    const data = res.status === 204 ? {} : await res.json().catch(() => ({}));
    if (!res.ok) {
      const msg = data?.error?.message || `HTTP ${res.status}`;
      const err = new Error(msg);
      err.code = data?.error?.code || "ERROR";
      err.payload = data;
      throw err;
    }
    return data;
  }

  function buildAllergenChips(containerId, selected = []) {
    const el = $(containerId);
    el.innerHTML = ALLERGENS.map((a) => {
      const chk = selected.includes(a) ? "checked" : "";
      return `<label class="chip-check"><input type="checkbox" value="${a}" ${chk} />${a.replace("_", " ")}</label>`;
    }).join("");
  }

  function getSelectedAllergens(containerId) {
    return [...$(containerId).querySelectorAll("input:checked")].map((i) => i.value);
  }

  function populateCities() {
    for (const id of ["auth-city", "prof-city"]) {
      const sel = $(id);
      if (!sel) continue;
      sel.innerHTML = state.cities
        .map((c) => `<option value="${esc(c.city)}">${esc(c.city)}</option>`)
        .join("");
    }
  }

  // ------------------------------------------------------------------ bootstrap
  async function init() {
    const [citiesRes, cfgRes] = await Promise.all([api("/api/cities"), api("/api/config")]);
    state.cities = citiesRes.cities || [];
    state.config = cfgRes || { confirm_threshold: 2000 };
    populateCities();
    buildAllergenChips("auth-allergens", []);
    buildAllergenChips("prof-allergens", []);

    const params = new URLSearchParams(window.location.search);
    const groupCode = params.get("group");

    if (state.token) {
      try {
        const me = await api("/api/auth/me");
        state.user = me.user;
        hideAuthModal();
        await loadWorkspace();
      } catch {
        state.token = "";
        localStorage.removeItem("twiggy_token");
        showAuthModal();
      }
    } else {
      showAuthModal();
    }

    if (groupCode) {
      openGroupModal(groupCode);
    }
  }

  function showAuthModal() {
    $("auth-modal").classList.remove("hidden");
  }
  function hideAuthModal() {
    $("auth-modal").classList.add("hidden");
  }

  async function loadWorkspace() {
    renderProfile();
    await Promise.all([
      loadCart(),
      loadOrders(),
      loadPreferences(),
      loadSuggestions(),
      loadGuardrailEvents(),
      loadChatHistory(),
    ]);
  }

  function renderProfile() {
    if (!state.user) return;
    $("user-name").textContent = state.user.display_name;
    $("user-meta").textContent = `${state.user.city} · Budget ${state.user.default_budget ? "₹" + state.user.default_budget : "none"}`;
    $("user-address").textContent = state.user.address_line || "";
    const badges = [`<span class="pill pill-accent">${esc(state.user.diet)}</span>`];
    for (const a of state.user.allergens || []) {
      badges.push(`<span class="pill pill-err">no ${esc(a.replace("_", " "))}</span>`);
    }
    $("user-badges").innerHTML = badges.join("");
  }

  // ----------------------------------------------------------------------- cart
  async function loadCart() {
    const data = await api("/api/cart");
    renderCart(data.cart, data.budget, data.warnings || []);
  }

  function renderCart(cart, budget = null, warnings = []) {
    const items = cart?.items || [];
    if (!items.length) {
      $("cart-empty").classList.remove("hidden");
      $("cart-filled").classList.add("hidden");
      return;
    }
    $("cart-empty").classList.add("hidden");
    $("cart-filled").classList.remove("hidden");
    $("cart-rest-name").textContent = cart.restaurant_name || cart.restaurant_id || "";
    $("cart-eta").textContent = `ETA ~${cart.eta_minutes} min`;
    $("cart-items").innerHTML = items
      .map(
        (i) => `
      <div class="cart-line">
        <div>
          <div class="small"><strong>${esc(i.name)}</strong></div>
          <div class="tiny muted">₹${i.unit_price} × ${i.qty} = ₹${i.line_total}</div>
        </div>
        <div class="qty-ctrl">
          <button type="button" data-qty-id="${esc(i.dish_id)}" data-qty-val="${i.qty - 1}">−</button>
          <span class="small">${i.qty}</span>
          <button type="button" data-qty-id="${esc(i.dish_id)}" data-qty-val="${i.qty + 1}">+</button>
        </div>
      </div>`
      )
      .join("");

    $("cart-items").querySelectorAll("button[data-qty-id]").forEach((btn) => {
      btn.onclick = async () => {
        try {
          const res = await api(`/api/cart/items/${btn.dataset.qtyId}`, {
            method: "PATCH",
            body: JSON.stringify({ qty: Number(btn.dataset.qtyVal) }),
          });
          // Cart mutated directly -> invalidate any stale preview card & confirmation id.
          state.pendingConfirmationId = null;
          clearPreviewCards();
          renderCart(res.cart, res.budget, res.warnings || []);
        } catch (err) {
          alert(err.message);
        }
      };
    });

    $("tot-sub").textContent = `₹${cart.subtotal}`;
    $("tot-del").textContent = `₹${cart.delivery_fee}`;
    $("tot-tax").textContent = `₹${cart.tax}`;
    $("tot-grand").textContent = `₹${cart.total}`;

    const profBudget = budget?.profile_budget ?? state.user?.default_budget;
    if (profBudget) {
      $("budget-bar-wrap").classList.remove("hidden");
      const pct = Math.round((cart.total / profBudget) * 100);
      $("budget-label").textContent = `Profile budget ₹${profBudget}`;
      $("budget-pct").textContent = `${pct}%`;
      const fill = $("budget-fill");
      fill.style.width = `${Math.min(100, pct)}%`;
      fill.classList.toggle("over", cart.total > profBudget);
    } else {
      $("budget-bar-wrap").classList.add("hidden");
    }

    const warnEls = [];
    for (const w of warnings) {
      warnEls.push(`<div class="alert alert-warn">⚠️ ${esc(w)}</div>`);
    }
    if (!warnings.length && cart.total > (state.config.confirm_threshold || 2000)) {
      warnEls.push(`<div class="alert alert-warn">⚠️ Above ₹${state.config.confirm_threshold}: explicit extra confirmation required.</div>`);
    }
    $("cart-warnings").innerHTML = warnEls.join("");
  }

  // --------------------------------------------------------------------- orders
  async function loadOrders() {
    const res = await api("/api/orders?limit=8");
    const orders = res.orders || [];
    if (!orders.length) {
      $("orders-list").innerHTML = `<div class="tiny muted">No orders yet.</div>`;
      return;
    }
    $("orders-list").innerHTML = orders
      .map((o) => {
        const pillCls =
          o.status === "DELIVERED" ? "pill-ok" : o.status === "CANCELLED" ? "pill-err" : "pill-accent";
        const active = !["DELIVERED", "CANCELLED"].includes(o.status);
        const cancellable = ["PLACED", "ACCEPTED"].includes(o.status);
        return `
        <div class="order-mini">
          <div class="row-between">
            <strong class="small">${esc(o.restaurant_name)}</strong>
            <span class="pill ${pillCls}">${esc(o.status)}</span>
          </div>
          <div class="tiny muted">₹${o.total} · ${esc(o.order_id.slice(0, 8))}…</div>
          <div class="row gap-6" style="margin-top:6px;">
            <button class="link-btn" type="button" data-track="${esc(o.order_id)}">Track live</button>
            ${active ? `<button class="link-btn" type="button" data-advance="${esc(o.order_id)}">Advance</button>` : ""}
            ${cancellable ? `<button class="link-btn danger" type="button" data-cancel="${esc(o.order_id)}">Cancel</button>` : ""}
          </div>
        </div>`;
      })
      .join("");

    $("orders-list").querySelectorAll("[data-track]").forEach((b) => {
      b.onclick = () => openLiveTracker(b.dataset.track);
    });
    $("orders-list").querySelectorAll("[data-advance]").forEach((b) => {
      b.onclick = async () => {
        await api(`/api/orders/${b.dataset.advance}/advance`, { method: "POST" });
        await loadOrders();
      };
    });
    $("orders-list").querySelectorAll("[data-cancel]").forEach((b) => {
      b.onclick = async () => {
        try {
          await api(`/api/orders/${b.dataset.cancel}/cancel`, {
            method: "POST",
            body: JSON.stringify({ reason: "Cancelled from sidebar" }),
          });
          await loadOrders();
        } catch (err) {
          alert(err.message);
        }
      };
    });
  }

  function openLiveTracker(orderId) {
    if (state.activeStream) {
      state.activeStream.close();
      state.activeStream = null;
    }
    const existing = document.querySelector(`[data-tracker-id="${orderId}"]`);
    let card = existing;
    if (!card) {
      const wrap = document.createElement("div");
      wrap.className = "msg assistant";
      wrap.innerHTML = `<div class="tracker-card" data-tracker-id="${esc(orderId)}">Connecting live tracker…</div>`;
      removeEmptyChat();
      $("chat-messages").appendChild(wrap);
      card = wrap.querySelector(".tracker-card");
      scrollChatBottom();
    }

    const es = new EventSource(`/api/orders/${orderId}/stream?token=${encodeURIComponent(state.token)}`);
    state.activeStream = es;
    const render = (data) => {
      const idx = ORDER_STEPS.indexOf(data.status);
      const isCancelled = data.status === "CANCELLED";
      const stepsHtml = ORDER_STEPS.map((s, i) => {
        const cls = isCancelled ? "" : i < idx ? "done" : i === idx ? "current" : "";
        return `<div class="step-dot ${cls}">${s.replace(/_/g, " ")}</div>`;
      }).join("");
      const lastNote = (data.timeline || []).slice(-1)[0]?.note || "";
      card.innerHTML = `
        <div class="row-between">
          <strong>Live Order Tracker</strong>
          <span class="pill ${isCancelled ? "pill-err" : data.status === "DELIVERED" ? "pill-ok" : "pill-accent"}">${esc(data.status)}</span>
        </div>
        <div class="tiny muted">Order ${esc(data.order_id.slice(0, 8))}… ${data.eta_minutes != null ? "· ETA ~" + data.eta_minutes + " min" : ""}</div>
        <div class="steps-bar">${stepsHtml}</div>
        <div class="tiny muted">${esc(lastNote)}</div>`;
      loadOrders();
    };
    es.addEventListener("status", (e) => render(JSON.parse(e.data)));
    es.addEventListener("done", (e) => {
      render(JSON.parse(e.data));
      es.close();
      state.activeStream = null;
    });
    es.onerror = () => {
      es.close();
      state.activeStream = null;
    };
  }

  // ------------------------------------------------ G2 prefs, suggestions, logs
  async function loadPreferences() {
    const res = await api("/api/preferences");
    if (res.usual_dishes && res.usual_dishes.length) {
      const top = res.usual_dishes[0];
      $("usual-card").classList.remove("hidden");
      $("usual-body").innerHTML = `<strong>${esc(top.name)}</strong><div class="tiny muted">${esc(top.restaurant_name)} · ordered ${top.total_qty}×</div>`;
    } else {
      $("usual-card").classList.add("hidden");
    }
  }

  async function loadSuggestions() {
    const res = await api("/api/suggestions");
    $("suggestions-label").textContent = res.headline || "Suggestions";
    const list = res.suggestions || [];
    if (!list.length) {
      $("suggestions-list").innerHTML = `<div class="tiny muted">No suggestions fit your budget right now.</div>`;
      return;
    }
    $("suggestions-list").innerHTML = list
      .map(
        (s) => `
      <button class="sugg-btn" type="button" data-dish-prompt="Add ${esc(s.dish_id)}">
        <div><strong>${esc(s.dish_name)}</strong></div>
        <div class="tiny muted">${esc(s.restaurant_name)} · ₹${s.total_estimate} · ${s.eta_minutes}m</div>
      </button>`
      )
      .join("");
    $("suggestions-list").querySelectorAll("[data-dish-prompt]").forEach((b) => {
      b.onclick = () => sendMessage(b.dataset.dishPrompt);
    });
  }

  async function loadGuardrailEvents() {
    const res = await api("/api/guardrail-events?limit=8");
    const evs = res.events || [];
    if (!evs.length) {
      $("guardrail-log").innerHTML = `<div class="tiny muted">No blocks yet — all checks active.</div>`;
      return;
    }
    $("guardrail-log").innerHTML = evs
      .map((e) => {
        const cls = e.rule.includes("BLOCK") ? "pill-err" : e.rule.includes("injection") ? "pill-warn" : "pill-accent";
        return `<div><span class="pill ${cls}">${esc(e.rule)}</span> <span class="tiny muted">${esc(e.dish_id || e.restaurant_id || "")}</span></div>`;
      })
      .join("");
  }

  // ------------------------------------------------------------------ browsing
  async function browseRestaurants(query = "") {
    const url = query
      ? `/api/restaurants?q=${encodeURIComponent(query)}&limit=6`
      : `/api/restaurants?limit=6`;
    const res = await api(url);
    const list = res.results || [];
    if (!list.length) {
      $("browse-results").innerHTML = `<div class="small muted">No safe open restaurants matched "${esc(query)}".</div>`;
      return;
    }
    $("browse-results").innerHTML = list
      .map(
        (r) => `
      <div class="rest-card">
        <div class="row-between">
          <strong class="small">${esc(r.name)}</strong>
          <span class="pill pill-ok">★ ${r.rating}</span>
        </div>
        <div class="tiny muted">${esc(r.cuisine)} · ETA ~${r.eta_minutes} min</div>
        <div style="margin-top:6px;">
          ${(r.matching_dishes || [])
            .slice(0, 4)
            .map(
              (d) => `
            <div class="dish-row">
              <div>
                <div class="small">${esc(d.name)}</div>
                <div class="tiny muted">${esc(d.dish_id)} · ₹${d.price} (est. ₹${d.total_estimate})</div>
              </div>
              <button class="btn btn-soft btn-sm" type="button" data-add-dish="${esc(d.dish_id)}">Add</button>
            </div>`
            )
            .join("")}
        </div>
      </div>`
      )
      .join("");

    $("browse-results").querySelectorAll("[data-add-dish]").forEach((btn) => {
      btn.onclick = async () => {
        try {
          const out = await api("/api/cart/items", {
            method: "POST",
            body: JSON.stringify({ dish_id: btn.dataset.addDish, qty: 1 }),
          });
          renderCart(out.cart, null, out.warnings || []);
          switchRightTab("cart");
        } catch (err) {
          alert(`${err.code}: ${err.message}`);
          loadGuardrailEvents();
        }
      };
    });
  }

  function switchRightTab(tab) {
    const isCart = tab === "cart";
    $("right-tab-cart").classList.toggle("active", isCart);
    $("right-tab-browse").classList.toggle("active", !isCart);
    $("cart-panel").classList.toggle("hidden", !isCart);
    $("browse-panel").classList.toggle("hidden", isCart);
    if (!isCart) browseRestaurants($("browse-query").value.trim());
  }

  // ----------------------------------------------------------------------- chat
  function removeEmptyChat() {
    const e = $("chat-messages").querySelector(".empty-chat");
    if (e) e.remove();
  }

  function scrollChatBottom() {
    const c = $("chat-messages");
    c.scrollTop = c.scrollHeight;
  }

  function appendUserBubble(text) {
    removeEmptyChat();
    const d = document.createElement("div");
    d.className = "msg user";
    d.innerHTML = `<div class="bubble">${esc(text)}</div>`;
    $("chat-messages").appendChild(d);
    scrollChatBottom();
  }

  function createAssistantShell() {
    removeEmptyChat();
    const d = document.createElement("div");
    d.className = "msg assistant";
    d.innerHTML = `
      <div class="trace-wrap"></div>
      <div class="bubble">…</div>
      <div class="extras stack gap-8"></div>`;
    $("chat-messages").appendChild(d);
    scrollChatBottom();
    return {
      root: d,
      trace: d.querySelector(".trace-wrap"),
      bubble: d.querySelector(".bubble"),
      extras: d.querySelector(".extras"),
    };
  }

  function addTraceCard(traceEl, callData) {
    const card = document.createElement("div");
    card.className = "trace-item";
    const okPill = callData.ok
      ? `<span class="pill pill-ok">OK · ${callData.latency_ms}ms</span>`
      : `<span class="pill pill-err">${esc(callData.error_code || "ERR")}</span>`;
    card.innerHTML = `
      <div class="trace-head">
        <span class="trace-name">⚙ ${esc(callData.tool)}</span>
        <span class="tiny muted" style="flex:1; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">${esc(callData.summary || "")}</span>
        ${okPill}
      </div>
      <div class="trace-body hidden">${esc(JSON.stringify({ arguments: callData.arguments, result: callData.result }, null, 2))}</div>`;
    card.querySelector(".trace-head").onclick = () => card.querySelector(".trace-body").classList.toggle("hidden");
    traceEl.appendChild(card);
    scrollChatBottom();
  }

  function addDishChips(containerEl, chips) {
    if (!Array.isArray(chips) || !chips.length) return;
    const row = document.createElement("div");
    row.className = "chip-grid";
    row.style.marginTop = "4px";
    for (const c of chips) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "chip";
      btn.textContent = c.label || (c.dish_id ? `Add ${c.dish_id}` : c.prompt || "Select");
      const msg = c.dish_id ? `Add ${c.dish_id}` : c.prompt;
      if (msg) btn.onclick = () => sendMessage(msg);
      row.appendChild(btn);
    }
    containerEl.appendChild(row);
    scrollChatBottom();
  }

  function clearPreviewCards() {
    document.querySelectorAll("#chat-messages .preview-card").forEach((el) => el.remove());
  }

  function addPreviewCard(extrasEl, preview) {
    // Fix 5: keep at most one active preview card so add + Preview Order never stack.
    clearPreviewCards();
    const warn = preview.requires_extra_confirm;
    const card = document.createElement("div");
    card.className = `preview-card ${warn ? "extra-warn" : ""}`;
    card.innerHTML = `
      <div class="row-between">
        <strong>${warn ? "⚠️ Extra Confirmation Required" : "Order Preview Ready"}</strong>
        <span class="tiny muted">ID ${esc(preview.confirmation_id.slice(0, 8))}…</span>
      </div>
      <div class="small" style="margin:6px 0;">${esc(preview.summary_text)}</div>
      <div class="row gap-8">
        <button class="btn btn-primary btn-sm" type="button" data-confirm-yes="1">Yes, Place Order</button>
        <button class="btn btn-ghost btn-sm" type="button" data-confirm-no="1">No, Hold On</button>
      </div>`;
    card.querySelector("[data-confirm-yes]").onclick = () => sendMessage("yes");
    card.querySelector("[data-confirm-no]").onclick = () => sendMessage("no");
    extrasEl.appendChild(card);
    scrollChatBottom();
  }

  async function loadChatHistory() {
    const res = await api("/api/chat/history");
    state.pendingConfirmationId = res.pending_confirmation_id || null;
    const msgs = res.messages || [];
    if (!msgs.length) return;
    $("chat-messages").innerHTML = "";
    let lastPreviewShell = null;
    let lastPreviewData = null;
    for (const m of msgs) {
      if (m.role === "user") {
        appendUserBubble(m.content);
      } else {
        const shell = createAssistantShell();
        shell.bubble.innerHTML = renderMdLite(m.content);
        for (const t of m.meta?.trace || []) addTraceCard(shell.trace, t);
        if (m.meta?.chips?.length) addDishChips(shell.extras, m.meta.chips);
        if (m.meta?.preview) {
          lastPreviewShell = shell;
          lastPreviewData = m.meta.preview;
        }
      }
    }
    if (state.pendingConfirmationId && lastPreviewShell && lastPreviewData) {
      addPreviewCard(lastPreviewShell.extras, lastPreviewData);
    }
    scrollChatBottom();
  }

  async function sendMessage(text) {
    const clean = (text || "").trim();
    if (!clean) return;
    const now = Date.now();
    // Fix 5: strictly one turn at a time + ignore rapid double-submits within 400ms.
    if (state.inFlight || now - state.lastSubmitAt < 400) return;
    state.inFlight = true;
    state.lastSubmitAt = now;

    const inputEl = $("chat-input");
    const sendBtn = $("send-btn");
    inputEl.value = "";
    inputEl.disabled = true;
    sendBtn.disabled = true;

    appendUserBubble(clean);
    const shell = createAssistantShell();
    let streamed = "";
    const pendingArgs = {};

    try {
      const resp = await fetch("/api/chat", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${state.token}`,
        },
        body: JSON.stringify({
          message: clean,
          confirmation_id: state.pendingConfirmationId,
        }),
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);

      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buf = "";

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        const parts = buf.split("\n\n");
        buf = parts.pop() || "";

        for (const block of parts) {
          let evName = "message";
          let dataLine = "";
          for (const line of block.split("\n")) {
            if (line.startsWith("event:")) evName = line.slice(6).trim();
            if (line.startsWith("data:")) dataLine += line.slice(5).trim();
          }
          if (!dataLine) continue;
          const payload = JSON.parse(dataLine);

          if (evName === "tool_call") {
            pendingArgs[payload.tool] = payload.arguments;
          } else if (evName === "tool_result") {
            addTraceCard(shell.trace, { ...payload, arguments: pendingArgs[payload.tool] });
            if (payload.error_code === "CART_CHANGED") {
              state.pendingConfirmationId = null;
              clearPreviewCards();
            }
          } else if (evName === "cart_update") {
            renderCart(payload);
          } else if (evName === "dish_chips") {
            addDishChips(shell.extras, payload.chips || []);
          } else if (evName === "preview") {
            state.pendingConfirmationId = payload.confirmation_id;
            addPreviewCard(shell.extras, payload);
          } else if (evName === "order_update") {
            const oid = payload.order?.order_id || payload.order_id;
            if (oid) {
              loadOrders();
              openLiveTracker(oid);
            }
          } else if (evName === "delta") {
            streamed += payload.text || "";
            shell.bubble.innerHTML = renderMdLite(streamed);
            scrollChatBottom();
          } else if (evName === "done") {
            state.pendingConfirmationId = payload.pending_confirmation_id || null;
            if (!streamed && payload.reply) {
              streamed = payload.reply;
              shell.bubble.innerHTML = renderMdLite(streamed);
            }
            if (state.ttsEnabled && streamed && "speechSynthesis" in window) {
              const utter = new SpeechSynthesisUtterance(streamed.replace(/\*\*/g, "").replace(/`/g, ""));
              utter.rate = 1.05;
              window.speechSynthesis.speak(utter);
            }
          }
        }
      }
      loadGuardrailEvents();
      loadPreferences();
    } catch (err) {
      shell.bubble.textContent = `Error: ${err.message}`;
    } finally {
      state.inFlight = false;
      inputEl.disabled = false;
      sendBtn.disabled = false;
      inputEl.focus();
    }
  }

  // ---------------------------------------------------------------- group order
  async function openGroupModal(code) {
    state.activeGroupCode = code.toUpperCase();
    $("group-modal").classList.remove("hidden");
    $("group-error").classList.add("hidden");
    try {
      const g = await api(`/api/group-orders/${state.activeGroupCode}`);
      $("group-modal-title").textContent = `${g.title} (${g.share_code})`;
      const shareUrl = `${window.location.origin}/?group=${g.share_code}`;
      $("group-modal-meta").innerHTML = `City: <strong>${esc(g.city)}</strong> · Total: <strong>₹${g.total}</strong> · Link: <code>${esc(shareUrl)}</code>`;
      $("group-items-list").innerHTML = (g.items || []).length
        ? g.items.map((i) => `<div class="cart-line"><div class="small"><strong>${esc(i.participant)}</strong>: ${i.qty}× ${esc(i.name)}</div><span class="small">₹${i.line_total}</span></div>`).join("")
        : `<div class="tiny muted">No items added yet. Share the link above!</div>`;
      $("group-merge-btn").classList.toggle("hidden", !state.token || !(g.items || []).length);
    } catch (err) {
      $("group-error").textContent = err.message;
      $("group-error").classList.remove("hidden");
    }
  }

  // ----------------------------------------------------------------- event wires
  $("tab-login").onclick = () => {
    state.authMode = "login";
    $("tab-login").classList.add("active");
    $("tab-signup").classList.remove("active");
    $("signup-extra").classList.add("hidden");
    $("auth-submit").textContent = "Log in";
  };
  $("tab-signup").onclick = () => {
    state.authMode = "signup";
    $("tab-signup").classList.add("active");
    $("tab-login").classList.remove("active");
    $("signup-extra").classList.remove("hidden");
    $("auth-submit").textContent = "Create Account";
  };

  $("auth-form").onsubmit = async (e) => {
    e.preventDefault();
    $("auth-error").classList.add("hidden");
    const email = $("auth-email").value.trim();
    const password = $("auth-password").value;
    try {
      let res;
      if (state.authMode === "login") {
        res = await api("/api/auth/login", { method: "POST", body: JSON.stringify({ email, password }) });
      } else {
        const bVal = $("auth-budget").value;
        res = await api("/api/auth/signup", {
          method: "POST",
          body: JSON.stringify({
            email,
            password,
            display_name: $("auth-name").value.trim() || undefined,
            city: $("auth-city").value,
            diet: $("auth-diet").value,
            budget: bVal ? Number(bVal) : null,
            address_line: $("auth-address").value.trim() || undefined,
            allergens: getSelectedAllergens("auth-allergens"),
          }),
        });
      }
      state.token = res.token;
      state.user = res.user;
      localStorage.setItem("twiggy_token", res.token);
      hideAuthModal();
      await loadWorkspace();
    } catch (err) {
      $("auth-error").textContent = err.message;
      $("auth-error").classList.remove("hidden");
    }
  };

  $("demo-btn").onclick = async () => {
    const email = `demo_${Date.now()}@twiggy.local`;
    const res = await api("/api/auth/signup", {
      method: "POST",
      body: JSON.stringify({
        email,
        password: "demo-password-123",
        display_name: "Demo Foodie",
        city: "Bengaluru",
        diet: "veg",
        allergens: ["peanut"],
        budget: 500,
        address_line: "100ft Rd, Indiranagar, Bengaluru",
      }),
    });
    state.token = res.token;
    state.user = res.user;
    localStorage.setItem("twiggy_token", res.token);
    hideAuthModal();
    await loadWorkspace();
  };

  $("logout-btn").onclick = async () => {
    await api("/api/auth/logout", { method: "POST" }).catch(() => {});
    state.token = "";
    state.user = null;
    state.pendingConfirmationId = null;
    localStorage.removeItem("twiggy_token");
    $("chat-messages").innerHTML = "";
    showAuthModal();
  };

  $("edit-profile-btn").onclick = () => {
    if (!state.user) return;
    $("prof-city").value = state.user.city;
    $("prof-diet").value = state.user.diet;
    $("prof-budget").value = state.user.default_budget || "";
    $("prof-address").value = state.user.address_line || "";
    buildAllergenChips("prof-allergens", state.user.allergens || []);
    $("profile-modal").classList.remove("hidden");
  };
  $("close-profile-btn").onclick = () => $("profile-modal").classList.add("hidden");

  $("profile-form").onsubmit = async (e) => {
    e.preventDefault();
    const bVal = $("prof-budget").value;
    const res = await api("/api/profile", {
      method: "PATCH",
      body: JSON.stringify({
        city: $("prof-city").value,
        diet: $("prof-diet").value,
        budget: bVal ? Number(bVal) : null,
        address_line: $("prof-address").value.trim(),
        allergens: getSelectedAllergens("prof-allergens"),
      }),
    });
    state.user = res.user;
    $("profile-modal").classList.add("hidden");
    renderProfile();
    await Promise.all([loadCart(), loadSuggestions()]);
  };

  $("chat-form").onsubmit = (e) => {
    e.preventDefault();
    sendMessage($("chat-input").value);
  };
  $("quick-chips").querySelectorAll(".chip").forEach((c) => {
    c.onclick = () => sendMessage(c.dataset.prompt);
  });
  $("clear-chat-btn").onclick = async () => {
    await api("/api/chat/history", { method: "DELETE" });
    state.pendingConfirmationId = null;
    $("chat-messages").innerHTML = `<div class="empty-chat"><div class="empty-icon">✨</div><h2>Fresh conversation started</h2><p class="muted">Tell me what you'd like to eat.</p></div>`;
  };
  $("tts-toggle-btn").onclick = () => {
    state.ttsEnabled = !state.ttsEnabled;
    $("tts-toggle-btn").textContent = state.ttsEnabled ? "🔊 TTS" : "🔇 TTS";
  };

  // Bonus: Voice input via Web Speech API
  $("mic-btn").onclick = () => {
    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRec) {
      alert("Speech recognition is not supported in this browser.");
      return;
    }
    const rec = new SpeechRec();
    rec.lang = "en-IN";
    rec.interimResults = false;
    $("mic-btn").classList.add("recording");
    rec.onresult = (ev) => {
      const transcript = ev.results[0][0].transcript;
      $("chat-input").value = transcript;
      sendMessage(transcript);
    };
    rec.onend = () => $("mic-btn").classList.remove("recording");
    rec.onerror = () => $("mic-btn").classList.remove("recording");
    rec.start();
  };

  $("order-usual-btn").onclick = () => sendMessage("Order my usual");
  $("refresh-orders-btn").onclick = loadOrders;
  $("clear-cart-btn").onclick = async () => {
    const res = await api("/api/cart", { method: "DELETE" });
    state.pendingConfirmationId = null;
    clearPreviewCards();
    renderCart(res.cart, res.budget, res.warnings || []);
  };
  $("preview-cart-btn").onclick = () => sendMessage("preview order");

  $("right-tab-cart").onclick = () => switchRightTab("cart");
  $("right-tab-browse").onclick = () => switchRightTab("browse");
  $("browse-form").onsubmit = (e) => {
    e.preventDefault();
    browseRestaurants($("browse-query").value.trim());
  };

  $("create-group-btn").onclick = async () => {
    const g = await api("/api/group-orders", { method: "POST", body: JSON.stringify({ title: `${state.user?.display_name || "Team"}'s Order` }) });
    const url = `${window.location.origin}/?group=${g.share_code}`;
    $("group-status").innerHTML = `Code <strong>${esc(g.share_code)}</strong><br/><a href="${esc(url)}">${esc(url)}</a>`;
    openGroupModal(g.share_code);
  };
  $("close-group-btn").onclick = () => $("group-modal").classList.add("hidden");
  $("group-add-btn").onclick = async () => {
    $("group-error").classList.add("hidden");
    try {
      await api(`/api/group-orders/${state.activeGroupCode}/items`, {
        method: "POST",
        body: JSON.stringify({
          participant: $("group-participant").value.trim() || "Friend",
          dish_id: $("group-dish-id").value.trim().toUpperCase(),
          qty: 1,
        }),
      });
      openGroupModal(state.activeGroupCode);
    } catch (err) {
      $("group-error").textContent = `${err.code}: ${err.message}`;
      $("group-error").classList.remove("hidden");
    }
  };
  $("group-merge-btn").onclick = async () => {
    try {
      const res = await api(`/api/group-orders/${state.activeGroupCode}/merge`, { method: "POST" });
      state.pendingConfirmationId = null;
      clearPreviewCards();
      renderCart(res.cart, res.budget, res.warnings || []);
      $("group-modal").classList.add("hidden");
      switchRightTab("cart");
    } catch (err) {
      $("group-error").textContent = err.message;
      $("group-error").classList.remove("hidden");
    }
  };

  init();
})();
