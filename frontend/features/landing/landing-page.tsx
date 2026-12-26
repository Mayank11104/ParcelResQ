import Link from "next/link";
import {
  Activity,
  ArrowRight,
  BarChart3,
  CheckCircle2,
  ClipboardCheck,
  Clock,
  Lock,
  MapPinOff,
  MessageSquareText,
  PackageCheck,
  PackageX,
  PhoneOff,
  RefreshCw,
  ShieldCheck,
  UserCheck,
  Wallet,
} from "lucide-react";
import { HeroProductPreview } from "@/features/landing/hero-product-preview";
import { LandingNavbar } from "@/features/landing/landing-navbar";

const PROBLEM_ITEMS = [
  {
    icon: PhoneOff,
    title: "Customers unreachable at doorstep",
    description:
      "Calls go unanswered during delivery hours, leaving shipments stuck without customer confirmation.",
  },
  {
    icon: MapPinOff,
    title: "Incomplete address details",
    description:
      "Missing flat numbers, unclear landmarks, or mismatched pincodes stall repeated doorstep attempts.",
  },
  {
    icon: Wallet,
    title: "Cash on Delivery not ready",
    description:
      "Doorstep cash unavailability creates avoidable delivery failures that require rescheduling or prepaid alternatives.",
  },
  {
    icon: Clock,
    title: "Manual operations follow-up",
    description:
      "Delivery coordinators spend valuable hours chasing updates across spreadsheets and partner tools.",
  },
  {
    icon: PackageX,
    title: "Escalation into Return to Origin (RTO)",
    description:
      "Without timely resolution and structured tracking, unresolved failed deliveries return to the warehouse.",
  },
] as const;

const SOLUTION_PILLARS = [
  {
    badge: "Visibility",
    toneClass: "bg-butter/80 text-text-primary",
    icon: ClipboardCheck,
    title: "Delivery issue visibility",
    description:
      "Consolidate failed delivery cases, courier remarks, reason breakdowns, and masked parcel details in one shared console.",
  },
  {
    badge: "Communication",
    toneClass: "bg-lilac/40 text-text-primary",
    icon: MessageSquareText,
    title: "Structured customer conversations",
    description:
      "Designed for multilingual customer recovery across English, Hindi, Hinglish, and Tamil with clean escalation to staff.",
  },
  {
    badge: "Validation",
    toneClass: "bg-mint/50 text-text-accent",
    icon: RefreshCw,
    title: "Controlled recovery actions",
    description:
      "Verify delivery date windows, required address fields, payment transitions, and opt-out rules before writing updates.",
  },
  {
    badge: "Oversight",
    toneClass: "bg-bg-chip text-text-accent",
    icon: Activity,
    title: "Operational monitoring",
    description:
      "Track whether recovery updates were confirmed, failed, or await verification without guessing partner state.",
  },
] as const;

const WORKFLOW_STEPS = [
  {
    step: "01",
    title: "Detect",
    subtitle: "Identify a failed delivery",
    description:
      "Sync failed delivery records and surface open cases by reason, attempt count, and payment type.",
  },
  {
    step: "02",
    title: "Understand",
    subtitle: "Collect customer intent and details",
    description:
      "Structured multilingual conversation flows are designed to capture preferred slots, landmarks, or payment preferences.",
  },
  {
    step: "03",
    title: "Recover",
    subtitle: "Validate and perform recovery actions",
    description:
      "Enforce deterministic checks on serviceability, valid date slots, and suppression rules before executing updates.",
  },
  {
    step: "04",
    title: "Track",
    subtitle: "Monitor confirmation and outcomes",
    description:
      "Keep reliable recovery tracking across confirmed partner responses, pending checks, and human handoffs.",
  },
] as const;

const PRODUCT_FEATURES = [
  {
    icon: PackageX,
    availability: "Available in Ops Console",
    availabilityClass: "bg-mint/45 text-text-accent",
    title: "Delivery Issues Management",
    description:
      "Search cases by AWB number, filter by failure reason and language, and review masked parcel details cleanly.",
  },
  {
    icon: MessageSquareText,
    availability: "Workspace Ready · Messaging Next",
    availabilityClass: "bg-butter/80 text-text-primary",
    title: "Conversation Workspace",
    description:
      "Dedicated inbox layout, internal-only operator notes, and customer chat interfaces built for multilingual recovery.",
  },
  {
    icon: RefreshCw,
    availability: "Workflow Direction",
    availabilityClass: "bg-bg-chip text-text-secondary",
    title: "Recovery Management",
    description:
      "Intelligent delivery recovery workflows covering reattempt scheduling, address completion, prepaid requests, opt-out, and RTO.",
  },
  {
    icon: UserCheck,
    availability: "Platform Direction",
    availabilityClass: "bg-lilac/40 text-text-primary",
    title: "Human Takeover",
    description:
      "Human-supervised automation where operators can step into edge cases and pause automated replies when needed.",
  },
  {
    icon: Activity,
    availability: "Available in Ops Console",
    availabilityClass: "bg-mint/45 text-text-accent",
    title: "Delivery Operations Monitoring",
    description:
      "Live operational summary tracking open cases, confirmed updates, failed attempts, and items awaiting verification.",
  },
  {
    icon: BarChart3,
    availability: "Planned Expansion",
    availabilityClass: "bg-bg-chip text-text-secondary",
    title: "Recovery Analytics",
    description:
      "Operational breakdowns designed to track failure trends, response handling, and Return to Origin reduction over time.",
  },
] as const;

const TRUST_SAFEGUARDS = [
  {
    title: "Tenant-aware access",
    description:
      "Every workspace request and database query scopes shipment, case, and conversation visibility strictly to the authorized tenant.",
  },
  {
    title: "Controlled delivery operations",
    description:
      "Deterministic validation rules check slot dates, Sunday exclusions, address completeness, and pincode serviceability prior to action.",
  },
  {
    title: "Human intervention",
    description:
      "Operations staff maintain visibility and can pause automation whenever a parcel requires manual judgment.",
  },
  {
    title: "Customer opt-out handling",
    description:
      "Suppression tracking ensures STOP requests are respected consistently across future recovery actions.",
  },
  {
    title: "Recovery operation tracking",
    description:
      "Every write operation records confirmed success, failure, or awaiting verification explicitly without synthetic completion states.",
  },
  {
    title: "Privacy-conscious customer data handling",
    description:
      "Customer names, contact numbers, and street lines remain masked across routine operational views.",
  },
] as const;

export function LandingPage() {
  return (
    <div className="min-h-screen w-full overflow-x-clip bg-bg-page text-text-primary">
      <a
        href="#landing-main"
        className="sr-only focus:not-sr-only focus:fixed focus:left-9 focus:top-9 focus:z-50 focus:rounded-md focus:border focus:border-border-focus focus:bg-bg-card focus:px-11 focus:py-6 focus:text-sm focus:font-semibold focus:text-text-primary focus:shadow-panel"
      >
        Skip to main content
      </a>

      <LandingNavbar />

      <main id="landing-main" tabIndex={-1} className="outline-none">
        {/* Hero Section */}
        <section
          id="product"
          aria-labelledby="hero-heading"
          className="border-b border-border-subtle bg-bg-page py-15 sm:py-18 lg:py-19"
        >
          <div className="mx-auto grid w-full max-w-[1280px] grid-cols-1 items-center gap-14 px-9 sm:px-14 lg:grid-cols-12 lg:gap-15">
            <div className="min-w-0 space-y-10 lg:col-span-6">
              <div className="inline-flex items-center rounded-pill border border-border-default bg-bg-chip px-9 py-3 text-xs font-semibold text-text-accent">
                Save Parcels. Reduce RTO. Restore Trust.
              </div>

              <div className="space-y-8">
                <h1
                  id="hero-heading"
                  className="text-display font-bold tracking-tight text-text-primary sm:text-[42px] lg:text-hero"
                >
                  Every failed delivery deserves a second chance.
                </h1>
                <p className="max-w-[56ch] text-base leading-body text-text-secondary sm:text-[16px]">
                  Turn failed delivery attempts into recovery opportunities. ParcelResQ brings customer communication, delivery operations, and recovery workflows into one intelligent workspace.
                </p>
              </div>

              <div className="flex flex-wrap items-center gap-5 pt-2">
                <a
                  href="#how-it-works"
                  className="inline-flex min-h-[44px] items-center justify-center gap-4 rounded-md bg-bg-dark px-12 py-6 text-base font-semibold text-text-inverse transition-colors duration-instant hover:bg-text-accent"
                >
                  <span>Explore the platform</span>
                  <ArrowRight className="h-[16px] w-[16px]" aria-hidden="true" />
                </a>
                <Link
                  href="/login"
                  className="inline-flex min-h-[44px] items-center justify-center rounded-md border border-border-default bg-bg-card px-12 py-6 text-base font-semibold text-text-primary transition-colors duration-instant hover:bg-bg-strong"
                >
                  Operator sign in
                </Link>
              </div>
            </div>

            <div className="min-w-0 lg:col-span-6">
              <HeroProductPreview />
            </div>
          </div>
        </section>

        {/* Problem Section */}
        <section
          aria-labelledby="problem-heading"
          className="border-b border-border-subtle bg-bg-panel/60 py-16 sm:py-18"
        >
          <div className="mx-auto w-full max-w-[1280px] px-9 sm:px-14">
            <div className="max-w-[68ch] space-y-5">
              <span className="text-xs font-semibold tracking-wider text-text-accent uppercase">
                Operational Challenge
              </span>
              <h2
                id="problem-heading"
                className="text-4xl font-semibold tracking-tight text-text-primary sm:text-display"
              >
                Failed deliveries cost more than the shipment.
              </h2>
              <p className="text-base leading-body text-text-secondary">
                When doorstep attempts miss the customer, operations teams inherit repetitive manual follow-ups while shipments remain exposed to Return to Origin.
              </p>
            </div>

            <div className="mt-13 grid grid-cols-1 gap-8 sm:grid-cols-2 lg:grid-cols-5">
              {PROBLEM_ITEMS.map((item) => {
                const Icon = item.icon;
                return (
                  <article
                    key={item.title}
                    className="flex min-w-0 flex-col gap-6 rounded-lg border border-border-subtle bg-bg-card p-10"
                  >
                    <span className="inline-flex h-[36px] w-[36px] items-center justify-center rounded-md bg-coral/25 text-text-primary">
                      <Icon className="h-[18px] w-[18px]" aria-hidden="true" />
                    </span>
                    <div className="space-y-3">
                      <h3 className="text-xl font-semibold text-text-primary">
                        {item.title}
                      </h3>
                      <p className="text-md leading-body text-text-secondary">
                        {item.description}
                      </p>
                    </div>
                  </article>
                );
              })}
            </div>
          </div>
        </section>

        {/* Solution Section */}
        <section
          aria-labelledby="solution-heading"
          className="border-b border-border-subtle bg-bg-page py-16 sm:py-18"
        >
          <div className="mx-auto w-full max-w-[1280px] px-9 sm:px-14">
            <div className="max-w-[68ch] space-y-5">
              <span className="text-xs font-semibold tracking-wider text-text-accent uppercase">
                Platform Architecture
              </span>
              <h2
                id="solution-heading"
                className="text-4xl font-semibold tracking-tight text-text-primary sm:text-display"
              >
                One workspace for delivery recovery.
              </h2>
              <p className="text-base leading-body text-text-secondary">
                Connect delivery operations, rule-checked recovery workflows, and human supervision without forcing coordinators across fragmented tools.
              </p>
            </div>

            <div className="mt-13 grid grid-cols-1 gap-9 md:grid-cols-2">
              {SOLUTION_PILLARS.map((pillar) => {
                const Icon = pillar.icon;
                return (
                  <article
                    key={pillar.title}
                    className="flex min-w-0 flex-col gap-6 rounded-lg border border-border-subtle bg-bg-card p-12 sm:p-14"
                  >
                    <div className="flex items-center justify-between gap-4">
                      <span className="inline-flex h-[40px] w-[40px] items-center justify-center rounded-md bg-bg-panel text-text-accent">
                        <Icon className="h-[20px] w-[20px]" aria-hidden="true" />
                      </span>
                      <span
                        className={`rounded-pill px-7 py-2 text-xs font-medium ${pillar.toneClass}`}
                      >
                        {pillar.badge}
                      </span>
                    </div>
                    <div className="space-y-4">
                      <h3 className="text-3xl font-semibold text-text-primary">
                        {pillar.title}
                      </h3>
                      <p className="text-base leading-body text-text-secondary">
                        {pillar.description}
                      </p>
                    </div>
                  </article>
                );
              })}
            </div>
          </div>
        </section>

        {/* How It Works */}
        <section
          id="how-it-works"
          aria-labelledby="how-it-works-heading"
          className="border-b border-border-subtle bg-bg-panel/60 py-16 sm:py-18"
        >
          <div className="mx-auto w-full max-w-[1280px] px-9 sm:px-14">
            <div className="max-w-[68ch] space-y-5">
              <span className="text-xs font-semibold tracking-wider text-text-accent uppercase">
                How It Works
              </span>
              <h2
                id="how-it-works-heading"
                className="text-4xl font-semibold tracking-tight text-text-primary sm:text-display"
              >
                From missed attempt to verified recovery outcome.
              </h2>
              <p className="text-base leading-body text-text-secondary">
                ParcelResQ connects delivery-partner syncing, planned multilingual recovery workflows, validation rules, and operational oversight into four clear stages.
              </p>
            </div>

            <ol className="relative mt-13 grid grid-cols-1 gap-8 md:grid-cols-2 lg:grid-cols-4">
              {WORKFLOW_STEPS.map((item, idx) => (
                <li
                  key={item.step}
                  className="relative flex min-w-0 flex-col gap-5 rounded-lg border border-border-default bg-bg-card p-11"
                >
                  <div className="flex items-center justify-between gap-4">
                    <span className="inline-flex h-[32px] items-center rounded-pill bg-bg-dark px-7 text-xs font-semibold text-mint">
                      Step {item.step}
                    </span>
                    {idx < WORKFLOW_STEPS.length - 1 ? (
                      <ArrowRight
                        className="hidden h-[16px] w-[16px] text-text-tertiary lg:inline-block"
                        aria-hidden="true"
                      />
                    ) : null}
                  </div>
                  <div className="space-y-3">
                    <h3 className="text-3xl font-semibold text-text-primary">
                      {item.title}
                    </h3>
                    <p className="text-sm font-semibold text-text-accent">
                      {item.subtitle}
                    </p>
                    <p className="text-md leading-body text-text-secondary">
                      {item.description}
                    </p>
                  </div>
                </li>
              ))}
            </ol>
          </div>
        </section>

        {/* Product Features */}
        <section
          id="features"
          aria-labelledby="features-heading"
          className="border-b border-border-subtle bg-bg-page py-16 sm:py-18"
        >
          <div className="mx-auto w-full max-w-[1280px] px-9 sm:px-14">
            <div className="max-w-[68ch] space-y-5">
              <span className="text-xs font-semibold tracking-wider text-text-accent uppercase">
                Capabilities
              </span>
              <h2
                id="features-heading"
                className="text-4xl font-semibold tracking-tight text-text-primary sm:text-display"
              >
                Built for connected delivery operations.
              </h2>
              <p className="text-base leading-body text-text-secondary">
                Operational visibility and Delivery Issues tracking are active in the console today, alongside the platform workspace built for upcoming messaging and automated recovery.
              </p>
            </div>

            <div className="mt-13 grid grid-cols-1 gap-8 md:grid-cols-2 lg:grid-cols-3">
              {PRODUCT_FEATURES.map((feature) => {
                const Icon = feature.icon;
                return (
                  <article
                    key={feature.title}
                    className="flex min-w-0 flex-col gap-6 rounded-lg border border-border-subtle bg-bg-card p-11 sm:p-13"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-4">
                      <span className="inline-flex h-[36px] w-[36px] items-center justify-center rounded-md bg-bg-panel text-text-accent">
                        <Icon className="h-[18px] w-[18px]" aria-hidden="true" />
                      </span>
                      <span
                        className={`rounded-pill px-6 py-2 text-[11px] font-medium ${feature.availabilityClass}`}
                      >
                        {feature.availability}
                      </span>
                    </div>
                    <div className="space-y-3">
                      <h3 className="text-2xl font-semibold text-text-primary">
                        {feature.title}
                      </h3>
                      <p className="text-md leading-body text-text-secondary">
                        {feature.description}
                      </p>
                    </div>
                  </article>
                );
              })}
            </div>
          </div>
        </section>

        {/* Trust and Safety Section */}
        <section
          id="trust"
          aria-labelledby="trust-heading"
          className="border-b border-border-subtle bg-bg-panel/60 py-16 sm:py-18"
        >
          <div className="mx-auto w-full max-w-[1280px] px-9 sm:px-14">
            <div className="flex flex-col gap-6 lg:flex-row lg:items-end lg:justify-between">
              <div className="max-w-[68ch] space-y-5">
                <span className="inline-flex items-center gap-4 text-xs font-semibold tracking-wider text-text-accent uppercase">
                  <ShieldCheck className="h-[15px] w-[15px]" aria-hidden="true" />
                  <span>About &amp; Operational Safeguards</span>
                </span>
                <h2
                  id="trust-heading"
                  className="text-4xl font-semibold tracking-tight text-text-primary sm:text-display"
                >
                  Automation with operational control.
                </h2>
                <p className="text-base leading-body text-text-secondary">
                  Designed so operations teams never lose visibility over tenant boundaries, partner mutations, or customer communication preferences.
                </p>
              </div>
              <span className="inline-flex items-center gap-3 self-start rounded-pill border border-border-default bg-bg-card px-8 py-3 text-xs font-medium text-text-accent">
                <Lock className="h-[14px] w-[14px]" aria-hidden="true" />
                <span>Human-supervised workflow design</span>
              </span>
            </div>

            <div className="mt-13 grid grid-cols-1 gap-8 md:grid-cols-2 lg:grid-cols-3">
              {TRUST_SAFEGUARDS.map((item) => (
                <article
                  key={item.title}
                  className="flex min-w-0 items-start gap-5 rounded-lg border border-border-subtle bg-bg-card p-11"
                >
                  <CheckCircle2
                    className="mt-1 h-[18px] w-[18px] shrink-0 text-text-accent"
                    aria-hidden="true"
                  />
                  <div className="min-w-0 space-y-2">
                    <h3 className="text-xl font-semibold text-text-primary">
                      {item.title}
                    </h3>
                    <p className="text-md leading-body text-text-secondary">
                      {item.description}
                    </p>
                  </div>
                </article>
              ))}
            </div>
          </div>
        </section>

        {/* Final CTA Section */}
        <section
          aria-labelledby="final-cta-heading"
          className="bg-bg-page py-16 sm:py-18"
        >
          <div className="mx-auto w-full max-w-[1280px] px-9 sm:px-14">
            <div className="flex flex-col items-start justify-between gap-10 rounded-2xl border border-border-strong/20 bg-bg-dark p-13 text-text-inverse sm:p-16 lg:flex-row lg:items-center">
              <div className="max-w-[58ch] space-y-4">
                <p className="text-xs font-semibold tracking-wider text-mint uppercase">
                  Save Parcels. Reduce RTO. Restore Trust.
                </p>
                <h2
                  id="final-cta-heading"
                  className="text-4xl font-semibold tracking-tight text-text-inverse sm:text-display"
                >
                  Make every delivery attempt count.
                </h2>
                <p className="text-base leading-body text-text-accent-soft">
                  Sign in with your operator account to inspect failed delivery cases, review operational summaries, and monitor recovery readiness.
                </p>
              </div>

              <Link
                href="/login"
                className="inline-flex min-h-[44px] shrink-0 items-center justify-center gap-4 rounded-md bg-mint px-13 py-6 text-base font-semibold text-text-primary transition-opacity duration-instant hover:opacity-90"
              >
                <span>Enter your workspace</span>
                <ArrowRight className="h-[16px] w-[16px]" aria-hidden="true" />
              </Link>
            </div>
          </div>
        </section>
      </main>

      {/* Footer */}
      <footer className="border-t border-border-subtle bg-bg-panel/80 py-14">
        <div className="mx-auto flex w-full max-w-[1280px] flex-col gap-10 px-9 sm:px-14">
          <div className="flex flex-col justify-between gap-9 md:flex-row md:items-start">
            <div className="max-w-[44ch] space-y-4">
              <Link
                href="/"
                className="inline-flex min-h-[44px] items-center gap-4 rounded-md pr-3 text-lg font-bold text-text-primary"
              >
                <span className="inline-flex h-[28px] w-[28px] items-center justify-center rounded-md bg-bg-dark text-mint">
                  <PackageCheck className="h-[15px] w-[15px]" aria-hidden="true" />
                </span>
                <span>ParcelResQ</span>
              </Link>
              <p className="text-sm leading-body text-text-secondary">
                A delivery recovery and operations platform helping logistics teams reduce failed-delivery losses through structured workflows and human-supervised automation.
              </p>
            </div>

            <nav
              aria-label="Footer navigation"
              className="flex flex-wrap items-center gap-4 sm:gap-8"
            >
              <a
                href="#product"
                className="inline-flex min-h-[44px] items-center rounded-md px-4 text-sm font-medium text-text-secondary hover:text-text-primary"
              >
                Product
              </a>
              <a
                href="#how-it-works"
                className="inline-flex min-h-[44px] items-center rounded-md px-4 text-sm font-medium text-text-secondary hover:text-text-primary"
              >
                How it works
              </a>
              <a
                href="#features"
                className="inline-flex min-h-[44px] items-center rounded-md px-4 text-sm font-medium text-text-secondary hover:text-text-primary"
              >
                Features
              </a>
              <a
                href="#trust"
                className="inline-flex min-h-[44px] items-center rounded-md px-4 text-sm font-medium text-text-secondary hover:text-text-primary"
              >
                About
              </a>
              <Link
                href="/login"
                className="inline-flex min-h-[44px] items-center rounded-md px-4 text-sm font-semibold text-text-accent hover:text-text-primary"
              >
                Sign in
              </Link>
            </nav>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-4 border-t border-border-default pt-8 text-xs text-text-secondary">
            <span>© 2026 ParcelResQ. All rights reserved.</span>
            <span>Save Parcels. Reduce RTO. Restore Trust.</span>
          </div>
        </div>
      </footer>
    </div>
  );
}
