import { useState } from "react";
import { normalizePrimaryColor } from "@/components/chat/chatTheme";
import { ErrorMessage } from "@/components/feedback/ErrorMessage";
import { Button } from "@/components/ui/button";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { useSubmit } from "@/hooks/useSubmit";

export function WebsiteColorSuggestion({
  getDraftRevision,
  onSuggest,
  onSuggested,
  suggestion,
  onDiscard,
}) {
  const [url, setUrl] = useState("");
  const [inconclusive, setInconclusive] = useState(false);
  const { submit, submitting, error } = useSubmit(onSuggest);

  async function scan(event) {
    event.preventDefault();
    setInconclusive(false);
    const revisionAtStart = getDraftRevision();
    const { ok, result } = await submit(url.trim());
    if (!ok || revisionAtStart !== getDraftRevision()) return;
    const color = normalizePrimaryColor(result?.primary_color);
    if (color) onSuggested(color);
    else setInconclusive(true);
  }

  return (
    <details className="rounded-md border p-3">
      <summary className="cursor-pointer text-sm font-medium">Suggest color from website</summary>
      <form className="mt-3 grid gap-2" onSubmit={scan}>
        <Field
          label="Public website URL"
          hint="We look for a declared theme color, then check button and navigation colors."
        >
          {(props) => (
            <Input
              {...props}
              type="url"
              placeholder="https://your-business.com"
              required
              maxLength={2048}
              value={url}
              onChange={(event) => setUrl(event.target.value)}
            />
          )}
        </Field>
        <Button
          type="submit"
          variant="outline"
          className="justify-self-start"
          disabled={!url.trim() || submitting}
        >
          {submitting ? "Scanning…" : "Scan website"}
        </Button>
        <ErrorMessage error={error} />
        {inconclusive && (
          <p role="status" className="text-sm text-muted-foreground">
            No clear color found. You can still use the manual picker.
          </p>
        )}
        {suggestion && (
          <div className="flex flex-wrap items-center gap-2">
            <p role="status" className="text-sm text-muted-foreground">
              Website suggested {suggestion}.
            </p>
            <Button type="button" size="sm" variant="outline" onClick={onDiscard}>
              Discard suggestion
            </Button>
          </div>
        )}
      </form>
    </details>
  );
}
