import type { PropsWithChildren, ReactNode } from "react";
import { Car } from "lucide-react";
import { cn } from "@/lib/utils";

interface AuthShellProps extends PropsWithChildren {
  title: string;
  subtitle: string;
  badge?: string;
  maxWidth?: "md" | "lg";
  headerExtra?: ReactNode;
}

export function AuthShell({
  title,
  subtitle,
  badge,
  maxWidth = "md",
  children,
}: AuthShellProps) {
  return (
    <main className="flex min-h-screen flex-col items-center justify-center bg-background p-gutter-md lg:p-gutter-xl">
      <div
        className={cn(
          "flex w-full flex-col gap-gutter-lg",
          maxWidth === "lg" ? "max-w-lg" : "max-w-md"
        )}
      >
        <div className="flex flex-col items-center gap-gutter-sm text-center">
          <div className="inline-flex items-center gap-2.5">
            <span className="inline-flex h-10 w-10 items-center justify-center rounded bg-primary text-primary-foreground">
              <Car className="h-6 w-6" aria-hidden="true" />
            </span>
            <span className="text-headline-md tracking-tight text-foreground">
              RideFlow
            </span>
            {badge ? (
              <span className="inline-flex shrink-0 items-center whitespace-nowrap rounded-full border border-border bg-surface-subtle px-2 py-0.5 text-label-sm text-surface-on-subtle">
                {badge}
              </span>
            ) : null}
          </div>
          <h1 className="mt-gutter-xs text-headline-lg text-foreground">
            {title}
          </h1>
          <p className="text-pretty text-body-md text-secondary-text">
            {subtitle}
          </p>
        </div>

        <section className="flex flex-col gap-gutter-md rounded-md border border-border bg-surface p-gutter-lg shadow-card lg:p-gutter-xl">
          {children}
        </section>
      </div>
    </main>
  );
}
