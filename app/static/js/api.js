// Session lives in an HttpOnly cookie that JavaScript cannot read. The CSRF token
// is kept in memory only: nothing is ever written to localStorage.
let csrfToken = null;
let onUnauthorized = () => {};

export const getCsrfToken = () => csrfToken;
export const setCsrfToken = (token) => { csrfToken = token; };
export const setUnauthorizedHandler = (handler) => { onUnauthorized = handler; };

const MESSAGES = {
  "Invalid username or password": "Nieprawidłowy nick lub hasło.",
  "Too many login attempts": "Za dużo nieudanych prób. Spróbuj ponownie za 15 minut.",
  "Choose a less common password": "To hasło jest zbyt popularne. Wybierz inne.",
  "Username or email is already registered": "Ten nick lub e-mail jest już zajęty.",
  "Current password is incorrect": "Obecne hasło jest nieprawidłowe.",
  "Email address is unavailable": "Ten adres e-mail jest niedostępny.",
  "Betting is closed": "Zakłady w tej rundzie są już zamknięte.",
  "Insufficient balance": "Masz za mało żetonów.",
  "Daily bonus already claimed": "Dzisiejszy bonus jest już odebrany.",
  "Strategy limit reached": "Możesz mieć najwyżej 10 strategii.",
  "Strategy name already exists": "Masz już strategię o tej nazwie.",
  "Strategy not found": "Nie ma już takiej strategii.",
  "Message not found": "Nie ma już takiej wiadomości.",
  "Authentication required": "Sesja wygasła. Zaloguj się ponownie.",
};

const FIELDS = {
  username: "Nick: 3–20 znaków, tylko litery bez polskich znaków, cyfry i _.",
  email: "Podaj poprawny adres e-mail.",
  password: "Hasło musi mieć od 8 do 128 znaków.",
  new_password: "Nowe hasło musi mieć od 8 do 128 znaków.",
  name: "Nazwa strategii musi mieć od 1 do 40 znaków.",
  body: "Wiadomość musi mieć od 1 do 500 znaków.",
  amount: "Stawka musi być dodatnią liczbą całkowitą.",
};

export function describeError(status, detail) {
  if (Array.isArray(detail)) {
    const field = detail[0]?.loc?.find((part) => FIELDS[part]);
    return FIELDS[field] ?? "Popraw dane w formularzu.";
  }
  return MESSAGES[detail] ?? `Coś poszło nie tak (błąd ${status}). Spróbuj ponownie.`;
}

export class ApiError extends Error {
  constructor(status, detail) {
    super(describeError(status, detail));
    this.status = status;
  }
}

async function send(method, path, body) {
  const headers = {};
  if (method !== "GET") headers["X-CSRF-Token"] = csrfToken ?? "";
  if (body !== undefined) headers["Content-Type"] = "application/json";
  try {
    return await fetch(path, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      credentials: "same-origin",
    });
  } catch {
    const error = new ApiError(0, null);
    error.message = "Brak połączenia z serwerem.";
    throw error;
  }
}

export async function refreshCsrf() {
  const response = await send("GET", "/csrf");
  if (!response.ok) throw new ApiError(response.status, null);
  csrfToken = (await response.json()).csrf_token;
}

export async function api(method, path, body, { quiet401 = false } = {}) {
  if (method !== "GET" && !csrfToken) await refreshCsrf();
  let response = await send(method, path, body);
  if (response.status === 403 && method !== "GET") {
    // The token expired or another tab logged in again: fetch a new one, retry once.
    await refreshCsrf();
    response = await send(method, path, body);
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new ApiError(response.status, data.detail);
    if (response.status === 401 && !quiet401) onUnauthorized();
    throw error;
  }
  return data;
}
