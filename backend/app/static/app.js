// Twiggy Genie web app. Plain JavaScript, no build step.
// All text from the server is inserted with textContent (never innerHTML), so
// restaurant data can't inject HTML or scripts into the page.

const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];
const DIETS = { veg: "Vegetarian", jain: "Jain", eggetarian: "Eggetarian", nonveg: "Non-veg" };
const ALLERGENS = ["peanut", "tree_nut", "dairy", "gluten", "soy", "egg", "shellfish"];
// Shown only if /api/suggestions can't be reached; deliberately diet-neutral.
const FALLBACK_SUGGESTIONS = [
  "Something spicy under Rs 300 that arrives in 30 minutes",
  "A light lunch under Rs 250",
  "Surprise me with something popular",
];
const STEPS = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];

const state = {
  token: localStorage.getItem("tg_token"),
  sessionId: localStorage.getItem("tg_session"),
  user: null,
  busy: false,
  trackingOrder: null,
};

// ---------- small helpers ----------
const $ = (sel) => document.querySelector(sel);
function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v);
  }
  for (const c of children.flat()) node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return node;
}
const rupees = (n) => `Rs ${Number(n).toLocaleString("en-IN")}`;

async function api(path, { method = "GET", body } = {}) {
  const headers = { "Content-Type": "application/json" };
  if (state.token) headers.Authorization = `Bearer ${state.token}`;
  const res = await fetch(path, { method, headers, body: body ? JSON.stringify(body) : undefined });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = data.message || (Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join("; ") : data.detail);
    throw new Error(detail || `HTTP ${res.status}`);
  }
  return data;
}

// Read a Server-Sent Events stream from fetch (EventSource can't send the Authorization header).
async function readSSE(response, onEvent) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let cut;
    while ((cut = buffer.indexOf("\n\n")) >= 0) {
      const chunk = buffer.slice(0, cut);
      buffer = buffer.slice(cut + 2);
      const data = chunk.split("\n").filter((l) => l.startsWith("data: ")).map((l) => l.slice(6)).join("\n");
      if (data) onEvent(JSON.parse(data));
    }
  }
}

// ---------- sign-in screen ----------
function fillProfileInputs(form) {
  for (const s of form.querySelectorAll("select[name=city]")) s.replaceChildren(...CITIES.map((c) => el("option", { value: c }, c)));
  for (const s of form.querySelectorAll("select[name=diet]"))
    s.replaceChildren(...Object.entries(DIETS).map(([v, t]) => el("option", { value: v }, t)));
  for (const box of form.querySelectorAll("[data-allergens]"))
    box.replaceChildren(...ALLERGENS.map((a) => el("label", {}, el("input", { type: "checkbox", value: a }), a.replace("_", " "))));
}
const checked = (form) => [...form.querySelectorAll("[data-allergens] input:checked")].map((i) => i.value);

function showAuthError(e) { $("#auth-error").textContent = e.message; }

function setupAuth() {
  document.querySelectorAll("#auth form").forEach(fillProfileInputs);
  document.querySelectorAll(".tab").forEach((tab) =>
    tab.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t === tab));
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("hidden", p.id !== `${tab.dataset.tab}-form`));
      $("#auth-error").textContent = "";
    }),
  );

  $("#demo-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target;
    try {
      const { token } = await api("/api/eval/token", {
        method: "POST",
        body: { city: f.city.value, diet: f.diet.value, allergens: checked(f), budget: Number(f.budget.value) || 500 },
      });
      await signedIn(token);
    } catch (err) { showAuthError(err); }
  });

  $("#login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const r = await api("/api/auth/login", { method: "POST", body: { email: e.target.email.value, password: e.target.password.value } });
      await signedIn(r.token);
    } catch (err) { showAuthError(err); }
  });

  $("#signup-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target;
    try {
      const r = await api("/api/auth/signup", {
        method: "POST",
        body: {
          name: f.name.value, email: f.email.value, password: f.password.value, address: f.address.value,
          city: f.city.value, diet: f.diet.value, allergens: checked(f), default_budget: Number(f.default_budget.value) || 500,
        },
      });
      await signedIn(r.token);
    } catch (err) { showAuthError(err); }
  });
}

async function signedIn(token) {
  state.token = token;
  localStorage.setItem("tg_token", token);
  newChat();
  await boot();
}

// ---------- chat ----------
function addMessage(role, text) {
  const node = el("div", { class: `msg ${role}` }, text);
  $("#messages").append(node);
  node.scrollIntoView({ block: "end" });
  return node;
}

// One tap picks an option: the chip sends the choice as the user's own message, which is the
// permission Genie needs before it relaxes a preference.
function showOptions(options) {
  $("#suggestions").replaceChildren(...options.map((o) => el("button", {
    type: "button", class: "option-chip",
    onclick: () => send(`Option ${o.option}: ${o.dish_name} from ${o.restaurant_name}`),
  }, `Option ${o.option} · ${o.dish_name} · Rs ${o.price} · ${o.eta_minutes} min`)));
}

// "Genie is thinking" line with animated dots; its text follows the server's status events.
function showStatus(text) {
  const node = el("div", { class: "msg status", role: "status", "aria-live": "polite" },
    el("span", { class: "dots", "aria-hidden": "true" }, el("i"), el("i"), el("i")),
    el("span", { class: "status-text" }, text));
  $("#messages").append(node);
  node.scrollIntoView({ block: "end" });
  return node;
}

// A friendly "couldn't answer" card with a one-tap retry of the same message.
// With no retryText (e.g. the daily limit is used up) there is no button: retrying cannot help.
function addProblem(message, retryText) {
  const card = el("div", { class: "msg problem" },
    el("span", { class: "problem-icon", "aria-hidden": "true" }, "🧑‍🍳"),
    el("span", {}, message));
  if (retryText) {
    const retry = el("button", { class: "retry", type: "button" }, "Try again");
    retry.addEventListener("click", () => {
      if (state.busy) return;
      card.remove();
      send(retryText, true);
    });
    card.append(retry);
  }
  $("#messages").append(card);
  card.scrollIntoView({ block: "end" });
  return card;
}

function summarize(name, ok, data) {
  if (!ok) return String(data).replace(/^Error executing tool \w+: /, "");
  if (name === "search_restaurants") {
    const alts = (data.alternatives || []).length;
    return data.count || !alts ? `${data.count} restaurant(s) found` : `no exact match · ${alts} alternative(s)`;
  }
  if (name === "get_menu") return `${data.dishes.length} dishes at ${data.restaurant.name}`;
  if (name === "preview_order") return `Preview: ${rupees(data.cart.total)}, ~${data.cart.eta_minutes} min`;
  if (["add_to_cart", "update_cart_item", "clear_cart", "view_cart"].includes(name)) return `Cart: ${data.item_count} item(s), ${rupees(data.total)}`;
  if (data && data.order_id) return `${data.order_id}: ${data.status}`;
  return "done";
}

function addTrace(container, event, args) {
  const label = el("summary", { class: event.ok ? "ok" : "bad" }, `${event.name}  ·  ${summarize(event.name, event.ok, event.data)}`);
  const body = el("pre", {}, `arguments: ${JSON.stringify(args, null, 1)}\n\nresult: ${typeof event.data === "string" ? event.data : JSON.stringify(event.data, null, 1)}`);
  container.append(el("details", {}, label, body));
  container.scrollIntoView({ block: "end" });
}

async function send(text, retrying = false) {
  if (state.busy || !text.trim()) return;
  state.busy = true;
  $("#send").disabled = true;
  $("#suggestions").replaceChildren();
  if (!retrying) addMessage("user", text);  // a retry re-sends the message already shown
  const viaVoice = voice.fromVoice;  // spoken questions get spoken answers
  voice.fromVoice = false;

  const trace = el("div", { class: "trace" });
  $("#messages").append(trace);
  // Instant feedback: shown before the request even leaves, then updated by the server's
  // status events ("Searching restaurants…") until the reply starts streaming.
  let status = showStatus("Thinking…");
  const clearStatus = () => { if (status) { status.remove(); status = null; } };
  let bubble = null;
  let options = [];  // alternatives from a search with no exact match, offered as chips after the reply
  const pendingArgs = {};
  let reply = "";

  try {
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${state.token}` },
      body: JSON.stringify({ message: text, session_id: state.sessionId }),
    });
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      throw new Error(data.detail || data.message || `HTTP ${res.status}`);
    }
    await readSSE(res, (ev) => {
      if (ev.type === "session") {
        state.sessionId = ev.session_id;
        localStorage.setItem("tg_session", ev.session_id);
      } else if (ev.type === "status") {
        if (!status) status = showStatus(ev.text);
        status.querySelector(".status-text").textContent = ev.text;
        $("#messages").append(status);  // keep it last, under any tool trace
        status.scrollIntoView({ block: "end" });
      } else if (ev.type === "text") {
        clearStatus();
        if (!bubble) { bubble = addMessage("assistant typing", ""); }
        reply += ev.delta;
        bubble.textContent = reply;
        bubble.scrollIntoView({ block: "end" });
      } else if (ev.type === "text_reset") {
        // The server is retrying a malformed reply: drop what was streamed so far.
        if (bubble) { bubble.remove(); bubble = null; reply = ""; }
      } else if (ev.type === "tool_call") {
        // Text before a tool call was the model thinking aloud; start a new bubble after the tools.
        if (bubble) { bubble.classList.remove("typing"); bubble = null; reply = ""; }
        pendingArgs[ev.id] = ev.arguments;
      } else if (ev.type === "tool_result") {
        addTrace(trace, ev, pendingArgs[ev.id]);
        if (ev.ok && ev.name === "search_restaurants") options = ev.data.alternatives || [];
      } else if (ev.type === "cart") {
        renderCart(ev.cart);
      } else if (ev.type === "order") {
        renderOrder(ev.order);
        if (!["DELIVERED", "CANCELLED"].includes(ev.order.status)) trackOrder(ev.order.order_id);
      } else if (ev.type === "error") {
        clearStatus();
        if (bubble) { bubble.remove(); bubble = null; reply = ""; }
        addProblem(ev.message, ev.code === "closed" ? null : text);
      } else if (ev.type === "done") {
        clearStatus();
        if (bubble) bubble.classList.remove("typing");
        if (options.length) showOptions(options);
        if (ev.reply) speak(ev.reply, viaVoice);
      }
    });
  } catch (err) {
    clearStatus();
    addProblem(err.message || "Sorry, something went wrong. Please try again.", text);
  } finally {
    clearStatus();
    state.busy = false;
    $("#send").disabled = false;
    $("#chat-input").focus();
  }
}

function newChat() {
  state.sessionId = null;
  localStorage.removeItem("tg_session");
  $("#messages").replaceChildren();
  addMessage("assistant", "Hi! I'm Genie. Tell me what you feel like eating: a dish, a cuisine, a budget or how fast you need it.");
  loadSuggestions();
}

// Quick prompts built on the server for this user: their city, diet, allergens, usual orders and
// the time of day. A vegetarian never sees a chicken dish here.
async function loadSuggestions() {
  let tips = FALLBACK_SUGGESTIONS;
  try { tips = (await api("/api/suggestions")).suggestions; } catch { /* keep the fallback */ }
  $("#suggestions").replaceChildren(...tips.map((s) => el("button", { type: "button", onclick: () => send(s) }, s)));
}

async function restoreChat() {
  if (!state.sessionId) return newChat();
  try {
    const { messages } = await api(`/api/chat/${state.sessionId}`);
    $("#messages").replaceChildren();
    for (const m of messages) addMessage(m.role, m.content);
    if (!messages.length) newChat();
  } catch { newChat(); }
}

// ---------- cart and order panels ----------
function renderCart(cart) {
  const box = $("#cart");
  if (!cart || !cart.items.length) { box.className = "muted"; box.replaceChildren("Empty"); return; }
  box.className = "";
  box.replaceChildren(
    el("div", { class: "muted small" }, cart.restaurant_name),
    ...cart.items.map((i) => el("div", { class: "line" }, el("span", {}, `${i.quantity} × ${i.name}`), el("span", {}, rupees(i.line_total)))),
    el("div", { class: "line total" }, el("span", {}, "Total"), el("span", {}, rupees(cart.total))),
    cart.eta_minutes ? el("div", { class: "muted small" }, `Arrives in about ${cart.eta_minutes} min`) : "",
    ...cart.warnings.map((w) => el("div", { class: "warn" }, `⚠ ${w}`)),
  );
}

function renderOrder(order) {
  const box = $("#order");
  box.className = "";
  const reached = STEPS.indexOf(order.status);
  box.replaceChildren(
    el("div", { class: "line" }, el("strong", {}, order.order_id), el("span", {}, rupees(order.total))),
    el("div", { class: "muted small" }, `${order.restaurant_name} → ${order.delivery_address}`),
    order.status === "CANCELLED"
      ? el("div", { class: "warn" }, "Cancelled")
      : el("ul", { class: "steps" }, ...STEPS.map((s, i) =>
          el("li", { class: `${i <= reached ? "done" : ""} ${i === reached ? "current" : ""}` }, s.replaceAll("_", " ").toLowerCase()))),
    order.minutes_remaining ? el("div", { class: "muted small" }, `About ${order.minutes_remaining} min to go`) : "",
  );
}

// Live order tracking pushed from the server (SSE), shown in the panel and in the chat.
async function trackOrder(orderId) {
  if (state.trackingOrder === orderId) return;
  state.trackingOrder = orderId;
  try {
    const res = await fetch(`/api/orders/${orderId}/events`, { headers: { Authorization: `Bearer ${state.token}` } });
    let first = true;
    await readSSE(res, (order) => {
      renderOrder(order);
      if (!first) addMessage("assistant", `Order ${order.order_id}: ${order.status.replaceAll("_", " ").toLowerCase()}.`);
      first = false;
    });
  } catch { /* tracking is best-effort */ }
  if (state.trackingOrder === orderId) state.trackingOrder = null;
}

// ---------- voice (bonus) ----------
const VOICE_LANGS = [
  { code: "en-IN", label: "EN", name: "English" },
  { code: "hi-IN", label: "हि", name: "Hindi" },
];
const voice = { listening: false, langIdx: 0, fromVoice: false };

function voiceHint(text, tone = "") {
  const hint = $("#voice-hint");
  hint.textContent = text || "";
  hint.className = `voice-hint ${tone}`;
  hint.classList.toggle("hidden", !text);
}

// Text that sounds right when read out: no markdown stars, no emoji, "Rs" said as rupees.
function speakable(text) {
  return text
    .replace(/[*_`#]/g, "")
    .replace(/\p{Extended_Pictographic}/gu, "")
    .replace(/\bRs\.? ?(\d)/g, "rupees $1")
    .replace(/\s+/g, " ")
    .trim();
}

function speak(text, force = false) {
  if (!(force || $("#speak-toggle").checked) || !("speechSynthesis" in window)) return;
  speechSynthesis.cancel();
  const u = new SpeechSynthesisUtterance(speakable(text));
  u.lang = /[\u0900-\u097F]/.test(text) ? "hi-IN" : "en-IN";
  const voices = speechSynthesis.getVoices();
  u.voice = voices.find((v) => v.lang === u.lang) || voices.find((v) => v.lang.startsWith(u.lang.slice(0, 2))) || null;
  u.rate = 1.02;
  speechSynthesis.speak(u);
}

function setupVoice() {
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  const mic = $("#mic");
  const langBtn = $("#mic-lang");
  const input = $("#chat-input");
  const placeholder = input.placeholder;

  langBtn.addEventListener("click", () => {
    voice.langIdx = (voice.langIdx + 1) % VOICE_LANGS.length;
    const lang = VOICE_LANGS[voice.langIdx];
    const next = VOICE_LANGS[(voice.langIdx + 1) % VOICE_LANGS.length];
    langBtn.textContent = lang.label;
    langBtn.title = `Voice language: ${lang.name} (tap for ${next.name})`;
    voiceHint(`Voice language: ${lang.name}`);
    setTimeout(() => { if ($("#voice-hint").textContent.startsWith("Voice language")) voiceHint(""); }, 1800);
  });

  if (!Recognition) {
    mic.classList.add("unsupported");
    mic.title = "Voice ordering works in Chrome or Edge";
    langBtn.classList.add("hidden");
    mic.addEventListener("click", () => voiceHint("Voice ordering works in Chrome or Edge. You can type here instead.", "warn"));
    return;
  }

  const rec = new Recognition();
  rec.interimResults = true;  // show words as they are spoken
  rec.continuous = false;     // stop by itself after a pause
  let heard = "";
  let gotWords = false;
  let failed = false;

  const MESSAGES = {
    "not-allowed": "The microphone is blocked. Click the icon left of the address bar and allow the microphone.",
    "service-not-allowed": "The microphone is blocked. Click the icon left of the address bar and allow the microphone.",
    "no-speech": "I didn't hear anything. Tap the mic and try again.",
    "audio-capture": "No microphone found. Check that one is connected.",
    "network": "Voice needs an internet connection. You can type instead.",
  };

  rec.onstart = () => {
    voice.listening = true;
    mic.classList.add("listening");
    mic.setAttribute("aria-pressed", "true");
    input.placeholder = "Listening… speak now";
    voiceHint("Listening… tap the mic again when you're done", "live");
  };
  rec.onresult = (e) => {
    let final = "";
    let interim = "";
    for (const r of e.results) (r.isFinal ? (final += r[0].transcript) : (interim += r[0].transcript));
    heard = final;
    gotWords = true;
    input.value = (final + interim).trim();
  };
  rec.onerror = (e) => {
    if (e.error === "aborted") return;
    failed = true;
    voiceHint(MESSAGES[e.error] || "Voice didn't work this time. Tap the mic to try again.", "warn");
  };
  rec.onend = () => {
    voice.listening = false;
    mic.classList.remove("listening");
    mic.setAttribute("aria-pressed", "false");
    input.placeholder = placeholder;
    const text = (heard || (gotWords ? input.value : "")).trim();
    if (text && !failed) {
      voiceHint("");
      input.value = "";
      voice.fromVoice = true;
      send(text);
    } else if (!failed) {
      voiceHint("");
    }
  };

  mic.addEventListener("click", () => {
    if (voice.listening) { rec.stop(); return; }
    if (state.busy) return;
    if ("speechSynthesis" in window) speechSynthesis.cancel();  // don't listen to Genie talking
    heard = "";
    gotWords = false;
    failed = false;
    rec.lang = VOICE_LANGS[voice.langIdx].code;
    try { rec.start(); } catch { /* already starting */ }
  });
}

// ---------- food theme (decorative, drawn with emoji: no image downloads) ----------
const FOODS = ["🍛", "🍕", "🍜", "🥗", "🍩", "🌮", "🍔", "🥟", "🍢", "🧁", "🍲", "🥘", "🍦", "🥭", "🌶️", "🫓", "🍤", "🥞"];

function drawFoodSky() {
  const sky = $("#food-sky");
  if (!sky || sky.childElementCount) return;
  const count = window.innerWidth < 700 ? 12 : 22;
  for (let i = 0; i < count; i++) {
    const s = document.createElement("span");
    s.textContent = FOODS[i % FOODS.length];
    const size = 28 + Math.random() * 46;
    s.style.left = `${Math.random() * 96}%`;
    s.style.fontSize = `${size}px`;
    s.style.animationDuration = `${14 + Math.random() * 16}s`;
    s.style.animationDelay = `${-Math.random() * 30}s`;  // start mid-flight, so the sky is full at once
    s.style.setProperty("--o", (0.55 + Math.random() * 0.4).toFixed(2));
    s.style.setProperty("--spin", `${Math.random() > 0.5 ? "" : "-"}${90 + Math.round(Math.random() * 270)}deg`);
    sky.appendChild(s);
  }
}

function setFoodPattern() {
  // A faint tile of food emoji behind the chat, as an inline SVG.
  const items = [["🍕", 20, 44], ["🥗", 120, 30], ["🍜", 70, 110], ["🧁", 170, 130], ["🌮", 18, 180], ["🍛", 120, 200]];
  const text = items.map(([e, x, y]) => `<text x="${x}" y="${y}" font-size="30" opacity=".10">${e}</text>`).join("");
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="220" height="220">${text}</svg>`;
  document.documentElement.style.setProperty("--food-pattern", `url("data:image/svg+xml,${encodeURIComponent(svg)}")`);
}

// ---------- start ----------
async function boot() {
  drawFoodSky();
  setFoodPattern();
  if (!state.token) {
    document.body.classList.remove("in-app");
    $("#auth").classList.remove("hidden");
    $("#app").classList.add("hidden");
    return;
  }
  try {
    state.user = await api("/api/me");
  } catch {
    localStorage.removeItem("tg_token");
    state.token = null;
    return boot();
  }
  $("#auth").classList.add("hidden");
  $("#app").classList.remove("hidden");
  document.body.classList.add("in-app");
  const u = state.user;
  $("#profile-line").textContent =
    `${u.city} · ${DIETS[u.diet] || u.diet} · allergies: ${u.allergens.length ? u.allergens.join(", ") : "none"} · budget ${rupees(u.default_budget)}`;
  await restoreChat();
  renderCart(await api("/api/cart"));
  try {
    const { orders } = await api("/api/orders");
    if (orders.length) {
      renderOrder(orders[0]);
      if (!["DELIVERED", "CANCELLED"].includes(orders[0].status)) trackOrder(orders[0].order_id);
    }
  } catch { /* no orders yet */ }
}

setupAuth();
setupVoice();
$("#chat-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const input = $("#chat-input");
  const text = input.value;
  input.value = "";
  send(text);
});
$("#new-chat").addEventListener("click", newChat);
$("#logout").addEventListener("click", async () => {
  try { await api("/api/auth/logout", { method: "POST" }); } catch { /* already gone */ }
  localStorage.removeItem("tg_token");
  localStorage.removeItem("tg_session");
  state.token = null;
  boot();
});
boot();
