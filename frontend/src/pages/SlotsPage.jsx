import { CalendarDays, Plus, RefreshCw } from "lucide-react";
import { useCallback, useState } from "react";
import { createSlot, editSlot, listSlots, removeSlot } from "@/api/slots";
import { useAuth } from "@/auth/AuthContext";
import { EmptyState } from "@/components/feedback/EmptyState";
import { ErrorMessage } from "@/components/feedback/ErrorMessage";
import { useToast } from "@/components/feedback/Toaster";
import { PageHeader } from "@/components/layout/PageHeader";
import { SlotDialog } from "@/components/slots/SlotDialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useApiRequest } from "@/hooks/useApiRequest";

const statusLabels = { available: "Available", booked: "Booked", past: "Past" };

function slotFormatters(timeZone) {
  const date = new Intl.DateTimeFormat(undefined, {
    timeZone,
    weekday: "short",
    month: "short",
    day: "numeric",
    year: "numeric",
  });
  const time = new Intl.DateTimeFormat(undefined, {
    timeZone,
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  });

  return {
    slotDate: (slot) => date.format(Date.parse(slot.start_at)),
    slotHours(slot) {
      const start = time.format(Date.parse(slot.start_at));
      const end = time.format(Date.parse(slot.end_at));
      const endDate = slot.end_at.slice(0, 10) !== slot.start_at.slice(0, 10);
      return endDate
        ? `${start}–${end} (${date.format(Date.parse(slot.end_at))})`
        : `${start}–${end}`;
    },
  };
}

function SlotList({ label, slots, format, onAction, loading }) {
  return (
    <ul aria-label={label} className="divide-y rounded-lg border bg-card">
      {slots.map((slot) => {
        const date = format.slotDate(slot);
        const hours = format.slotHours(slot);
        return (
          <li
            key={slot.id}
            className="grid grid-cols-[1fr_auto] items-center gap-x-4 gap-y-2 px-4 py-4 sm:grid-cols-[minmax(9rem,1fr)_minmax(7rem,1fr)_auto_minmax(9rem,auto)]"
          >
            <p className="font-medium">{date}</p>
            <p className="col-start-1 row-start-2 text-sm text-muted-foreground tabular-nums sm:col-auto sm:row-auto">
              {hours}
            </p>
            <Badge
              variant={slot.status === "available" ? "success" : "muted"}
              className="col-start-2 row-start-1 justify-self-end sm:col-auto sm:row-auto sm:justify-self-start"
            >
              {statusLabels[slot.status]}
            </Badge>
            {slot.status === "available" && (
              <div className="col-span-2 flex gap-2 pt-1 sm:col-auto sm:justify-end sm:pt-0">
                <Button
                  size="sm"
                  variant="outline"
                  disabled={loading}
                  aria-label={`Edit slot on ${date}, ${hours}`}
                  onClick={() => onAction("edit", slot)}
                >
                  Edit
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={loading}
                  aria-label={`Remove slot on ${date}, ${hours}`}
                  onClick={() => onAction("remove", slot)}
                >
                  Remove
                </Button>
              </div>
            )}
          </li>
        );
      })}
    </ul>
  );
}

export default function SlotsPage() {
  const { token } = useAuth();
  const toast = useToast();
  const [dialog, setDialog] = useState(null);
  const load = useCallback(() => listSlots(token), [token]);
  const { data, error, loading, reload } = useApiRequest(load);
  const upcoming = data?.slots.filter((slot) => slot.status !== "past") ?? [];
  const past = data?.slots.filter((slot) => slot.status === "past") ?? [];
  const format = data ? slotFormatters(data.timezone) : null;

  function openDialog(action, slot) {
    setDialog({ action, slot });
  }

  function saveSlot(values) {
    if (dialog.action === "remove") return removeSlot(token, dialog.slot.id);
    if (dialog.action === "edit") return editSlot(token, dialog.slot.id, values);
    return createSlot(token, values);
  }

  function handleSaved() {
    const titles = { add: "Slot added", edit: "Slot updated", remove: "Slot removed" };
    toast({ title: titles[dialog.action], variant: "success" });
    setDialog(null);
    reload();
  }

  const addButton = (
    <Button onClick={() => openDialog("add")} disabled={loading}>
      <Plus aria-hidden="true" /> Add slot
    </Button>
  );

  return (
    <>
      <PageHeader
        title="Slots"
        description="Set the appointment times customers can book through your chat links."
        actions={upcoming.length > 0 && addButton}
      />
      {error && <ErrorMessage error={error} onRetry={reload} className="mb-4" />}
      {loading && !data && (
        <div aria-busy="true" className="grid gap-3">
          <p role="status" className="sr-only">
            Loading schedule…
          </p>
          <Skeleton className="h-16 w-full" />
          <Skeleton className="h-16 w-full" />
        </div>
      )}
      {data && (
        <section aria-labelledby="upcoming-slots" className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 id="upcoming-slots" className="text-xl font-semibold">
                Upcoming
              </h2>
              <p className="text-sm text-muted-foreground">Times in {data.timezone}</p>
            </div>
            <Button variant="outline" size="sm" onClick={reload} disabled={loading}>
              <RefreshCw aria-hidden="true" /> Refresh
            </Button>
          </div>
          {upcoming.length > 0 ? (
            <SlotList
              label="Upcoming slots"
              slots={upcoming}
              format={format}
              onAction={openDialog}
              loading={loading}
            />
          ) : (
            <EmptyState icon={CalendarDays} title="No upcoming slots" action={addButton}>
              Add an appointment time to make it available through your chat links.
            </EmptyState>
          )}
          {past.length > 0 && (
            <details>
              <summary className="mb-3 cursor-pointer py-2 text-sm font-medium">Past slots</summary>
              <SlotList label="Past slots" slots={past} format={format} />
            </details>
          )}
        </section>
      )}
      {dialog && (
        <SlotDialog
          action={dialog.action}
          slot={dialog.slot}
          timezone={data.timezone}
          description={
            dialog.slot && `${format.slotDate(dialog.slot)}, ${format.slotHours(dialog.slot)}`
          }
          onSubmit={saveSlot}
          onSaved={handleSaved}
          onClose={() => setDialog(null)}
        />
      )}
    </>
  );
}
