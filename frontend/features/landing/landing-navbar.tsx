"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { ArrowRight, Menu, PackageCheck, X } from "lucide-react";

const LANDING_NAV_LINKS = [
  { label: "Product", href: "#product" },
  { label: "How it works", href: "#how-it-works" },
  { label: "Features", href: "#features" },
  { label: "About", href: "#trust" },
] as const;

export function LandingNavbar() {
  const [mobileOpen, setMobileOpen] = useState(false);
  const closeBtnRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!mobileOpen) {
      return;
    }
    closeBtnRef.current?.focus();

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setMobileOpen(false);
      }
    };
    document.addEventListener("keydown", handleKeyDown);
    return () => document.removeEventListener("keydown", handleKeyDown);
  }, [mobileOpen]);

  return (
    <header className="sticky top-0 z-40 border-b border-border-subtle bg-bg-page/95 backdrop-blur-xs">
      <div className="mx-auto flex h-[68px] w-full max-w-[1280px] items-center justify-between gap-6 px-9 sm:px-14">
        <Link
          href="/"
          className="inline-flex min-h-[44px] items-center gap-5 rounded-md pr-4 text-text-primary transition-opacity hover:opacity-90"
        >
          <span className="inline-flex h-[34px] w-[34px] shrink-0 items-center justify-center rounded-md bg-bg-dark text-mint">
            <PackageCheck className="h-[18px] w-[18px]" aria-hidden="true" />
          </span>
          <span className="text-xl font-bold tracking-tight text-text-primary">
            ParcelResQ
          </span>
        </Link>

        <nav
          aria-label="Primary landing navigation"
          className="hidden items-center gap-9 md:flex"
        >
          {LANDING_NAV_LINKS.map((item) => (
            <a
              key={item.href}
              href={item.href}
              className="inline-flex min-h-[44px] items-center rounded-md px-5 text-base font-medium text-text-secondary transition-colors duration-instant hover:text-text-primary"
            >
              {item.label}
            </a>
          ))}
        </nav>

        <div className="hidden items-center gap-5 md:flex">
          <Link
            href="/login"
            className="inline-flex min-h-[44px] items-center rounded-md border border-border-default bg-bg-card px-10 text-base font-medium text-text-primary transition-colors duration-instant hover:bg-bg-strong"
          >
            Sign in
          </Link>
          <Link
            href="/login"
            className="inline-flex min-h-[44px] items-center gap-4 rounded-md bg-bg-dark px-11 text-base font-semibold text-text-inverse transition-colors duration-instant hover:bg-text-accent"
          >
            <span>Get started</span>
            <ArrowRight className="h-[16px] w-[16px]" aria-hidden="true" />
          </Link>
        </div>

        <div className="flex items-center gap-3 md:hidden">
          <Link
            href="/login"
            className="inline-flex min-h-[44px] items-center rounded-md border border-border-default bg-bg-card px-8 text-sm font-semibold text-text-primary transition-colors hover:bg-bg-strong"
          >
            Sign in
          </Link>
          <button
            type="button"
            onClick={() => setMobileOpen(true)}
            aria-label="Open navigation menu"
            aria-expanded={mobileOpen}
            className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-md border border-border-default bg-bg-card text-text-primary transition-colors hover:bg-bg-strong"
          >
            <Menu className="h-[18px] w-[18px]" aria-hidden="true" />
          </button>
        </div>
      </div>

      {mobileOpen ? (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Mobile navigation menu"
          className="fixed inset-0 z-50 flex flex-col bg-bg-page p-11 md:hidden"
        >
          <div className="flex items-center justify-between border-b border-border-subtle pb-8">
            <span className="inline-flex items-center gap-5 text-xl font-bold text-text-primary">
              <span className="inline-flex h-[34px] w-[34px] items-center justify-center rounded-md bg-bg-dark text-mint">
                <PackageCheck className="h-[18px] w-[18px]" aria-hidden="true" />
              </span>
              <span>ParcelResQ</span>
            </span>
            <button
              ref={closeBtnRef}
              type="button"
              onClick={() => setMobileOpen(false)}
              aria-label="Close navigation menu"
              className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-md border border-border-default bg-bg-card text-text-primary"
            >
              <X className="h-[18px] w-[18px]" aria-hidden="true" />
            </button>
          </div>

          <nav aria-label="Mobile links" className="mt-9 flex flex-1 flex-col gap-4">
            {LANDING_NAV_LINKS.map((item) => (
              <a
                key={item.href}
                href={item.href}
                onClick={() => setMobileOpen(false)}
                className="inline-flex min-h-[44px] items-center rounded-md border border-border-subtle bg-bg-card px-9 text-base font-medium text-text-primary hover:bg-bg-strong"
              >
                {item.label}
              </a>
            ))}
          </nav>

          <div className="flex flex-col gap-5 border-t border-border-subtle pt-9">
            <Link
              href="/login"
              onClick={() => setMobileOpen(false)}
              className="inline-flex min-h-[44px] items-center justify-center rounded-md border border-border-default bg-bg-card px-11 text-base font-medium text-text-primary"
            >
              Sign in
            </Link>
            <Link
              href="/login"
              onClick={() => setMobileOpen(false)}
              className="inline-flex min-h-[44px] items-center justify-center gap-4 rounded-md bg-bg-dark px-11 text-base font-semibold text-text-inverse"
            >
              <span>Get started</span>
              <ArrowRight className="h-[16px] w-[16px]" aria-hidden="true" />
            </Link>
          </div>
        </div>
      ) : null}
    </header>
  );
}
