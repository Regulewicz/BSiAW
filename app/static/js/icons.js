import { h } from "./dom.js";

const NS = "http://www.w3.org/2000/svg";
const PATHS = {
  wheel: "M3 12a9 9 0 1 0 18 0 9 9 0 1 0-18 0M8 12a4 4 0 1 0 8 0 4 4 0 1 0-8 0M12 3v5m0 8v5M3 12h5m8 0h5M5.6 5.6l3.5 3.5m5.8 5.8 3.5 3.5m0-12.8-3.5 3.5m-5.8 5.8-3.5 3.5",
  chat: "M4 5h16v11H9l-5 4z",
  edit: "M4 20l1-5L16 4l4 4L9 19zM14 6l4 4",
  trash: "M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v5m4-5v5",
  plus: "M12 5v14M5 12h14",
  close: "M6 6l12 12M18 6L6 18",
  send: "M21 3L3 10l7 4 4 7zM10 14L21 3",
  check: "M5 13l4 4L19 7",
  history: "M4 12a8 8 0 1 0 3-6.2L4 8M4 4v4h4M12 8v4l3 2",
  grid: "M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z",
  trophy: "M8 4h8v5a4 4 0 0 1-8 0zM8 6H4c0 3 1.500 5 4 5M16 6h4c0 3-1.500 5-4 5M12 13v4M8 20h8",
  user: "M8 8a4 4 0 1 0 8 0 4 4 0 1 0-8 0M5 21c0-4 3-6 7-6s7 2 7 6",
  logout: "M10 4H5v16h5M14 8l4 4-4 4M9 12h9",
};

export function icon(name, size = 18) {
  const svg = document.createElementNS(NS, "svg");
  const attrs = { viewBox: "0 0 24 24", width: size, height: size, fill: "none", stroke: "currentColor",
    "stroke-width": 1.8, "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" };
  for (const [key, value] of Object.entries(attrs)) svg.setAttribute(key, value);
  const path = document.createElementNS(NS, "path");
  path.setAttribute("d", PATHS[name]);
  svg.append(path);
  return svg;
}

export const iconButton = (name, label, onclick) =>
  h("button", { type: "button", class: "icon-btn", "aria-label": label, title: label, onclick }, icon(name, 17));

export const logo = () => [
  h("span", { class: "logo-mark" }, icon("wheel", 22)),
  h("span", { class: "logo-text" }, "Spin", h("b", {}, "Mee"), h("small", {}, "Wirtualny stół")),
];

export const initials = (name) => (name ?? "?").slice(0, 2).toUpperCase();
