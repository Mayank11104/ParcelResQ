import { Suspense } from "react";
import { DashboardShell } from "@/components/layout/dashboard-shell";

function DashboardShellFallback() {
  return (
    <div className="flex min-h-screen w-full bg-bg-page text-text-primary">
      <div className="hidden md:block md:w-[72px] lg:w-[248px] shrink-0 border-r border-border-subtle bg-bg-panel" />
      <div className="flex min-w-0 flex-1 flex-col">
        <div className="h-[60px] shrink-0 border-b border-border-subtle bg-bg-card" />
        <main className="flex-1 px-11 py-13 sm:px-14 sm:py-14 lg:px-15 lg:py-15">
          <div className="mx-auto w-full max-w-[1440px]">
            <div className="h-[220px] w-full animate-pulse rounded-lg border border-border-subtle bg-bg-card" />
          </div>
        </main>
      </div>
    </div>
  );
}

export default function DashboardLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <Suspense fallback={<DashboardShellFallback />}>
      <DashboardShell>{children}</DashboardShell>
    </Suspense>
  );
}
