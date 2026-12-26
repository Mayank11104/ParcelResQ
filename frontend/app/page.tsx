import type { Metadata } from "next";
import { LandingPage } from "@/features/landing/landing-page";

export const metadata: Metadata = {
  title: "ParcelResQ — Save Parcels. Reduce RTO. Restore Trust.",
  description:
    "Turn failed delivery attempts into recovery opportunities. ParcelResQ unifies customer recovery workflows, delivery operations, and oversight.",
};

export default function HomePage() {
  return <LandingPage />;
}
