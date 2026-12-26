"use client";

import { usePathname } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { Header } from "@/components/layout/header";
import { type DesktopSidebarMode, Sidebar } from "@/components/layout/sidebar";
import type { OperatorProfile } from "@/features/auth/types";

interface DashboardShellProps {
  children: React.ReactNode;
  operator?: OperatorProfile | null;
}

export function DashboardShell({ children, operator }: DashboardShellProps) {
  const pathname = usePathname();
  const [desktopMode, setDesktopMode] = useState<DesktopSidebarMode>("auto");
  const [openForPathname, setOpenForPathname] = useState<string | null>(null);
  const mobileOpen = openForPathname === pathname;

  const handleToggleDesktopMode = useCallback(() => {
    setDesktopMode((prev) => {
      if (prev === "auto") {
        const isLargeDesktop = window.matchMedia("(min-width: 1024px)").matches;
        return isLargeDesktop ? "collapsed" : "expanded";
      }
      return prev === "collapsed" ? "expanded" : "collapsed";
    });
  }, []);

  const handleOpenMobile = useCallback(() => {
    setOpenForPathname(pathname);
  }, [pathname]);

  const handleCloseMobile = useCallback(() => {
    setOpenForPathname(null);
  }, []);

  useEffect(() => {
    if (!mobileOpen) {
      return;
    }
    const mediaQuery = window.matchMedia("(min-width: 768px)");
    const handleViewportChange = (event: MediaQueryListEvent) => {
      if (event.matches) {
        setOpenForPathname(null);
      }
    };
    mediaQuery.addEventListener("change", handleViewportChange);
    return () => mediaQuery.removeEventListener("change", handleViewportChange);
  }, [mobileOpen]);

  return (
    <div className="flex min-h-screen w-full overflow-x-hidden bg-bg-page text-text-primary">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:left-9 focus:top-9 focus:z-[60] focus:rounded-md focus:border focus:border-border-focus focus:bg-bg-card focus:px-11 focus:py-6 focus:text-sm focus:font-semibold focus:text-text-primary focus:shadow-panel"
      >
        Skip to main content
      </a>

      <Sidebar
        desktopMode={desktopMode}
        onToggleDesktopMode={handleToggleDesktopMode}
        mobileOpen={mobileOpen}
        onCloseMobile={handleCloseMobile}
      />

      <div className="flex min-w-0 flex-1 flex-col">
        <Header
          onOpenMobileMenu={handleOpenMobile}
          mobileOpen={mobileOpen}
          operator={operator}
        />

        <main
          id="main-content"
          tabIndex={-1}
          className="min-w-0 flex-1 px-11 py-13 outline-none sm:px-14 sm:py-14 lg:px-15 lg:py-15"
        >
          <div className="mx-auto w-full max-w-[1440px]">{children}</div>
        </main>
      </div>
    </div>
  );
}
