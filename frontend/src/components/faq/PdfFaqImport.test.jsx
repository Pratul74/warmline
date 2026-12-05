import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import FaqPage from "@/pages/FaqPage";
import { MAX_PDF_BYTES, PdfFaqImport } from "./PdfFaqImport";

vi.mock("@/auth/AuthContext", () => ({ useAuth: () => ({ token: "fake-token" }) }));

const review = {
  pages: [{ page: 1, text: "A tune-up costs $49.00.\nOpen Monday-Friday." }],
  review_token: "review-authorization",
};
const price = {
  index: 0,
  question: "How much is a tune-up?",
  answer: "A tune-up costs $49.00.",
  excerpt: "A tune-up costs $49.00.",
  page: 1,
  status: "new",
  existing_answer: null,
};
const hours = {
  index: 1,
  question: "When do you open?",
  answer: "Open Monday-Friday.",
  excerpt: "Open Monday-Friday.",
  page: 1,
  status: "new",
  existing_answer: null,
};
const preview = { publish_token: "publish-authorization", suggestions: [price, hours] };

function reply(status, body) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function pdf(name = "guide.pdf", contents = "%PDF-test") {
  return new File([contents], name);
}

function setup() {
  const onPublished = vi.fn();
  const user = userEvent.setup({ applyAccept: false });
  render(<PdfFaqImport token="fake-token" onPublished={onPublished} />);
  return { user, onPublished };
}

async function upload(user, file = pdf()) {
  await user.upload(screen.getByLabelText("PDF file"), file);
  await user.click(screen.getByRole("button", { name: "Review PDF text" }));
}

async function generate(user) {
  await user.click(await screen.findByRole("button", { name: "Generate FAQ drafts" }));
}

beforeEach(() => vi.stubGlobal("fetch", vi.fn()));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("PDF FAQ import", () => {
  it("rejects unsupported, empty, and oversized files before sending them", async () => {
    const { user } = setup();
    const input = screen.getByLabelText("PDF file");
    await user.upload(input, pdf("guide.csv"));
    expect(screen.getByRole("alert").textContent).toBe("Choose a .pdf file.");
    await user.upload(input, pdf("empty.pdf", ""));
    expect(screen.getByRole("alert").textContent).toContain("file is empty");
    await user.upload(input, pdf("big.pdf", "x".repeat(MAX_PDF_BYTES + 1)));
    expect(screen.getByRole("alert").textContent).toContain("larger than 1 MiB");
    expect(screen.getByRole("button", { name: "Review PDF text" }).disabled).toBe(true);
    expect(fetch).not.toHaveBeenCalled();
  });

  it("sends raw PDF bytes, shows progress, and waits for the owner to send the exact text", async () => {
    let finish;
    fetch
      .mockReturnValueOnce(new Promise((resolve) => (finish = resolve)))
      .mockResolvedValueOnce(reply(200, preview));
    const { user } = setup();
    const file = pdf("guide.PDF");
    await upload(user, file);
    expect(screen.getByRole("button", { name: "Reading PDF…" }).disabled).toBe(true);
    const [url, options] = fetch.mock.calls[0];
    expect(url).toContain("/faq/pdf/extract");
    expect(options.headers).toEqual({
      Authorization: "Bearer fake-token",
      "Content-Type": "application/pdf",
    });
    expect(options.body).toBeInstanceOf(Blob);
    expect(options.body.size).toBe(file.size);
    finish(reply(200, review));

    const region = await screen.findByRole("region", { name: "Extracted PDF text" });
    expect(region.querySelector("pre").textContent).toBe(review.pages[0].text);
    expect(fetch).toHaveBeenCalledTimes(1);
    await generate(user);
    expect(await screen.findByText("Review suggested FAQs")).toBeTruthy();
    expect(fetch.mock.calls[1][0]).toContain("/faq/pdf/preview");
    expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual(review);
    expect(screen.queryByRole("region", { name: "Extracted PDF text" })).toBeNull();
  });

  it("shows server extraction errors and retains the review through a generation rate limit", async () => {
    fetch
      .mockResolvedValueOnce(
        reply(422, { detail: "This PDF appears to be scanned. Upload selectable text." }),
      )
      .mockResolvedValueOnce(reply(200, review))
      .mockResolvedValueOnce(reply(429, { detail: "Gemini is rate limited." }))
      .mockResolvedValueOnce(reply(200, { ...preview, suggestions: [] }));
    const { user } = setup();
    await upload(user);
    expect((await screen.findByRole("alert")).textContent).toContain("appears to be scanned");
    await upload(user, pdf("selectable.pdf"));
    await generate(user);
    expect((await screen.findByRole("alert")).textContent).toBe("Gemini is rate limited.");
    expect(screen.getByRole("region", { name: "Extracted PDF text" })).toBeTruthy();
    await generate(user);
    expect((await screen.findByRole("status")).textContent).toContain("No FAQ drafts");
  });

  it("keeps edits and selection after a failed publish and sends only the selected edit on retry", async () => {
    fetch
      .mockResolvedValueOnce(reply(200, review))
      .mockResolvedValueOnce(reply(200, preview))
      .mockResolvedValueOnce(reply(503, { detail: "Could not publish FAQs. Try again." }))
      .mockResolvedValueOnce(
        reply(200, [{ index: 0, status: "published", existing_answer: null }]),
      );
    const { user, onPublished } = setup();
    await upload(user);
    await generate(user);
    const first = await screen.findByRole("group", { name: "Suggested FAQ 1" });
    expect(within(first).getByText("Source page 1")).toBeTruthy();
    expect(
      within(first).getByText("A tune-up costs $49.00.", { selector: "blockquote" }),
    ).toBeTruthy();
    const second = screen.getByRole("group", { name: "Suggested FAQ 2" });
    await user.click(within(second).getByLabelText("Include in publish"));
    const answer = within(first).getByLabelText("Answer");
    await user.clear(answer);
    await user.type(answer, "A bicycle tune-up costs $49.00.");
    const publish = screen.getByRole("button", { name: "Publish selected (1)" });
    await user.click(publish);
    expect((await screen.findByRole("alert")).textContent).toContain("Could not publish");
    expect(answer.value).toBe("A bicycle tune-up costs $49.00.");
    expect(onPublished).not.toHaveBeenCalled();
    await user.click(publish);
    expect((await screen.findByRole("status")).textContent).toContain("1 published");
    const request = JSON.parse(fetch.mock.calls[3][1].body);
    expect(request).toEqual({
      publish_token: preview.publish_token,
      entries: [{ index: 0, question: price.question, answer: "A bicycle tune-up costs $49.00." }],
    });
    expect(fetch.mock.calls[2][1].body).toBe(fetch.mock.calls[3][1].body);
    expect(onPublished).toHaveBeenCalledOnce();
    expect(screen.queryByRole("group", { name: "Suggested FAQ 1" })).toBeNull();
    expect(screen.getByRole("group", { name: "Suggested FAQ 2" })).toBeTruthy();
  });

  it("defaults existing matches to deselected and shows a new conflict without losing the draft", async () => {
    const conflict = { ...hours, status: "conflict", existing_answer: "Open weekends." };
    fetch
      .mockResolvedValueOnce(reply(200, review))
      .mockResolvedValueOnce(reply(200, { ...preview, suggestions: [price, conflict] }))
      .mockResolvedValueOnce(
        reply(200, [{ index: 0, status: "conflict", existing_answer: "A tune-up costs $55.00." }]),
      );
    const { user } = setup();
    await upload(user);
    await generate(user);
    const first = await screen.findByRole("group", { name: "Suggested FAQ 1" });
    const second = screen.getByRole("group", { name: "Suggested FAQ 2" });
    expect(within(second).getByLabelText("Include in publish").checked).toBe(false);
    expect(within(second).getByText(/Open weekends/)).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Publish selected (1)" }));
    expect((await within(first).findByText(/costs \$55\.00/)).textContent).toContain(
      "will be kept",
    );
    expect(within(first).getByLabelText("Answer").value).toBe(price.answer);
    expect(within(first).getByLabelText("Include in publish").checked).toBe(false);
  });

  it("refreshes the published FAQ table and keeps CSV visible when PDF import is enabled", async () => {
    let published = false;
    fetch.mockImplementation(async (url) => {
      if (url.endsWith("/availability")) return reply(200, { enabled: true });
      if (url.endsWith("/extract")) return reply(200, review);
      if (url.endsWith("/preview")) return reply(200, { ...preview, suggestions: [price] });
      if (url.endsWith("/publish")) {
        published = true;
        return reply(200, [{ index: 0, status: "published", existing_answer: null }]);
      }
      const items = published
        ? [
            {
              id: 1,
              question: price.question,
              answer: price.answer,
              updated_at: "2026-12-04T12:00:00Z",
            },
          ]
        : [];
      return reply(200, { items, total: items.length, page: 1, page_size: 10 });
    });
    const user = userEvent.setup();
    render(<FaqPage />);
    expect(await screen.findByText("No FAQ entries yet")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Upload CSV" })).toBeTruthy();
    await upload(user, new File(["%PDF-test"], "booklet.pdf", { type: "application/pdf" }));
    await generate(user);
    await user.click(await screen.findByRole("button", { name: "Publish selected (1)" }));
    expect(await screen.findByRole("cell", { name: price.question })).toBeTruthy();
  });

  it("keeps the PDF option hidden when the server flag is off", async () => {
    fetch.mockImplementation(async (url) =>
      url.endsWith("/availability")
        ? reply(200, { enabled: false })
        : reply(200, { items: [], total: 0, page: 1 }),
    );
    render(<FaqPage />);
    expect(await screen.findByText("No FAQ entries yet")).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Import from PDF" })).toBeNull();
    expect(screen.getByRole("heading", { name: "Upload CSV" })).toBeTruthy();
  });
});
