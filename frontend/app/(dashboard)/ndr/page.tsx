import type { Metadata } from "next";
import { Suspense } from "react";
import { NdrManagementView } from "@/features/ndr/ndr-management-view";

export const metadata: Metadata = {
  title: "Delivery Issues | ParcelResQ",
};

function NdrPageFallback() {
  return (
    <div className="space-y-11" aria-label="Loading delivery cases">
      <div className="h-[132px] w-full animate-pulse rounded-lg border border-border-subtle bg-bg-card" />
      <div className="h-[150px] w-full animate-pulse rounded-lg border border-border-subtle bg-bg-card" />
      <div className="h-[320px] w-full animate-pulse rounded-lg border border-border-subtle bg-bg-card" />
    </div>
  );
}

export default function NdrManagementPage() {
  return (
    <Suspense fallback={<NdrPageFallback />}>
      <NdrManagementView />
    </Suspense>
  );
}
