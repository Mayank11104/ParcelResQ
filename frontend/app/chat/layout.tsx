import type { Metadata } from "next";
import type { ReactNode } from "react";

export const metadata: Metadata = {
  title: "Delivery Support Chat | ParcelResQ",
  description:
    "Multilingual customer delivery support interface for ParcelResQ.",
};

/**
 * Standalone layout for public customer chat routes.
 * Intentionally separated from the Operator Dashboard shell, sidebar, and header.
 */
export default function CustomerChatLayout({
  children,
}: Readonly<{
  children: ReactNode;
}>) {
  return <>{children}</>;
}
