import { api } from "./api.js";
import { field, handleSubmit } from "./auth.js";
import { betLabel } from "./bets.js";
import { formatChips, formatSigned, h, toast } from "./dom.js";
import { icon, initials } from "./icons.js";

const PAGE_SIZE = 10;
const heading = (eyebrow, title, text) => h("header", { class: "page-heading" },
  h("div", {}, h("p", { class: "eyebrow" }, eyebrow), h("h1", {}, title), h("p", {}, text)));
const signClass = (n) => (n > 0 ? "positive" : n < 0 ? "negative" : "");

export async function historyView() {
  const { bets } = await api("GET", "/api/bets/me");
  const root = h("div", { class: "content-page" },
    heading("Twoja aktywność", "Historia zakładów", "Przejrzyj swoje ostatnie zakłady i ich wyniki."));
  if (!bets.length) {
    root.append(h("p", { class: "muted" }, "Nie masz jeszcze żadnych zakładów. Postaw pierwszy przy stole."));
    return root;
  }
  const today = new Date().toDateString();
  const settled = bets.filter((bet) => bet.payout !== null);
  const net = settled.filter((bet) => new Date(bet.created_at).toDateString() === today)
    .reduce((sum, bet) => sum + bet.payout - bet.amount, 0);
  const won = settled.filter((bet) => bet.payout > 0).length;
  const body = h("tbody", {});
  const info = h("span", {});
  const pages = h("div", {});
  const pageCount = Math.ceil(bets.length / PAGE_SIZE);

  function show(page) {
    const from = page * PAGE_SIZE;
    const visible = bets.slice(from, from + PAGE_SIZE);
    body.replaceChildren(...visible.map((bet) => {
      const result = bet.payout === null ? null : bet.payout - bet.amount;
      return h("tr", {}, h("td", {}, h("b", {}, `#${formatChips(bet.round_id)}`)),
        h("td", {}, new Date(bet.created_at).toLocaleString("pl-PL", { dateStyle: "short", timeStyle: "short" })),
        h("td", {}, betLabel(bet)), h("td", {}, `${formatChips(bet.amount)} żet.`),
        h("td", {}, result === null ? "W grze" : `${formatChips(bet.payout)} żet.`),
        h("td", {}, h("b", { class: signClass(result) }, result === null ? "" : `${formatSigned(result)} żet.`)));
    }));
    info.textContent = `${from + 1}–${from + visible.length} z ${bets.length}${bets.length === 100 ? " ostatnich" : ""}`;
    pages.replaceChildren(...Array.from({ length: pageCount }, (_, i) => h("button", {
      type: "button", class: i === page ? "active" : "", "aria-label": `Strona ${i + 1}`,
      "aria-current": i === page ? "page" : null, onclick: () => show(i),
    }, String(i + 1))));
  }
  show(0);

  const cell = (label, value, cls) => h("div", {}, h("span", {}, label), h("b", { class: cls }, value));
  root.append(
    h("div", { class: "history-summary" }, cell("Bilans dzisiaj", `${formatSigned(net)} żetonów`, signClass(net)),
      cell("Ostatnie zakłady", String(bets.length)),
      cell("Skuteczność", settled.length ? `${Math.round((won / settled.length) * 100)}%` : "0%")),
    h("div", { class: "table-card card" },
      h("div", { class: "table-scroll" }, h("table", {}, h("thead", {}, h("tr", {},
        ["Runda", "Czas", "Zakład", "Stawka", "Wypłata", "Bilans"].map((t) => h("th", { scope: "col" }, t)))), body)),
      h("div", { class: "pagination" }, info, pages)));
  return root;
}

export async function rankingsView({ store }) {
  let mode = "balance";
  let period = "week";
  const controls = h("div", { class: "rank-controls" });
  const card = h("section", { class: "ranking-card card" });

  async function render() {
    const segment = (options, value, pick) => h("div", { class: "segmented" }, options.map(([id, label]) =>
      h("button", { type: "button", class: id === value ? "active" : "", "aria-pressed": String(id === value),
        onclick: () => { pick(id); render().catch((e) => toast(e.message, "error")); } }, label)));
    controls.replaceChildren(
      segment([["balance", "Największe saldo"], ["wins", "Największe wygrane"]], mode, (id) => { mode = id; }),
      ...(mode === "wins" ? [segment([["day", "Dzień"], ["week", "Tydzień"]], period, (id) => { period = id; })] : []));
    const request = `${mode}:${period}`;
    const { rankings } = await api("GET", mode === "balance" ? "/api/rankings/balance" : `/api/rankings/wins?period=${period}`);
    if (request !== `${mode}:${period}`) return; // a newer choice is already loading
    const value = (r) => formatChips(mode === "balance" ? r.balance : r.net_winnings);
    const isMe = (r) => r.username === store.me.username;
    const row = (rank, name, amount, mine) => h("li", { class: mine ? "rank-row mine" : "rank-row" },
      h("span", {}, rank), h("span", { class: "tiny-avatar", "aria-hidden": "true" }, initials(name)),
      h("b", {}, mine ? `Ty: ${name}` : name), h("strong", {}, amount, h("small", {}, " żetonów")));
    card.replaceChildren(
      rankings.length
        ? h("ol", { class: "podium" }, rankings.slice(0, 3).map((r) => h("li", { class: `podium-place place-${r.rank}` },
          h("span", { class: "medal" }, String(r.rank)), h("span", { class: "podium-avatar", "aria-hidden": "true" }, initials(r.username)),
          h("h3", {}, isMe(r) ? `Ty: ${r.username}` : r.username), h("b", {}, value(r), h("small", {}, " żetonów")))))
        : h("p", { class: "muted empty" }, "Nikt nie jest jeszcze na plusie w tym okresie."),
      h("ol", { class: "rank-list" }, rankings.slice(3).map((r) => row(String(r.rank), r.username, value(r), isMe(r))),
        mode === "balance" && !rankings.some(isMe) && row("–", store.me.username, formatChips(store.me.balance), true)));
  }
  await render();
  return h("div", { class: "content-page" },
    heading("Najlepsi gracze", "Ranking", "Sprawdź, kto najlepiej radzi sobie przy stole."), controls, card);
}

export async function profileView({ store }) {
  await store.refresh();
  const { me } = store;
  const stat = (label, value, note, cls) => h("div", {}, h("span", {}, label), h("b", { class: cls }, value), h("small", {}, note));
  const email = h("span", {}, me.email);
  const current = () => field("Obecne hasło", { name: "current_password", type: "password", required: true, maxlength: 128, autocomplete: "current-password" });
  const fresh = (label, name) => field(label, { name, type: "password", required: true, minlength: 8, maxlength: 128, autocomplete: "new-password" });

  const passwordForm = h("form", { class: "card" }, h("h2", {}, "Zmień hasło"), current(),
    fresh("Nowe hasło (min. 8 znaków)", "new_password"), fresh("Powtórz nowe hasło", "repeat"),
    h("p", { class: "form-note" }, "Zmiana wyloguje Cię na pozostałych urządzeniach."),
    h("button", { type: "submit", class: "btn btn-primary" }, "Zapisz nowe hasło"));
  handleSubmit(passwordForm, async ({ current_password, new_password, repeat }) => {
    if (new_password !== repeat) throw new Error("Nowe hasła nie są takie same.");
    await api("POST", "/api/auth/password", { current_password, new_password });
    passwordForm.reset();
    toast("Hasło zmienione.");
  });

  const emailForm = h("form", { class: "card" }, h("h2", {}, "Zmień e-mail"),
    field("Nowy adres e-mail", { name: "email", type: "email", required: true, autocomplete: "email", placeholder: "nowy@przyklad.pl" }), current(),
    h("p", { class: "form-note" }, "Dla bezpieczeństwa potwierdź zmianę aktualnym hasłem."),
    h("button", { type: "submit", class: "btn btn-primary" }, "Zmień adres e-mail"));
  handleSubmit(emailForm, async (data) => {
    email.textContent = (await api("POST", "/api/auth/email", data)).email;
    emailForm.reset();
    toast("E-mail zmieniony.");
  });

  return h("div", { class: "content-page" }, heading("Twoje konto", "Profil", "Zarządzaj danymi konta i sprawdź swoje wyniki."),
    h("section", { class: "profile-head card" }, h("span", { class: "profile-avatar", "aria-hidden": "true" }, initials(me.username)),
      h("div", {}, h("h2", {}, me.username), email),
      h("div", { class: "profile-balance" }, h("span", {}, "Aktualne saldo"), h("b", {}, icon("wheel"), `${formatChips(me.balance)} żetonów`))),
    h("div", { class: "stats-grid" }, stat("Liczba zakładów", formatChips(me.stats.bets_placed), "od początku"),
      stat("Największa wygrana", formatChips(me.stats.largest_win), "żetonów"),
      stat("Bilans", formatSigned(me.stats.net_balance), "od początku", signClass(me.stats.net_balance))),
    h("div", { class: "profile-forms" }, passwordForm, emailForm));
}
