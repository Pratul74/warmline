import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { useAuth } from "@/auth/AuthContext";
import LoginPage from "./LoginPage";
import VerifySignupPage from "./VerifySignupPage";

vi.mock("@/auth/AuthContext", () => ({ useAuth: vi.fn() }));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it.each([
  {
    path: "/login",
    Page: LoginPage,
    otherField: "Email",
    otherValue: "owner@example.test",
    autocomplete: "current-password",
  },
  {
    path: `/register/verify#${"a".repeat(43)}`,
    Page: VerifySignupPage,
    otherField: "Business name",
    otherValue: "Fake Bike Shop",
    autocomplete: "new-password",
  },
])(
  "toggles password visibility by keyboard on $path without submitting",
  async ({ path, Page, otherField, otherValue, autocomplete }) => {
    const login = vi.fn();
    const fetch = vi.fn();
    vi.mocked(useAuth).mockReturnValue({ account: null, login });
    vi.stubGlobal("fetch", fetch);
    const user = userEvent.setup();
    render(
      <MemoryRouter initialEntries={[path]}>
        <Page />
      </MemoryRouter>,
    );
    const input = screen.getByLabelText("Password");
    const show = screen.getByRole("button", { name: "Show password" });
    expect(input.type).toBe("password");
    expect(show.type).toBe("button");
    expect(show.getAttribute("aria-controls")).toBe(input.id);

    await user.type(screen.getByLabelText(otherField), otherValue);
    await user.tab();
    expect(document.activeElement).toBe(input);
    await user.keyboard("fake-test-password");
    await user.tab();
    expect(document.activeElement).toBe(show);
    await user.keyboard("{Enter}");
    expect(input.type).toBe("text");
    const hide = screen.getByRole("button", { name: "Hide password" });
    expect(document.activeElement).toBe(hide);
    await user.keyboard(" ");
    expect(screen.getByRole("button", { name: "Show password" })).toBe(show);
    expect(screen.getByLabelText("Password")).toBe(input);
    expect(input.type).toBe("password");
    expect(input.value).toBe("fake-test-password");
    expect(input.name).toBe("password");
    expect(input.autocomplete).toBe(autocomplete);
    expect(login).not.toHaveBeenCalled();
    expect(fetch).not.toHaveBeenCalled();
  },
);
