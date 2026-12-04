import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { MemoryRouter, Route, Routes } from "react-router";
import RegisterPage from "./RegisterPage";
import VerifySignupPage from "./VerifySignupPage";

vi.mock("@/auth/AuthContext", () => ({ useAuth: () => ({ account: null }) }));

const token = "a".repeat(43);

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

it("requests email only, shows resend limits and lets the owner fix a typo", async () => {
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(new Response("{}", { status: 202 }))
    .mockResolvedValueOnce(
      new Response('{"detail":"Too many signup requests."}', {
        status: 429,
        headers: { "Retry-After": "60" },
      }),
    );
  vi.stubGlobal("fetch", fetch);
  const user = userEvent.setup();
  render(
    <MemoryRouter>
      <RegisterPage />
    </MemoryRouter>,
  );

  await user.type(screen.getByLabelText("Email"), "typo@example.test");
  await user.click(screen.getByRole("button", { name: "Send signup link" }));
  expect(await screen.findByRole("heading", { name: "Check your email" })).toBeTruthy();
  expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({ email: "typo@example.test" });
  await user.click(screen.getByRole("button", { name: "Resend link" }));
  expect((await screen.findByRole("alert")).textContent).toContain("Too many signup requests.");
  expect(fetch.mock.calls[1][0]).toMatch(/\/auth\/register\/resend$/);
  expect(screen.getByRole("status").textContent).toContain("1 min");
  await user.click(screen.getByRole("button", { name: "Change email" }));
  expect(screen.getByLabelText("Email").value).toBe("typo@example.test");
});

it("opens the link without sending a request, strips it from the URL and submits on click", async () => {
  const fetch = vi
    .fn()
    .mockResolvedValue(new Response('{"email":"owner@example.test"}', { status: 201 }));
  vi.stubGlobal("fetch", fetch);
  const user = userEvent.setup();
  const link = `/register/verify#${token}`;
  window.history.replaceState(null, "", link);
  render(
    <MemoryRouter initialEntries={[link]}>
      <Routes>
        <Route path="/register/verify" element={<VerifySignupPage />} />
        <Route path="/login" element={<h1>Log in</h1>} />
      </Routes>
    </MemoryRouter>,
  );
  expect(fetch).not.toHaveBeenCalled();
  expect(window.location.hash).toBe("");
  await user.type(screen.getByLabelText("Business name"), "Fake Bikes");
  await user.type(screen.getByLabelText("Password"), "a fake long password");
  await user.click(screen.getByRole("button", { name: "Create account" }));
  expect(await screen.findByRole("heading", { name: "Log in" })).toBeTruthy();
  expect(fetch.mock.calls[0][0]).toMatch(/\/auth\/register\/complete$/);
  expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({
    token,
    password: "a fake long password",
    business_name: "Fake Bikes",
  });
});

it("offers a new link when the server rejects an expired link", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("{}", { status: 400 })));
  const user = userEvent.setup();
  render(
    <MemoryRouter initialEntries={[`/register/verify#${token}`]}>
      <VerifySignupPage />
    </MemoryRouter>,
  );
  await user.type(screen.getByLabelText("Business name"), "Fake Bikes");
  await user.type(screen.getByLabelText("Password"), "a fake long password");
  await user.click(screen.getByRole("button", { name: "Create account" }));
  expect(
    (await screen.findByRole("link", { name: "Request a new link" })).getAttribute("href"),
  ).toBe("/register");
});
