import { startGoogle } from "@/api/auth";
import { ErrorMessage } from "@/components/feedback/ErrorMessage";
import { useSubmit } from "@/hooks/useSubmit";

export function GoogleButton({ disabled = false }) {
  const { submit, submitting, error } = useSubmit(startGoogle);

  async function begin() {
    const { ok, result } = await submit();
    if (ok) window.location.assign(result.url);
  }

  return (
    <>
      <ErrorMessage error={error} />
      <button
        type="button"
        className="w-fit rounded-sm focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60"
        onClick={begin}
        disabled={disabled || submitting}
        aria-busy={submitting}
      >
        <img src="/google-sign-in.png" alt="Sign in with Google" width={180} height={40} />
      </button>
    </>
  );
}
