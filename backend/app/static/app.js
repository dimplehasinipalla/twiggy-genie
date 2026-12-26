// Twiggy Genie web app. Plain JavaScript, no build step.
// All text from the server is inserted as text nodes (never innerHTML), so restaurant data
// can't inject HTML or scripts into the page. The Markdown renderer below builds DOM nodes too.

const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];
const DIETS = { veg: "Vegetarian", jain: "Jain", eggetarian: "Eggetarian", nonveg: "Non-veg" };
const ALLERGENS = ["peanut", "tree_nut", "dairy", "gluten", "soy", "egg", "shellfish"];
// Shown only if /api/suggestions can't be reached; deliberately diet-neutral.
const FALLBACK_SUGGESTIONS = ["Something spicy under Rs 300 in 30 minutes", "A light lunch under Rs 250", "Surprise me with something popular"];
const STEPS = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];
const ART = {
  "Biryani": "biryani", "South Indian": "south", "North Indian": "north", "Chinese": "chinese",
  "Healthy": "healthy", "Seafood": "table", "Desserts": "icecream", "Street Food": "street",
};
// Photos illustrate the dish or cuisine. Only catalogue fields drive dietary labels.
const FOOD_PHOTOS = [
  [/biryani/i, "biryani"], [/dosa|uttapam/i, "south"], [/idli|upma|medu vada/i, "idli"],
  [/pav bhaji|vada pav|dabeli/i, "street"], [/thali|chole|paratha/i, "thali"],
  [/khichdi|salad|sprouts|light|healthy/i, "healthy"], [/grilled|bowl/i, "bowl"],
  [/tikka/i, "grill"], [/chilli|manchurian|kung pao/i, "chilli"],
  [/paneer|kadai/i, "north"], [/fried rice|noodle|jeera rice|lemon rice/i, "chinese"],
  [/chicken|masala|dal|curry|rogan/i, "curry"], [/chaat|puri|snack/i, "snack"],
  [/sweet|dessert|cream|brownie|custard|rasmalai|jamun|chikki/i, "icecream"],
];
function foodPhoto(label, fallback = "feast", cls = "") {
  const key = FOOD_PHOTOS.find(([pattern]) => pattern.test(label))?.[1] || fallback;
  return el("img", { class: cls, alt: "", loading: "lazy", decoding: "async", src: "/photos/" + key + ".webp" });
}

// One-click demo profiles (each creates a fresh test account with POST /api/eval/token).
const PERSONAS = [
  { name: "Priya", diet: "veg", allergens: ["peanut"], city: "Bengaluru", budget: 400, art: "south" },
  { name: "Arjun", diet: "nonveg", allergens: [], city: "Hyderabad", budget: 600, art: "biryani" },
  { name: "Meera", diet: "jain", allergens: ["dairy"], city: "Mumbai", budget: 350, art: "healthy" },
  { name: "Rahul", diet: "eggetarian", allergens: ["gluten"], city: "Delhi", budget: 500, art: "north" },
];
// What each MCP tool means, in plain words (the technical name is shown next to it).
const FRIENDLY = {
  get_profile: "Reading your profile", search_restaurants: "Searching restaurants", get_menu: "Reading the menu",
  add_to_cart: "Adding to your cart", update_cart_item: "Updating your cart", clear_cart: "Clearing your cart",
  view_cart: "Checking your cart", preview_order: "Preparing your order preview", place_order: "Placing your order",
  track_order: "Checking your order", cancel_order: "Cancelling your order", get_usual_orders: "Looking up your usual orders",
};

const state = {
  token: localStorage.getItem("tg_token"),
  sessionId: localStorage.getItem("tg_session"),
  user: null,
  busy: false,
  trackingOrder: null,
  confirmRow: null,
  cartNotice: null,  // why the last cart button press was refused (over the user's limit)  // the activity row still waiting for the user's yes
};

// ---------- small helpers ----------
const $ = (sel) => document.querySelector(sel);
function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v);
  }
  for (const c of children.flat()) if (c !== null && c !== undefined && c !== "") node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return node;
}
const SVG = "http://www.w3.org/2000/svg";
function icon(id, cls = "") {
  const svg = document.createElementNS(SVG, "svg");
  if (cls) svg.setAttribute("class", cls);
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(SVG, "use");
  use.setAttribute("href", `#${id}`);
  svg.append(use);
  return svg;
}
const rupees = (n) => `₹${Number(n).toLocaleString("en-IN")}`;
function applyTheme(dark) {
  document.documentElement.classList.toggle("dark", dark);
  for (const button of document.querySelectorAll(".theme")) {
    button.setAttribute("aria-pressed", String(dark));
    button.title = dark ? "Use light mode" : "Use dark mode";
    button.replaceChildren(icon(dark ? "i-sun" : "i-moon"));
  }
}
applyTheme(localStorage.getItem("tg_theme") === "dark");
document.querySelectorAll(".theme").forEach(button => button.addEventListener("click", () => {
  const dark = !document.documentElement.classList.contains("dark");
  applyTheme(dark);
  localStorage.setItem("tg_theme", dark ? "dark" : "light");
}));

const pretty = (s) => String(s).replaceAll("_", " ");
const scrollDown = () => { const m = $("#messages"); m.scrollTop = m.scrollHeight; };

// What people see when a request fails: never "Failed to fetch", "HTTP 502" or validator wording.
const FIELD_HELP = {
  email: "Please enter a full email address, like name@example.com.",
  password: "Please use a password of 8 to 128 characters.",
  default_budget: "Please enter your budget as a whole number, up to Rs 1,00,000.",
  budget: "Please enter your budget as a whole number, up to Rs 1,00,000.",
  message: "That message is too long. Please shorten it and send it again.",
};
function failure(res, data) {
  let text = data.message || (typeof data.detail === "string" ? data.detail : "");
  if (Array.isArray(data.detail)) {
    const fields = [...new Set(data.detail.map((d) => d.loc?.[1]))];
    text = fields.map((f) => FIELD_HELP[f] || `Please check the ${pretty(f || "details")} and try again.`).join(" ");
  }
  if (res.status >= 500 && !text) text = "Genie is restarting. Please try again in a minute.";
  const err = new Error(text || "Sorry, something went wrong. Please try again.");
  err.code = data.error;
  err.status = res.status;
  return err;
}

// fetch, with a clear message when there is no connection, and a sign-in prompt when the login has ended.
async function request(path, options) {
  const token = state.token;
  let res;
  try { res = await fetch(path, options); } catch {
    throw new Error("Can't reach Genie. Please check your internet connection and try again.");
  }
  if (res.ok) return res;
  const err = failure(res, await res.json().catch(() => ({})));
  if (res.status === 401 && token) {
    err.message = "Your session has ended. Please sign in again.";
    if (state.token === token) signedOut(err);
  }
  throw err;
}

async function api(path, { method = "GET", body } = {}) {
  const headers = { "Content-Type": "application/json" };
  if (state.token) headers.Authorization = `Bearer ${state.token}`;
  const res = await request(path, { method, headers, body: body ? JSON.stringify(body) : undefined });
  return res.json().catch(() => ({}));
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

// ---------- Markdown (safe subset: paragraphs, lists, **bold**, *italic*, `code`) ----------
function inline(text) {
  const out = [];
  const re = /(\*\*[^*]+\*\*|`[^`]+`|\*[^*\s][^*]*\*|_[^_\s][^_]*_)/g;
  let last = 0;
  for (const m of text.matchAll(re)) {
    if (m.index > last) out.push(text.slice(last, m.index));
    const t = m[0];
    if (t.startsWith("**")) out.push(el("strong", {}, t.slice(2, -2)));
    else if (t.startsWith("`")) out.push(el("code", {}, t.slice(1, -1)));
    else out.push(el("em", {}, t.slice(1, -1)));
    last = m.index + t.length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

function renderMarkdown(text) {
  const frag = document.createDocumentFragment();
  const lines = String(text).replace(/\r/g, "").split("\n");
  let para = [];
  let list = null;
  const flushPara = () => {
    if (!para.length) return;
    const p = el("p");
    para.forEach((line, i) => { if (i) p.append(el("br")); p.append(...inline(line)); });
    frag.append(p);
    para = [];
  };
  for (const raw of lines) {
    const line = raw.trimEnd();
    const item = line.match(/^\s*(?:[-*•]|(\d+)[.)])\s+(.*)$/);
    if (item) {
      flushPara();
      const tag = item[1] ? "ol" : "ul";
      if (!list || list.tagName.toLowerCase() !== tag) { list = el(tag); frag.append(list); }
      list.append(el("li", {}, ...inline(item[2])));
    } else if (!line.trim()) {
      flushPara(); list = null;
    } else {
      list = null; para.push(line.replace(/^#{1,6}\s+/, ""));
    }
  }
  flushPara();
  return frag;
}

// ---------- landing / sign-in ----------
function fillProfileInputs(form) {
  for (const s of form.querySelectorAll("select[name=city]")) s.replaceChildren(...CITIES.map((c) => el("option", { value: c }, c)));
  for (const s of form.querySelectorAll("select[name=diet]"))
    s.replaceChildren(...Object.entries(DIETS).map(([v, t]) => el("option", { value: v }, t)));
  for (const box of form.querySelectorAll("[data-allergens]"))
    box.replaceChildren(...ALLERGENS.map((a) => el("label", {}, el("input", { type: "checkbox", value: a }), pretty(a))));
}
const checked = (form) => [...form.querySelectorAll("[data-allergens] input:checked")].map((i) => i.value);
const profileText = (p) =>
  `${DIETS[p.diet]} · ${p.allergens.length ? `no ${p.allergens.map(pretty).join(", ")}` : "no allergies"} · ${p.city} · ${rupees(p.budget ?? p.default_budget)}`;

function showAuthError(e) { $("#auth-error").textContent = e.message; }

// Runs a sign-in form once: a second tap while it is working must not create a second request.
async function submitOnce(form, action) {
  const button = form.querySelector("button[type=submit]");
  if (button.disabled) return;
  const label = button.textContent;
  $("#auth-error").textContent = "";
  button.disabled = true;
  button.textContent = "One moment…";
  try { await action(); } catch (err) { showAuthError(err); } finally { button.disabled = false; button.textContent = label; }
}

// Nothing of one person's session may stay on the page for the next one.
function clearSession() {
  localStorage.removeItem("tg_session");
  Object.assign(state, { sessionId: null, trackingOrder: null, confirmRow: null, cartNotice: null });
  cartNoteShown = false;
  $("#messages").replaceChildren();
  $("#order").className = "muted";
  $("#order").replaceChildren("No active order");
  closeDrawer();
  document.querySelectorAll("dialog[open]").forEach((d) => d.close());
}

function signedOut(err) {
  localStorage.removeItem("tg_token");
  Object.assign(state, { token: null, user: null });
  clearSession();
  boot();
  if (err) showAuthError(err);
}

function setupAuth() {
  document.querySelectorAll("#auth form, #profile-form").forEach(fillProfileInputs);
  $("#personas").replaceChildren(...PERSONAS.map((p) => {
    const b = el("button", { type: "button", class: "persona" },
      foodPhoto("", p.art), el("div", { class: "identity" },
        el("b", {}, p.name, el("span", {}, icon("i-pin"), p.city)),
        el("small", {}, DIETS[p.diet], " · ", p.allergens.length ? "No " + p.allergens.map(pretty).join(", ") : "No allergies", " · ", rupees(p.budget))),
      el("span", { class: "go", "aria-hidden": "true" }));
    b.addEventListener("click", async () => {
      if (b.getAttribute("aria-busy")) return;
      $("#auth-error").textContent = "";
      b.setAttribute("aria-busy", "true");
      try {
        const { token } = await api("/api/eval/token", { method: "POST", body: { city: p.city, diet: p.diet, allergens: p.allergens, budget: p.budget } });
        state.token = token;
        await api("/api/me", { method: "PATCH", body: { name: p.name } }).catch(() => {});  // so Genie greets them by name
        await signedIn(token);
      } catch (err) { showAuthError(err); } finally { b.removeAttribute("aria-busy"); }
    });
    return b;
  }));
  document.querySelectorAll("[data-open]").forEach((link) => link.addEventListener("click", () => {
    for (const id of ["login-form", "signup-form"]) $(`#${id}`).classList.toggle("hidden", id !== link.dataset.open);
    $("#auth-error").textContent = "";
    if (!$(`#${link.dataset.open}`).classList.contains("hidden")) $(`#${link.dataset.open} input`).focus();
  }));

  $("#demo-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target;
    await submitOnce(f, async () => {
      const { token } = await api("/api/eval/token", {
        method: "POST",
        body: { city: f.city.value, diet: f.diet.value, allergens: checked(f), budget: Number(f.budget.value) || 500 },
      });
      await signedIn(token);
    });
  });
  $("#login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target;
    await submitOnce(f, async () => {
      const r = await api("/api/auth/login", { method: "POST", body: { email: f.email.value, password: f.password.value } });
      await signedIn(r.token);
    });
  });
  $("#signup-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target;
    await submitOnce(f, async () => {
      const r = await api("/api/auth/signup", {
        method: "POST",
        body: {
          name: f.name.value, email: f.email.value, password: f.password.value, address: f.address.value,
          city: f.city.value, diet: f.diet.value, allergens: checked(f), default_budget: Number(f.default_budget.value) || 500,
        },
      });
      await signedIn(r.token);
    });
  });
}

async function signedIn(token) {
  clearSession();
  state.token = token;
  localStorage.setItem("tg_token", token);
  await boot();
}

// ---------- chat messages ----------
function addMessage(role, text) {
  const node = el("div", { class: `msg ${role}` });
  if (role.startsWith("assistant")) node.append(renderMarkdown(text)); else node.textContent = text;
  $("#messages").append(node);
  scrollDown();
  return node;
}
const addNote = (text) => addMessage("note", text);

function showStatus(text) {
  const node = el("div", { class: "msg status", role: "status" },
    el("span", { class: "dots", "aria-hidden": "true" }, el("i"), el("i"), el("i")), el("span", { class: "status-text" }, text));
  $("#messages").append(node);
  scrollDown();
  return node;
}

// A friendly "couldn't answer" card with a one-tap retry. No retryText (daily limit) = no button.
function addProblem(message, retryText) {
  const card = el("div", { class: "msg problem" }, icon("i-shield", "problem-icon"), el("span", {}, message));
  if (retryText) {
    card.append(el("button", { class: "retry", type: "button", onclick: () => { if (state.busy) return; card.remove(); send(retryText, true); } }, "Try again"));
  }
  $("#messages").append(card);
  scrollDown();
}

// ---------- Genie activity: each MCP tool call in plain words, with a developer view ----------
const SECRET_KEYS = /token|authorization|password|secret/i;
function sanitize(value, depth = 0) {
  if (typeof value === "string") return value.length > 160 ? `${value.slice(0, 160)}…` : value;
  if (Array.isArray(value)) {
    const head = value.slice(0, 3).map((v) => sanitize(v, depth + 1));
    return value.length > 3 ? [...head, `… ${value.length - 3} more`] : head;
  }
  if (value && typeof value === "object") {
    if (depth > 3) return "{…}";
    return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, SECRET_KEYS.test(k) ? "[hidden]" : sanitize(v, depth + 1)]));
  }
  return value;
}

function summarize(name, ok, data) {
  if (!ok) {
    const text = String(data).replace(/^Error executing tool \w+: /, "");
    if (text.startsWith("BLOCKED_BY_GENIE")) return "Stopped by a safety check";
    const limit = text.match(/^NOT_CHANGED_OVER_LIMIT: .*?total Rs (\d+).*?Rs (\d+) limit/);
    if (limit) return `Kept as is: Rs ${limit[1]} is over your Rs ${limit[2]} limit`;
    const code = text.match(/\b[A-Z][A-Z_]{4,}\b/);
    return code ? pretty(code[0]).toLowerCase() : "didn't work";
  }
  if (name === "search_restaurants") {
    const alts = (data.alternatives || []).length;
    return data.count ? `${data.count} restaurant(s) found` : alts ? `No exact match · ${alts} option(s)` : "Nothing found";
  }
  if (name === "get_menu") return `${data.dishes.length} dishes at ${data.restaurant.name}`;
  if (name === "preview_order") return `Preview ready · ${rupees(data.cart.total)}`;
  if (["add_to_cart", "update_cart_item", "clear_cart", "view_cart"].includes(name)) return `${data.item_count} item(s) · ${rupees(data.total)}`;
  if (data && data.order_id) return `${data.order_id} · ${pretty(data.status).toLowerCase()}`;
  return "Done";
}

function makeActivity() {
  const started = performance.now();
  const table = el("table");
  const time = el("span", { class: "time" }, "");
  const devList = el("div");
  const dev = el("details", { class: "dev" }, el("summary", {}, "Developer view: MCP calls"), devList);
  const root = el("details", { open: "", class: "activity", "aria-label": "Genie activity" },
    el("summary", { class: "activity-head" }, "Genie activity", time), table, dev);
  const row = (label, tool, status, cls) => {
    const st = el("td", { class: `st ${cls}` }, status);
    const tr = el("tr", {}, el("td", {}, label, tool ? [" ", el("code", {}, tool)] : []), st);
    table.append(tr);
    return { set(text, c) { st.textContent = text; st.className = `st ${c}`; } };
  };
  const understanding = row("Understanding your request", "", "… working", "st-run");
  return {
    root, row, understanding, tools: 0,
    dev(name, args, ok, data, ms) {
      devList.append(el("div", { class: "dev-call" },
        el("header", {}, el("code", {}, name), ok ? "ok" : "error", el("span", {}, ms !== undefined ? `${ms} ms` : "")),
        el("pre", {}, `input: ${JSON.stringify(sanitize(args ?? {}), null, 1)}\n\noutput: ${typeof data === "string" ? sanitize(data) : JSON.stringify(sanitize(data), null, 1)}`)));
    },
    finish() {
      const ms = performance.now() - started;
      time.textContent = ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`;
    },
  };
}

// ---------- recommendation, alternative and preview cards ----------
function dietCheck(d) {
  const diet = state.user.diet;
  if (diet === "veg") return ["Vegetarian", d.veg_type === "veg" ? "✅ Matches" : "⚠ Check"];
  if (diet === "eggetarian") return ["Eggetarian", d.veg_type !== "nonveg" ? "✅ Matches" : "⚠ Check"];
  if (diet === "jain") return ["Jain", d.jain_friendly ? "✅ Jain-friendly" : "⚠ Check"];
  return ["Your diet", "✅ Any dish"];
}

function whyTable(d, args) {
  const u = state.user;
  const left = u.default_budget - d.price;
  const rows = [
    dietCheck(d),
    ["Budget", left >= 0 ? `✅ ${rupees(left)} remaining` : `⚠ ${rupees(-left)} over`],
    ["Delivery", args?.max_eta_minutes ? (d.eta_minutes <= args.max_eta_minutes ? `✅ Within ${args.max_eta_minutes} min` : `⚠ ${d.eta_minutes} min`) : `🛵 About ${d.eta_minutes} min`],
    ["Spice", `🌶️ ${d.spice_level}/5`],
    ...(u.allergens.length
      ? u.allergens.map((a) => [`No ${pretty(a)}`, (d.allergens || []).includes(a) ? "⚠ Listed" : "✅ Not listed in allergen data"])
      : [["Allergies", "None on your profile"]]),
  ];
  return el("table", { class: "why" }, el("caption", {}, "Why Genie picked this"),
    ...rows.map(([k, v]) => el("tr", {}, el("td", {}, k), el("td", { class: v.startsWith("✅") ? "yes" : v.startsWith("⚠") ? "meh" : "" }, v))));
}

const CAUTION = "Allergen details come from the restaurant's listing. Kitchens can't guarantee against cross-contact; for a severe allergy, check with the restaurant.";

function dishCard({ dish, restaurant, art, badge, why, actions }) {
  return el("article", { class: "rec" },
    el("div", { class: "rec-top" },
      foodPhoto(dish.name, art, "rec-art"),
      el("div", {}, badge ? el("span", { class: "badge" }, badge) : "", el("h3", {}, dish.name),
        el("div", { class: "where" }, `${restaurant.name} · ⭐ ${restaurant.rating ?? dish.rating}`))),
    el("div", { class: "rec-facts" }, el("span", {}, rupees(dish.price)), el("span", {}, icon("i-scooter"), `${dish.eta_minutes} min`)),
    dish.veg_type ? el("div", { class: "diet-tags" },
      vegMark(dish), dish.veg_type === "veg" ? "Veg" : dish.veg_type === "egg" ? "Egg" : "Non-veg",
      dish.jain_friendly ? el("strong", {}, "Jain-friendly") : "",
      el("small", {}, dish.allergens?.length ? "Contains " + dish.allergens.map(pretty).join(", ") : "No allergens listed")) : "",
    why, state.user.allergens.length ? el("p", { class: "caution" }, CAUTION) : "",
    el("div", { class: "rec-actions" }, ...actions));
}

function renderRecs(search, args) {
  const picks = [];
  const rs = search.restaurants;
  if (rs.length === 1) rs[0].matching_dishes.slice(0, 3).forEach((d) => picks.push([d, rs[0]]));
  else rs.slice(0, 3).forEach((r) => picks.push([r.matching_dishes[0], r]));
  if (!picks.length) return;
  const box = el("section", { class: "recs", "aria-label": "Recommendations" }, el("div", { class: "recs-title" }, "Genie’s picks", el("small", {}, "Illustrative photos")));
  let compare = null;
  picks.forEach(([d, r], i) => {
    const why = whyTable(d, args);
    if (i > 0) why.classList.add("hidden");
    box.append(dishCard({
      dish: d, restaurant: r, art: ART[r.cuisine] || "north", why,
      actions: [
        el("button", { class: "primary", type: "button", onclick: () => send(`Add 1 × ${d.name} from ${r.name} [${d.id}]`, false, `Add 1 × ${d.name} from ${r.name}`) }, "+ Add to cart"),
        el("button", { type: "button", onclick: () => { compare.classList.toggle("hidden"); compare.scrollIntoView({ block: "nearest" }); } }, "Compare"),
        el("button", { type: "button", onclick: () => why.classList.toggle("hidden") }, "Why this dish?"),
      ],
    }));
  });
  const all = rs.flatMap((r) => r.matching_dishes.slice(0, 2).map((d) => [d, r])).slice(0, 8);
  compare = el("div", { class: "compare hidden" }, el("table", {},
    el("tr", {}, ...["Dish", "Restaurant", "Price", "Delivery", "Spice", "Dish rating"].map((h) => el("th", {}, h))),
    ...all.map(([d, r]) => el("tr", {}, el("td", {}, d.name), el("td", {}, r.name), el("td", {}, rupees(d.price)),
      el("td", {}, `${d.eta_minutes} min`), el("td", {}, `${d.spice_level}/5`), el("td", {}, `⭐ ${d.rating}`)))));
  box.append(compare);
  $("#messages").append(box);
}

function renderAlternatives(search) {
  const box = el("section", { class: "recs", "aria-label": "Options" }, el("div", { class: "recs-title" }, search.alternatives.length === 1 ? "Closest option: it's your choice" : "Closest options: you choose what to change"));
  for (const o of search.alternatives) {
    const why = el("table", { class: "why" }, el("caption", {}, "What changes"),
      ...o.kept.map((k) => el("tr", {}, el("td", {}, `Your ${k}`), el("td", { class: "yes" }, "✅ Kept"))),
      ...o.relaxed.map((x) => el("tr", {}, el("td", {}, `Your ${x.preference}`), el("td", { class: "meh" }, `⚠ ${x.actual} instead of ${x.asked}`))),
      el("tr", {}, el("td", {}, "Diet, allergies, city"), el("td", { class: "yes" }, "✅ Never relaxed")));
    box.append(dishCard({
      dish: { name: o.dish_name, price: o.price, eta_minutes: o.eta_minutes, rating: o.rating },
      restaurant: { name: o.restaurant_name, rating: o.rating }, art: ART[o.cuisine] || "street", badge: `Option ${o.option} · ${o.label}`, why,
      actions: [el("button", { class: "primary", type: "button", onclick: () => send(`Option ${o.option}: ${o.dish_name} from ${o.restaurant_name}`) }, `Choose option ${o.option}`)],
    }));
  }
  $("#messages").append(box);
}

function renderPreview(p) {
  const c = p.cart;
  $("#messages").append(el("section", { class: "preview-card", "aria-label": "Order preview" },
    el("h3", {}, `Order preview · ${c.restaurant_name}`),
    ...c.items.map((i) => el("div", { class: "line" }, el("span", {}, `${i.quantity} × ${i.name}`), el("span", {}, rupees(i.line_total)))),
    el("div", { class: "line total" }, el("span", {}, "Total"), el("span", {}, rupees(c.total))),
    el("div", { class: "meta" }, `Arrives in about ${c.eta_minutes} min · ${p.delivery_address}`),
    p.requires_high_value_confirmation ? el("div", { class: "warn" }, "Above Rs 2,000: Genie will ask you to confirm the amount once more.") : "",
    el("div", { class: "actions" },
      el("button", { class: "primary", type: "button", onclick: () => send("Yes") }, "Yes, place it"),
      el("button", { type: "button", onclick: () => $("#chat-input").focus() }, "Change something"))));
}

// Only the preview in Genie's latest reply can be confirmed (the server enforces the same rule),
// so older preview cards are locked, with a note saying why, as soon as anything else happens.
function lockPreviews(note) {
  document.querySelectorAll(".preview-card:not(.stale)").forEach((card) => {
    card.classList.add("stale");
    card.querySelectorAll("button").forEach((b) => { b.disabled = true; });
    if (note) card.append(el("div", { class: "stale-note" }, note));
  });
}

function renderHighValueConfirm(total) {
  $("#messages").append(el("section", { class: "preview-card", "aria-label": "Confirm the amount" },
    el("h3", {}, `Confirm the amount: ${rupees(total)}`),
    el("div", { class: "meta" }, "Orders above Rs 2,000 need a second yes."),
    el("div", { class: "actions" },
      el("button", { class: "primary", type: "button", onclick: () => send("Yes") }, `Yes, place it for ${rupees(total)}`),
      el("button", { type: "button", onclick: () => $("#chat-input").focus() }, "Change something"))));
}

function showOptions(options) {
  $("#suggestions").replaceChildren(...options.map((o) => el("button", {
    type: "button", class: "option-chip", onclick: () => send(`Option ${o.option}: ${o.dish_name} from ${o.restaurant_name}`),
  }, `Option ${o.option} · ${o.dish_name} · ${rupees(o.price)} · ${o.eta_minutes} min`)));
}

// ---------- one chat turn ----------
// label: what the chat bubble shows when the sent text carries an internal id.
async function send(text, retrying = false, label = null) {
  if (state.busy || !text.trim()) return;
  $("#welcome")?.remove();
  state.busy = true;
  $("#send").disabled = true;
  $("#suggestions").replaceChildren();
  if (!retrying) addMessage("user", label || text);
  lockPreviews(/^\s*yes\s*$/i.test(text) ? null : "No longer active: Genie will show a fresh preview before ordering.");
  const viaVoice = voice.fromVoice;
  voice.fromVoice = false;

  const act = makeActivity();
  $("#messages").append(act.root);
  let status = showStatus("Thinking…");  // instant feedback, before the request even leaves
  let skeletons = null;
  const clearStatus = () => { status?.remove(); status = null; skeletons?.remove(); skeletons = null; };
  let bubble = null;
  let reply = "";
  const calls = {};
  const turn = { search: null, searchArgs: null, preview: null, ordered: false, confirmTotal: null };
  const token = state.token;
  let finished = false;          // the reply arrived completely
  let changedSomething = false;  // a cart or order step already ran, so repeating the message isn't safe

  try {
    const res = await request("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${state.token}` },
      body: JSON.stringify({ message: text, session_id: state.sessionId }),
    });
    await readSSE(res, (ev) => {
      if (state.token !== token) return;  // someone else signed in while this reply was arriving
      if (["done", "error"].includes(ev.type)) finished = true;
      if (["add_to_cart", "update_cart_item", "clear_cart", "place_order", "cancel_order"].includes(ev.name)) changedSomething = true;
      if (ev.type === "session") {
        state.sessionId = ev.session_id;
        localStorage.setItem("tg_session", ev.session_id);
      } else if (ev.type === "status") {
        if (!status) status = showStatus(ev.text);
        status.querySelector(".status-text").textContent = ev.text;
        $("#messages").append(status);
        if (/^(Searching|Reading)/.test(ev.text) && !skeletons) {
          skeletons = el("div", { class: "skeletons", "aria-hidden": "true" }, el("div", { class: "skeleton" }), el("div", { class: "skeleton" }), el("div", { class: "skeleton" }));
          $("#messages").append(skeletons);
        }
        scrollDown();
      } else if (ev.type === "text") {
        act.understanding.set("✅ Done", "st-ok");
        clearStatus();
        if (!bubble) bubble = addMessage("assistant typing", "");
        reply += ev.delta;
        bubble.replaceChildren(renderMarkdown(reply));
        scrollDown();
      } else if (ev.type === "text_reset") {
        bubble?.remove(); bubble = null; reply = "";
      } else if (ev.type === "tool_call") {
        act.understanding.set("✅ Done", "st-ok");
        if (bubble) { bubble.classList.remove("typing"); bubble = null; reply = ""; }
        act.tools += 1;
        calls[ev.id] = { args: ev.arguments, row: act.row(FRIENDLY[ev.name] || "Working", ev.name, "… running", "st-run") };
      } else if (ev.type === "tool_result") {
        const call = calls[ev.id] || { row: act.row(FRIENDLY[ev.name] || "Working", ev.name, "", "st-run") };
        const blocked = !ev.ok && String(ev.data).includes("BLOCKED_BY_GENIE");
        call.row.set(`${ev.ok ? "✅" : blocked ? "⛔" : "⚠"} ${summarize(ev.name, ev.ok, ev.data)}`, ev.ok ? "st-ok" : "st-bad");
        act.dev(ev.name, call.args, ev.ok, ev.data, ev.ms);
        afterTool(act, turn, ev, call.args);
        if (["search_restaurants", "get_menu"].includes(ev.name)) { skeletons?.remove(); skeletons = null; }
      } else if (ev.type === "limit") {
        act.row("Your spending limit", "", ev.limit != null ? `✅ Saved: ${rupees(ev.limit)} for this order` : "✅ Removed", "st-ok");
        api("/api/cart").then(renderCart).catch(() => {});
      } else if (ev.type === "cart") {
        renderCart(ev.cart);
      } else if (ev.type === "order") {
        renderOrder(ev.order);
        api("/api/cart").then(renderCart).catch(() => {});
        if (!["DELIVERED", "CANCELLED"].includes(ev.order.status)) trackOrder(ev.order.order_id);
      } else if (ev.type === "error") {
        clearStatus();
        bubble?.remove(); bubble = null; reply = "";
        addProblem(ev.message, ev.code === "closed" ? null : text);
      } else if (ev.type === "done") {
        clearStatus();
        bubble?.classList.remove("typing");
        act.understanding.set("✅ Done", "st-ok");
        act.finish();
        if (!act.tools) act.root.remove();  // a plain answer needs no activity box
        if (ev.can_confirm === false && (turn.preview || turn.confirmTotal) && !turn.ordered) {
          state.confirmRow?.set("Review your cart and request a fresh preview", "st-run");
          state.confirmRow = null;
        } else if (turn.preview && !turn.ordered) renderPreview(turn.preview);
        else if (turn.confirmTotal && !turn.ordered) renderHighValueConfirm(turn.confirmTotal);
        else if (turn.search?.count && !turn.ordered) renderRecs(turn.search, turn.searchArgs);
        else if (turn.search?.alternatives?.length) { renderAlternatives(turn.search); showOptions(turn.search.alternatives); }
        scrollDown();
        if (ev.reply) speak(ev.reply, viaVoice);
      }
    });
    if (!finished) throw new Error("cut off");
  } catch (err) {
    clearStatus();
    if (state.token === token) {
      bubble?.classList.remove("typing");
      act.finish();
      if (!act.tools) act.root.remove();
      const cutOff = !finished && !err.status && (act.tools || reply || err.message === "cut off");
      if (!cutOff) addProblem(err.message, err.status === 422 ? null : text);
      else {
        api("/api/cart").then(renderCart).catch(() => {});
        if (changedSomething) addProblem("The connection dropped before Genie finished. Please check your cart and order before asking again.", null);
        else addProblem("The connection dropped before Genie finished. Please try again.", text);
      }
    }
  } finally {
    clearStatus();
    state.busy = false;
    $("#send").disabled = false;
    $("#chat-input").focus();
  }
}

// Extra activity rows that explain the safety checks behind each tool result.
function afterTool(act, turn, ev, args) {
  const u = state.user;
  if (ev.name === "search_restaurants" && ev.ok) {
    turn.search = ev.data; turn.searchArgs = args;
    const hidden = ev.data.restaurants.reduce((n, r) => n + (r.hidden_for_profile || 0), 0);
    const allergyText = u.allergens.length ? `, none listing ${u.allergens.map(pretty).join(", ")}` : "";
    act.row("Diet and allergy checks", "", `✅ Only ${DIETS[u.diet].toLowerCase()} dishes${allergyText}${hidden ? ` (${hidden} hidden)` : ""}`, "st-ok");
    if (!ev.data.count && ev.data.alternatives?.length) act.row("Your choice", "", "⏳ Pick an option to relax a preference", "st-wait");
  }
  if (ev.name === "preview_order" && ev.ok) {
    turn.preview = ev.data;
    const left = u.default_budget - ev.data.cart.total;
    act.row("Budget check", "", left >= 0 ? `✅ ${rupees(left)} under your budget` : `⚠ ${rupees(-left)} over your usual budget`, left >= 0 ? "st-ok" : "st-wait");
    state.confirmRow = act.row("Your confirmation", "", "⏳ Waiting for your yes", "st-wait");
  }
  if (ev.name === "place_order") {
    if (ev.ok) {
      turn.ordered = true;
      state.confirmRow?.set("✅ You said yes", "st-ok");
      state.confirmRow = null;
      lockPreviews(null);  // an old preview can't be placed twice
    }
    else if (String(ev.data).includes("HIGH_VALUE")) {
      act.row("Second confirmation (above Rs 2,000)", "", "⏳ Waiting for your yes", "st-wait");
      const total = String(ev.data).match(/Rs ([\d,]+)/);
      if (total) turn.confirmTotal = Number(total[1].replace(/,/g, ""));
    }
  }
}

function newChat() {
  state.sessionId = null;
  localStorage.removeItem("tg_session");
  $("#messages").replaceChildren();
  $("#suggestions").replaceChildren();
  $("#messages").append(el("section", { id: "welcome" },
    el("div", { class: "banner" },
      el("div", { class: "kicker" }, icon("i-pin"), state.user.city),
      el("h1", {}, "What are you ", el("em", {}, "craving?")),
      el("p", {}, "Tell me what you like, your budget and when you want it."),
      el("button", { type: "button", class: "explore", onclick: () => $("#browse").click() },
        icon("i-menu"), "Explore dishes", " →")),
    el("div", { class: "picks-title" }, el("h2", {}, "Start a conversation"), el("small", {}, "Illustrative photos")),
    el("div", { id: "quick", "aria-label": "Try a request" },
      Array.from({ length: 4 }, () => el("div", { class: "skeleton", "aria-hidden": "true" })))));
  loadSuggestions();
}

// Quick prompts built on the server for this user: city, diet, allergens, usual orders, time of day.
async function loadSuggestions() {
  const user = state.user;
  const quick = $("#quick");
  let tips = FALLBACK_SUGGESTIONS;
  try { tips = (await api("/api/suggestions")).suggestions; } catch { /* keep the fallback */ }
  if (user !== state.user || quick !== $("#quick") || state.busy) return;
  if (quick) {
    quick.replaceChildren(...tips.map(s =>
      el("button", { type: "button", onclick: () => send(s) },
        foodPhoto(s, "feast"), el("span", {}, s.replace(/Rs (?=\d)/g, "₹")),
        el("i", { "aria-hidden": "true" }, "→"))));
    return;
  }
  $("#suggestions").replaceChildren(...tips.map((s) => el("button", { type: "button", onclick: () => send(s) }, s)));
}

async function restoreChat() {
  if (!state.sessionId) return newChat();
  try {
    const { messages } = await api(`/api/chat/${state.sessionId}`);
    $("#messages").replaceChildren();
    for (const m of messages) {
      if (!["user", "assistant"].includes(m.role) || !m.content) continue;
      addMessage(m.role, m.role === "user" ? m.content.replace(/ \[D\d{4}\]$/, "") : m.content);  // hide card dish ids
    }
    if (!messages.length) newChat(); else loadSuggestions();
  } catch { newChat(); }
}

// ---------- cart and order panels ----------
let cartNoteShown = false;
// The user changed the cart themselves (cart buttons or Browse menu).
function cartChangedByHand() {
  // Any earlier preview no longer matches the cart (the server would refuse it too): lock it.
  lockPreviews("Cart changed: ask Genie for a fresh preview.");
  state.confirmRow?.set("Cart changed: preview again", "st-run");
  state.confirmRow = null;
  if (!cartNoteShown) { addNote("You changed the cart. Tap “Preview order” when you're ready, and Genie will show the new total."); cartNoteShown = true; }
}

async function changeQuantity(item, quantity) {
  try {
    state.cartNotice = null;
    renderCart(await api(`/api/cart/items/${encodeURIComponent(item.dish_id)}`, { method: "PATCH", body: { quantity } }));
    cartChangedByHand();
  } catch (err) {
    if (err.code !== "NOT_CHANGED_OVER_LIMIT") return addProblem(err.message, null);
    // Over the limit the user set: the server kept the cart as it was. Say so in the cart, and
    // let the user raise the limit themselves if they really want this.
    // The text is built here from the numbers only: server wording is never shown as it is.
    const m = err.message.match(/total Rs (\d+), Rs (\d+) above the Rs (\d+) limit/);
    const change = quantity > item.quantity ? "Increasing the quantity" : "This change";
    state.cartNotice = m
      ? { text: `${change} would cost ${rupees(+m[1])}, exceeding your ${rupees(+m[3])} limit by ${rupees(+m[2])}. Your cart remains unchanged.`,
          need: +m[1], retry: () => changeQuantity(item, quantity) }
      : { text: "That change would go over the limit you set. Your cart remains unchanged." };
    renderCart(await api("/api/cart"));
  }
}

async function setLimit(limit, then) {
  try {
    state.cartNotice = null;
    renderCart(await api("/api/cart/limit", { method: "PUT", body: { limit } }));
    if (then) await then();
  } catch (err) { addProblem(err.message, null); }
}

// Shown in the cart when a +/- press would go over the user's limit. Only the user changes the
// limit: "Change budget" opens a field (pre-filled with what the change needs) and saving it
// applies the change they asked for, if the new limit allows it.
function limitNotice(cart) {
  const n = state.cartNotice;
  const keep = () => { state.cartNotice = null; renderCart(cart); };
  const box = el("div", { class: "warn limit-notice", role: "status" }, el("div", {}, n.text));
  if (n.editing) {
    const input = el("input", { type: "number", min: "1", max: "100000", value: n.need || cart.spending_limit || cart.total, "aria-label": "New limit in rupees" });
    box.append(el("div", { class: "notice-actions" }, el("span", {}, "New limit (Rs)"), input,
      el("button", { type: "button", class: "mini", onclick: () => { const v = Number(input.value); if (v >= 1) setLimit(v, n.need && v >= n.need ? n.retry : null); } }, "Save"),
      el("button", { type: "button", class: "mini", onclick: keep }, "Cancel")));
    setTimeout(() => input.focus(), 0);
  } else {
    box.append(el("div", { class: "notice-actions" },
      el("button", { type: "button", class: "mini", onclick: keep }, "Keep current cart"),
      el("button", { type: "button", class: "mini", onclick: () => { n.editing = true; renderCart(cart); } }, "Change budget")));
  }
  return box;
}

function limitRow(cart) {
  const row = el("div", { class: "limit-row" });
  const show = () => row.replaceChildren(
    el("span", {}, cart.spending_limit != null ? `Your limit for this order: ${rupees(cart.spending_limit)}` : "No spending limit set"),
    el("button", { type: "button", class: "mini", onclick: edit }, cart.spending_limit != null ? "Change" : "Set a limit"),
    cart.spending_limit != null ? el("button", { type: "button", class: "mini", onclick: () => setLimit(null) }, "Remove") : "");
  const edit = () => {
    const input = el("input", { type: "number", min: "1", max: "100000", value: cart.spending_limit ?? cart.total, "aria-label": "Spending limit in rupees" });
    row.replaceChildren(el("span", {}, "Limit (Rs)"), input,
      el("button", { type: "button", class: "mini", onclick: () => { const v = Number(input.value); if (v >= 1) setLimit(v); } }, "Save"),
      el("button", { type: "button", class: "mini", onclick: show }, "Cancel"));
    input.focus();
  };
  show();
  return row;
}

// Distinguish the profile budget from the enforced limit for this cart.
function budgetMeter(cart) {
  const cap = cart?.spending_limit ?? state.user?.default_budget;
  if (!(cap > 0)) return "";
  const spent = cart?.total ?? 0;
  const label = cart?.spending_limit != null ? "Order limit" : "Profile budget";
  return el("div", { class: spent > cap ? "budget over" : "budget" },
    el("div", { class: "line" }, label, el("strong", {}, rupees(cap))),
    el("progress", { max: cap, value: Math.min(spent, cap), "aria-label": label + " used" }),
    el("span", {}, rupees(Math.abs(cap - spent)) + (spent > cap ? " over budget" : " remaining")));
}

function renderCart(cart) {
  const box = $("#cart");
  const fab = $("#cart-fab-text");
  if (!cart || !cart.items.length) {
    box.className = "muted"; box.replaceChildren(
      el("div", { class: "empty-cart" }, icon("i-cart"), el("strong", {}, "Ready when you are"),
        el("small", {}, "Add a dish from the menu or ask Genie."),
        el("button", { type: "button", onclick: () => { closeDrawer(); $("#browse").click(); } }, "Browse dishes")),
      budgetMeter(cart),
      cart?.spending_limit != null ? limitRow(cart) : "");  // a limit set earlier can still be changed
    fab.textContent = "Cart";
    $("#cart-fab").classList.add("hidden");
    return;
  }
  fab.textContent = `${cart.item_count} ${cart.item_count === 1 ? "item" : "items"} · ${rupees(cart.total)}`;
  $("#cart-fab").classList.remove("hidden");
  box.className = "";
  box.replaceChildren(
    el("div", { class: "cart-rest" }, cart.restaurant_name),
    ...cart.items.map((i) => el("div", { class: "cart-line" },
      el("span", { class: "name" }, foodPhoto(i.name, "feast", "cart-photo"), i.name), el("span", { class: "price" }, rupees(i.line_total)),
      el("div", { class: "ctrls" },
        el("div", { class: "qty" },
          el("button", { type: "button", "aria-label": `One less ${i.name}`, onclick: () => changeQuantity(i, i.quantity - 1) }, "−"),
          el("span", {}, i.quantity),
          el("button", { type: "button", "aria-label": `One more ${i.name}`, onclick: () => changeQuantity(i, i.quantity + 1) }, "+")),
        el("button", { type: "button", class: "mini", onclick: () => send(`Replace ${i.name} with something similar`) }, "Replace"),
        el("button", { type: "button", class: "mini", onclick: () => changeQuantity(i, 0) }, "Remove")))),
    el("div", { class: "line total" }, el("span", {}, "Total"), el("span", {}, rupees(cart.total))),
    cart.eta_minutes ? el("div", { class: "muted small" }, `Arrives in about ${cart.eta_minutes} min`) : "",
    budgetMeter(cart),
    ...cart.warnings.map((w) => el("div", { class: "warn" }, w)),
    state.cartNotice ? limitNotice(cart) : "",
    limitRow(cart),
    el("div", { class: "cart-actions" },
      el("button", { type: "button", class: "primary", onclick: () => { closeDrawer(); send("Show me the order preview"); } }, "Preview order"),
      el("button", { type: "button", onclick: async () => { renderCart(await api("/api/cart", { method: "DELETE" })); } }, "Clear")),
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
          el("li", { "aria-current": i === reached ? "step" : null, class: `${i <= reached ? "done" : ""} ${i === reached ? "current" : ""}` }, pretty(s).toLowerCase()))),
    order.minutes_remaining ? el("div", { class: "muted small" }, `About ${order.minutes_remaining} min to go`) : "",
    order.can_cancel ? el("div", { class: "cart-actions" }, el("button", { type: "button", onclick: () => send(`Cancel order ${order.order_id}`) }, "Cancel order")) : "",
  );
}

// Live order tracking pushed from the server (SSE), shown in the panel and in the chat.
async function trackOrder(orderId) {
  if (state.trackingOrder === orderId) return;
  state.trackingOrder = orderId;
  const token = state.token;
  const current = () => state.token === token && state.trackingOrder === orderId;
  let status = null;
  // Phones drop the live stream when the screen locks: connect again until the order ends.
  for (let tries = 0; tries < 20 && current() && !["DELIVERED", "CANCELLED"].includes(status); tries++) {
    if (tries) await new Promise((r) => setTimeout(r, 3000));
    if (!current()) return;
    try {
      const res = await request(`/api/orders/${orderId}/events`, { headers: { Authorization: `Bearer ${token}` } });
      await readSSE(res, (order) => {
        if (!current()) return;
        renderOrder(order);
        if (status && order.status !== status) addNote(`Order ${order.order_id}: ${pretty(order.status).toLowerCase()}`);
        status = order.status;
      });
    } catch { /* try again */ }
  }
  if (current()) state.trackingOrder = null;
}

// Mobile: the cart and order panels slide up as a drawer.
function openDrawer() { $("#side").classList.add("open"); $("#drawer-backdrop").classList.remove("hidden"); }
function closeDrawer() { $("#side").classList.remove("open"); $("#drawer-backdrop").classList.add("hidden"); }

// ---------- preferences ----------
function updateProfileLine() {
  const u = state.user;
  $(".banner .kicker")?.replaceChildren(icon("i-pin"), u.city);
  $("#profile-line").textContent = profileText({ ...u, budget: u.default_budget });
}

function setupProfile() {
  const dialog = $("#profile-dialog");
  const form = $("#profile-form");
  $("#profile-chip").addEventListener("click", () => {
    const u = state.user;
    form.name.value = u.name || ""; form.address.value = u.address || "";
    form.city.value = u.city; form.diet.value = u.diet; form.default_budget.value = u.default_budget;
    form.querySelectorAll("[data-allergens] input").forEach((i) => { i.checked = u.allergens.includes(i.value); });
    $("#profile-error").textContent = "";
    dialog.showModal();
  });
  $("#profile-cancel").addEventListener("click", () => dialog.close());
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      state.user = await api("/api/me", {
        method: "PATCH",
        body: {
          name: form.name.value, address: form.address.value, city: form.city.value, diet: form.diet.value,
          allergens: checked(form), default_budget: Number(form.default_budget.value) || 0,
        },
      });
      dialog.close();
      updateProfileLine();
      addNote("Preferences saved. Genie and every safety check use them from your next message.");
      loadSuggestions();
      renderCart(await api("/api/cart"));
    } catch (err) { $("#profile-error").textContent = err.message; }
  });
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
  return text.replace(/[*_`#]/g, "").replace(/\p{Extended_Pictographic}/gu, "").replace(/\bRs\.? ?(\d)/g, "rupees $1").replace(/\s+/g, " ").trim();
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
  rec.interimResults = true;
  rec.continuous = false;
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
    if (text && !failed) { voiceHint(""); input.value = ""; voice.fromVoice = true; send(text); }
    else if (!failed) voiceHint("");
  };
  mic.addEventListener("click", () => {
    if (voice.listening) { rec.stop(); return; }
    if (state.busy) return;
    if ("speechSynthesis" in window) speechSynthesis.cancel();
    heard = ""; gotWords = false; failed = false;
    rec.lang = VOICE_LANGS[voice.langIdx].code;
    try { rec.start(); } catch { /* already starting */ }
  });
}

// ---------- start ----------
// ---------- Browse menu ----------
// Search and add dishes by hand. It uses the same API as everything else, so the same rules hold:
// dishes that break the user's diet or allergies never appear (and can't be added), and the
// spending limit refuses an add that goes over it.
const browse = { cuisine: "", seq: 0, timer: null };

function vegMark(d) {
  const kind = d.veg_type === "veg" ? "veg" : d.veg_type === "egg" ? "egg" : "nonveg";
  const label = kind === "veg" ? "Vegetarian" : kind === "egg" ? "Contains egg" : "Non-vegetarian";
  return el("span", { class: `veg-mark ${kind}`, title: label, role: "img", "aria-label": label });
}

function browseSafeLine() {
  const u = state.user;
  const allergens = u.allergens.map(pretty);
  const diet = { veg: "vegetarian", jain: "Jain-friendly", eggetarian: "vegetarian and egg", nonveg: "all" }[u.diet];
  $("#browse-safe").replaceChildren(icon("i-shield"), el("span", {},
    `Showing ${diet} dishes in ${u.city}${allergens.length ? `, none listing ${allergens.join(" or ")}` : ""}. `,
    "Dishes that break your diet or allergies are hidden and can't be added."));
}

function browseFoot(cart) {
  const foot = $("#browse-foot");
  if (!cart || !cart.items.length) return foot.classList.add("hidden");
  foot.classList.remove("hidden");
  foot.replaceChildren(icon("i-cart"), el("span", {}, `${cart.item_count} ${cart.item_count === 1 ? "item" : "items"} · ${rupees(cart.total)} · ${cart.restaurant_name}`),
    el("button", { type: "button", class: "primary", onclick: () => { $("#browse-dialog").close(); openDrawer(); } }, "View cart"));
}

function dishRow(d, r) {
  const notice = el("div", { class: "dish-notice hidden", role: "status" });
  const btn = el("button", { type: "button", class: "primary add", "aria-label": `Add ${d.name} to cart` }, "+ Add");
  btn.addEventListener("click", () => browseAdd(d, r, btn, notice));
  const allergens = (d.allergens || []).map(pretty);
  return el("div", { class: "dish-row" },
    foodPhoto(d.name, ART[r.cuisine], "dish-art"),
    el("div", { class: "dish-main" },
      el("div", { class: "dish-name" }, vegMark(d), el("span", {}, d.name)),
      el("div", { class: "dish-meta" }, `🌶️ ${d.spice_level}/5 · ⭐ ${d.rating} · ${d.eta_minutes} min`),
      el("div", { class: "dish-allergens" }, allergens.length ? `Contains: ${allergens.join(", ")}` : "No allergens listed")),
    el("div", { class: "dish-buy" }, el("b", {}, rupees(d.price)), btn),
    notice);
}

async function browseAdd(d, r, btn, notice, replace = false) {
  btn.disabled = true;
  notice.classList.add("hidden");
  try {
    const cart = await api("/api/cart/items", { method: "POST", body: { dish_id: d.id, quantity: 1, replace_cart: replace } });
    state.cartNotice = null;
    renderCart(cart);
    cartChangedByHand();
    browseFoot(cart);
    const n = cart.items.find((i) => i.dish_id === d.id)?.quantity || 1;
    btn.textContent = `Added · ${n}`;
    btn.classList.add("added");
  } catch (err) {
    // REST messages are written for the customer, so they can be shown as they are.
    const actions = [];
    if (err.code === "DIFFERENT_RESTAURANT") {
      actions.push(el("button", { type: "button", class: "mini", onclick: () => browseAdd(d, r, btn, notice, true) }, "Start a new cart with this"),
        el("button", { type: "button", class: "mini", onclick: () => notice.classList.add("hidden") }, "Keep my cart"));
    } else if (err.code === "NOT_CHANGED_OVER_LIMIT" || err.code === "OVER_SPENDING_LIMIT") {
      actions.push(el("button", { type: "button", class: "mini", onclick: () => { $("#browse-dialog").close(); openDrawer(); } }, "Change budget in cart"));
    }
    notice.replaceChildren(el("div", {}, err.message), actions.length ? el("div", { class: "notice-actions" }, ...actions) : "");
    notice.classList.remove("hidden");
  } finally {
    btn.disabled = false;
  }
}

function browseParams() {
  const f = $("#browse-form");
  const p = new URLSearchParams({ limit: "20" });
  const q = $("#browse-q").value.trim();
  if (q) p.set("query", q);
  if (browse.cuisine) p.set("cuisine", browse.cuisine);
  for (const k of ["max_price", "max_eta_minutes", "min_rating"]) if (f.elements[k].value) p.set(k, f.elements[k].value);
  if (f.elements.spice.value === "mild") p.set("max_spice", "2");
  if (f.elements.spice.value === "spicy") p.set("min_spice", "3");
  if (f.elements.veg_only.checked) p.set("veg_only", "true");
  return p;
}

async function browseSearch() {
  const seq = ++browse.seq;
  const box = $("#browse-results");
  box.replaceChildren(el("p", { class: "muted" }, "Loading…"));
  let res;
  try { res = await api(`/api/restaurants?${browseParams()}`); } catch (err) {
    if (seq === browse.seq) box.replaceChildren(el("p", { class: "error" }, err.message));
    return;
  }
  if (seq !== browse.seq) return;  // a newer search already started
  if (!res.restaurants.length) {
    box.replaceChildren(el("div", { class: "browse-empty" },
      el("p", {}, "Nothing open matches all of these filters for your diet and allergies."),
      el("p", { class: "muted small" }, "Try fewer filters, or ask Genie: it can suggest the closest options and tell you what would change.")));
    return;
  }
  box.replaceChildren(...res.restaurants.map((r) => el("section", { class: "browse-rest" },
    el("div", { class: "rest-head" },
      el("div", {}, el("h3", {}, r.name), el("div", { class: "muted small" }, `${r.cuisine} · ⭐ ${r.rating} · from ${r.eta_minutes} min · ${r.distance_km} km`)),
      el("button", { type: "button", class: "mini", onclick: () => browseMenu(r.id) }, "Full menu")),
    ...r.matching_dishes.map((d) => dishRow(d, r)),
    r.hidden_for_profile ? el("p", { class: "muted small hidden-note" }, `${r.hidden_for_profile} more dish(es) hidden for your diet or allergies`) : "")));
}

async function browseMenu(restaurantId) {
  const seq = ++browse.seq;
  const box = $("#browse-results");
  box.replaceChildren(el("p", { class: "muted" }, "Loading the menu…"));
  let res;
  try { res = await api(`/api/restaurants/${encodeURIComponent(restaurantId)}/menu`); } catch (err) {
    if (seq === browse.seq) box.replaceChildren(el("p", { class: "error" }, err.message));
    return;
  }
  if (seq !== browse.seq) return;
  const r = res.restaurant;
  const ok = res.dishes.filter((d) => d.allowed);
  const hidden = res.dishes.filter((d) => !d.allowed);
  box.replaceChildren(
    el("button", { type: "button", class: "mini back", onclick: browseSearch }, "← All restaurants"),
    el("section", { class: "browse-rest" },
      el("div", { class: "rest-head" }, el("div", {}, el("h3", {}, r.name),
        el("div", { class: "muted small" }, `${r.cuisine} · ⭐ ${r.rating} · ${r.distance_km} km · ${r.is_open ? `open ${r.open_hours}` : "closed now"}`))),
      ...ok.map((d) => dishRow(d, r)),
      hidden.length ? el("details", { class: "hidden-dishes" },
        el("summary", {}, `${hidden.length} dish(es) hidden for your diet or allergies`),
        ...hidden.map((d) => el("div", { class: "muted small" }, `${d.name}: ${d.blocked_reasons.join(", ")}`))) : ""));
}

function setupBrowse() {
  const dialog = $("#browse-dialog");
  const cuisines = $("#browse-cuisines");
  const chip = (label, value) => el("button", { type: "button", class: `browse-chip${value === browse.cuisine ? " on" : ""}`, "aria-pressed": String(value === browse.cuisine),
    onclick: () => { browse.cuisine = value; drawChips(); browseSearch(); } }, label);
  const drawChips = () => cuisines.replaceChildren(chip("All", ""), ...Object.keys(ART).map((c) => chip(c, c)));
  drawChips();
  $("#browse").addEventListener("click", async () => {
    if (!state.user) return;
    browseSafeLine();
    $("#browse-form .veg-only").classList.toggle("hidden", state.user.diet === "veg" || state.user.diet === "jain");
    if (["veg", "jain"].includes(state.user.diet)) $("#browse-form").elements.veg_only.checked = false;
    dialog.showModal();
    // Always load afresh: the profile (allergies, diet, city) may have changed since the last
    // time, and an old list must never sit under the "none listing ..." line.
    browseSearch();
    browseFoot(await api("/api/cart").catch(() => null));
  });
  $("#browse-close").addEventListener("click", () => dialog.close());
  dialog.addEventListener("click", (e) => { if (e.target === dialog) dialog.close(); });
  $("#browse-form").addEventListener("submit", (e) => { e.preventDefault(); browseSearch(); });
  $("#browse-form").addEventListener("change", (e) => { if (e.target.id !== "browse-q") browseSearch(); });
  $("#browse-q").addEventListener("input", () => { clearTimeout(browse.timer); browse.timer = setTimeout(browseSearch, 350); });
}

async function boot() {
  if (!state.token) {
    $("#auth").classList.remove("hidden");
    $("#app").classList.add("hidden");
    return;
  }
  try {
    state.user = await api("/api/me");
  } catch (err) {
    if (!state.token) return;  // the login had ended: signedOut() already showed the sign-in page
    // No connection, or the server is restarting: keep the login, so reloading carries on from here.
    $("#auth").classList.remove("hidden");
    $("#app").classList.add("hidden");
    return showAuthError(err);
  }
  $("#auth").classList.add("hidden");
  $("#app").classList.remove("hidden");
  updateProfileLine();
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
setupProfile();
setupVoice();
setupBrowse();
$("#chat-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const input = $("#chat-input");
  const text = input.value;
  input.value = "";
  send(text);
});
$("#new-chat").addEventListener("click", newChat);
$("#cart-fab").addEventListener("click", openDrawer);
$("#close-drawer").addEventListener("click", closeDrawer);
$("#drawer-backdrop").addEventListener("click", closeDrawer);
$("#logout").addEventListener("click", async () => {
  try { await api("/api/auth/logout", { method: "POST" }); } catch { /* already gone */ }
  if (state.token) signedOut();
});
boot();
