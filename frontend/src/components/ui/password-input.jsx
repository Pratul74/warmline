import { useState } from "react";
import { Button } from "./button";
import { Input } from "./input";

export function PasswordInput({ id, passwordLabel = "password", disabled, ...props }) {
  const [visible, setVisible] = useState(false);
  const action = visible ? "Hide" : "Show";

  return (
    <div className="flex gap-2">
      <Input {...props} id={id} type={visible ? "text" : "password"} disabled={disabled} />
      <Button
        type="button"
        variant="outline"
        className="w-16 px-0"
        disabled={disabled}
        aria-label={`${action} ${passwordLabel}`}
        aria-controls={id}
        onClick={() => setVisible((shown) => !shown)}
      >
        {action}
      </Button>
    </div>
  );
}
