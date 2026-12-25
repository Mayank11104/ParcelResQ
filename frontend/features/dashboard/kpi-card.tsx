import Link from "next/link";
import type { LucideIcon } from "lucide-react";
import { ArrowUpRight } from "lucide-react";
import { formatNumber } from "@/features/dashboard/formatters";

export type KpiTone =
  | "default"
  | "mint"
  | "butter"
  | "lilac"
  | "coral"
  | "danger";

export type KpiStatus = "loading" | "unavailable" | "ready";

interface KpiCardProps {
  label: string;
  value: number | null;
  status: KpiStatus;
  explanation: string;
  icon: LucideIcon;
  tone?: KpiTone;
  href?: string;
  linkLabel?: string;
}

function getToneAccentClasses(tone: KpiTone, unavailable: boolean): string {
  if (unavailable) {
    return "bg-bg-panel text-text-secondary border-border-default";
  }
  switch (tone) {
    case "mint":
      return "bg-mint/45 text-text-accent border-text-accent/20";
    case "butter":
      return "bg-butter/85 text-text-primary border-[#D9A726]/35";
    case "lilac":
      return "bg-lilac/45 text-text-primary border-[#8A70DB]/35";
    case "coral":
      return "bg-coral/35 text-text-primary border-[#D96846]/35";
    case "danger":
      return "bg-error/25 text-text-primary border-[#D64545]/35";
    case "default":
    default:
      return "bg-bg-chip text-text-accent border-border-default";
  }
}

export function KpiCard({
  label,
  value,
  status,
  explanation,
  icon: Icon,
  tone = "default",
  href,
  linkLabel,
}: KpiCardProps) {
  const isLoading = status === "loading";
  const isUnavailable = status === "unavailable" || value === null;

  return (
    <article className="flex h-full flex-col justify-between gap-9 rounded-lg border border-border-subtle bg-bg-card p-11 transition-colors duration-instant hover:border-border-default">
      <div className="flex items-start justify-between gap-6">
        <div className="min-w-0 space-y-3">
          <p className="text-sm font-medium leading-compact text-text-secondary">
            {label}
          </p>
          {isLoading ? (
            <div
              role="status"
              aria-label={`${label} loading`}
              className="h-[28px] w-[72px] animate-pulse rounded-sm bg-bg-chip"
            />
          ) : (
            <p
              aria-label={isUnavailable ? `${label}: Unavailable` : undefined}
              className={`text-display font-semibold tabular-nums tracking-tight ${
                isUnavailable ? "text-text-secondary" : "text-text-primary"
              }`}
            >
              {isUnavailable ? "—" : formatNumber(value)}
            </p>
          )}
        </div>

        <span
          className={`flex h-[34px] w-[34px] shrink-0 items-center justify-center rounded-md border ${getToneAccentClasses(tone, !isLoading && isUnavailable)}`}
        >
          <Icon className="h-[17px] w-[17px]" aria-hidden="true" />
        </span>
      </div>

      <div className="flex flex-col gap-6 border-t border-border-subtle pt-7">
        <p className="text-xs leading-compact text-text-secondary">
          {!isLoading && isUnavailable
            ? "Currently unavailable. Try refreshing once service access is restored."
            : explanation}
        </p>
        {href && linkLabel ? (
          <Link
            href={href}
            className="inline-flex min-h-[44px] w-fit items-center gap-3 py-3 text-xs font-semibold text-text-accent transition-colors duration-instant hover:underline"
          >
            <span>{linkLabel}</span>
            <ArrowUpRight className="h-[13px] w-[13px]" aria-hidden="true" />
          </Link>
        ) : null}
      </div>
    </article>
  );
}
