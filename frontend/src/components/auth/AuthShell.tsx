import type { PropsWithChildren, ReactNode } from "react";
import {
  ArrowLeft,
  Car,
  CheckCircle2,
  MapPin,
  ShieldCheck,
  Wallet,
} from "lucide-react";
import { Link } from "react-router-dom";
import { cn } from "@/lib/utils";

export type AuthShellVariant = "passenger" | "driver" | "admin";

interface AuthShellProps extends PropsWithChildren {
  title: string;
  subtitle: string;
  badge?: string;
  maxWidth?: "md" | "lg";
  variant?: AuthShellVariant;
  headerExtra?: ReactNode;
}

const PANEL_COPY: Record<
  AuthShellVariant,
  {
    eyebrow: string;
    heading: string;
    description: string;
    points: ReadonlyArray<{ icon: typeof ShieldCheck; label: string }>;
    showHeroPhoto: boolean;
  }
> = {
  passenger: {
    eyebrow: "RideFlow Mobility",
    heading: "Your Ride, Your Way.",
    description:
      "Fast, reliable, and transparent rides across your city with real-time tracking from pickup to drop-off.",
    points: [
      { icon: CheckCircle2, label: "Upfront INR fare estimates before booking" },
      { icon: MapPin, label: "Live GPS driver tracking on vector maps" },
      { icon: ShieldCheck, label: "KYC-verified drivers and protected trip chat" },
    ],
    showHeroPhoto: true,
  },
  driver: {
    eyebrow: "Driver Partner",
    heading: "Drive with RideFlow.",
    description:
      "Complete rides on your schedule, track every trip earning transparently, and request verified payouts.",
    points: [
      { icon: Wallet, label: "Ride-wise earnings & immutable ledger" },
      { icon: MapPin, label: "Real-time dispatch offers & trip navigation" },
      { icon: ShieldCheck, label: "Fast KYC onboarding & verified payouts" },
    ],
    showHeroPhoto: true,
  },
  admin: {
    eyebrow: "Operations Console",
    heading: "RideFlow Admin",
    description:
      "Restricted management workspace for driver onboarding, fleet verification, dispatch oversight, settlements, and audit logs.",
    points: [
      { icon: ShieldCheck, label: "Role-gated access protected by JWT RBAC" },
      { icon: CheckCircle2, label: "Reconciliation & immutable audit trails" },
      { icon: Wallet, label: "Controlled settlement batches & payouts" },
    ],
    showHeroPhoto: false,
  },
};

export function AuthShell({
  title,
  subtitle,
  badge,
  maxWidth = "md",
  variant = "passenger",
  headerExtra,
  children,
}: AuthShellProps) {
  const panel = PANEL_COPY[variant];
  const isAdmin = variant === "admin";

  return (
    <div className="flex min-h-screen flex-col bg-[#F3F4F6] text-[#111827]">
      {/* Top minimal navigation bar */}
      <header className="w-full border-b border-neutral-200 bg-white/95 backdrop-blur">
        <div className="mx-auto flex h-16 max-w-6xl items-center justify-between px-4 sm:px-6 lg:px-8">
          <Link
            to="/"
            className="inline-flex items-center gap-2.5 rounded-lg focus:outline-none focus-visible:ring-2 focus-visible:ring-[#111827] focus-visible:ring-offset-2"
            aria-label="RideFlow home"
          >
            <span
              className={cn(
                "inline-flex h-9 w-9 items-center justify-center rounded-xl shadow-sm",
                isAdmin
                  ? "bg-[#111827] text-[#FACC15]"
                  : "bg-[#FACC15] text-[#111827]"
              )}
            >
              <Car className="h-5 w-5" aria-hidden="true" />
            </span>
            <span className="text-xl font-bold tracking-tight text-[#111827]">
              Ride<span className="text-[#CA8A04]">Flow</span>
            </span>
            {badge ? (
              <span className="inline-flex shrink-0 items-center whitespace-nowrap rounded-full bg-[#111827] px-2.5 py-0.5 text-[11px] font-semibold uppercase tracking-wide text-[#FACC15]">
                {badge}
              </span>
            ) : null}
          </Link>

          <Link
            to="/"
            className="inline-flex items-center gap-1.5 rounded-full px-3.5 py-2 text-sm font-semibold text-neutral-700 transition-colors hover:bg-neutral-100 hover:text-[#111827]"
          >
            <ArrowLeft className="h-4 w-4" aria-hidden="true" />
            <span>Back to home</span>
          </Link>
        </div>
      </header>

      {/* Main split container */}
      <main className="flex flex-1 items-center justify-center px-4 py-8 sm:px-6 sm:py-12 lg:px-8">
        <div
          className={cn(
            "grid w-full overflow-hidden rounded-3xl border border-neutral-200 bg-white shadow-xl lg:grid-cols-12",
            maxWidth === "lg" ? "max-w-5xl" : "max-w-4xl"
          )}
        >
          {/* Left obsidian brand panel (desktop / laptop) */}
          <aside className="hidden flex-col justify-between bg-[#111827] p-8 text-white lg:col-span-5 lg:flex xl:p-10">
            <div className="space-y-5">
              <span className="inline-flex items-center gap-2 rounded-full bg-white/10 px-3 py-1 text-xs font-semibold uppercase tracking-wider text-[#FACC15]">
                <span
                  className="h-1.5 w-1.5 rounded-full bg-[#FACC15]"
                  aria-hidden="true"
                />
                {panel.eyebrow}
              </span>

              <div className="space-y-2.5">
                <h2 className="text-3xl font-extrabold leading-tight tracking-tight text-white">
                  {panel.heading}
                </h2>
                <div
                  aria-hidden="true"
                  className="h-1 w-12 rounded-full bg-[#FACC15]"
                />
                <p className="pt-1 text-sm leading-6 text-neutral-300">
                  {panel.description}
                </p>
              </div>

              {panel.showHeroPhoto ? (
                <div className="overflow-hidden rounded-2xl border border-white/10 bg-neutral-900">
                  <img
                    src="/images/landing/hero-ride.jpg"
                    alt="RideFlow bike taxi, auto-rickshaw, and passenger cab"
                    className="aspect-[4/3] w-full object-cover"
                    loading="eager"
                    decoding="sync"
                  />
                </div>
              ) : (
                <div className="rounded-2xl border border-white/10 bg-white/5 p-5">
                  <div className="flex items-center gap-3">
                    <span className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-[#FACC15] text-[#111827]">
                      <ShieldCheck className="h-6 w-6" aria-hidden="true" />
                    </span>
                    <div>
                      <p className="text-sm font-bold text-white">
                        Security Notice
                      </p>
                      <p className="text-xs text-neutral-400">
                        Authorized RideFlow administrators only. All privileged
                        actions are recorded in the audit log.
                      </p>
                    </div>
                  </div>
                </div>
              )}
            </div>

            <ul className="mt-8 space-y-3 border-t border-white/10 pt-6">
              {panel.points.map(({ icon: Icon, label }) => (
                <li
                  key={label}
                  className="flex items-center gap-2.5 text-xs font-medium text-neutral-300"
                >
                  <Icon
                    className="h-4 w-4 shrink-0 text-[#FACC15]"
                    aria-hidden="true"
                  />
                  <span>{label}</span>
                </li>
              ))}
            </ul>
          </aside>

          {/* Right white form panel */}
          <section className="flex flex-col justify-center gap-5 p-6 sm:p-9 lg:col-span-7 xl:p-11">
            <div className="space-y-1.5">
              <div className="flex items-center justify-between gap-2">
                <h1 className="text-2xl font-extrabold tracking-tight text-[#111827] sm:text-3xl">
                  {title}
                </h1>
                {headerExtra}
              </div>
              <div
                aria-hidden="true"
                className="h-1 w-10 rounded-full bg-[#FACC15]"
              />
              <p className="pt-1 text-sm leading-6 text-neutral-600">
                {subtitle}
              </p>
            </div>

            {children}
          </section>
        </div>
      </main>
    </div>
  );
}
