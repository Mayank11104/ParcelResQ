"use client";

import { usePathname } from "next/navigation";
import { Bell, ChevronRight, Menu, User } from "lucide-react";
import { findActiveNavItem } from "@/components/layout/navigation";

interface HeaderProps {
  onOpenMobileMenu: () => void;
  mobileOpen: boolean;
}

export function Header({ onOpenMobileMenu, mobileOpen }: HeaderProps) {
  const pathname = usePathname();
  const activeItem = findActiveNavItem(pathname);
  const pageTitle = activeItem?.label ?? "Operations Console";
  const groupTitle = activeItem?.group ?? "Workspace";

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

      <div className="flex shrink-0 items-center gap-2 sm:gap-6">
        <button
          type="button"
          aria-label="Notifications"
          title="Notifications"
          className="flex min-h-[44px] min-w-[44px] items-center justify-center rounded-md border border-border-subtle bg-bg-page text-text-accent transition-colors duration-instant hover:border-border-default hover:bg-bg-strong hover:text-text-primary"
        >
          <Bell className="h-[18px] w-[18px]" aria-hidden="true" />
        </button>

        <button
          type="button"
          aria-label="Operator account"
          title="Operator account"
          className="flex min-h-[44px] min-w-[44px] items-center justify-center gap-6 rounded-md border border-border-subtle bg-bg-page px-6 text-text-primary transition-colors duration-instant hover:border-border-default hover:bg-bg-strong sm:px-9"
        >
          <span className="flex h-[28px] w-[28px] shrink-0 items-center justify-center rounded-pill bg-bg-chip text-text-accent">
            <User className="h-[15px] w-[15px]" aria-hidden="true" />
          </span>
          <span className="hidden text-left sm:flex sm:flex-col">
            <span className="text-sm font-semibold leading-tight text-text-primary">
              Ops Team
            </span>
            <span className="text-xs leading-tight text-text-secondary">
              Dellivery Desk
            </span>
          </span>
        </button>
      </div>
    </header>
  );
}
