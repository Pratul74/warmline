import { useEffect, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router";
import { completePasswordReset, MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH } from "@/api/auth";
import { useAuth } from "@/auth/AuthContext";
import { ErrorMessage } from "@/components/feedback/ErrorMessage";
import { AuthLayout } from "@/components/layout/AuthLayout";
import { Button } from "@/components/ui/button";
import { Field } from "@/components/ui/field";
import { PasswordInput } from "@/components/ui/password-input";
import { useSubmit } from "@/hooks/useSubmit";

export default function ResetPasswordPage() {
  const location = useLocation();
  const navigate = useNavigate();
  const { logout } = useAuth();
  const [token] = useState(() => location.hash.slice(1));
  const [password, setPassword] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [showMismatch, setShowMismatch] = useState(false);
  const { submit, submitting, error } = useSubmit(completePasswordReset);
  const invalidLink = !/^[A-Za-z0-9_-]{43}$/.test(token) || error?.status === 400;
  const mismatch = showMismatch && password !== confirmation;

  useEffect(() => {
    if (window.location.hash) {
      const { pathname, search } = window.location;
      window.history.replaceState(window.history.state, "", pathname + search);
    }
  }, []);

  async function handleSubmit(event) {
    event.preventDefault();
    if (password !== confirmation) {
      setShowMismatch(true);
      return;
    }
    const { ok } = await submit({ token, password, confirmation });
    if (ok) {
      logout();
      navigate("/login", { replace: true, state: { passwordReset: true } });
    }
  }

  return (
    <AuthLayout
      title={invalidLink ? "Request a new reset link" : "Reset password"}
      subtitle={invalidLink ? "This reset link is invalid or expired." : "Choose a new password."}
    >
      <title>Reset password · Warmline</title>
      {!invalidLink && (
        <form className="mb-5 grid gap-5" onSubmit={handleSubmit}>
          <ErrorMessage error={error} />
          <Field label="New password" hint={`At least ${MIN_PASSWORD_LENGTH} characters.`}>
            {(props) => (
              <PasswordInput
                {...props}
                name="password"
                passwordLabel="new password"
                autoComplete="new-password"
                required
                minLength={MIN_PASSWORD_LENGTH}
                maxLength={MAX_PASSWORD_LENGTH}
                value={password}
                onChange={(event) => setPassword(event.target.value)}
              />
            )}
          </Field>
          <Field label="Confirm password" error={mismatch ? "Passwords must match" : undefined}>
            {(props) => (
              <PasswordInput
                {...props}
                name="confirmation"
                passwordLabel="password confirmation"
                autoComplete="new-password"
                required
                maxLength={MAX_PASSWORD_LENGTH}
                value={confirmation}
                onChange={(event) => setConfirmation(event.target.value)}
              />
            )}
          </Field>
          <Button type="submit" disabled={submitting}>
            {submitting ? "Saving…" : "Reset password"}
          </Button>
        </form>
      )}
      <Link
        to="/forgot-password"
        className="text-sm font-medium text-primary underline-offset-4 hover:underline"
      >
        Request a new link
      </Link>
    </AuthLayout>
  );
}
