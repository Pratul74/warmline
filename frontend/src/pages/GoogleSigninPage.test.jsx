import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useAuth } from "@/auth/AuthContext";
import GoogleSigninPage from "./GoogleSigninPage";

vi.mock("@/auth/AuthContext", () => ({ useAuth: vi.fn() }));

const acceptSession = vi.fn();
const session = { access_token: "fake-session", expires_in: 1800 };

function response(body) {
  return new Response(JSON.stringify(body), { status: 200 });
}

function showPage(path = "/auth/google") {
  render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/auth/google" element={<GoogleSigninPage />} />
        <Route path="/app/integrations" element={<h1>Dashboard</h1>} />
      </Routes>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  vi.mocked(useAuth).mockReturnValue({ acceptSession, account: null, token: null });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

it("collects the business name and installs the existing Warmline session after signup", async () => {
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(response({ mode: "create", email: "owner@gmail.com" }))
    .mockResolvedValueOnce(response(session));
  vi.stubGlobal("fetch", fetch);
  showPage();
  const user = userEvent.setup();
  await user.type(await screen.findByLabelText("Business name"), "  Fake Shop  ");
  await user.click(screen.getByRole("button", { name: "Create account" }));
  expect(await screen.findByRole("heading", { name: "Dashboard" })).toBeTruthy();
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({ business_name: "Fake Shop" });
  expect(fetch.mock.calls[1][1].credentials).toBe("include");
  expect(acceptSession).toHaveBeenCalledWith(session);
});

it("asks the matching Warmline owner to sign in before linking", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(response({ mode: "link", email: "owner@gmail.com" }));
  vi.stubGlobal("fetch", fetch);
  showPage();
  expect(
    (
      await screen.findByRole("link", { name: "Log in to your existing Warmline account" })
    ).getAttribute("href"),
  ).toBe("/login");
  expect(screen.queryByRole("button", { name: "Link Google" })).toBeNull();
  expect(fetch).toHaveBeenCalledTimes(1);
});

it("links only when the signed-in owner confirms", async () => {
  vi.mocked(useAuth).mockReturnValue({
    acceptSession,
    account: { email: "owner@gmail.com" },
    token: "existing-token",
  });
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(response({ mode: "link", email: "owner@gmail.com" }))
    .mockResolvedValueOnce(response(session));
  vi.stubGlobal("fetch", fetch);
  showPage();
  const button = await screen.findByRole("button", { name: "Link Google" });
  expect(fetch).toHaveBeenCalledTimes(1);
  await userEvent.setup().click(button);
  expect(await screen.findByRole("heading", { name: "Dashboard" })).toBeTruthy();
  expect(fetch.mock.calls[1][0]).toMatch(/\/auth\/google\/link$/);
  expect(fetch.mock.calls[1][1].headers.Authorization).toBe("Bearer existing-token");
});

it("strips the email code from the URL and verifies only on click", async () => {
  const code = "a".repeat(43);
  const path = `/auth/google#${code}`;
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(response({ mode: "email", email: "owner@example.test" }))
    .mockResolvedValueOnce(response({ verified: true }))
    .mockResolvedValueOnce(response({ mode: "create", email: "owner@example.test" }));
  vi.stubGlobal("fetch", fetch);
  window.history.replaceState(null, "", path);
  showPage(path);
  const button = await screen.findByRole("button", { name: "Verify email" });
  expect(window.location.hash).toBe("");
  expect(fetch).toHaveBeenCalledTimes(1);
  await userEvent.setup().click(button);
  expect(await screen.findByLabelText("Business name")).toBeTruthy();
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({ token: code });
});
