import { useEffect, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router";
import {
  completeGoogle,
  linkGoogle,
  MAX_BUSINESS_NAME_LENGTH,
  pendingGoogle,
  requestGoogleEmail,
  verifyGoogleEmail,
} from "@/api/auth";
import { useAuth } from "@/auth/AuthContext";
import { ErrorMessage } from "@/components/feedback/ErrorMessage";
import { AuthLayout } from "@/components/layout/AuthLayout";
import { Button } from "@/components/ui/button";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { useApiRequest } from "@/hooks/useApiRequest";
import { useSubmit } from "@/hooks/useSubmit";

export default function GoogleSigninPage() {
  const location = useLocation();
  if (new URLSearchParams(location.search).has("error")) {
    return (
      <AuthLayout title="Google sign-in couldn’t finish">
        <Link to="/login">Back to login</Link>
      </AuthLayout>
    );
  }
  return <GoogleFinish />;
}

function GoogleFinish() {
  const location = useLocation();
  const navigate = useNavigate();
  const { account, token: sessionToken, acceptSession, logout } = useAuth();
  const [emailCode, setEmailCode] = useState(() => location.hash.slice(1));
  const [businessName, setBusinessName] = useState("");
  const [mailRequested, setMailRequested] = useState(false);
  const { data, error, loading, reload } = useApiRequest(pendingGoogle);
  const action = useSubmit(async () => {
    const session =
      data.mode === "link"
        ? await linkGoogle(sessionToken)
        : await completeGoogle(data.mode === "create" ? businessName.trim() : undefined);
    await acceptSession(session);
  });
  const mail = useSubmit(requestGoogleEmail);
  const proof = useSubmit(verifyGoogleEmail);

  useEffect(() => {
    if (window.location.hash) {
      window.history.replaceState(
        window.history.state,
        "",
        window.location.pathname + window.location.search,
      );
    }
  }, []);

  async function finish(event) {
    event.preventDefault();
    if ((await action.submit()).ok) navigate("/app/integrations", { replace: true });
  }

  async function verify() {
    if ((await proof.submit(emailCode)).ok) {
      setEmailCode("");
      reload();
    }
  }

  async function sendMail() {
    if ((await mail.submit()).ok) {
      setEmailCode("");
      proof.clearError();
      setMailRequested(true);
    }
  }

  return (
    <AuthLayout title="Continue with Google">
      <title>Continue with Google · Warmline</title>
      {loading && <p role="status">Checking your sign-in…</p>}
      {!loading && error && (
        <div className="grid gap-4">
          <ErrorMessage error={error} />
          <p className="text-sm text-muted-foreground">
            Open the email link in the same browser where you started Google sign-in.
          </p>
          <Link to="/login">Start again</Link>
        </div>
      )}
      {!loading && !error && data?.mode === "email" && (
        <div className="grid gap-4">
          <p className="text-sm">Verify that you can open the inbox for {data.email}.</p>
          <ErrorMessage error={proof.error || mail.error} />
          {emailCode && !proof.error ? (
            <Button type="button" onClick={verify} disabled={proof.submitting}>
              Verify email
            </Button>
          ) : (
            <Button type="button" onClick={sendMail} disabled={mail.submitting}>
              {mailRequested || emailCode ? "Resend link" : "Send verification link"}
            </Button>
          )}
          {mailRequested && (
            <p role="status">Check your email and open the link in this browser.</p>
          )}
        </div>
      )}
      {!loading && !error && data?.mode === "link" && !account && (
        <Link to="/login" state={{ from: "/auth/google", linkEmail: data.email }}>
          Log in to your existing Warmline account
        </Link>
      )}
      {!loading && !error && data?.mode === "link" && account && (
        <form className="grid gap-4" onSubmit={finish}>
          <ErrorMessage error={action.error} />
          <p className="text-sm">
            You’re signed in as {account.email}. Link Google for {data.email} to continue.
          </p>
          <Button type="submit" disabled={action.submitting}>
            Link Google
          </Button>
          <Button type="button" variant="outline" onClick={() => logout()}>
            Use a different Warmline account
          </Button>
        </form>
      )}
      {!loading && !error && (data?.mode === "create" || data?.mode === "login") && (
        <form className="grid gap-4" onSubmit={finish}>
          <ErrorMessage
            error={action.error}
            onRetry={action.error?.status === 409 ? reload : undefined}
          />
          <p className="text-sm">Continue as {data.email}.</p>
          {data.mode === "create" && (
            <Field label="Business name">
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
          )}
          <Button type="submit" disabled={action.submitting}>
            {data.mode === "create" ? "Create account" : "Continue to Warmline"}
          </Button>
        </form>
      )}
    </AuthLayout>
  );
}
