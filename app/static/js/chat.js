import { api, describeError, getCsrfToken } from "./api.js";
import { formatChips, h, toast } from "./dom.js";
import { icon, iconButton, initials } from "./icons.js";
import { openSocket } from "./socket.js";

const EDITED = " (edytowano)";
const NO_WIN = "No winning bets this round.";

function systemText(body) {
  const win = body.match(/^(\w+) won (\d+) chips\.$/);
  return win ? `Najwyższa wypłata w rundzie: ${win[1]}, ${formatChips(Number(win[2]))} żetonów` : body;
}

export function createChat({ me, onDenied }) {
  const messages = new Map();
  let editing = null;
  let nextBefore;

  const list = h("ol", {});
  const older = h("button", { type: "button", class: "text-btn", onclick: loadOlder }, "Pokaż starsze");
  const counter = h("span", {}, "0/500");
  const input = h("textarea", { maxlength: 500, placeholder: "Napisz wiadomość…", "aria-label": "Wiadomość", oninput: updateCounter });
  const submit = h("button", { type: "submit", class: "send", "aria-label": "Wyślij", title: "Wyślij" }, icon("send", 16));
  const cancel = h("button", { type: "button", class: "text-btn", hidden: true, onclick: stopEditing }, "Anuluj edycję");
  const form = h("form", { class: "chat-compose" }, cancel, input, counter, submit);
  const scroller = h("div", { class: "messages", tabindex: 0, "aria-label": "Historia czatu" }, older, list);
  const element = h("aside", { class: "chat card" },
    h("div", { class: "chat-header" }, icon("chat"), h("h2", {}, "Czat stołu")), scroller, form);

  function updateCounter() { counter.textContent = `${input.value.length}/500`; }

  const socket = openSocket("/ws/chat", { onMessage, onDenied });

  function onMessage(event) {
    if (event.type === "history") {
      messages.clear();
      event.messages.forEach((m) => messages.set(m.id, m));
      nextBefore = event.messages.length >= 100 ? event.messages[0].id : null;
      render(true);
    } else if (event.type === "error") {
      toast(describeError(event.status ?? 0, event.detail), "error");
    } else if (event.message) {
      const atBottom = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 60;
      messages.set(event.message.id, event.message);
      render(atBottom || event.message.user_id === me.id);
    }
  }

  async function loadOlder() {
    older.disabled = true;
    try {
      const page = await api("GET", `/api/chat/messages?limit=100&before_id=${nextBefore}`);
      page.messages.forEach((m) => messages.set(m.id, m));
      nextBefore = page.next_before_id;
      const fromBottom = scroller.scrollHeight - scroller.scrollTop;
      render(false);
      scroller.scrollTop = scroller.scrollHeight - fromBottom;
    } catch (e) {
      toast(e.message, "error");
    } finally {
      older.disabled = false;
    }
  }

  function send(action, extra) {
    const sent = socket.send({ action, csrf_token: getCsrfToken(), ...extra });
    if (!sent) toast("Czat łączy się ponownie. Spróbuj za chwilę.", "error");
    return sent;
  }

  function startEditing(message) {
    editing = message.id;
    input.value = message.body.endsWith(EDITED) && message.edited_at
      ? message.body.slice(0, -EDITED.length) : message.body;
    updateCounter();
    cancel.hidden = false;
    input.focus();
  }

  function stopEditing() {
    editing = null;
    input.value = "";
    updateCounter();
    cancel.hidden = true;
  }

  function row(message) {
    const bot = message.user_id === null;
    const own = message.user_id === me.id;
    const time = new Date(message.created_at);
    const edited = message.edited_at && !message.deleted;
    const body = edited && message.body.endsWith(EDITED) ? message.body.slice(0, -EDITED.length) : message.body;
    const cls = ["message", bot && "system-message", own && "own-message", message.deleted && "deleted-message"];
    return h("li", { class: cls.filter(Boolean).join(" ") },
      h("span", { class: "message-avatar", "aria-hidden": "true" }, bot ? icon("wheel", 16) : initials(message.username)),
      h("div", { class: "message-body" },
        h("div", { class: "message-meta" },
          h("strong", {}, bot ? "KasynoBot" : message.username ?? "?"),
          h("time", { datetime: message.created_at, title: time.toLocaleString("pl-PL") },
            time.toLocaleTimeString("pl-PL", { hour: "2-digit", minute: "2-digit" })),
          own && !message.deleted && h("span", { class: "message-actions" },
            iconButton("edit", "Edytuj wiadomość", () => startEditing(message)),
            iconButton("trash", "Usuń wiadomość", () => {
              if (send("delete", { message_id: message.id }) && editing === message.id) stopEditing();
            }))),
        h("p", {}, message.deleted ? "Wiadomość usunięta" : bot ? systemText(body) : body,
          edited && h("small", {}, " (edytowano)"))));
  }

  function render(scrollDown) {
    const visible = [...messages.values()]
      .sort((a, b) => a.id - b.id)
      // The bot posts every round, even when nobody won; those would bury the chat.
      .filter((m) => m.user_id !== null || m.body !== NO_WIN);
    list.replaceChildren(...visible.map(row));
    if (!visible.length) list.append(h("li", { class: "muted" }, "Na razie cisza. Przywitaj się ze stołem."));
    older.hidden = !nextBefore;
    if (scrollDown) scroller.scrollTop = scroller.scrollHeight;
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const body = input.value.trim();
    if (!body) return;
    if (send(editing ? "edit" : "create", { body, ...(editing && { message_id: editing }) })) stopEditing();
  });
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      form.requestSubmit();
    }
  });

  return { element, close: socket.close };
}
