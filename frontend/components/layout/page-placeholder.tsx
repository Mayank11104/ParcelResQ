interface PagePlaceholderProps {
  section: string;
  title: string;
  description: string;
}

export function PagePlaceholder({
  section,
  title,
  description,
}: PagePlaceholderProps) {
  return (
    <section className="rounded-lg border border-border-subtle bg-bg-card p-11 sm:p-14">
      <div className="flex flex-col items-start gap-6">
        <span className="inline-flex items-center rounded-pill bg-bg-chip px-9 py-3 text-xs font-medium text-text-accent">
          {section}
        </span>

        <div className="space-y-4">
          <h2 className="text-3xl font-semibold tracking-tight text-text-primary sm:text-4xl">
            {title}
          </h2>
          <p className="max-w-[65ch] text-md leading-body text-text-secondary sm:text-base">
            {description}
          </p>
        </div>

        <div className="mt-4 flex w-full flex-wrap items-center justify-between gap-6 border-t border-border-subtle pt-11 text-sm text-text-secondary">
          <span>
            This workspace section is not yet enabled. Tools and reports here will appear in an upcoming update.
          </span>
        </div>
      </div>
    </section>
  );
}
