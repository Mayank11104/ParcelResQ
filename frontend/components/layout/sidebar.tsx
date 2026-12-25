"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useRef } from "react";
import { ChevronsLeft, PackageCheck, X } from "lucide-react";
import {
  DASHBOARD_NAV_SECTIONS,
  isNavItemActive,
} from "@/components/layout/navigation";

export type DesktopSidebarMode = "auto" | "expanded" | "collapsed";

interface SidebarProps {
  desktopMode: DesktopSidebarMode;
  onToggleDesktopMode: () => void;
  mobileOpen: boolean;
  onCloseMobile: () => void;
}

export function Sidebar({
  desktopMode,
  onToggleDesktopMode,
  mobileOpen,
  onCloseMobile,
}: SidebarProps) {
  const pathname = usePathname();
  const closeButtonRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!mobileOpen) {
      return;
    }

    closeButtonRef.current?.focus();

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        onCloseMobile();
      }
    };

    document.addEventListener("keydown", handleKeyDown);
    return () => document.removeEventListener("keydown", handleKeyDown);
  }, [mobileOpen, onCloseMobile]);

  const widthClass =
    desktopMode === "auto"
      ? "md:w-[72px] lg:w-[248px]"
      : desktopMode === "collapsed"
        ? "md:w-[72px]"
        : "md:w-[248px]";

  const labelVisibilityClass =
    desktopMode === "auto"
      ? "md:sr-only lg:not-sr-only"
      : desktopMode === "collapsed"
        ? "sr-only"
        : "";

  const sectionHeadingVisibilityClass =
    desktopMode === "auto"
      ? "md:sr-only lg:not-sr-only lg:block"
      : desktopMode === "collapsed"
        ? "sr-only"
        : "block";

  const iconAlignClass =
    desktopMode === "auto"
      ? "md:justify-center lg:justify-start"
      : desktopMode === "collapsed"
        ? "justify-center"
        : "justify-start";

  const brandPaddingClass =
    desktopMode === "auto"
      ? "md:justify-center lg:justify-between md:px-6 lg:px-11"
      : desktopMode === "collapsed"
        ? "justify-center px-6"
        : "justify-between px-11";

  const chevronRotateClass =
    desktopMode === "auto"
      ? "md:rotate-180 lg:rotate-0"
      : desktopMode === "collapsed"
        ? "rotate-180"
        : "rotate-0";

  const renderNavSections = (isMobileDrawer: boolean) => (
    <nav aria-label="Operations navigation" className="flex-1 overflow-y-auto px-6 py-11 space-y-14">
      {DASHBOARD_NAV_SECTIONS.map((section) => (
        <div key={section.title} className="space-y-3">
          <p
            className={`px-7 text-xs font-medium tracking-wider text-text-accent uppercase ${
              isMobileDrawer ? "block" : sectionHeadingVisibilityClass
            }`}
          >
            {section.title}
          </p>
          <ul className="space-y-2">
            {section.items.map((item) => {
              const Icon = item.icon;
              const active = isNavItemActive(pathname, item.href);

              return (
                <li key={item.href}>
                  <Link
                    href={item.href}
                    aria-current={active ? "page" : undefined}
                    title={
                      !isMobileDrawer && desktopMode !== "expanded"
                        ? item.label
                        : undefined
                    }
                    onClick={isMobileDrawer ? onCloseMobile : undefined}
                    className={`group flex min-h-[44px] items-center gap-7 rounded-md px-7 py-6 text-md transition-colors duration-instant ${
                      isMobileDrawer ? "justify-start" : iconAlignClass
                    } ${
                      active
                        ? "border border-border-default bg-bg-card font-semibold text-text-primary shadow-sm"
                        : "border border-transparent font-medium text-text-accent hover:bg-bg-strong hover:text-text-primary"
                    }`}
                  >
                    <span
                      className={`flex h-13 w-13 shrink-0 items-center justify-center rounded-sm transition-colors duration-instant ${
                        active
                          ? "bg-mint text-text-primary"
                          : "text-text-accent group-hover:text-text-primary"
                      }`}
                    >
                      <Icon className="h-[18px] w-[18px]" aria-hidden="true" />
                    </span>
                    <span
                      className={`truncate ${
                        isMobileDrawer ? "" : labelVisibilityClass
                      }`}
                    >
                      {item.label}
                    </span>
                  </Link>
                </li>
              );
            })}
          </ul>
        </div>
      ))}
    </nav>
  );

  return (
    <>
      {/* Desktop and Tablet Persistent Sidebar */}
      <aside
        aria-label="Primary sidebar"
        className={`hidden md:flex md:shrink-0 md:flex-col border-r border-border-default bg-bg-panel transition-[width] duration-fast ${widthClass}`}
      >
        <div
          className={`flex h-[60px] shrink-0 items-center border-b border-border-default ${brandPaddingClass}`}
        >
          <Link
            href="/overview"
            className={`flex min-h-[44px] items-center gap-6 rounded-md px-3 text-text-primary ${
              desktopMode === "auto"
                ? "md:hidden lg:flex"
                : desktopMode === "collapsed"
                  ? "hidden"
                  : "flex"
            }`}
          >
            <span className="flex h-[28px] w-[28px] shrink-0 items-center justify-center rounded-md bg-bg-dark text-mint">
              <PackageCheck className="h-[16px] w-[16px]" aria-hidden="true" />
            </span>
            <span className="text-xl font-semibold tracking-tight">
              ParcelResQ
            </span>
          </Link>

          {desktopMode === "auto" ? (
            <>
              <button
                type="button"
                onClick={onToggleDesktopMode}
                aria-label="Expand sidebar"
                aria-expanded={false}
                className="flex min-h-[44px] min-w-[44px] items-center justify-center rounded-md border border-transparent text-text-accent transition-colors duration-instant hover:border-border-default hover:bg-bg-card hover:text-text-primary lg:hidden"
              >
                <ChevronsLeft
                  className="h-[18px] w-[18px] rotate-180 transition-transform duration-fast"
                  aria-hidden="true"
                />
              </button>
              <button
                type="button"
                onClick={onToggleDesktopMode}
                aria-label="Collapse sidebar"
                aria-expanded={true}
                className="hidden min-h-[44px] min-w-[44px] items-center justify-center rounded-md border border-transparent text-text-accent transition-colors duration-instant hover:border-border-default hover:bg-bg-card hover:text-text-primary lg:flex"
              >
                <ChevronsLeft
                  className="h-[18px] w-[18px] transition-transform duration-fast"
                  aria-hidden="true"
                />
              </button>
            </>
          ) : (
            <button
              type="button"
              onClick={onToggleDesktopMode}
              aria-label={
                desktopMode === "collapsed"
                  ? "Expand sidebar"
                  : "Collapse sidebar"
              }
              aria-expanded={desktopMode === "expanded"}
              className="flex min-h-[44px] min-w-[44px] items-center justify-center rounded-md border border-transparent text-text-accent transition-colors duration-instant hover:border-border-default hover:bg-bg-card hover:text-text-primary"
            >
              <ChevronsLeft
                className={`h-[18px] w-[18px] transition-transform duration-fast ${chevronRotateClass}`}
                aria-hidden="true"
              />
            </button>
          )}
        </div>

        {renderNavSections(false)}
      </aside>

      {/* Mobile Slide-In Navigation Drawer */}
      {mobileOpen ? (
        <div
          className="fixed inset-0 z-50 flex md:hidden"
          role="dialog"
          aria-modal="true"
          aria-label="Navigation menu"
        >
          <div
            className="fixed inset-0 bg-bg-dark/40 transition-opacity duration-fast"
            aria-hidden="true"
            onClick={onCloseMobile}
          />
          <aside className="relative z-10 flex h-full w-[min(280px,85vw)] flex-col border-r border-border-default bg-bg-panel shadow-panel">
            <div className="flex h-[60px] shrink-0 items-center justify-between border-b border-border-default px-11">
              <Link
                href="/overview"
                onClick={onCloseMobile}
                className="flex min-h-[44px] items-center gap-6 rounded-md px-3 text-text-primary"
              >
                <span className="flex h-[28px] w-[28px] shrink-0 items-center justify-center rounded-md bg-bg-dark text-mint">
                  <PackageCheck className="h-[16px] w-[16px]" aria-hidden="true" />
                </span>
                <span className="text-xl font-semibold tracking-tight">
                  ParcelResQ
                </span>
              </Link>

              <button
                ref={closeButtonRef}
                type="button"
                onClick={onCloseMobile}
                aria-label="Close navigation menu"
                className="flex min-h-[44px] min-w-[44px] items-center justify-center rounded-md border border-transparent text-text-accent transition-colors duration-instant hover:border-border-default hover:bg-bg-card hover:text-text-primary"
              >
                <X className="h-[18px] w-[18px]" aria-hidden="true" />
              </button>
            </div>

            {renderNavSections(true)}
          </aside>
        </div>
      ) : null}
    </>
  );
}
