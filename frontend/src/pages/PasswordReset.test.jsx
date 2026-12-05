import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { useAuth } from "@/auth/AuthContext";
import ForgotPasswordPage from "./ForgotPasswordPage";
import LoginPage from "./LoginPage";
import ResetPasswordPage from "./ResetPasswordPage";

vi.mock("@/auth/AuthContext", () => ({ useAuth: vi.fn() }));

const token = "t".repeat(43);

function renderAuth(path) {
  const logout = vi.fn();
  vi.mocked(useAuth).mockReturnValue({ account: null, logout });
  window.history.replaceState(null, "", path);
  render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route path="/forgot-password" element={<ForgotPasswordPage />} />
        <Route path="/reset-password" element={<ResetPasswordPage />} />
      </Routes>
    </MemoryRouter>,
  );
  return logout;
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

it("opens forgot password from login and shows the generic response", async () => {
  const message = "If this address can reset a password, we’ll send a link.";
  const fetch = vi
    .fn()
    .mockResolvedValue(new Response(JSON.stringify({ message }), { status: 202 }));
  vi.stubGlobal("fetch", fetch);
  const user = userEvent.setup();
  renderAuth("/login");

  await user.click(screen.getByRole("link", { name: "Forgot password?" }));
  await user.type(screen.getByLabelText("Email"), "fake@example.test");
  await user.click(screen.getByRole("button", { name: "Send reset link" }));
  expect((await screen.findByRole("status")).textContent).toBe(message);
  expect(fetch.mock.calls[0][0]).toMatch(/\/auth\/password-reset$/);
  expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({ email: "fake@example.test" });
});

it("strips the token, waits for matching passwords, and returns to login", async () => {
  const fetch = vi.fn().mockResolvedValue(new Response(null, { status: 204 }));
  vi.stubGlobal("fetch", fetch);
  const user = userEvent.setup();
  const logout = renderAuth(`/reset-password#${token}`);
  const password = "fake new password";
  const newPassword = screen.getByLabelText("New password");
  const confirmation = screen.getByLabelText("Confirm password");
  expect(window.location.hash).toBe("");
  expect(fetch).not.toHaveBeenCalled();

  expect(newPassword.type).toBe("password");
  expect(confirmation.type).toBe("password");
  await user.type(newPassword, password);
  await user.type(confirmation, "different fake password");
  await user.click(screen.getByRole("button", { name: "Show new password" }));
  expect(newPassword.type).toBe("text");
  expect(confirmation.type).toBe("password");
  await user.click(screen.getByRole("button", { name: "Show password confirmation" }));
  await user.click(screen.getByRole("button", { name: "Hide new password" }));
  expect(newPassword.type).toBe("password");
  expect(confirmation.type).toBe("text");
  expect(fetch).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "Reset password" }));
  expect(confirmation.getAttribute("aria-invalid")).toBe("true");
  expect(confirmation.getAttribute("aria-describedby")).toBeTruthy();
  expect(fetch).not.toHaveBeenCalled();

  await user.clear(confirmation);
  await user.type(confirmation, password);
  await user.click(screen.getByRole("button", { name: "Reset password" }));
  expect((await screen.findByRole("status")).textContent).toContain("Password reset.");
  expect(logout).toHaveBeenCalledOnce();
  expect(fetch.mock.calls[0][0]).toMatch(/\/auth\/password-reset\/complete$/);
  expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({
    token,
    password,
    confirmation: password,
  });
});

it("offers a fresh link when the server rejects an expired link", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("{}", { status: 400 })));
  const user = userEvent.setup();
  renderAuth(`/reset-password#${token}`);
  await user.type(screen.getByLabelText("New password"), "fake new password");
  await user.type(screen.getByLabelText("Confirm password"), "fake new password");
  await user.click(screen.getByRole("button", { name: "Reset password" }));
  expect(await screen.findByRole("heading", { name: "Request a new reset link" })).toBeTruthy();
  expect(screen.getByRole("link", { name: "Request a new link" }).getAttribute("href")).toBe(
    "/forgot-password",
  );
});
