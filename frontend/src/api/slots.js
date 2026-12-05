import { apiFetch } from "./client";

export function listSlots(token) {
  return apiFetch("/slots", { token });
}

export function createSlot(token, body) {
  return apiFetch("/slots", { method: "POST", token, body });
}

export function editSlot(token, id, body) {
  return apiFetch(`/slots/${id}`, { method: "PATCH", token, body });
}

export function removeSlot(token, id) {
  return apiFetch(`/slots/${id}`, { method: "DELETE", token });
}
