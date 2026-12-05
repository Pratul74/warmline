import { useEffect, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router";
import {
  completeSignup,
  MAX_BUSINESS_NAME_LENGTH,
  MAX_PASSWORD_LENGTH,
  MIN_PASSWORD_LENGTH,
} from "@/api/auth";
import { ErrorMessage } from "@/components/feedback/ErrorMessage";
import { AuthLayout } from "@/components/layout/AuthLayout";
import { Button } from "@/components/ui/button";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { PasswordInput } from "@/components/ui/password-input";
import { useSubmit } from "@/hooks/useSubmit";

export default function VerifySignupPage() {
  const location = useLocation();
  const navigate = useNavigate();
  const [token] = useState(() => location.hash.slice(1));
  const [businessName, setBusinessName] = useState("");
  const [password, setPassword] = useState("");
  const { submit, submitting, error } = useSubmit(completeSignup);
  const invalidLink = !/^[A-Za-z0-9_-]{43}$/.test(token) || error?.status === 400;

  useEffect(() => {
    // Keep the code in memory while the form is open and remove it from the address bar.
    if (window.location.hash) {
      const { pathname, search } = window.location;
      window.history.replaceState(window.history.state, "", pathname + search);
    }
  }, []);

  async function handleSubmit(event) {
    event.preventDefault();
    const { ok, result } = await submit({ token, password, businessName: businessName.trim() });
    if (ok) navigate("/login", { replace: true, state: { verifiedEmail: result.email } });
  }

  return (
    <AuthLayout
      title={invalidLink ? "Request a new signup link" : "Finish creating your account"}
      subtitle={
        invalidLink
          ? "This signup link is invalid or expired."
          : "Choose your password and enter your business name."
      }
    >
      <title>Finish signup · Warmline</title>
      {invalidLink ? (
        <Link
          to="/register"
          className="font-medium text-primary underline-offset-4 hover:underline"
        >
          Request a new link
        </Link>
      ) : (
        <form className="grid gap-5" onSubmit={handleSubmit}>
          <ErrorMessage error={error} />
          <Field label="Business name" hint="Customers see this name in the chat.">
            {(props) => (
              <Input
                {...props}
                autoComplete="organization"
                required
                maxLength={MAX_BUSINESS_NAME_LENGTH}
                value={businessName}
                onChange={(event) => setBusinessName(event.target.value)}
              />
            )}
          </Field>
          <Field label="Password" hint={`At least ${MIN_PASSWORD_LENGTH} characters.`}>
            {(props) => (
              <PasswordInput
                {...props}
                name="password"
                autoComplete="new-password"
                required
                minLength={MIN_PASSWORD_LENGTH}
                maxLength={MAX_PASSWORD_LENGTH}
                value={password}
                onChange={(event) => setPassword(event.target.value)}
              />
            )}
          </Field>
          <Button type="submit" disabled={submitting}>
            {submitting ? "Creating account…" : "Create account"}
          </Button>
        </form>
      )}
    </AuthLayout>
  );
}
