import { SendHorizontal } from "lucide-react";
import { Button } from "@/components/ui/button";

export function ChatSendButton({ type = "submit", ...props }) {
  return (
    <Button
      type={type}
      size="icon"
      className="size-11 rounded-full border border-[color:var(--chat-send-border,transparent)]"
      {...props}
    >
      <SendHorizontal aria-hidden="true" />
      <span className="sr-only">Send</span>
    </Button>
  );
}
