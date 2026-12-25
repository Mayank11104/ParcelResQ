import type { LucideIcon } from "lucide-react";
import {
  Activity,
  BarChart3,
  LayoutDashboard,
  MessageSquareText,
  PackageX,
  RefreshCw,
  Settings,
} from "lucide-react";

export type NavGroupId = "Workspace" | "Monitoring" | "System";

export interface NavItem {
  label: string;
  href: string;
  group: NavGroupId;
  description: string;
  icon: LucideIcon;
}

export interface NavSection {
  title: NavGroupId;
  items: NavItem[];
}

export const DASHBOARD_NAV_SECTIONS: NavSection[] = [
  {
    title: "Workspace",
    items: [
      {
        label: "Overview",
        href: "/overview",
        group: "Workspace",
        description:
          "Monitor failed deliveries, recovery progress, and cases needing attention.",
        icon: LayoutDashboard,
      },
      {
        label: "Delivery Issues",
        href: "/ndr",
        group: "Workspace",
        description:
          "Review failed delivery attempts, customer reasons, and shipment details.",
        icon: PackageX,
      },
      {
        label: "Conversations",
        href: "/conversations",
        group: "Workspace",
        description:
          "Review customer messages across languages and step in when needed.",
        icon: MessageSquareText,
      },
      {
        label: "Recovery Management",
        href: "/recovery",
        group: "Workspace",
        description:
          "Track scheduled reattempts, address updates, prepaid requests, customer opt-outs, and Return to Origin (RTO) confirmations.",
        icon: RefreshCw,
      },
    ],
  },
  {
    title: "Monitoring",
    items: [
      {
        label: "Operations Monitor",
        href: "/operations",
        group: "Monitoring",
        description:
          "Track recovery action updates, partner confirmations, and retry activity.",
        icon: Activity,
      },
      {
        label: "Analytics",
        href: "/analytics",
        group: "Monitoring",
        description:
          "Track delivery recovery trends, Return to Origin (RTO) reduction, and response speed.",
        icon: BarChart3,
      },
    ],
  },
  {
    title: "System",
    items: [
      {
        label: "Settings",
        href: "/settings",
        group: "System",
        description:
          "Manage delivery desk preferences, recovery rules, and partner connections.",
        icon: Settings,
      },
    ],
  },
];

export const ALL_NAV_ITEMS: NavItem[] = DASHBOARD_NAV_SECTIONS.flatMap(
  (section) => section.items
);

export function isNavItemActive(pathname: string, href: string): boolean {
  return pathname === href || pathname.startsWith(`${href}/`);
}

export function findActiveNavItem(pathname: string): NavItem | undefined {
  return ALL_NAV_ITEMS.find((item) => isNavItemActive(pathname, item.href));
}
