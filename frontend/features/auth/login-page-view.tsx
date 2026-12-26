import Link from "next/link";
import type { ReactNode } from "react";
import { ArrowLeft, CheckCircle2, Lock, PackageCheck } from "lucide-react";
import { LoginForm } from "@/features/auth/login-form";

interface LoginPageViewProps {
  initialNotice?: string | null;
  formSlot?: ReactNode;
}

const LOGIN_HIGHLIGHTS = [
  "Tenant-isolated delivery operations workspace",
  "Human-supervised workflows with strict rule validation",
  "Protected server-side session authentication",
] as const;

export function LoginPageView({
  initialNotice = null,
  formSlot,
}: LoginPageViewProps) {
  return (
    <div className="min-h-screen w-full overflow-x-clip bg-bg-page text-text-primary">
      <a
        href="#login-main"
        className="sr-only focus:not-sr-only focus:fixed focus:left-9 focus:top-9 focus:z-50 focus:rounded-md focus:border focus:border-border-focus focus:bg-bg-card focus:px-11 focus:py-6 focus:text-sm focus:font-semibold focus:text-text-primary focus:shadow-panel"
      >
        Skip to sign in form
      </a>

      <div className="grid min-h-screen grid-cols-1 lg:grid-cols-12">
        {/* Brand & Positioning Panel */}
        <aside className="flex flex-col justify-between gap-12 bg-bg-dark p-11 text-text-inverse sm:p-15 lg:col-span-5 lg:p-16">
          <div className="space-y-12">
            <Link
              href="/"
              className="inline-flex min-h-[44px] items-center gap-5 rounded-md pr-4 text-text-inverse transition-opacity hover:opacity-90"
            >
              <span className="inline-flex h-[36px] w-[36px] shrink-0 items-center justify-center rounded-md bg-mint text-text-primary">
                <PackageCheck className="h-[18px] w-[18px]" aria-hidden="true" />
              </span>
              <span className="text-xl font-bold tracking-tight">
                ParcelResQ
              </span>
            </Link>

            <div className="space-y-6">
              <span className="inline-flex items-center rounded-pill border border-text-accent-soft/30 bg-text-accent/35 px-7 py-2 text-xs font-medium text-mint">
                Save Parcels. Reduce RTO. Restore Trust.
              </span>
              <h1 className="text-4xl font-semibold tracking-tight text-text-inverse sm:text-display">
                Sign in to your delivery recovery workspace.
              </h1>
              <p className="max-w-[46ch] text-base leading-body text-text-accent-soft">
                Access your tenant-scoped operations console to review failed delivery cases, monitor recovery updates, and supervise operational workflows.
              </p>
            </div>

            <ul className="space-y-6 border-t border-text-accent-soft/20 pt-10">
              {LOGIN_HIGHLIGHTS.map((item) => (
                <li
                  key={item}
                  className="flex items-start gap-4 text-sm text-text-inverse"
                >
                  <CheckCircle2
                    className="mt-1 h-[16px] w-[16px] shrink-0 text-mint"
                    aria-hidden="true"
                  />
                  <span>{item}</span>
                </li>
              ))}
            </ul>
          </div>

          <div className="flex items-center gap-4 border-t border-text-accent-soft/20 pt-8 text-xs text-text-accent-soft">
            <Lock className="h-[14px] w-[14px] shrink-0" aria-hidden="true" />
            <span>
              Sessions are stored strictly in protected server-managed cookies.
            </span>
          </div>
        </aside>

        {/* Login Form Panel */}
        <main
          id="login-main"
          tabIndex={-1}
          className="flex flex-col justify-between bg-bg-page px-9 py-13 outline-none sm:px-14 sm:py-16 lg:col-span-7 lg:px-18"
        >
          <div className="flex items-center justify-between">
            <Link
              href="/"
              className="inline-flex min-h-[44px] items-center gap-4 rounded-md border border-border-default bg-bg-card px-9 text-sm font-medium text-text-primary transition-colors hover:bg-bg-strong"
            >
              <ArrowLeft className="h-[15px] w-[15px]" aria-hidden="true" />
              <span>Back to website</span>
            </Link>
          </div>

          <div className="mx-auto my-12 w-full max-w-[440px]">
            <section
              aria-labelledby="login-card-heading"
              className="rounded-2xl border border-border-subtle bg-bg-card p-11 shadow-panel sm:p-15"
            >
              <div className="mb-10 space-y-3">
                <h2
                  id="login-card-heading"
                  className="text-4xl font-semibold tracking-tight text-text-primary"
                >
                  Operator sign in
                </h2>
                <p className="text-md leading-body text-text-secondary">
                  Enter your assigned workspace credentials to access the ParcelResQ operations console.
                </p>
              </div>

              {formSlot ?? <LoginForm initialNotice={initialNotice} />}
            </section>
          </div>

          <p className="text-center text-xs text-text-tertiary">
            Authorized delivery operations access only · ParcelResQ
          </p>
        </main>
      </div>
    </div>
  );
}
