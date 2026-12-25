import type { Metadata } from "next";
import { PagePlaceholder } from "@/components/layout/page-placeholder";

export const metadata: Metadata = {
  title: "Operations Monitor | ParcelResQ",
};

export default function OperationsMonitorPage() {
  return (
    <PagePlaceholder
      section="Monitoring"
      title="Operations Monitor"
      description="Track recovery action updates, partner confirmations, and retry activity."
    />
  );
}
