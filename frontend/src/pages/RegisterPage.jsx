import { useState } from "react";
import { Link, Navigate } from "react-router";
import { requestSignup } from "@/api/auth";
import { useAuth } from "@/auth/AuthContext";
import { GoogleButton } from "@/auth/GoogleButton";
import { ErrorMessage } from "@/components/feedback/ErrorMessage";
import { AuthLayout } from "@/components/layout/AuthLayout";
import { Button } from "@/components/ui/button";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { useSubmit } from "@/hooks/useSubmit";

export default function RegisterPage() {
  const { account } = useAuth();
  const [email, setEmail] = useState("");
  const [emailRequested, setEmailRequested] = useState(false);
  const [resent, setResent] = useState(false);
  const { submit, submitting, error, clearError } = useSubmit(requestSignup);

  if (account) return <Navigate to="/app/integrations" replace />;

  async function handleSubmit(event) {
    event.preventDefault();
    const { ok } = await submit(email.trim(), emailRequested);
    if (!ok) return;
    setResent(emailRequested);
    setEmailRequested(true);
  }

  function changeEmail() {
    clearError();
    setResent(false);
    setEmailRequested(false);
  }

  return (
    <AuthLayout
      title={emailRequested ? "Check your email" : "Create your account"}
      subtitle={
        emailRequested
          ? "Open the email link to finish creating your account."
          : "Enter your work email to get a signup link."
      }
    >
      <title>{emailRequested ? "Check your email · Warmline" : "Create account · Warmline"}</title>
      <form className="grid gap-5" onSubmit={handleSubmit}>
        <ErrorMessage error={error} />
        {error?.retryAfter && (
          <p role="status" className="text-sm text-muted-foreground">
            Try again in about {Math.ceil(error.retryAfter / 60)} min.
          </p>
        )}
        {emailRequested ? (
          <>
            <p className="text-sm break-words text-muted-foreground">
              If you can sign up with <strong>{email.trim()}</strong>, the link will arrive there.
              Check your spam folder or try again if it doesn’t arrive.
            </p>
            {resent && !error && (
              <p role="status" className="text-sm text-muted-foreground">
                Another link was requested.
              </p>
            )}
          </>
        ) : (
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
        )}
        <Button type="submit" disabled={submitting}>
          {submitting ? "Requesting…" : emailRequested ? "Resend link" : "Send signup link"}
        </Button>
        {emailRequested && (
          <Button type="button" variant="outline" disabled={submitting} onClick={changeEmail}>
            Change email
          </Button>
        )}
        {!emailRequested && <GoogleButton disabled={submitting} />}
        <p className="text-sm text-muted-foreground">
          Already have an account?{" "}
          <Link to="/login" className="font-medium text-primary underline-offset-4 hover:underline">
            Log in
          </Link>
        </p>
      </form>
    </AuthLayout>
  );
}
