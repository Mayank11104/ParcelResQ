import type { Metadata } from "next";
import { Suspense } from "react";
import { NdrDetailView } from "@/features/ndr/ndr-detail-view";

export const metadata: Metadata = {
  title: "Delivery Case Details | ParcelResQ",
};

function NdrDetailFallback() {
  return (
    <div className="space-y-11" aria-label="Loading delivery case details">
      <div className="h-[140px] w-full animate-pulse rounded-lg border border-border-subtle bg-bg-card" />
      <div className="grid grid-cols-1 gap-11 xl:grid-cols-2">
        <div className="h-[260px] w-full animate-pulse rounded-lg border border-border-subtle bg-bg-card" />
        <div className="h-[260px] w-full animate-pulse rounded-lg border border-border-subtle bg-bg-card" />
      </div>
    </div>
  );
}

async function NdrDetailParamsLoader({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  return <NdrDetailView caseId={id} />;
}

export default function NdrDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  return (
    <Suspense fallback={<NdrDetailFallback />}>
      <NdrDetailParamsLoader params={params} />
    </Suspense>
  );
}
