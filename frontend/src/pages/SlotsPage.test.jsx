import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { Toaster } from "@/components/feedback/Toaster";
import SlotsPage from "./SlotsPage";

vi.mock("@/auth/AuthContext", () => ({ useAuth: () => ({ token: "fake-owner-token" }) }));

const slot = {
  id: 1,
  start_at: "2030-02-02T10:00:00+05:30",
  end_at: "2030-02-02T11:00:00+05:30",
  status: "available",
};

function reply(body, status = 200) {
  return new Response(status === 204 ? null : JSON.stringify(body), { status });
}

function schedule(...slots) {
  return reply({ timezone: "Asia/Kolkata", slots });
}

function showPage(response) {
  fetch.mockResolvedValueOnce(response);
  render(
    <Toaster>
      <SlotsPage />
    </Toaster>,
  );
  return userEvent.setup();
}

beforeEach(() => vi.stubGlobal("fetch", vi.fn()));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("publishes a first slot from the empty schedule using business-local times", async () => {
  const user = showPage(schedule());
  await screen.findByRole("heading", { name: "No upcoming slots" });
  expect(screen.getByText("Times in Asia/Kolkata")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Add slot" }));
  const form = within(screen.getByRole("dialog", { name: "Add slot" }));
  expect(form.getByText("Choose a date and time in Asia/Kolkata.")).toBeTruthy();
  fireEvent.change(form.getByLabelText("Date"), { target: { value: "2030-02-02" } });
  fireEvent.change(form.getByLabelText("Start time"), { target: { value: "10:00" } });
  fireEvent.change(form.getByLabelText("End time"), { target: { value: "11:00" } });
  fetch.mockResolvedValueOnce(reply(slot, 201)).mockResolvedValueOnce(schedule(slot));
  await user.click(form.getByRole("button", { name: "Add slot" }));

  await screen.findByText("10:00–11:00");
  const [url, request] = fetch.mock.calls[1];
  expect(url).toMatch(/\/slots$/);
  expect(request.method).toBe("POST");
  expect(request.headers.Authorization).toBe("Bearer fake-owner-token");
  expect(JSON.parse(request.body)).toEqual({
    date: "2030-02-02",
    start_time: "10:00",
    end_time: "11:00",
  });
});

it("prefills the edit and keeps the entered times after an overlap error", async () => {
  const user = showPage(schedule(slot));
  await user.click(await screen.findByRole("button", { name: /Edit slot on/ }));
  const form = within(screen.getByRole("dialog", { name: "Edit slot" }));
  expect(form.getByLabelText("Date").value).toBe("2030-02-02");
  expect(form.getByLabelText("Start time").value).toBe("10:00");
  const end = form.getByLabelText("End time");
  expect(end.value).toBe("11:00");
  fireEvent.change(end, { target: { value: "10:30" } });
  fetch.mockResolvedValueOnce(reply({ detail: "This time overlaps another slot." }, 409));
  await user.click(form.getByRole("button", { name: "Save changes" }));
  expect((await form.findByRole("alert")).textContent).toContain("overlaps another slot");
  expect(end.value).toBe("10:30");

  const replacement = { ...slot, id: 2, end_at: "2030-02-02T10:30:00+05:30" };
  fetch.mockResolvedValueOnce(reply(replacement)).mockResolvedValueOnce(schedule(replacement));
  await user.click(form.getByRole("button", { name: "Save changes" }));
  await screen.findByText("10:00–10:30");
  const [url, request] = fetch.mock.calls[2];
  expect(url).toMatch(/\/slots\/1$/);
  expect(request.method).toBe("PATCH");
  expect(JSON.parse(request.body).end_time).toBe("10:30");
});

it("asks before removing availability", async () => {
  const user = showPage(schedule(slot));
  const remove = await screen.findByRole("button", { name: /Remove slot on/ });
  await user.click(remove);
  let dialog = within(screen.getByRole("dialog", { name: "Remove slot?" }));
  await user.click(dialog.getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(fetch.mock.calls).toHaveLength(1);

  await user.click(remove);
  dialog = within(screen.getByRole("dialog", { name: "Remove slot?" }));
  expect(dialog.getByText(/will no longer be available/).textContent).toContain("10:00–11:00");
  fetch.mockResolvedValueOnce(reply(null, 204)).mockResolvedValueOnce(schedule());
  await user.click(dialog.getByRole("button", { name: "Remove slot" }));
  await screen.findByRole("heading", { name: "No upcoming slots" });
  expect(fetch.mock.calls[1][0]).toMatch(/\/slots\/1$/);
  expect(fetch.mock.calls[1][1].method).toBe("DELETE");
});

it("refreshes the booked status and leaves booked and past slots read-only", async () => {
  const past = {
    id: 2,
    start_at: "2020-01-01T15:00:00+05:30",
    end_at: "2020-01-01T16:00:00+05:30",
    status: "past",
  };
  const user = showPage(schedule(past, slot));
  await screen.findByText("Available");
  fetch.mockResolvedValueOnce(schedule(past, { ...slot, status: "booked" }));
  await user.click(screen.getByRole("button", { name: "Refresh" }));
  await screen.findByText("Booked");
  await user.click(screen.getByText("Past slots", { selector: "summary" }));
  expect(
    within(screen.getByRole("list", { name: "Past slots" })).getByText("15:00–16:00"),
  ).toBeTruthy();
  expect(screen.queryByRole("button", { name: /Edit slot on/ })).toBeNull();
  expect(screen.queryByRole("button", { name: /Remove slot on/ })).toBeNull();
});
