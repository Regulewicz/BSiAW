// The only way this app builds HTML. Strings always become text nodes, so chat
// messages and usernames can never be interpreted as markup (no innerHTML).
export function h(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "class") node.className = value;
    else if (key === "vars") {
      for (const [name, v] of Object.entries(value)) node.style.setProperty(name, v);
    } else if (value === true) node.setAttribute(key, "");
    else node.setAttribute(key, value);
  }
  node.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}

export const formatChips = (n) => new Intl.NumberFormat("pl-PL").format(n);
export const formatSigned = (n) => (n > 0 ? "+" : "") + formatChips(n);

export function toast(text, kind = "info") {
  const node = h("p", { class: `toast ${kind}` }, text);
  document.getElementById("toasts").append(node);
  setTimeout(() => node.remove(), 5000);
}
