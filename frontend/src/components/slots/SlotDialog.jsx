import { ErrorMessage } from "@/components/feedback/ErrorMessage";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { useSubmit } from "@/hooks/useSubmit";

const fields = [
  { name: "date", label: "Date", type: "date" },
  { name: "start_time", label: "Start time", type: "time" },
  { name: "end_time", label: "End time", type: "time" },
];

export function SlotDialog({ action, slot, timezone, description, onSubmit, onSaved, onClose }) {
  const removing = action === "remove";
  const editing = action === "edit";
  const title = removing ? "Remove slot?" : editing ? "Edit slot" : "Add slot";
  const submitLabel = removing ? "Remove slot" : editing ? "Save changes" : "Add slot";
  const { submit, submitting, error } = useSubmit(onSubmit);

  const initialValues = {
    date: slot?.start_at.slice(0, 10) ?? "",
    start_time: slot?.start_at.slice(11, 16) ?? "",
    end_time: slot?.end_at.slice(11, 16) ?? "",
  };

  async function handleSubmit(event) {
    event.preventDefault();
    const values = Object.fromEntries(new FormData(event.currentTarget));
    const { ok } = await submit(values);
    if (ok) onSaved();
  }

  return (
    <Dialog open onOpenChange={(open) => !open && !submitting && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>
            {removing
              ? `${description} will no longer be available through your chat links.`
              : `Choose a date and time in ${timezone}.`}
          </DialogDescription>
        </DialogHeader>
        <form className="grid gap-4" onSubmit={handleSubmit}>
          <ErrorMessage error={error} />
          {!removing && (
            <div className="grid grid-cols-2 gap-4 [&>div:first-child]:col-span-2">
              {fields.map(({ name, label, type }) => (
                <Field key={name} label={label}>
                  {(props) => (
                    <Input
                      {...props}
                      type={type}
                      name={name}
                      defaultValue={initialValues[name]}
                      disabled={submitting}
                      required
                    />
                  )}
                </Field>
              ))}
            </div>
          )}
          <DialogFooter>
            <DialogClose asChild>
              <Button type="button" variant="outline" disabled={submitting}>
                Cancel
              </Button>
            </DialogClose>
            <Button
              type="submit"
              variant={removing ? "destructive" : "default"}
              disabled={submitting}
            >
              {submitting ? (removing ? "Removing…" : "Saving…") : submitLabel}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
