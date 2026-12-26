import type { Metadata } from "next";
import { OperationsMonitorView } from "@/features/operations/operations-monitor-view";

export const metadata: Metadata = {
  title: "Operations Monitor | ParcelResQ",
};

export default function OperationsMonitorPage() {
  return <OperationsMonitorView />;
}
