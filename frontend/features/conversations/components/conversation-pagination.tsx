import { ChevronLeft, ChevronRight } from "lucide-react";
import { formatNumber } from "../formatters";

interface ConversationPaginationProps {
  page: number;
  perPage: number;
  total: number;
  totalPages: number;
  disabled?: boolean;
  onPageChange: (nextPage: number) => void;
}

export function ConversationPagination({
  page,
  perPage,
  total,
  totalPages,
  disabled = false,
  onPageChange,
}: ConversationPaginationProps) {
  if (total === 0) {
    return null;
  }

  const startRow = (page - 1) * perPage + 1;
  const endRow = Math.min(total, page * perPage);
  const canPrev = page > 1 && !disabled;
  const canNext = totalPages > 0 && page < totalPages && !disabled;

  return (
    <nav
      aria-label="Conversations pagination"
      className="flex flex-col gap-6 rounded-lg border border-border-subtle bg-bg-card px-11 py-9 sm:flex-row sm:items-center sm:justify-between sm:px-13"
    >
      <p className="text-sm tabular-nums text-text-secondary">
        Showing{" "}
        <span className="font-semibold text-text-primary">
          {formatNumber(startRow)}–{formatNumber(endRow)}
        </span>{" "}
        of{" "}
        <span className="font-semibold text-text-primary">
          {formatNumber(total)}
        </span>{" "}
        {total === 1 ? "conversation" : "conversations"} · Page{" "}
        <span className="font-semibold text-text-primary">
          {formatNumber(page)}
        </span>{" "}
        of{" "}
        <span className="font-semibold text-text-primary">
          {formatNumber(Math.max(1, totalPages))}
        </span>
      </p>

      <div className="flex items-center gap-6">
        <button
          type="button"
          onClick={() => onPageChange(page - 1)}
          disabled={!canPrev}
          aria-label="Previous page"
          className="inline-flex min-h-[44px] min-w-[44px] flex-1 items-center justify-center gap-3 rounded-md border border-border-default bg-bg-page px-11 text-sm font-medium text-text-primary transition-colors duration-instant hover:bg-bg-strong disabled:cursor-not-allowed disabled:opacity-50 sm:flex-initial"
        >
          <ChevronLeft className="h-[16px] w-[16px]" aria-hidden="true" />
          <span>Previous</span>
        </button>

        <button
          type="button"
          onClick={() => onPageChange(page + 1)}
          disabled={!canNext}
          aria-label="Next page"
          className="inline-flex min-h-[44px] min-w-[44px] flex-1 items-center justify-center gap-3 rounded-md border border-border-default bg-bg-page px-11 text-sm font-medium text-text-primary transition-colors duration-instant hover:bg-bg-strong disabled:cursor-not-allowed disabled:opacity-50 sm:flex-initial"
        >
          <span>Next</span>
          <ChevronRight className="h-[16px] w-[16px]" aria-hidden="true" />
        </button>
      </div>
    </nav>
  );
}
