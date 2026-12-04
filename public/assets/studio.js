"use strict";

const byId = (id) => document.getElementById(id);
const fields = Object.fromEntries(
  ["prompt", "instructions", "mode", "thinking", "output-limit", "usage-scope"]
    .map((id) => [id, byId(id)]),
);
const number = new Intl.NumberFormat();
const dollars = new Intl.NumberFormat("en-US", {
  style: "currency", currency: "USD", minimumFractionDigits: 2, maximumFractionDigits: 8,
});
const storageKey = "genai-chat-studio-v1";
const messageHistory = byId("message-history");
const defaults = { instructions: "", mode: "text", thinking: "minimal", "output-limit": "1024" };
const metrics = ["input", "output", "total", "thinking", "cached", "estimated_usd"];
let model = "";
let available = false;
let pending = null;
let retryAt = 0;
let retryTimer;
let sessionStorageOnly = false;

function notice(id, text) {
  const target = byId(id);
  target.textContent = text;
  target.hidden = !text;
}

function newChat() {
  return {
    id: crypto.randomUUID(), name: "New chat", settings: { ...defaults },
    draft: "", exchanges: [], ledger: [],
  };
}

function safeData(data) {
  if (!data || typeof data.active !== "string" || !Array.isArray(data.chats) || !data.chats.length) return false;
  const string = (value) => typeof value === "string";
  const usage = (value) => value === null || (value && metrics.every(
    (key) => value[key] === null || (Number.isFinite(value[key]) && value[key] >= 0),
  ));
  const structured = (value) => value === null || (value && string(value.answer) &&
    string(value.summary) && Array.isArray(value.key_points) && value.key_points.every(string));
  return data.chats.every((chat) =>
    chat && string(chat.id) && string(chat.name) && string(chat.draft) && chat.settings &&
    string(chat.settings.instructions) && ["text", "json"].includes(chat.settings.mode) &&
    ["minimal", "medium"].includes(chat.settings.thinking) &&
    ["512", "1024", "2048"].includes(chat.settings["output-limit"]) &&
    Array.isArray(chat.exchanges) && chat.exchanges.every((turn) => turn && string(turn.user) &&
      string(turn.text) && string(turn.model) && structured(turn.structured) && usage(turn.usage) &&
      Number.isSafeInteger(turn.omitted) && turn.omitted >= 0) &&
    Array.isArray(chat.ledger) && chat.ledger.every((entry) => entry &&
      ["ok", "failed"].includes(entry.status) && usage(entry.usage)),
  ) && data.chats.some((chat) => chat.id === data.active);
}

function load() {
  try {
    const stored = localStorage.getItem(storageKey);
    if (stored) {
      const parsed = JSON.parse(stored);
      if (!safeData(parsed)) throw new Error("Invalid local history");
      return parsed;
    }
  } catch {
    sessionStorageOnly = true;
    notice("storage-warning", "Saved chats could not be read. This session will keep new changes in memory.");
  }
  const chat = newChat();
  return { active: chat.id, chats: [chat] };
}

const state = load();
const activeChat = () => state.chats.find((chat) => chat.id === state.active);

function save() {
  if (sessionStorageOnly) return;
  try {
    localStorage.setItem(storageKey, JSON.stringify(state));
    notice("storage-warning", "");
  } catch {
    notice("storage-warning", "Browser storage is unavailable or full. The latest changes may be lost on refresh.");
  }
}

function element(tag, value, className) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (value !== undefined) node.textContent = value;
  return node;
}

function renderCodeAndText(container, text) {
  const fences = /^\x60{3}[^\n]*\n([\s\S]*?)^\x60{3}[ \t]*(?=\r?$)/gm;
  let position = 0;
  for (const fence of text.matchAll(fences)) {
    if (fence.index > position) container.append(element("p", text.slice(position, fence.index)));
    const block = element("pre");
    block.append(element("code", fence[1]));
    container.append(block);
    position = fence.index + fence[0].length;
  }
  if (position < text.length) container.append(element("p", text.slice(position)));
}

function copyButton(label, value) {
  const button = element("button", label);
  button.type = "button";
  button.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(value);
      notice("send-status", "Copied to clipboard.");
    } catch {
      notice("send-status", "Clipboard access is unavailable. Select and copy the reply manually.");
    }
  });
  return button;
}

function fmt(value, format = number) {
  return value == null ? "—" : format.format(value);
}

function renderThread(chat) {
  const thread = byId("thread");
  thread.replaceChildren();
  byId("welcome").hidden = chat.exchanges.length > 0 || pending?.chatId === chat.id;
  for (const turn of chat.exchanges) {
    const user = element("article", undefined, "message user-message");
    const userBody = element("div", undefined, "message-body");
    userBody.append(element("p", turn.user));
    user.append(element("h3", "You"), userBody);

    const reply = element("article", undefined, "message");
    reply.append(element("h3", "Gemini"));
    const body = element("div", undefined, "message-body");
    const footer = element("div", undefined, "message-footer");
    if (turn.structured) {
      const { answer, summary, key_points: points } = turn.structured;
      const list = element("ul");
      list.append(...points.map((point) => element("li", point)));
      const json = JSON.stringify(turn.structured, null, 2);
      body.append(element("p", answer), element("h4", "Summary"), element("p", summary),
        element("h4", "Key points"), list, element("pre", json));
      footer.append(copyButton("Copy answer", answer), copyButton("Copy JSON", json));
    } else {
      renderCodeAndText(body, turn.text);
      footer.append(copyButton("Copy reply", turn.text));
    }
    const usage = turn.usage;
    footer.append(element("span", turn.model));
    if (usage) {
      footer.append(element("span", [
        `Input ${fmt(usage.input)}`, `Output ${fmt(usage.output)}`, `Total ${fmt(usage.total)}`,
        `Thinking ${fmt(usage.thinking)}`, `Cached ${fmt(usage.cached)}`,
        `Est. ${fmt(usage.estimated_usd, dollars)}`,
      ].join(" · ")));
      if (usage.estimate_basis === "uncached_upper_estimate") {
        footer.append(element("span", "Estimate assumes uncached input."));
      }
    } else {
      footer.append(element("span", "Usage unavailable"));
    }
    if (turn.omitted) footer.append(element("span", `${turn.omitted} older exchanges omitted from this request.`));
    reply.append(body, footer);
    thread.append(user, reply);
  }
  if (pending?.chatId === chat.id) {
    const working = element("article", undefined, "message user-message");
    const body = element("div", undefined, "message-body");
    body.append(element("p", pending.prompt));
    working.append(element("h3", "You"), body, element("p", "Gemini is generating…", "hint"));
    thread.append(working);
  }
}

function renderUsage() {
  const chats = fields["usage-scope"].value === "all" ? state.chats : [activeChat()];
  const entries = chats.flatMap((chat) => chat.ledger);
  const partial = [];
  for (const metric of metrics) {
    const known = entries.map((entry) => entry.usage?.[metric]).filter((value) => value != null);
    const sum = known.reduce((total, value) => total + value, 0);
    const display = known.length ? fmt(sum, metric === "estimated_usd" ? dollars : number) : "—";
    const incomplete = known.length > 0 && known.length < entries.length;
    byId(`usage-${metric}`).textContent = incomplete ? `${display} (partial)` : display;
    if (incomplete) partial.push(metric);
  }
  const failed = entries.filter((entry) => entry.status === "failed").length;
  const unknown = entries.filter((entry) => !entry.usage || entry.usage.total == null).length;
  const upper = entries.some((entry) => entry.usage?.estimate_basis === "uncached_upper_estimate");
  const details = [`${entries.length} recorded requests`, `${failed} failed`, `${unknown} with unknown totals`];
  if (upper) details.push("Some estimates assume uncached input");
  if (partial.length) details.push("Partial sums include reported values only");
  byId("ledger-status").textContent = entries.length ? `${details.join(" · ")}.` : "Usage appears after a generation.";
}

function updateControls() {
  const chat = activeChat();
  const blocked = !available || pending || Date.now() < retryAt;
  byId("send").disabled = Boolean(blocked || !chat.draft.trim());
  byId("clear-chat").disabled = (!chat.exchanges.length && !chat.draft && !chat.ledger.length) || pending?.chatId === chat.id;
  byId("delete-chat").disabled = pending?.chatId === chat.id;
}

function render() {
  const chat = activeChat();
  byId("chat-title").textContent = chat.name;
  const nav = byId("conversations");
  const focusedChat = nav.contains(document.activeElement) ? document.activeElement.dataset.chat : null;
  nav.replaceChildren(...state.chats.map((item) => {
    const button = element("button", item.name);
    button.type = "button";
    button.dataset.chat = item.id;
    if (item.id === state.active) button.setAttribute("aria-current", "true");
    return button;
  }));
  if (focusedChat) Array.from(nav.children).find((node) => node.dataset.chat === focusedChat)?.focus();
  fields.prompt.value = chat.draft;
  for (const key of Object.keys(defaults)) fields[key].value = chat.settings[key];
  renderThread(chat);
  renderUsage();
  updateControls();
}

function selectChat(id) {
  const changed = id !== state.active;
  state.active = id;
  notice("send-status", "");
  save();
  render();
  if (changed) messageHistory.scrollTop = 0;
}

byId("new-chat").addEventListener("click", () => {
  const chat = newChat();
  state.chats.unshift(chat);
  selectChat(chat.id);
  fields.prompt.focus();
});

byId("conversations").addEventListener("click", (event) => {
  if (event.target.dataset.chat) selectChat(event.target.dataset.chat);
});

fields.prompt.addEventListener("input", () => {
  activeChat().draft = fields.prompt.value;
  save();
  updateControls();
});
for (const key of Object.keys(defaults)) {
  fields[key].addEventListener("input", () => {
    activeChat().settings[key] = fields[key].value;
    save();
  });
}
fields["usage-scope"].addEventListener("change", renderUsage);

for (const button of document.querySelectorAll("[data-prompt]")) {
  button.addEventListener("click", () => {
    fields.prompt.value = button.dataset.prompt;
    fields.prompt.dispatchEvent(new Event("input"));
    fields.prompt.focus();
  });
}

const dialog = byId("action-dialog");
let dialogAction;
let dialogChatId;
const actionCopy = {
  rename: ["Rename conversation", "", "Save"],
  clear: ["Clear conversation?", "Remove this chat’s messages, draft and usage from this browser.", "Clear"],
  delete: ["Delete conversation?", "Remove this conversation and its local usage history from this browser.", "Delete"],
};
for (const [action, [title, message, confirm]] of Object.entries(actionCopy)) {
  byId(`${action}-chat`).addEventListener("click", () => {
    dialogAction = action;
    dialogChatId = state.active;
    byId("dialog-title").textContent = title;
    byId("dialog-message").textContent = message;
    byId("name-label").hidden = action !== "rename";
    byId("chat-name").hidden = action !== "rename";
    byId("chat-name").required = action === "rename";
    byId("chat-name").value = activeChat().name;
    byId("confirm-action").textContent = confirm;
    dialog.returnValue = "";
    dialog.showModal();
    if (action === "rename") {
      byId("chat-name").focus();
      byId("chat-name").select();
    }
  });
}
dialog.addEventListener("close", () => {
  if (dialog.returnValue !== "apply") return;
  const chat = state.chats.find((item) => item.id === dialogChatId);
  if (!chat || (dialogAction !== "rename" && pending?.chatId === chat.id)) return;
  if (dialogAction === "rename") chat.name = byId("chat-name").value.trim() || chat.name;
  if (dialogAction === "clear") Object.assign(chat, { exchanges: [], draft: "", ledger: [] });
  if (dialogAction === "delete") {
    state.chats = state.chats.filter((item) => item.id !== chat.id);
    if (!state.chats.length) state.chats.push(newChat());
    if (state.active === chat.id) state.active = state.chats[0].id;
  }
  notice("send-status", "");
  save();
  render();
});

function chatPayload(chat, prompt) {
  const history = [];
  const payload = {
    prompt, history, model, instructions: chat.settings.instructions, mode: chat.settings.mode,
    max_output_tokens: Number(chat.settings["output-limit"]), thinking: chat.settings.thinking,
  };
  let characters = Array.from(prompt).length + Array.from(payload.instructions).length;
  const encoder = new TextEncoder();
  for (const turn of chat.exchanges.slice(-10).reverse()) {
    const length = Array.from(turn.user).length + Array.from(turn.text).length;
    if (characters + length > 24000) break;
    history.unshift({ user: turn.user, assistant: turn.text });
    if (encoder.encode(JSON.stringify(payload)).length > 128 * 1024) {
      history.shift();
      break;
    }
    characters += length;
  }
  return payload;
}

function applyRetryAfter(value) {
  const seconds = /^\d+$/.test(value || "") ? Number(value) : (Date.parse(value) - Date.now()) / 1000;
  if (!Number.isFinite(seconds) || seconds <= 0) return "";
  const wait = Math.ceil(seconds);
  retryAt = Date.now() + wait * 1000;
  clearTimeout(retryTimer);
  const check = () => {
    const remaining = retryAt - Date.now();
    if (remaining > 0) retryTimer = setTimeout(check, Math.min(remaining, 2_147_483_647));
    else updateControls();
  };
  check();
  return ` Retry in ${number.format(wait)} seconds.`;
}

byId("composer").addEventListener("submit", async (event) => {
  event.preventDefault();
  const chat = activeChat();
  const prompt = chat.draft.trim();
  if (!prompt || !available || pending || Date.now() < retryAt) return;
  const originalDraft = chat.draft;
  const payload = chatPayload(chat, prompt);
  const omitted = chat.exchanges.length - payload.history.length;
  pending = { chatId: chat.id, prompt };
  notice("send-status", "");
  renderThread(chat);
  messageHistory.scrollTop = messageHistory.scrollHeight;
  updateControls();

  let message = "";
  try {
    const response = await fetch("/api/chat", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
    });
    const body = await response.json().catch(() => null);
    if (!response.ok || !body || typeof body.text !== "string") {
      const error = body?.error;
      if (error?.attempted || (!error && response.status >= 500)) {
        chat.ledger.push({ status: "failed", usage: error?.usage || null });
      }
      if (error?.code === "disabled" || error?.code === "missing_key") {
        available = false;
        notice("service-status", error.message);
      }
      message = error?.message || (response.status === 429
        ? "This browser’s public access is temporarily rate limited."
        : "The server did not return a complete reply.");
      if (response.status === 429 || response.headers.has("Retry-After")) {
        message += applyRetryAfter(response.headers.get("Retry-After") || String(error?.retry_after ?? ""));
      }
    } else {
      chat.ledger.push({ status: "ok", usage: body.usage || null });
      chat.exchanges.push({
        user: prompt, text: body.text, structured: body.structured, model: body.model,
        usage: body.usage || null, omitted: omitted + body.history_omitted,
      });
      if (chat.draft === originalDraft) chat.draft = "";
    }
  } catch {
    chat.ledger.push({ status: "failed", usage: null });
    message = "Connection lost. The draft is still here. Gemini may have received the request.";
  } finally {
    pending = null;
    save();
    if (state.active === chat.id) {
      const scrollTop = messageHistory.scrollTop;
      const nearBottom = messageHistory.scrollHeight - messageHistory.clientHeight - scrollTop <= 24;
      fields.prompt.value = chat.draft;
      renderThread(chat);
      notice("send-status", message);
      messageHistory.scrollTop = nearBottom ? messageHistory.scrollHeight : scrollTop;
    }
    renderUsage();
    updateControls();
  }
});

fields.prompt.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    if (!byId("send").disabled) byId("composer").requestSubmit();
  }
});

async function checkService() {
  try {
    const response = await fetch("/api/health", { cache: "no-store" });
    if (!response.ok) throw new Error("Health check failed");
    const health = await response.json();
    model = health.model;
    available = health.generation === "available";
    byId("model").textContent = model;
    notice("service-status", health.message || "");
  } catch {
    byId("model").textContent = "Unavailable";
    notice("service-status", "Could not reach the service. Refresh to check again.");
  }
  updateControls();
}

render();
checkService();
