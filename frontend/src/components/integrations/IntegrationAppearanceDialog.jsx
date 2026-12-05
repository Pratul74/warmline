import { useRef, useState } from "react";
import { ChatHeader } from "@/components/chat/ChatHeader";
import { ChatSendButton } from "@/components/chat/ChatSendButton";
import { MessageBubble } from "@/components/chat/MessageBubble";
import {
  chatThemeStyle,
  DEFAULT_PRIMARY_COLOR,
  normalizePrimaryColor,
} from "@/components/chat/chatTheme";
import { ErrorMessage } from "@/components/feedback/ErrorMessage";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { useSubmit } from "@/hooks/useSubmit";
import { WebsiteColorSuggestion } from "./WebsiteColorSuggestion";

const DEFAULT_DRAFT = { color: null, hex: DEFAULT_PRIMARY_COLOR, suggestion: null, previous: null };

function AppearanceForm({ integration, businessName, onSave, onDone, onSuggest }) {
  const [draft, setDraft] = useState(() => ({
    ...DEFAULT_DRAFT,
    color: integration.primary_color ?? null,
    hex: integration.primary_color ?? DEFAULT_PRIMARY_COLOR,
  }));
  const draftRevision = useRef(0);
  const { color, hex, suggestion } = draft;
  const { submit, submitting, error } = useSubmit(onSave);
  const valid = normalizePrimaryColor(hex) !== null;

  function changeHex(value) {
    draftRevision.current += 1;
    const normalized = normalizePrimaryColor(value);
    setDraft((current) => ({ ...current, hex: value, color: normalized ?? current.color }));
  }

  function reset() {
    draftRevision.current += 1;
    setDraft(DEFAULT_DRAFT);
  }

  function previewSuggestion(value) {
    setDraft((current) => ({
      color: value,
      hex: value,
      suggestion: value,
      previous: current.previous ?? { color: current.color, hex: current.hex },
    }));
  }

  function discardSuggestion() {
    draftRevision.current += 1;
    setDraft((current) => ({ ...DEFAULT_DRAFT, ...current.previous }));
  }

  async function handleSubmit(event) {
    event.preventDefault();
    if (!valid) return;
    const { ok, result } = await submit({ primary_color: color });
    if (ok) onDone(result);
  }

  return (
    <>
      {onSuggest && (
        <WebsiteColorSuggestion
          getDraftRevision={() => draftRevision.current}
          onSuggest={onSuggest}
          onSuggested={previewSuggestion}
          suggestion={suggestion}
          onDiscard={discardSuggestion}
        />
      )}
      <form className="grid gap-4" onSubmit={handleSubmit}>
        <ErrorMessage error={error} />
        <div className="grid grid-cols-[auto_1fr] gap-3">
          <Field label="Color picker">
            {(props) => (
              <Input
                {...props}
                type="color"
                className="w-full cursor-pointer p-1"
                value={color ?? DEFAULT_PRIMARY_COLOR}
                onChange={(event) => changeHex(event.target.value)}
              />
            )}
          </Field>
          <Field label="Hex color" error={valid ? undefined : "Enter a color like #7c3aed."}>
            {(props) => (
              <Input
                {...props}
                value={hex}
                spellCheck={false}
                onChange={(event) => changeHex(event.target.value)}
              />
            )}
          </Field>
        </div>
        <div className="grid gap-2">
          <p className="text-sm font-medium">Preview</p>
          <section
            aria-label="Chat preview"
            className="overflow-hidden rounded-md border bg-background"
            style={chatThemeStyle(color)}
          >
            <ChatHeader businessName={businessName} linkName={integration.name} heading="h2" />
            <ul className="px-4 py-3">
              <MessageBubble message={{ role: "user", text: "Hi! What are your hours?" }} />
            </ul>
            <div className="flex justify-end border-t bg-card px-4 py-2" inert>
              <ChatSendButton type="button" />
            </div>
          </section>
        </div>
        <DialogFooter>
          <Button type="button" variant="outline" disabled={submitting} onClick={reset}>
            Reset to default
          </Button>
          <Button type="submit" disabled={!valid || submitting}>
            {submitting ? "Saving…" : "Save appearance"}
          </Button>
        </DialogFooter>
      </form>
    </>
  );
}

export function IntegrationAppearanceDialog({
  open,
  onOpenChange,
  integration,
  businessName,
  onSave,
  onSaved,
  onSuggest,
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[calc(100dvh-2rem)] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Customize appearance</DialogTitle>
          <DialogDescription>
            Preview a color for this chat link. Save appearance to apply it to your hosted chat.
          </DialogDescription>
        </DialogHeader>
        <AppearanceForm
          integration={integration}
          businessName={businessName}
          onSave={onSave}
          onSuggest={onSuggest}
          onDone={(updated) => {
            onSaved(updated);
            onOpenChange(false);
          }}
        />
      </DialogContent>
    </Dialog>
  );
}
