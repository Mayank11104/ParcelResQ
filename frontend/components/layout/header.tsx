"use client";

import { usePathname, useRouter } from "next/navigation";
import { useState } from "react";
import { Bell, ChevronRight, LogOut, Menu, User } from "lucide-react";
import { findActiveNavItem } from "@/components/layout/navigation";
import type { OperatorProfile } from "@/features/auth/types";

interface HeaderProps {
  onOpenMobileMenu: () => void;
  mobileOpen: boolean;
  operator?: OperatorProfile | null;
}

export function Header({
  onOpenMobileMenu,
  mobileOpen,
  operator,
}: HeaderProps) {
  const pathname = usePathname();
  const router = useRouter();
  const [signingOut, setSigningOut] = useState(false);

  const activeItem = findActiveNavItem(pathname);
  const pageTitle = activeItem?.label ?? "Operations Console";
  const groupTitle = activeItem?.group ?? "Workspace";

  async function handleSignOut() {
    if (signingOut) {
      return;
    }
    setSigningOut(true);
    try {
      await fetch("/api/auth/logout", {
        method: "POST",
        credentials: "same-origin",
        cache: "no-store",
      });
    } catch {
      // Logout navigates back to sign-in even if network fails
    } finally {
      router.replace("/login");
      router.refresh();
      setSigningOut(false);
    }
  }

  return (
    <header className="sticky top-0 z-30 flex h-[60px] shrink-0 items-center justify-between gap-3 border-b border-border-subtle bg-bg-card px-6 sm:gap-6 sm:px-14">
      <div className="flex min-w-0 flex-1 items-center gap-3 sm:gap-6">
        <button
          type="button"
          onClick={onOpenMobileMenu}
          aria-label="Open navigation menu"
          aria-expanded={mobileOpen}
          className="flex min-h-[44px] min-w-[44px] shrink-0 items-center justify-center rounded-md border border-border-default bg-bg-page text-text-primary transition-colors duration-instant hover:bg-bg-strong md:hidden"
        >
          <Menu className="h-[18px] w-[18px]" aria-hidden="true" />
        </button>

        <nav
          aria-label="Breadcrumb"
          className="flex min-w-0 items-center gap-4 text-sm sm:text-base"
        >
          <span className="hidden font-medium text-text-secondary sm:inline">
            {groupTitle}
          </span>
          <ChevronRight
            className="hidden h-[14px] w-[14px] shrink-0 text-text-tertiary sm:inline"
            aria-hidden="true"
          />
          <h1 className="truncate text-base font-semibold text-text-primary sm:text-2xl">
            {pageTitle}
          </h1>
        </nav>
      </div>

      <div className="flex shrink-0 items-center gap-3 sm:gap-6">
        <button
          type="button"
          aria-label="Notifications"
          title="Notifications"
          className="hidden min-h-[44px] min-w-[44px] items-center justify-center rounded-md border border-border-subtle bg-bg-page text-text-accent transition-colors duration-instant hover:border-border-default hover:bg-bg-strong hover:text-text-primary sm:flex"
        >
          <Bell className="h-[18px] w-[18px]" aria-hidden="true" />
        </button>

        <div
          aria-label="Operator profile"
          className="hidden min-h-[44px] items-center gap-5 rounded-md border border-border-subtle bg-bg-page px-8 text-text-primary sm:flex"
        >
          <span className="flex h-[28px] w-[28px] shrink-0 items-center justify-center rounded-pill bg-bg-chip text-text-accent">
            <User className="h-[15px] w-[15px]" aria-hidden="true" />
          </span>
          <span className="flex flex-col text-left">
            <span className="text-sm font-semibold leading-tight text-text-primary">
              {operator?.display_name ?? "Ops Team"}
            </span>
            <span className="text-xs leading-tight text-text-secondary">
              {operator ? `@${operator.username}` : "Delivery Desk"}
            </span>
          </span>
        </div>

        <button
          type="button"
          onClick={handleSignOut}
          disabled={signingOut}
          aria-label={signingOut ? "Signing out" : "Sign out"}
          title="Sign out"
          className="flex min-h-[44px] min-w-[44px] items-center justify-center gap-4 rounded-md border border-border-default bg-bg-page px-6 text-xs font-medium text-text-primary transition-colors duration-instant hover:bg-bg-strong disabled:cursor-not-allowed disabled:opacity-60 sm:px-9"
        >
          <LogOut className="h-[16px] w-[16px] shrink-0 text-text-secondary" aria-hidden="true" />
          <span className="hidden sm:inline">
            {signingOut ? "Signing out..." : "Sign out"}
          </span>
        </button>
      </div>
    </header>
  );
}
