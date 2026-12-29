import { api, setCsrfToken } from "./api.js";
import { h } from "./dom.js";
import { icon, logo } from "./icons.js";

export function field(label, attrs, hint) {
  return h("label", { class: "field" }, h("span", {}, label), h("input", attrs), hint && h("small", {}, hint));
}

// Runs a form submit with the button locked and the error shown in the form.
export function handleSubmit(form, action) {
  const error = h("p", { class: "form-error", role: "alert" });
  form.querySelector("button[type=submit]").before(error);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = form.querySelector("button[type=submit]");
    button.disabled = true;
    error.textContent = "";
    try {
      await action(Object.fromEntries(new FormData(form)));
    } catch (e) {
      error.textContent = e.message;
    } finally {
      button.disabled = false;
    }
  });
  return form;
}

export function authView({ onLogin, notice }) {
  const card = h("section", { class: "auth-card card" });

  function render(mode) {
    const isLogin = mode === "login";
    const tab = (id, label) => h("button", {
      type: "button", class: id === mode ? "active" : "", "aria-pressed": String(id === mode),
      onclick: () => { notice = null; render(id); },
    }, label);
    const form = h("form", {},
      field("Nick", {
        name: "username", required: true, autocomplete: "username", maxlength: 20, placeholder: "Twój nick",
        minlength: isLogin ? 1 : 3, pattern: isLogin ? null : "[A-Za-z0-9_]+",
      }, isLogin ? null : "3–20 znaków: litery bez polskich znaków, cyfry i _"),
      !isLogin && field("E-mail", { name: "email", type: "email", required: true, autocomplete: "email", placeholder: "nick@przyklad.pl" }),
      field("Hasło", {
        name: "password", type: "password", required: true, maxlength: 128, minlength: isLogin ? 1 : 8,
        autocomplete: isLogin ? "current-password" : "new-password",
      }, isLogin ? null : "Co najmniej 8 znaków. Popularne hasła są odrzucane."),
      h("button", { type: "submit", class: "btn btn-primary" }, isLogin ? "Zaloguj" : "Załóż konto"));
    handleSubmit(form, async (data) => {
      const result = await api("POST", `/api/auth/${isLogin ? "login" : "register"}`, data, { quiet401: true });
      setCsrfToken(result.csrf_token);
      await onLogin();
    });
    card.replaceChildren(
      h("div", { class: "auth-tabs" }, tab("login", "Logowanie"), tab("register", "Rejestracja")),
      h("div", { class: "auth-content" },
        h("p", { class: "eyebrow" }, isLogin ? "Witaj ponownie" : "Dołącz do stołu"),
        h("h2", {}, isLogin ? "Zaloguj się" : "Załóż konto"),
        h("p", { class: "muted" }, notice ?? (isLogin ? "Wpisz swoje dane, aby wrócić do gry." : "Konto wystarczy, żeby zacząć grać.")),
        form,
        h("p", { class: "virtual-note" }, icon("wheel"), "Gra na wirtualne żetony. Na start dostajesz 500 żetonów, codziennie +50.")));
  }

  render("login");
  return h("div", { class: "auth-page" },
    h("section", { class: "auth-brand" },
      h("div", { class: "logo" }, logo()),
      h("div", {},
        h("p", { class: "eyebrow" }, "Wspólny stół. Prawdziwe emocje."),
        h("h1", {}, "Zakręć kołem. ", h("em", {}, "Zagraj po swojemu.")),
        h("p", {}, "Klasyczna europejska ruletka w nowoczesnym wydaniu. Bez ryzyka: grasz wyłącznie wirtualnymi żetonami.")),
      h("div", { class: "auth-proof" },
        h("span", {}, icon("wheel"), h("b", {}, "500"), " żetonów na start"),
        h("span", {}, icon("check"), "Bez wpłat i płatności"))),
    card);
}
