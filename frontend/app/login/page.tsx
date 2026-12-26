import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { Suspense } from "react";
import { LoginPageView } from "@/features/auth/login-page-view";
import { verifyServerOperatorSession } from "@/lib/auth-cookies";

export const metadata: Metadata = {
  title: "Operator Sign In | ParcelResQ",
  description:
    "Sign in securely to access the ParcelResQ delivery recovery operations workspace.",
};

interface LoginPageProps {
  searchParams: Promise<{ reason?: string }>;
}

async function LoginGuard({ searchParams }: LoginPageProps) {
  const outcome = await verifyServerOperatorSession();
  if (outcome.status === "valid") {
    redirect("/overview");
  }

  const resolvedParams = await searchParams;
  const initialNotice =
    resolvedParams.reason === "session_unavailable"
      ? "We could not verify your previous session. Please sign in again."
      : null;

  return <LoginPageView initialNotice={initialNotice} />;
}

function LoginPageFallback() {
  return (
    <div className="flex min-h-screen w-full items-center justify-center bg-bg-page p-11">
      <div className="h-[420px] w-full max-w-[440px] animate-pulse rounded-2xl border border-border-subtle bg-bg-card motion-reduce:animate-none" />
    </div>
  );
}

export default function LoginPage({ searchParams }: LoginPageProps) {
  return (
    <Suspense fallback={<LoginPageFallback />}>
      <LoginGuard searchParams={searchParams} />
    </Suspense>
  );
}
