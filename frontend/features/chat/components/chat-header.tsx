"use client";

import { Globe, Package, PackageCheck } from "lucide-react";
import {
  CUSTOMER_CHAT_LOCALES,
  SUPPORTED_CHAT_LANGUAGES,
} from "../locales";
import type {
  ChatLanguageCode,
  CustomerChatLocaleCopy,
  CustomerShipmentSummary,
} from "../types";

interface ChatHeaderProps {
  locale: CustomerChatLocaleCopy;
  selectedLanguage: ChatLanguageCode;
  onLanguageChange: (language: ChatLanguageCode) => void;
  shipment?: CustomerShipmentSummary | null;
}

export function ChatHeader({
  locale,
  selectedLanguage,
  onLanguageChange,
  shipment,
}: ChatHeaderProps) {
  return (
    <header className="border-b border-border-subtle bg-bg-card px-9 py-8 sm:px-12 sm:py-10">
      <div className="flex flex-col gap-7">
        <div className="flex flex-wrap items-center justify-between gap-6">
          <div className="flex items-center gap-5">
            <span className="inline-flex h-15 w-15 shrink-0 items-center justify-center rounded-md bg-bg-dark text-mint">
              <PackageCheck aria-hidden="true" className="h-11 w-11" />
            </span>
            <div className="min-w-0">
              <h1 className="text-lg font-bold tracking-tight text-text-primary sm:text-xl">
                ParcelResQ
              </h1>
              <p className="text-xs text-text-secondary">
                {locale.brandSubtitle}
              </p>
            </div>
          </div>

          <div
            role="group"
            aria-label={locale.languageSelectorLabel}
            className="flex flex-wrap items-center gap-3"
          >
            <span className="sr-only">{locale.languageSelectorLabel}</span>
            <Globe
              aria-hidden="true"
              className="mr-1 hidden h-8 w-8 text-text-tertiary sm:inline-block"
            />
            {SUPPORTED_CHAT_LANGUAGES.map((code) => {
              const langLocale = CUSTOMER_CHAT_LOCALES[code];
              const isSelected = code === selectedLanguage;

              return (
                <button
                  key={code}
                  type="button"
                  lang={code === "hinglish" ? "en-IN" : code}
                  aria-pressed={isSelected}
                  onClick={() => onLanguageChange(code)}
                  className={`inline-flex min-h-[44px] items-center rounded-pill border px-7 py-2 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-focus ${
                    isSelected
                      ? "border-text-accent/35 bg-mint/45 text-text-accent"
                      : "border-border-default bg-bg-page text-text-secondary hover:bg-bg-chip hover:text-text-primary"
                  }`}
                >
                  {langLocale.nativeLabel}
                </button>
              );
            })}
          </div>
        </div>

        <section
          aria-label={locale.shipmentContextHeading}
          className="rounded-md border border-border-subtle bg-bg-page px-8 py-6"
        >
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div className="flex items-center gap-4 text-xs font-semibold text-text-primary">
              <Package aria-hidden="true" className="h-8 w-8 text-text-accent" />
              <span>{locale.shipmentContextHeading}</span>
            </div>

            {shipment ? (
              <span className="font-mono text-xs font-semibold text-text-primary">
                {shipment.referenceCode}
              </span>
            ) : (
              <span className="text-xs text-text-secondary">
                {locale.shipmentNotLinkedLabel}
              </span>
            )}
          </div>

          {shipment ? (
            <div className="mt-4 flex flex-wrap gap-x-9 gap-y-2 text-xs text-text-secondary">
              <span>{shipment.deliverySummary}</span>
              <span>{shipment.paymentSummary}</span>
              <span>{shipment.cityAndPincode}</span>
            </div>
          ) : null}
        </section>
      </div>
    </header>
  );
}
