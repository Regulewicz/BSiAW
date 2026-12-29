import { colorOf } from "./bets.js";

const ORDER = [0, 32, 15, 19, 4, 21, 2, 25, 17, 34, 6, 27, 13, 36, 11, 30, 8, 23, 10, 5, 24,
  16, 33, 1, 20, 14, 31, 9, 22, 18, 29, 7, 28, 12, 35, 3, 26];
const STEP = 360 / ORDER.length;
const NS = "http://www.w3.org/2000/svg";
const HUB_ICON = "M-9 0a9 9 0 1 0 18 0 9 9 0 1 0-18 0M-4 0a4 4 0 1 0 8 0 4 4 0 1 0-8 0M0-9v5M0 4v5M-9 0h5M4 0h5M-6.400-6.400l3.500 3.500M2.900 2.900l3.500 3.500M6.400-6.400l-3.500 3.500M-2.900 2.900l-3.500 3.500";

function svg(tag, attrs, ...children) {
  const node = document.createElementNS(NS, tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  node.append(...children);
  return node;
}

function point(radius, degrees) {
  const a = ((degrees - 90) * Math.PI) / 180;
  return [radius * Math.cos(a), radius * Math.sin(a)].map((n) => n.toFixed(2)).join(" ");
}

// Proportions follow the wheel in the Figma design, but every number has one
// pocket in its real color, with the digit on it.
export function createWheel() {
  const rotor = svg("g", { class: "rotor" }, svg("circle", { r: 116, class: "number-ring" }));
  ORDER.forEach((number, i) => {
    rotor.append(svg("path", {
      class: `pocket ${colorOf(number)}`, "data-number": number,
      d: `M 0 0 L ${point(107, (i - 0.5) * STEP)} A 107 107 0 0 1 ${point(107, (i + 0.5) * STEP)} Z`,
    }));
  });
  const labels = ORDER.map((number, i) => {
    const [x, y] = point(95, i * STEP).split(" ");
    const text = svg("text", { class: "pocket-number" });
    text.textContent = number;
    rotor.append(svg("g", { transform: `translate(${x} ${y})` }, text));
    return text;
  });
  rotor.append(svg("circle", { r: 107, class: "gold-ring" }), svg("circle", { r: 40, class: "hub" }),
    svg("circle", { r: 21, class: "hub-ring" }), svg("path", { d: HUB_ICON, class: "hub-icon" }));

  const element = svg("svg", { viewBox: "-126 -130 252 256", class: "wheel", "aria-hidden": "true" },
    svg("circle", { r: 123, class: "rim-shadow" }), rotor, svg("circle", { r: 118.5, class: "rim" }),
    svg("path", { d: "M -10 -128 L 10 -128 L 0 -108 Z", class: "pointer" }));

  let angle = 0;
  return {
    element,
    // Turns the wheel so the number drawn by the server stops under the pointer.
    spinTo(number, seconds) {
      const target = -ORDER.indexOf(number) * STEP;
      const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
      const duration = reduced ? 0 : Math.max(0, seconds);
      const delta = ((target - angle) % 360 + 360) % 360;
      angle += delta + (duration > 0 ? 4 : 0) * 360;
      const turn = (node, degrees) => {
        node.style.transition = duration ? `transform ${duration}s cubic-bezier(.12,.7,.08,1)` : "none";
        node.style.transform = `rotate(${degrees}deg)`;
      };
      turn(rotor, angle);
      labels.forEach((label) => turn(label, -angle)); // keeps the digits upright
      if (!duration) return Promise.resolve();
      // Wait until the wheel has really stopped; the timeout covers a hidden tab.
      return new Promise((resolve) => {
        const done = (event) => {
          if (event && event.target !== rotor) return;
          rotor.removeEventListener("transitionend", done);
          clearTimeout(timer);
          resolve();
        };
        const timer = setTimeout(done, duration * 1000 + 800);
        rotor.addEventListener("transitionend", done);
      });
    },
  };
}
