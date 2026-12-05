import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { DEFAULT_PRIMARY_COLOR } from "@/components/chat/chatTheme";
import { IntegrationAppearanceDialog } from "./IntegrationAppearanceDialog";

afterEach(cleanup);

function openAppearance(primaryColor = null, onSuggest) {
  const onSave = vi.fn().mockImplementation(async (values) => values);
  const onSaved = vi.fn();
  render(
    <IntegrationAppearanceDialog
      open
      onOpenChange={vi.fn()}
      integration={{ name: "Website chat", primary_color: primaryColor }}
      businessName="Fake Bikes"
      onSave={onSave}
      onSaved={onSaved}
      onSuggest={onSuggest}
    />,
  );
  const hex = screen.getByRole("textbox", { name: "Hex color" });
  const preview = screen.getByRole("region", { name: "Chat preview" });
  return { hex, preview, onSave, onSaved };
}

it("previews locally, blocks invalid hex, and saves only the color", async () => {
  const { hex, preview, onSave, onSaved } = openAppearance();
  const save = screen.getByRole("button", { name: "Save appearance" });
  expect(hex.value).toBe(DEFAULT_PRIMARY_COLOR);
  expect(preview.style.getPropertyValue("--primary")).toBe("");

  fireEvent.change(hex, { target: { value: "#7C3AED" } });
  expect(preview.style.getPropertyValue("--primary")).toBe("#7c3aed");
  expect(screen.getByLabelText("Color picker").value).toBe("#7c3aed");
  expect(onSave).not.toHaveBeenCalled();

  fireEvent.change(hex, { target: { value: "#bad" } });
  expect(save.disabled).toBe(true);
  expect(preview.style.getPropertyValue("--primary")).toBe("#7c3aed");
  fireEvent.change(hex, { target: { value: "#7c3aed" } });
  fireEvent.click(save);
  await vi.waitFor(() => expect(onSaved).toHaveBeenCalledWith({ primary_color: "#7c3aed" }));
  expect(onSave).toHaveBeenCalledExactlyOnceWith({ primary_color: "#7c3aed" });
});

it("previews the default immediately and publishes the reset on save", async () => {
  const { hex, preview, onSave, onSaved } = openAppearance("#7c3aed");
  fireEvent.click(screen.getByRole("button", { name: "Reset to default" }));
  expect(hex.value).toBe(DEFAULT_PRIMARY_COLOR);
  expect(preview.style.getPropertyValue("--primary")).toBe("");
  expect(onSave).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole("button", { name: "Save appearance" }));
  await vi.waitFor(() => expect(onSaved).toHaveBeenCalledWith({ primary_color: null }));
  expect(onSave).toHaveBeenCalledExactlyOnceWith({ primary_color: null });
});

function scanWebsite() {
  fireEvent.click(screen.getByText("Suggest color from website"));
  fireEvent.change(screen.getByLabelText("Public website URL"), {
    target: { value: "https://bikes.example" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Scan website" }));
}

it.each([
  [
    "hex edit",
    () => fireEvent.change(screen.getByLabelText("Hex color"), { target: { value: "#005aaa" } }),
    "#005aaa",
  ],
  [
    "color picker edit",
    () => fireEvent.change(screen.getByLabelText("Color picker"), { target: { value: "#005aaa" } }),
    "#005aaa",
  ],
  ["reset", () => fireEvent.click(screen.getByRole("button", { name: "Reset to default" })), null],
])("keeps a newer %s when the website scan finishes", async (_name, edit, expected) => {
  const scan = Promise.withResolvers();
  const onSuggest = vi.fn().mockReturnValue(scan.promise);
  const { hex, preview, onSave, onSaved } = openAppearance("#ffffff", onSuggest);
  scanWebsite();
  expect(onSuggest).toHaveBeenCalledOnce();
  edit();

  await act(async () => scan.resolve({ primary_color: "#7c3aed" }));

  expect(hex.value).toBe(expected ?? DEFAULT_PRIMARY_COLOR);
  expect(preview.style.getPropertyValue("--primary")).toBe(expected ?? "");
  expect(screen.queryByText("Website suggested #7c3aed.")).toBeNull();
  expect(onSave).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Save appearance" }));
  await vi.waitFor(() => expect(onSaved).toHaveBeenCalledWith({ primary_color: expected }));
});

it("previews a suggestion and discards it back to the preceding manual draft", async () => {
  const onSuggest = vi.fn().mockResolvedValue({ primary_color: "#7c3aed" });
  const { hex, preview, onSave } = openAppearance("#ffffff", onSuggest);
  fireEvent.change(hex, { target: { value: "#005aaa" } });
  scanWebsite();

  await screen.findByText("Website suggested #7c3aed.");
  expect(preview.style.getPropertyValue("--primary")).toBe("#7c3aed");
  expect(onSuggest).toHaveBeenCalledExactlyOnceWith("https://bikes.example");
  expect(onSave).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole("button", { name: "Discard suggestion" }));
  expect(hex.value).toBe("#005aaa");
  expect(preview.style.getPropertyValue("--primary")).toBe("#005aaa");
  expect(onSave).not.toHaveBeenCalled();
});

it("publishes only after the owner adjusts the suggestion and saves it", async () => {
  const onSuggest = vi.fn().mockResolvedValue({ primary_color: "#7c3aed" });
  const { hex, onSave, onSaved } = openAppearance(null, onSuggest);
  scanWebsite();
  await screen.findByText("Website suggested #7c3aed.");
  fireEvent.change(hex, { target: { value: "#7b55cc" } });
  expect(onSave).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole("button", { name: "Save appearance" }));
  await vi.waitFor(() => expect(onSaved).toHaveBeenCalledWith({ primary_color: "#7b55cc" }));
});

it("falls back to the manual picker and preserves the draft when a scan is inconclusive", async () => {
  const { hex, onSave } = openAppearance(
    "#005aaa",
    vi.fn().mockResolvedValue({ primary_color: null }),
  );
  scanWebsite();

  await screen.findByText("No clear color found. You can still use the manual picker.");
  expect(hex.value).toBe("#005aaa");
  expect(onSave).not.toHaveBeenCalled();
});
