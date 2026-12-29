// Mirrors app/game_config.py for display only. The server validates every bet.
export const RED = new Set([1, 3, 5, 7, 9, 12, 14, 16, 18, 19, 21, 23, 25, 27, 30, 32, 34, 36]);
export const colorOf = (n) => (n === 0 ? "green" : RED.has(n) ? "red" : "black");
export const numberAt = (row, col) => 3 * col + 3 - row; // row 0 is the top row: 3, 6, 9...

const LABELS = {
  red: "Czerwone", black: "Czarne", even: "Parzyste", odd: "Nieparzyste",
  low: "1–18", high: "19–36",
};
const INSIDE = { split: "Para", street: "Trójka", corner: "Czwórka", six_line: "Szóstka" };

export function betLabel({ bet_type: type, selection }) {
  if (type === "straight") return `Numer ${selection}`;
  if (type === "dozen") return `Tuzin ${selection * 12 - 11}–${selection * 12}`;
  if (type === "column") return `Kolumna ${selection}`;
  if (INSIDE[type]) return `${INSIDE[type]} ${selection.join("-")}`;
  return LABELS[type] ?? type;
}

export const betKey = ({ bet_type: type, selection }) =>
  `${type}:${Array.isArray(selection) ? [...selection].sort((a, b) => a - b).join("-") : selection ?? ""}`;

export function coveredNumbers({ bet_type: type, selection }) {
  const all = Array.from({ length: 36 }, (_, i) => i + 1);
  switch (type) {
    case "straight": return [selection];
    case "dozen": return all.filter((n) => Math.ceil(n / 12) === selection);
    case "column": return all.filter((n) => (n - 1) % 3 + 1 === selection);
    case "red": return all.filter((n) => RED.has(n));
    case "black": return all.filter((n) => !RED.has(n));
    case "even": return all.filter((n) => n % 2 === 0);
    case "odd": return all.filter((n) => n % 2 === 1);
    case "low": return all.filter((n) => n <= 18);
    case "high": return all.filter((n) => n > 18);
    default: return selection;
  }
}

// Spots on the lines between numbers; x and y are fractions of the number grid.
export function insideSpots() {
  const spots = [];
  const add = (bet_type, selection, x, y) =>
    spots.push({ bet: { bet_type, selection: selection.sort((a, b) => a - b) }, x, y });
  for (let col = 0; col < 12; col++) {
    const street = [0, 1, 2].map((row) => numberAt(row, col));
    add("street", [...street], (col + 0.5) / 12, 1);
    if (col < 11) {
      add("six_line", [...street, ...[0, 1, 2].map((row) => numberAt(row, col + 1))], (col + 1) / 12, 1);
    }
    for (let row = 0; row < 3; row++) {
      const n = numberAt(row, col);
      if (col < 11) add("split", [n, numberAt(row, col + 1)], (col + 1) / 12, (row + 0.5) / 3);
      if (row < 2) add("split", [n, numberAt(row + 1, col)], (col + 0.5) / 12, (row + 1) / 3);
      if (row < 2 && col < 11) {
        add("corner", [n, numberAt(row + 1, col), numberAt(row, col + 1), numberAt(row + 1, col + 1)],
          (col + 1) / 12, (row + 1) / 3);
      }
    }
  }
  for (let row = 0; row < 3; row++) add("split", [0, numberAt(row, 0)], 0, (row + 0.5) / 3);
  return spots;
}
