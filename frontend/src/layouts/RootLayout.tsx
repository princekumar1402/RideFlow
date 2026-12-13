import { useState } from "react";
import { Menu, ShieldCheck, X } from "lucide-react";
import { NavLink, Outlet } from "react-router-dom";
import { cn } from "@/lib/utils";

const navItems = [{ to: "/health", label: "Foundation Health" }];

export function RootLayout() {
  const [drawerOpen, setDrawerOpen] = useState(false);

  return (
    <div className="min-h-screen bg-background text-foreground">
      {/* Mobile drawer backdrop */}
      {drawerOpen && (
        <button
          type="button"
          aria-label="Close navigation menu"
          className="fixed inset-0 z-30 bg-foreground/30 lg:hidden"
          onClick={() => setDrawerOpen(false)}
        />
      )}

      {/* Persistent 256px sidebar on desktop, slide-over drawer on mobile/tablet */}
      <aside
        className={cn(
          "fixed inset-y-0 left-0 z-40 flex w-64 flex-col border-r border-border bg-surface transition-transform duration-enter ease-enter lg:translate-x-0",
          drawerOpen ? "translate-x-0" : "-translate-x-full"
        )}
      >
        <div className="flex h-16 items-center justify-between border-b border-border px-gutter-lg">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded bg-primary text-primary-foreground">
              <ShieldCheck className="h-4 w-4" />
            </div>
            <span className="text-title-md text-foreground">RideFlow</span>
          </div>
          <button
            type="button"
            aria-label="Close sidebar"
            className="rounded p-1 text-secondary-text hover:bg-surface-subtle lg:hidden"
            onClick={() => setDrawerOpen(false)}
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <nav className="flex-1 space-y-1 p-gutter-md" aria-label="Primary">
          {navItems.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end
              onClick={() => setDrawerOpen(false)}
              className={({ isActive }) =>
                cn(
                  "flex items-center rounded px-3 py-2 text-label-lg transition-colors duration-state",
                  isActive
                    ? "bg-primary-container text-primary-on-container"
                    : "text-surface-on-subtle hover:bg-surface-subtle"
                )
              }
            >
              {item.label}
            </NavLink>
          ))}
        </nav>

        <div className="border-t border-border p-gutter-md text-label-sm text-secondary-text">
          Milestone 12.1B Foundation
        </div>
      </aside>

      {/* Main area */}
      <div className="lg:pl-64">
        <header className="sticky top-0 z-20 flex h-16 items-center justify-between border-b border-border bg-surface px-gutter-lg">
          <div className="flex items-center gap-3">
            <button
              type="button"
              aria-label="Open navigation menu"
              className="rounded p-1.5 text-surface-on-subtle hover:bg-surface-subtle lg:hidden"
              onClick={() => setDrawerOpen(true)}
            >
              <Menu className="h-5 w-5" />
            </button>
            <span className="text-body-sm text-secondary-text">
              RideFlow Operations Shell
            </span>
          </div>
          <span className="rounded-full bg-surface-subtle px-3 py-1 font-mono text-mono-sm text-surface-on-subtle">
            v0.1.0
          </span>
        </header>

        <main className="mx-auto max-w-[1440px] p-gutter-lg xl:p-gutter-xl">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
