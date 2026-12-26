"use client";

import { useRouter } from "next/navigation";
import { useId, useState, type FormEvent } from "react";
import { AlertCircle, ArrowRight, Eye, EyeOff, Loader2 } from "lucide-react";
import type { AuthErrorPayload } from "@/features/auth/types";

interface LoginFormProps {
  initialNotice?: string | null;
}

interface LoginFormContentProps extends LoginFormProps {
  onSuccessNavigate: () => void;
}

export function LoginFormContent({
  initialNotice = null,
  onSuccessNavigate,
}: LoginFormContentProps) {
  const usernameId = useId();
  const passwordId = useId();
  const usernameErrorId = useId();
  const passwordErrorId = useId();
  const formErrorId = useId();

  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [usernameError, setUsernameError] = useState<string | null>(null);
  const [passwordError, setPasswordError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(initialNotice);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submitting) {
      return;
    }

    const trimmedUsername = username.trim();
    const nextUserError = trimmedUsername
      ? null
      : "Enter your operator username.";
    const nextPassError = password ? null : "Enter your password.";

    setUsernameError(nextUserError);
    setPasswordError(nextPassError);
    setFormError(null);

    if (nextUserError || nextPassError) {
      return;
    }

    setSubmitting(true);
    try {
      const response = await fetch("/api/auth/login", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
        },
        credentials: "same-origin",
        cache: "no-store",
        body: JSON.stringify({
          username: trimmedUsername,
          password,
        }),
      });

      if (!response.ok) {
        let errorMessage =
          "Sign in could not be completed. Please try again.";
        try {
          const payload = (await response.json()) as Partial<AuthErrorPayload>;
          if (typeof payload.error === "string" && payload.error.trim()) {
            errorMessage = payload.error.trim();
          }
        } catch {
          // Preserve safe fallback message
        }
        setFormError(errorMessage);
        setSubmitting(false);
        return;
      }

      onSuccessNavigate();
    } catch {
      setFormError(
        "Unable to reach the authentication service. Please check your connection and try again.",
      );
      setSubmitting(false);
    }
  }

  return (
    <form
      onSubmit={handleSubmit}
      noValidate
      aria-describedby={formError ? formErrorId : undefined}
      className="space-y-9"
    >
      {formError ? (
        <div
          id={formErrorId}
          role="alert"
          className="flex items-start gap-5 rounded-md border border-error/50 bg-error/15 p-8 text-sm text-text-primary"
        >
          <AlertCircle
            className="mt-1 h-[16px] w-[16px] shrink-0 text-text-primary"
            aria-hidden="true"
          />
          <span>{formError}</span>
        </div>
      ) : null}

      <div className="space-y-3">
        <label
          htmlFor={usernameId}
          className="block text-sm font-medium text-text-primary"
        >
          Username
        </label>
        <input
          id={usernameId}
          name="username"
          type="text"
          autoComplete="username"
          required
          disabled={submitting}
          value={username}
          onChange={(event) => {
            setUsername(event.target.value);
            if (usernameError) {
              setUsernameError(null);
            }
          }}
          aria-invalid={usernameError ? "true" : "false"}
          aria-describedby={usernameError ? usernameErrorId : undefined}
          placeholder="Enter your operator username"
          className="min-h-[44px] w-full rounded-md border border-border-default bg-bg-page px-9 text-base text-text-primary placeholder:text-text-tertiary focus-visible:border-border-focus disabled:cursor-not-allowed disabled:opacity-70"
        />
        {usernameError ? (
          <p
            id={usernameErrorId}
            role="alert"
            className="text-xs font-medium text-text-primary"
          >
            {usernameError}
          </p>
        ) : null}
      </div>

      <div className="space-y-3">
        <label
          htmlFor={passwordId}
          className="block text-sm font-medium text-text-primary"
        >
          Password
        </label>
        <div className="relative flex items-center">
          <input
            id={passwordId}
            name="password"
            type={showPassword ? "text" : "password"}
            autoComplete="current-password"
            required
            disabled={submitting}
            value={password}
            onChange={(event) => {
              setPassword(event.target.value);
              if (passwordError) {
                setPasswordError(null);
              }
            }}
            aria-invalid={passwordError ? "true" : "false"}
            aria-describedby={passwordError ? passwordErrorId : undefined}
            placeholder="Enter your password"
            className="min-h-[44px] w-full rounded-md border border-border-default bg-bg-page pl-9 pr-17 text-base text-text-primary placeholder:text-text-tertiary focus-visible:border-border-focus disabled:cursor-not-allowed disabled:opacity-70"
          />
          <button
            type="button"
            disabled={submitting}
            onClick={() => setShowPassword((prev) => !prev)}
            aria-label={showPassword ? "Hide password" : "Show password"}
            aria-pressed={showPassword}
            className="absolute right-1 inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-md text-text-secondary transition-colors duration-instant hover:text-text-primary disabled:opacity-60"
          >
            {showPassword ? (
              <EyeOff className="h-[17px] w-[17px]" aria-hidden="true" />
            ) : (
              <Eye className="h-[17px] w-[17px]" aria-hidden="true" />
            )}
          </button>
        </div>
        {passwordError ? (
          <p
            id={passwordErrorId}
            role="alert"
            className="text-xs font-medium text-text-primary"
          >
            {passwordError}
          </p>
        ) : null}
      </div>

      <button
        type="submit"
        disabled={submitting}
        className="inline-flex min-h-[44px] w-full items-center justify-center gap-4 rounded-md bg-bg-dark px-11 text-base font-semibold text-text-inverse transition-colors duration-instant hover:bg-text-accent disabled:cursor-not-allowed disabled:opacity-75"
      >
        {submitting ? (
          <>
            <Loader2
              className="h-[16px] w-[16px] animate-spin motion-reduce:animate-none"
              aria-hidden="true"
            />
            <span>Signing in...</span>
          </>
        ) : (
          <>
            <span>Sign in</span>
            <ArrowRight className="h-[16px] w-[16px]" aria-hidden="true" />
          </>
        )}
      </button>
    </form>
  );
}

export function LoginForm({ initialNotice = null }: LoginFormProps) {
  const router = useRouter();
  return (
    <LoginFormContent
      initialNotice={initialNotice}
      onSuccessNavigate={() => {
        router.replace("/overview");
        router.refresh();
      }}
    />
  );
}
