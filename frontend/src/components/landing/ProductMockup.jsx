// A picture of the hosted chat, drawn with HTML and CSS instead of a screenshot: it stays
// sharp, costs no image download, and shows a real flow (FAQ answer, then a booking that waits
// for the customer's "yes"). The business and messages are made up and marked as an example.
const MESSAGES = [
  { speaker: "Customer", text: "Do you service e-bikes?" },
  { speaker: "Assistant", text: "Yes. A standard service takes about two days." },
  { speaker: "Customer", text: "Is Thursday morning available?" },
  { speaker: "Assistant", text: "Thursday at 10:00 is free. Would you like me to book it?" },
];

export function ProductMockup() {
  return (
    <div className="relative isolate mx-auto w-full max-w-sm self-start">
      <div
        aria-hidden="true"
        className="absolute -inset-3 -z-10 rotate-2 rounded-3xl bg-primary-soft"
      />
      <figure className="overflow-hidden rounded-2xl border bg-background shadow-raised">
        <figcaption className="flex items-center gap-3 border-b bg-card px-4 py-3">
          <span
            aria-hidden="true"
            className="grid size-9 place-items-center rounded-full bg-primary text-xs font-semibold text-primary-foreground"
          >
            CC
          </span>
          <div>
            <p className="text-xs text-muted-foreground">Example chat</p>
            <p className="font-display leading-tight font-semibold">Corner Cycles</p>
          </div>
        </figcaption>
        <ul className="flex flex-col gap-3 px-4 py-5 text-sm">
          {MESSAGES.map(({ speaker, text }) => (
            <li
              key={text}
              className={
                speaker === "Customer"
                  ? "max-w-[80%] self-end rounded-2xl rounded-br-md bg-secondary px-3.5 py-2"
                  : "max-w-[85%] self-start rounded-2xl rounded-bl-md border bg-card px-3.5 py-2"
              }
            >
              <span className="sr-only">{speaker}: </span>
              {text}
            </li>
          ))}
        </ul>
      </figure>
    </div>
  );
}
