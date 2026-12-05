// Owner accounts: sign up, log in, and "who am I" for a saved token.
import { apiFetch } from "./client";

// Same limits as app/services/accounts.py, so forms can warn before sending.
export const MIN_PASSWORD_LENGTH = 12;
export const MAX_PASSWORD_LENGTH = 128;
export const MAX_BUSINESS_NAME_LENGTH = 200;

export function requestSignup(email, resend = false) {
  return apiFetch(resend ? "/auth/register/resend" : "/auth/register", {
    method: "POST",
    body: { email },
  });
}

export function completeSignup({ token, password, businessName }) {
  return apiFetch("/auth/register/complete", {
    method: "POST",
    body: { token, password, business_name: businessName },
  });
}

// Returns {access_token, token_type: "bearer", expires_in (seconds)}. 401 = wrong email or password.
export function login({ email, password }) {
  return apiFetch("/auth/login", { method: "POST", body: { email, password } });
}

export function requestPasswordReset(email) {
  return apiFetch("/auth/password-reset", { method: "POST", body: { email } });
}

export function completePasswordReset({ token, password, confirmation }) {
  return apiFetch("/auth/password-reset/complete", {
    method: "POST",
    body: { token, password, confirmation },
  });
}

// Returns the account that owns the token: {id, email, business_name}. 401 = token no longer valid.
export function getMe(token) {
  return apiFetch("/auth/me", { token });
}

function googlePost(path, body = {}, token) {
  return apiFetch(`/auth/google/${path}`, { method: "POST", body, token, credentials: "include" });
}

export function startGoogle() {
  return googlePost("start");
}

export function pendingGoogle() {
  return apiFetch("/auth/google/pending", { credentials: "include" });
}

export function requestGoogleEmail() {
  return googlePost("email");
}

export function verifyGoogleEmail(token) {
  return googlePost("verify-email", { token });
}

export function completeGoogle(businessName) {
  return googlePost("complete", { business_name: businessName });
}

export function linkGoogle(sessionToken) {
  return googlePost("link", {}, sessionToken);
}
