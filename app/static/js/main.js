import { api, setCsrfToken, setUnauthorizedHandler } from "./api.js";
import { authView } from "./auth.js";
import { createChat } from "./chat.js";
import { formatChips, h, toast } from "./dom.js";
import { icon, initials, logo } from "./icons.js";
import { strategiesView } from "./strategies.js";
import { createTable } from "./table.js";
import { historyView, profileView, rankingsView } from "./views.js";

const root = document.getElementById("app");
const NAV = { table: "Stół", strategies: "Strategie", rankings: "Ranking" };
const VIEWS = { strategies: strategiesView, history: historyView, rankings: rankingsView, profile: profileView };
let closeGame = null;

function showAuth(notice) {
  closeGame?.();
  closeGame = null;
  setCsrfToken(null);
  root.replaceChildren(authView({ onLogin: start, notice }));
}

async function start() {
  const me = await api("GET", "/api/me", undefined, { quiet401: true });
  setCsrfToken(me.csrf_token);
  showGame(me);
}

function showGame(me) {
  const balance = h("strong", {});
  const bonus = h("button", { type: "button", class: "bonus-badge", onclick: claimBonus });
  const store = {
    me,
    setBalance(value) { store.me.balance = value; renderHeader(); },
    async refresh() {
      store.me = await api("GET", "/api/me");
      setCsrfToken(store.me.csrf_token);
      renderHeader();
    },
  };

  function renderHeader() {
    balance.textContent = formatChips(store.me.balance);
    const { available, amount } = store.me.bonus;
    bonus.disabled = !available;
    bonus.classList.toggle("available", available);
    bonus.replaceChildren(available ? `Odbierz +${amount}` : `+${amount}`, available ? "" : h("span", {}, " jutro"));
  }

  async function claimBonus() {
    bonus.disabled = true;
    try {
      const result = await api("POST", "/api/bonus");
      toast(`Dodano ${result.bonus} żetonów.`);
      await store.refresh();
    } catch (e) {
      toast(e.message, "error");
      renderHeader();
    }
  }

  const expired = () => showAuth("Sesja wygasła. Zaloguj się ponownie.");
  setUnauthorizedHandler(() => { if (closeGame) expired(); });
  const table = createTable({ store, onDenied: expired });
  const chat = createChat({ me, onDenied: expired });
  const game = h("div", { class: "table-page" }, table.element, chat.element);
  const page = h("div", { hidden: true });
  const links = Object.entries(NAV).map(([id, label]) => h("a", { href: `#${id}` }, label));
  const item = (id, name, label, cls) => h("a", { href: `#${id}`, class: cls }, icon(name), label);
  const menu = h("div", { class: "user-menu", hidden: true },
    item("table", "wheel", "Stół", "phone-only"), item("rankings", "trophy", "Ranking", "phone-only"),
    item("history", "history", "Historia"), item("strategies", "grid", "Strategie"), item("profile", "user", "Profil"),
    h("hr"), h("button", { type: "button", onclick: logout }, icon("logout"), "Wyloguj"));
  const avatar = h("button", { type: "button", class: "avatar", "aria-label": "Menu użytkownika", "aria-expanded": "false",
    onclick: () => toggleMenu(menu.hidden) }, initials(me.username));
  function toggleMenu(open) {
    menu.hidden = !open;
    avatar.setAttribute("aria-expanded", String(open));
  }
  const closeMenu = (event) => {
    if (event.type === "keydown" ? event.key === "Escape" : !menu.contains(event.target) && !avatar.contains(event.target)) toggleMenu(false);
  };

  // The table stays mounted while other pages are open, so the round keeps running.
  async function route() {
    const hash = location.hash.slice(1);
    const id = Object.hasOwn(VIEWS, hash) ? hash : "table";
    toggleMenu(false);
    links.forEach((link) => {
      if (link.hash === `#${id}`) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    });
    game.hidden = id !== "table";
    page.hidden = id === "table";
    if (id === "table") {
      table.loadStrategies();
      return;
    }
    scrollTo(0, 0);
    page.replaceChildren(h("p", { class: "content-page muted" }, "Wczytywanie…"));
    let content;
    try {
      content = await VIEWS[id]({ store, table, go: (target) => { location.hash = target; } });
    } catch (e) {
      content = h("p", { class: "content-page" }, e.message);
    }
    if (location.hash === `#${id}`) page.replaceChildren(content);
  }

  async function logout() {
    try {
      await api("POST", "/api/auth/logout", undefined, { quiet401: true });
    } catch (e) {
      if (e.status !== 401) { toast(e.message, "error"); return; }
    }
    location.hash = "";
    showAuth();
  }

  window.addEventListener("hashchange", route);
  document.addEventListener("click", closeMenu);
  document.addEventListener("keydown", closeMenu);
  closeGame = () => {
    document.querySelectorAll("dialog").forEach((dialog) => dialog.close());
    document.removeEventListener("click", closeMenu);
    document.removeEventListener("keydown", closeMenu);
    window.removeEventListener("hashchange", route);
    table.close();
    chat.close();
  };
  root.replaceChildren(
    h("header", { class: "topbar" },
      h("a", { class: "logo", href: "#table", "aria-label": "SpinMee, stół" }, logo()),
      h("nav", { "aria-label": "Główna nawigacja" }, links),
      h("div", { class: "top-actions" }, bonus,
        h("p", { class: "balance" }, icon("wheel", 20), balance, h("span", {}, "żetonów")), avatar, menu)),
    game, page, h("footer", {}, "SpinMee: gra wyłącznie na wirtualne żetony"));
  renderHeader();
  route();
}

start().catch((e) => showAuth(e.status === 401 ? null : e.message));
