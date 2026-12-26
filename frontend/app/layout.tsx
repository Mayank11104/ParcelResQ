import type { Metadata } from "next";
import { Host_Grotesk } from "next/font/google";
import "./globals.css";

const hostGrotesk = Host_Grotesk({
  weight: ["400", "500", "600", "700"],
  subsets: ["latin"],
  variable: "--font-host-grotesk",
  display: "swap",
});

export const metadata: Metadata = {
  title: "ParcelResQ — Save Parcels. Reduce RTO. Restore Trust.",
  description:
    "ParcelResQ is a delivery recovery and operations platform helping logistics teams reduce failed-delivery losses with structured workflows and human-supervised automation.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className={`${hostGrotesk.variable} h-full antialiased`}>
      <body className="min-h-full flex flex-col bg-bg-page text-text-primary font-sans">
        {children}
      </body>
    </html>
  );
}
