import type { Metadata } from "next";
import { OverviewDashboard } from "@/features/dashboard/overview-dashboard";

export const metadata: Metadata = {
  title: "Overview | ParcelResQ",
};

export default function OverviewPage() {
  return <OverviewDashboard />;
}
