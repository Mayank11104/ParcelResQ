import type { Metadata } from "next";
import { PagePlaceholder } from "@/components/layout/page-placeholder";

export const metadata: Metadata = {
  title: "Analytics | ParcelResQ",
};

export default function AnalyticsPage() {
  return (
    <PagePlaceholder
      section="Monitoring"
      title="Analytics"
      description="Track delivery recovery trends, Return to Origin (RTO) reduction, and response speed."
    />
  );
}
