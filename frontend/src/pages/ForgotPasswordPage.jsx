import { useState } from "react";
import { Link } from "react-router";
import { requestPasswordReset } from "@/api/auth";
import { ErrorMessage } from "@/components/feedback/ErrorMessage";
import { AuthLayout } from "@/components/layout/AuthLayout";
import { Button } from "@/components/ui/button";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { useSubmit } from "@/hooks/useSubmit";

export default function ForgotPasswordPage() {
  const [email, setEmail] = useState("");
  const [message, setMessage] = useState("");
  const { submit, submitting, error } = useSubmit(requestPasswordReset);

  async function handleSubmit(event) {
    event.preventDefault();
    const { ok, result } = await submit(email.trim());
    if (ok) setMessage(result.message);
  }

  return (
    <AuthLayout title="Forgot password?" subtitle="Request a password reset link by email.">
      <title>Forgot password · Warmline</title>
      <div className="grid gap-5">
        {message ? (
          <p role="status" className="rounded-md bg-success-soft p-3 text-sm text-success">
            {message}
          </p>
        ) : (
          <form className="grid gap-5" onSubmit={handleSubmit}>
            <ErrorMessage error={error} />
            <Field label="Email">
              {(props) => (
                <Input
                  {...props}
                  type="email"
                  autoComplete="email"
                  required
                  maxLength={320}
                  value={email}
                  onChange={(event) => setEmail(event.target.value)}
                />
              )}
            </Field>
            <Button type="submit" disabled={submitting}>
              {submitting ? "Sending…" : "Send reset link"}
            </Button>
          </form>
        )}
        <Link
          to="/login"
          className="text-sm font-medium text-primary underline-offset-4 hover:underline"
        >
          Back to login
        </Link>
      </div>
    </AuthLayout>
  );
}
