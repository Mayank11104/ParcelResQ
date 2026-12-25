import type { Metadata } from "next";
import { PagePlaceholder } from "@/components/layout/page-placeholder";

export const metadata: Metadata = {
  title: "Recovery Management | ParcelResQ",
};

export default function RecoveryManagementPage() {
  return (
    <PagePlaceholder
      section="Workspace"
      title="Recovery Management"
      description="Track scheduled reattempts, address updates, prepaid requests, customer opt-outs, and Return to Origin (RTO) confirmations."
    />
  );
}
