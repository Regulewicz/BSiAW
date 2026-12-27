import { api } from "./api.js";
import { betKey, betLabel, colorOf, coveredNumbers, insideSpots, numberAt } from "./bets.js";
import { formatChips, h, toast } from "./dom.js";
import { openStrategyDialog, totalOf as total } from "./strategies.js";
import { openSocket } from "./socket.js";
import { createWheel } from "./wheel.js";

const CHIPS = [10, 50, 100, 500];
const SPIN_SECONDS = 4;

export function createTable({ store, onDenied }) {
  let chip = 10;
  let round = null;
  let shownResult = null; // id of the round whose number was already animated
  let slip = []; // chosen but not sent yet: {bet_type, selection, amount}
  let undo = [];
  let placed = []; // accepted by the server in the current round
  let busy = false;

  const wheel = createWheel();
  const roundLabel = h("p", { class: "eyebrow" }, "Wspólny stół");
  const phase = h("span", {}, "Łączenie ze stołem…");
  const timer = h("p", { class: "timer" }, "–:––");
  const note = h("p", { class: "round-note" });
  const outcome = h("p", { class: "outcome", role: "status" });
  const recent = h("ol", {});
  const recentEmpty = h("p", { class: "muted" }, "Pojawią się po pierwszej rundzie.");
  const spots = new Map();
  const cells = new Map();

  function spot(bet, content, cls, vars) {
    const button = h("button", {
      type: "button", class: `spot ${cls}`, vars, "aria-label": betLabel(bet), title: betLabel(bet),
      onclick: () => addChip(bet),
      onpointerenter: () => highlight(bet, true), onpointerleave: () => highlight(bet, false),
      onfocus: () => highlight(bet, true), onblur: () => highlight(bet, false),
    }, content);
    spots.set(betKey(bet), button);
    return button;
  }

  function highlight(bet, on) {
    for (const n of coveredNumbers(bet)) cells.get(n)?.classList.toggle("covered", on);
  }

  const zero = spot({ bet_type: "straight", selection: 0 }, "0", "number green zero");
  cells.set(0, zero);
  const numbers = h("div", { class: "numbers" });
  for (let col = 0; col < 12; col++) {
    for (let row = 2; row >= 0; row--) {
      const n = numberAt(row, col);
      const cell = spot({ bet_type: "straight", selection: n }, String(n), `number ${colorOf(n)}`,
        { "--col": col + 1, "--row": row + 1, "--mcol": 3 - row });
      cells.set(n, cell);
      numbers.append(cell);
    }
  }
  for (const { bet, x, y } of insideSpots()) {
    numbers.append(spot(bet, "", "inside", { "--x": x, "--y": y }));
  }
  const columns = h("div", { class: "columns" }, [3, 2, 1].map((n) =>
    spot({ bet_type: "column", selection: n }, "2:1", "outside", { "--mcol": n })));
  const dozens = h("div", { class: "dozens" }, [1, 2, 3].map((n) =>
    spot({ bet_type: "dozen", selection: n }, `${n * 12 - 11}–${n * 12}`, "outside")));
  const evens = h("div", { class: "evens" }, [["low", "1–18"], ["even", "Parzyste"], ["red", "Czerwone"],
    ["black", "Czarne"], ["odd", "Nieparzyste"], ["high", "19–36"]].map(([type, label]) =>
    spot({ bet_type: type, selection: null }, label, `outside ${type}`)));
  const board = h("div", { class: "board" }, zero, numbers, columns, dozens, evens);

  const custom = h("input", {
    type: "number", min: 1, step: 1, inputmode: "numeric", placeholder: "Inna", "aria-label": "Inna stawka",
    oninput: () => {
      const value = Number(custom.value);
      if (Number.isSafeInteger(value) && value > 0) { chip = value; renderChips(); }
    },
  });
  const chipButtons = h("div", { class: "chip-buttons" });
  const count = h("b", {});
  const sumLabel = h("strong", {});
  const placedLine = h("p", { class: "placed-line", hidden: true });
  const button = (label, cls, onclick) => h("button", { type: "button", class: `btn ${cls}`, onclick }, label);
  const placeButton = button("Postaw", "btn-primary", placeSlip);
  const undoButton = button("Cofnij", "btn-ghost", () => { slip = undo.pop() ?? []; renderSlip(); });
  const clearButton = button("Wyczyść", "btn-ghost", () => { undo.push(slip); slip = []; renderSlip(); });
  const saveButton = button("Zapisz jako strategię", "btn-ghost", () => openStrategyDialog({ bets: slip, onSaved: loadStrategies }));
  const strategySelect = h("select", { "aria-label": "Moje strategie", onchange: renderSlip });
  const playButton = button("Postaw strategię", "btn-secondary", playStrategy);

  const element = h("div", { class: "table-main" },
    h("section", { class: "game-hero card" },
      h("div", { class: "round-info" }, roundLabel, h("p", { class: "phase" }, h("i"), phase), timer, note, outcome),
      h("div", { class: "wheel-wrap" }, wheel.element),
      h("div", { class: "last-results" }, h("h2", {}, "Ostatnie wyniki"), recentEmpty, recent)),
    h("section", { class: "bet-panel card" },
      h("div", { class: "bet-heading" },
        h("div", {}, h("h2", {}, "Postaw zakłady"), h("p", {}, "Wybierz żeton, a następnie pole na stole. Linie między numerami to pary, trójki i czwórki.")),
        h("div", { class: "chip-selector", role: "group", "aria-label": "Wartość żetonu" }, chipButtons, custom)),
      board, placedLine,
      h("div", { class: "bet-footer" },
        h("div", { class: "strategy-inline" }, strategySelect, playButton, saveButton),
        h("div", { class: "bet-total" }, h("span", {}, "Twoje zakłady ", count), sumLabel, undoButton, clearButton, placeButton))));

  function renderChips() {
    chipButtons.replaceChildren(...CHIPS.map((value) => h("button", {
      type: "button", "aria-pressed": String(value === chip && !custom.value),
      onclick: () => { chip = value; custom.value = ""; renderChips(); },
    }, h("span", {}, String(value)))));
  }

  function addChip(bet) {
    undo.push(slip);
    const key = betKey(bet);
    slip = slip.some((b) => betKey(b) === key)
      ? slip.map((b) => (betKey(b) === key ? { ...b, amount: b.amount + chip } : b))
      : [...slip, { ...bet, amount: chip }];
    renderSlip();
  }

  function renderSlip() {
    placedLine.hidden = !placed.length;
    placedLine.replaceChildren(h("b", {}, `Postawione w tej rundzie: ${formatChips(total(placed))}`),
      ` ${placed.map((bet) => `${betLabel(bet)} (${formatChips(bet.amount)})`).join(", ")}`);

    for (const spotButton of spots.values()) spotButton.querySelector(".stake")?.remove();
    const stakes = new Map();
    for (const [bets, state] of [[placed, "placed"], [slip, "draft"]]) {
      for (const bet of bets) {
        const old = stakes.get(betKey(bet));
        stakes.set(betKey(bet), { amount: (old?.amount ?? 0) + bet.amount, state });
      }
    }
    for (const [key, { amount, state }] of stakes) {
      spots.get(key)?.append(h("span", { class: `stake ${state}` }, amount > 9999 ? `${Math.floor(amount / 1000)}k` : String(amount)));
    }

    const sum = total(slip);
    const open = round?.phase === "betting" && round.time_remaining > 0;
    placeButton.textContent = !open ? "Zakłady zamknięte"
      : sum > store.me.balance ? "Za mało żetonów" : "Postaw";
    placeButton.disabled = busy || !open || !sum || sum > store.me.balance;
    count.textContent = String(slip.length);
    sumLabel.textContent = `${formatChips(sum)} żetonów`;
    undoButton.disabled = busy || !undo.length;
    clearButton.disabled = busy || !slip.length;
    saveButton.hidden = !slip.length;
    playButton.disabled = busy || !open || !strategySelect.value;
  }

  async function placeSlip() {
    busy = true;
    renderSlip();
    // The API takes one bet at a time; whatever is refused stays in the slip.
    try {
      for (const bet of [...slip]) {
        const { bets } = await api("POST", "/api/bets", bet);
        slip = slip.filter((b) => b !== bet);
        acceptBets(bets);
      }
      undo = [];
    } catch (e) {
      undo = [];
      toast(e.message, "error");
    } finally {
      busy = false;
      renderSlip();
    }
  }

  function acceptBets(bets) {
    placed.push(...bets.filter((bet) => bet.round_id === round?.id));
    store.setBalance(store.me.balance - total(bets));
    renderSlip();
  }

  async function loadStrategies() {
    try {
      const { strategies } = await api("GET", "/api/strategies");
      const selected = strategySelect.value;
      strategySelect.replaceChildren(h("option", { value: "" }, strategies.length ? "Moje strategie" : "Brak strategii"),
        ...strategies.map((s) => h("option", { value: s.id }, `${s.name} (${formatChips(total(s.bets))})`)));
      if (strategies.some((s) => String(s.id) === selected)) strategySelect.value = selected;
      renderSlip();
    } catch { /* playing single bets still works */ }
  }

  async function playStrategy() {
    busy = true;
    renderSlip();
    try {
      // Only the id is sent; the server reads the bets from its own database.
      const { bets } = await api("POST", `/api/strategies/${strategySelect.value}/play`);
      acceptBets(bets);
      toast("Postawiono strategię.");
    } catch (e) {
      toast(e.message, "error");
    } finally {
      busy = false;
      renderSlip();
    }
  }

  async function loadPlaced() {
    try {
      const { bets } = await api("GET", "/api/bets/me");
      placed = bets.filter((bet) => bet.round_id === round?.id).reverse();
      renderSlip();
    } catch { /* the slip still works without it */ }
  }

  async function onRound(next) {
    const changed = round?.id !== next.id;
    round = next;
    if (changed) {
      placed = [];
      for (const cell of cells.values()) cell.classList.remove("winner");
      loadPlaced();
    }
    roundLabel.textContent = `Runda #${formatChips(next.id)}`;
    if (next.phase === "betting") {
      phase.textContent = "Obstawianie";
      note.textContent = "Zakłady zostaną zamknięte automatycznie";
      timer.textContent = `0:${String(next.time_remaining).padStart(2, "0")}`;
      element.classList.remove("spinning");
      element.classList.toggle("closing", next.time_remaining <= 5);
    } else if (shownResult !== next.id) {
      shownResult = next.id;
      showResult(next);
    }
    renderSlip();
  }

  async function showResult(result) {
    const number = result.winning_number;
    element.classList.remove("closing");
    element.classList.add("spinning");
    phase.textContent = "Koło się kręci";
    note.textContent = "Zakłady zamknięte";
    timer.textContent = "0:00";
    outcome.textContent = "";
    await wheel.spinTo(number, Math.min(SPIN_SECONDS, result.time_remaining - 1));
    const names = { red: "czerwone", black: "czarne", green: "zero" };
    if (round?.id === result.id) {
      phase.textContent = "Wynik";
      note.textContent = names[colorOf(number)];
      timer.textContent = String(number);
      cells.get(number).classList.add("winner");
    }
    recentEmpty.hidden = true;
    recent.prepend(h("li", { class: `number-chip ${colorOf(number)}` }, String(number)));
    while (recent.children.length > 10) recent.lastChild.remove();
    try {
      // Payouts come from the server; the browser never works them out itself.
      const [{ bets }] = await Promise.all([api("GET", "/api/bets/me"), store.refresh()]);
      const mine = bets.filter((bet) => bet.round_id === result.id);
      if (mine.length) {
        const payout = mine.reduce((sum, bet) => sum + (bet.payout ?? 0), 0);
        outcome.textContent = payout
          ? `Wypłata: ${formatChips(payout)} (postawione ${formatChips(total(mine))})`
          : `Tym razem bez wygranej. Postawione: ${formatChips(total(mine))}`;
        outcome.classList.toggle("win", payout > 0);
      }
    } catch { /* the next round refreshes everything again */ }
  }

  const socket = openSocket("/ws/game", {
    onDenied,
    onStatus: (online) => {
      if (online) return;
      phase.textContent = "Łączenie ze stołem…";
      timer.textContent = "–:––";
      note.textContent = "";
      round = null;
      renderSlip();
    },
    onMessage: (event) => {
      if (event.type === "round") onRound(event.round);
      else if (event.type === "balance.updated") store.refresh().catch(() => {});
    },
  });

  renderChips();
  renderSlip();
  return { element, acceptBets, loadStrategies, close: socket.close };
}
