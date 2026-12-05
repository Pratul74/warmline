import { useEffect, useId, useRef, useState } from "react";
import { extractFaqPdf, previewFaqPdf, publishFaqPdf } from "@/api/faq";
import { Button } from "@/components/ui/button";
import { Card, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { useSubmit } from "@/hooks/useSubmit";

export const MAX_PDF_BYTES = 1024 * 1024;

function checkFile(file) {
  if (!file) return null;
  if (!file.name.toLowerCase().endsWith(".pdf")) return "Choose a .pdf file.";
  if (file.size === 0) return "The file is empty. Choose a PDF with selectable text.";
  if (file.size > MAX_PDF_BYTES) return "The file is larger than 1 MiB. Choose a smaller PDF.";
  return null;
}

function DraftFields({ row, disabled, update }) {
  const fieldId = useId();
  const matchesKnownQuestion = row.question.trim().toLowerCase() === row.matchedQuestion;
  const existingAnswer = matchesKnownQuestion ? row.existing_answer : null;
  return (
    <fieldset disabled={disabled} className="grid min-w-0 gap-3 rounded-lg border p-4">
      <legend className="sr-only">Suggested FAQ {row.index + 1}</legend>
      <label className="flex w-fit cursor-pointer items-center gap-2 text-sm font-medium">
        <input
          type="checkbox"
          checked={row.selected}
          className="size-4 accent-primary"
          onChange={(event) => update({ selected: event.target.checked })}
        />
        Include in publish
      </label>
      <div className="grid gap-1.5 text-sm font-medium">
        <label htmlFor={`${fieldId}-question`}>Question</label>
        <Input
          id={`${fieldId}-question`}
          value={row.question}
          maxLength={500}
          onChange={(event) => update({ question: event.target.value })}
        />
      </div>
      <div className="grid gap-1.5 text-sm font-medium">
        <label htmlFor={`${fieldId}-answer`}>Answer</label>
        <Textarea
          id={`${fieldId}-answer`}
          value={row.answer}
          maxLength={2000}
          onChange={(event) => update({ answer: event.target.value })}
        />
      </div>
      <div className="rounded-md border-l-2 border-primary/50 bg-muted/50 px-3 py-2 text-sm">
        <p className="font-medium">Source page {row.page}</p>
        <blockquote className="wrap-break-word whitespace-pre-wrap text-muted-foreground">
          {row.excerpt}
        </blockquote>
      </div>
      {existingAnswer !== null && (
        <p className="text-sm wrap-break-word text-muted-foreground">
          {row.answer.trim() === existingAnswer
            ? "This FAQ is already published. It will be skipped."
            : `Answer conflict. The published answer will be kept: ${existingAnswer}`}
        </p>
      )}
    </fieldset>
  );
}

function publishSummary(results) {
  const published = results.filter((row) => row.status === "published").length;
  const duplicates = results.filter((row) => row.status === "duplicate").length;
  const conflicts = results.filter((row) => row.status === "conflict").length;
  return `${published} published, ${duplicates} duplicates skipped, ${conflicts} conflicts kept.`;
}

export function PdfFaqImport({ token, onPublished }) {
  const heading = useRef(null);
  const fileInputId = useId();
  const [file, setFile] = useState(null);
  const [review, setReview] = useState(null);
  const [draft, setDraft] = useState(null);
  const [message, setMessage] = useState(null);
  const { submit, submitting, error, clearError } = useSubmit((action) => action());
  const stage = review ? "review" : draft ? "draft" : "upload";
  const fileError = checkFile(file);
  const selected = draft?.rows.filter((row) => row.selected) ?? [];
  const hasBlankSelection = selected.some((row) => !row.question.trim() || !row.answer.trim());

  useEffect(() => {
    if (stage !== "upload") heading.current?.focus();
  }, [stage]);

  function reset() {
    setFile(null);
    setReview(null);
    setDraft(null);
    setMessage(null);
    clearError();
  }

  async function handleExtract(event) {
    event.preventDefault();
    if (!file || fileError) return;
    const { ok, result } = await submit(() => extractFaqPdf(token, file));
    if (ok) {
      setFile(null);
      setReview(result);
    }
  }

  async function handlePreview() {
    const { ok, result } = await submit(() => previewFaqPdf(token, review));
    if (!ok) return;
    setReview(null);
    if (result.suggestions.length === 0) {
      setMessage("No FAQ drafts were found. Try a PDF with more customer-facing details.");
      return;
    }
    setDraft({
      publishToken: result.publish_token,
      rows: result.suggestions.map((row) => ({
        ...row,
        matchedQuestion: row.question.trim().toLowerCase(),
        selected: row.status === "new",
      })),
    });
  }

  function updateRow(index, change) {
    setDraft((current) => ({
      ...current,
      rows: current.rows.map((row) => (row.index === index ? { ...row, ...change } : row)),
    }));
  }

  async function handlePublish(event) {
    event.preventDefault();
    if (!selected.length || hasBlankSelection) return;
    const entries = selected.map(({ index, question, answer }) => ({ index, question, answer }));
    const { ok, result } = await submit(() =>
      publishFaqPdf(token, { publish_token: draft.publishToken, entries }),
    );
    if (!ok) return;

    const byIndex = new Map(result.map((row) => [row.index, row]));
    const remaining = draft.rows.flatMap((row) => {
      const outcome = byIndex.get(row.index);
      if (!outcome) return [row];
      if (outcome.status !== "conflict") return [];
      return [
        {
          ...row,
          matchedQuestion: row.question.trim().toLowerCase(),
          existing_answer: outcome.existing_answer,
          selected: false,
        },
      ];
    });
    setDraft(remaining.length ? { ...draft, rows: remaining } : null);
    setMessage(publishSummary(result));
    onPublished();
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Import from PDF</CardTitle>
        <CardDescription>
          Turn a brochure, service guide, price list, or policy into FAQ drafts you can review.
        </CardDescription>
      </CardHeader>

      {stage === "upload" && (
        <form onSubmit={handleExtract} className="grid gap-3">
          <label htmlFor={fileInputId} className="grid gap-1.5 text-sm font-medium">
            PDF file
            <Input
              id={fileInputId}
              type="file"
              accept=".pdf,application/pdf"
              disabled={submitting}
              aria-describedby="pdf-import-limit"
              className="h-auto py-2 file:mr-3 file:font-medium file:text-primary"
              onChange={(event) => {
                setFile(event.target.files[0] ?? null);
                setMessage(null);
                clearError();
              }}
            />
          </label>
          <p id="pdf-import-limit" className="text-sm text-muted-foreground">
            Selectable text only. Up to 1 MiB, 20 pages, and 30,000 characters.
          </p>
          {fileError && (
            <p role="alert" className="text-sm text-destructive">
              {fileError}
            </p>
          )}
          <Button
            className="w-fit"
            type="submit"
            disabled={!file || Boolean(fileError) || submitting}
          >
            {submitting ? "Reading PDF…" : "Review PDF text"}
          </Button>
        </form>
      )}

      {stage === "review" && (
        <section className="grid gap-3">
          <h3 ref={heading} tabIndex={-1} className="font-semibold">
            Review the text before sending
          </h3>
          <p className="text-sm text-muted-foreground">
            Gemini will receive the exact page text below. Continue only if it is public-facing and
            contains no personal or confidential information.
          </p>
          <div
            role="region"
            aria-label="Extracted PDF text"
            // Allow keyboard scrolling through the full extracted document.
            // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
            tabIndex={0}
            className="grid max-h-80 gap-3 overflow-auto rounded-lg border bg-muted/40 p-4"
          >
            {review.pages.map((page) => (
              <div key={page.page} className="min-w-0">
                <h4 className="text-sm font-medium">Page {page.page}</h4>
                <pre className="font-sans text-sm wrap-break-word whitespace-pre-wrap">
                  {page.text}
                </pre>
              </div>
            ))}
          </div>
          <div className="flex flex-wrap gap-2">
            <Button type="button" disabled={submitting} onClick={handlePreview}>
              {submitting ? "Generating FAQs…" : "Generate FAQ drafts"}
            </Button>
            <Button type="button" variant="ghost" disabled={submitting} onClick={reset}>
              Choose another PDF
            </Button>
          </div>
        </section>
      )}

      {stage === "draft" && (
        <form onSubmit={handlePublish} className="grid gap-4">
          <h3 ref={heading} tabIndex={-1} className="font-semibold">
            Review suggested FAQs
          </h3>
          <p className="text-sm text-muted-foreground">
            Check each answer against its source, make edits, and select what to publish. Existing
            answers are kept.
          </p>
          {draft.rows.map((row) => (
            <DraftFields
              key={row.index}
              row={row}
              disabled={submitting}
              update={(change) => updateRow(row.index, change)}
            />
          ))}
          {hasBlankSelection && (
            <p className="text-sm text-muted-foreground">
              Fill in a question and answer for each selected FAQ.
            </p>
          )}
          <div className="flex flex-wrap gap-2">
            <Button type="submit" disabled={!selected.length || hasBlankSelection || submitting}>
              {submitting ? "Publishing…" : `Publish selected (${selected.length})`}
            </Button>
            <Button type="button" variant="ghost" disabled={submitting} onClick={reset}>
              Discard remaining drafts
            </Button>
          </div>
        </form>
      )}

      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error.message}
        </p>
      )}
      {message && (
        <p role="status" className="rounded-md border bg-muted/40 px-3 py-2 text-sm">
          {message}
        </p>
      )}
    </Card>
  );
}
