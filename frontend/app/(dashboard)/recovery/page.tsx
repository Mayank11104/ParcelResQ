import type { Metadata } from "next";
import { RecoveryManagementView } from "@/features/recovery/recovery-management-view";

export const metadata: Metadata = {
  title: "Recovery Management | ParcelResQ",
};

export default function RecoveryManagementPage() {
  return <RecoveryManagementView />;
}
