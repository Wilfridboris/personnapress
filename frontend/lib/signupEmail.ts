/**
 * The address a person signed up with, handed from the sign-up form to the
 * "Check your inbox" page through sessionStorage so it never goes in a URL,
 * the history or a log. "Wrong email?" reads it back to prefill the form.
 */
export const SIGNUP_EMAIL_KEY = "pp:signup-email";

/** On the inbox page: no link was sent just now, so it asks for the address first, filled in when it is known. */
export const NEW_LINK_PARAM = "new";
export const NEW_LINK_HREF = `/verify-email?${NEW_LINK_PARAM}=1`;

export function readSignupEmail(): string {
  try {
    return window.sessionStorage.getItem(SIGNUP_EMAIL_KEY) ?? "";
  } catch {
    return "";
  }
}

export function storeSignupEmail(email: string): void {
  try {
    window.sessionStorage.setItem(SIGNUP_EMAIL_KEY, email);
  } catch {
    // storage unavailable: the inbox page asks for the address instead
  }
}

// sessionStorage has no change event within one tab; the value is read once
// per render, so the subscription does nothing.
export function subscribeSignupEmail(): () => void {
  return () => {};
}

/** On the server there is no sessionStorage. */
export function serverSignupEmail(): string {
  return "";
}

/** Forget the address once it has done its job (verified, or signed in). */
export function clearSignupEmail(): void {
  try {
    window.sessionStorage.removeItem(SIGNUP_EMAIL_KEY);
  } catch {
    // storage unavailable: nothing to clear
  }
}
