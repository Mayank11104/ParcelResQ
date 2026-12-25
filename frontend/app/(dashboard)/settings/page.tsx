import type { Metadata } from "next";
import { PagePlaceholder } from "@/components/layout/page-placeholder";

export const metadata: Metadata = {
  title: "Settings | ParcelResQ",
};

export default function SettingsPage() {
  return (
    <PagePlaceholder
      section="System"
      title="Settings"
      description="Manage delivery desk preferences, recovery rules, and partner connections."
    />
  );
}
