import { api } from "./api.js";
import { betKey, betLabel, insideSpots } from "./bets.js";
import { formatChips, h, toast } from "./dom.js";
import { icon, iconButton } from "./icons.js";

const MAX_BETS = 10;
const MAX_STRATEGIES = 10;
const range = (from, to) => Array.from({ length: to - from + 1 }, (_, i) => from + i);
const inside = insideSpots().map((spot) => spot.bet);
const ofType = (type) => inside.filter((bet) => bet.bet_type === type);
const outside = (types) => types.map((bet_type) => ({ bet_type, selection: null }));

const GROUPS = {
  Kolor: outside(["red", "black"]),
  "Parzyste / nieparzyste": outside(["even", "odd"]),
  Połowa: outside(["low", "high"]),
  Numer: range(0, 36).map((selection) => ({ bet_type: "straight", selection })),
  Tuzin: range(1, 3).map((selection) => ({ bet_type: "dozen", selection })),
  Kolumna: range(1, 3).map((selection) => ({ bet_type: "column", selection })),
  Para: ofType("split"),
  Trójka: ofType("street"),
  Czwórka: ofType("corner"),
  Szóstka: ofType("six_line"),
};
const groupOf = (bet) => Object.keys(GROUPS).find((name) => GROUPS[name].some((b) => betKey(b) === betKey(bet)));
export const totalOf = (bets) => bets.reduce((sum, bet) => sum + bet.amount, 0);

// Create or edit form. The server checks every bet again when it is saved.
export function openStrategyDialog({ strategy = null, bets = null, onSaved }) {
  const rows = (strategy?.bets ?? bets ?? [{ bet_type: "red", selection: null, amount: 10 }])
    .map(({ bet_type, selection, amount }) => ({ bet_type, selection, amount }));
  const name = h("input", { required: true, maxlength: 40, placeholder: "Np. Moje szczęśliwe liczby" });
  name.value = strategy?.name ?? "";
  const shared = h("input", { type: "checkbox" });
  shared.checked = strategy?.is_public ?? false;
  const list = h("div", {});
  const count = h("b", {});
  const total = h("b", {});
  const error = h("p", { class: "form-error", role: "alert" });
  const add = h("button", { type: "button", class: "btn btn-ghost", onclick: () => {
    rows.push({ bet_type: "straight", selection: 17, amount: 10 });
    render();
  } }, icon("plus", 15), "Dodaj zakład");
  const save = h("button", { type: "submit", class: "btn btn-primary" }, "Zapisz strategię");

  const select = (label, options, value, onchange) => {
    const node = h("select", { "aria-label": label, onchange: () => onchange(node.value) },
      options.map(([key, text]) => h("option", { value: key }, text)));
    node.value = value;
    return node;
  };

  function summary() {
    count.textContent = `Zakłady ${rows.length}/${MAX_BETS}`;
    total.textContent = `${formatChips(totalOf(rows))} żetonów`;
    add.disabled = rows.length >= MAX_BETS;
    save.disabled = !rows.length || rows.length > MAX_BETS;
  }

  function render() {
    list.replaceChildren(...rows.map((bet, i) => {
      const group = groupOf(bet);
      const amount = h("input", { type: "number", min: 1, step: 1, required: true, "aria-label": "Stawka", oninput: () => {
        bet.amount = Math.trunc(Number(amount.value)) || 0;
        summary();
      } });
      amount.value = bet.amount;
      return h("div", { class: "bet-row" },
        select("Rodzaj zakładu", Object.keys(GROUPS).map((g) => [g, g]), group, (next) => {
          Object.assign(bet, GROUPS[next][0]);
          render();
        }),
        select("Pole", GROUPS[group].map((b) => [betKey(b), betLabel(b)]), betKey(bet), (key) => {
          Object.assign(bet, GROUPS[group].find((b) => betKey(b) === key));
        }),
        amount,
        iconButton("trash", "Usuń zakład", () => { rows.splice(i, 1); render(); }));
    }));
    summary();
  }

  const close = () => dialog.close();
  const form = h("form", {},
    h("div", { class: "modal-header" }, h("h2", {}, strategy ? "Edytuj strategię" : "Nowa strategia"), iconButton("close", "Zamknij", close)),
    h("label", { class: "field" }, h("span", {}, "Nazwa strategii"), name),
    h("div", { class: "bet-rows-title" }, count, add), list,
    h("label", { class: "check" }, shared, "Inni gracze mogą ją zobaczyć i skopiować"),
    h("p", { class: "modal-total" }, "Łączna stawka", total), error,
    h("div", { class: "modal-actions" }, h("button", { type: "button", class: "btn btn-ghost", onclick: close }, "Anuluj"), save));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    save.disabled = true;
    error.textContent = "";
    const body = { name: name.value.trim(), is_public: shared.checked, bets: rows };
    try {
      await api(strategy ? "PUT" : "POST", strategy ? `/api/strategies/${strategy.id}` : "/api/strategies", body);
      dialog.close();
      toast(`Zapisano strategię „${body.name}”.`);
      await onSaved?.();
    } catch (e) {
      error.textContent = e.message;
      save.disabled = false;
    }
  });
  const dialog = h("dialog", { class: "modal card", onclose: () => dialog.remove() }, form);
  render();
  document.body.append(dialog);
  dialog.showModal();
}

export async function strategiesView({ table, store, go }) {
  const root = h("div", { class: "content-page" });

  async function run(button, action) {
    button.disabled = true;
    try { await action(); } catch (e) { toast(e.message, "error"); } finally { button.disabled = false; }
  }

  function card(strategy, top, action) {
    return h("li", { class: "strategy-card card" },
      h("div", { class: "strategy-top" }, top),
      h("h3", {}, strategy.name),
      h("ul", {}, strategy.bets.map((bet) => h("li", {}, betLabel(bet), h("b", {}, formatChips(bet.amount), h("small", {}, " żet."))))),
      h("div", { class: "strategy-bottom" }, h("span", {}, "Łączna stawka", h("b", {}, `${formatChips(totalOf(strategy.bets))} żetonów`)), action));
  }

  async function render() {
    const [{ strategies: mine }, { strategies: all }] = await Promise.all([
      api("GET", "/api/strategies"), api("GET", "/api/strategies/public")]);
    const shared = all.filter((s) => s.author_username !== store.me.username);
    const full = mine.length >= MAX_STRATEGIES;
    const create = () => openStrategyDialog({ onSaved: render });

    const own = mine.map((s, i) => {
      // Only the id is sent; the server reads the bets from its own database.
      const play = h("button", { type: "button", class: "btn btn-secondary", onclick: () => run(play, async () => {
        const { bets } = await api("POST", `/api/strategies/${s.id}/play`);
        table.acceptBets(bets);
        toast(`Postawiono strategię „${s.name}”.`);
        go("table");
      }) }, "Postaw");
      return card(s, [
        h("span", {}, String(i + 1).padStart(2, "0")), s.is_public && h("small", { class: "tag" }, "Publiczna"),
        h("div", {},
          iconButton("edit", `Edytuj strategię ${s.name}`, () => openStrategyDialog({ strategy: s, onSaved: render })),
          iconButton("trash", `Usuń strategię ${s.name}`, async (event) => {
            if (!confirm(`Usunąć strategię „${s.name}”?`)) return;
            await run(event.currentTarget ?? play, async () => { await api("DELETE", `/api/strategies/${s.id}`); await render(); });
          })),
      ], play);
    });
    const copies = shared.map((s) => {
      const copy = h("button", { type: "button", class: "btn btn-ghost", disabled: full, onclick: () => run(copy, async () => {
        await api("POST", `/api/strategies/public/${s.id}/copy`);
        toast("Skopiowano strategię do Twoich.");
        await render();
      }) }, "Skopiuj");
      return card(s, h("small", { class: "tag" }, `Autor: ${s.author_username}`), copy);
    });

    root.replaceChildren(
      h("header", { class: "page-heading" },
        h("div", {}, h("p", { class: "eyebrow" }, "Automatyzacja gry"), h("h1", {}, "Moje strategie"),
          h("p", {}, "Zapisuj ulubione zestawy zakładów i stawiaj je jednym kliknięciem.")),
        h("button", { type: "button", class: "btn btn-primary", disabled: full, onclick: create }, icon("plus", 16), "Nowa strategia")),
      h("div", { class: "usage-bar" }, `Wykorzystano ${mine.length} z ${MAX_STRATEGIES} strategii`,
        h("div", {}, h("i", { vars: { "--used": mine.length / MAX_STRATEGIES } }))),
      h("ul", { class: "strategy-grid" }, own, !full && h("li", {}, h("button", { type: "button", class: "add-strategy", onclick: create },
        h("span", {}, icon("plus")), h("b", {}, "Dodaj nową strategię"), h("small", {}, `Maksymalnie ${MAX_BETS} zakładów`)))),
      h("h2", { class: "section-title" }, "Udostępnione przez graczy"),
      copies.length ? h("ul", { class: "strategy-grid" }, copies) : h("p", { class: "muted" }, "Nikt inny nie udostępnił jeszcze strategii."));
  }
  await render();
  return root;
}
