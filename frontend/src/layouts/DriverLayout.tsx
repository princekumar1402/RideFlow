import { useState } from "react";
import {
  Bell,
  Car,
  CreditCard,
  LayoutDashboard,
  LogOut,
  Menu,
  Navigation,
  ReceiptText,
  ShieldCheck,
  ToggleLeft,
  User,
  X,
  Zap,
} from "lucide-react";
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "@/auth/AuthContext";
import { Badge } from "@/components/ui/badge";
import { useDriverProfileQuery, useDriverVehiclesQuery } from "@/hooks/driver";
import { useDriverActiveTripQuery } from "@/hooks/driver/useDriverTrips";
import {
  useNotificationWs,
  useUnreadNotificationCountQuery,
} from "@/hooks/passenger";
import { cn } from "@/lib/utils";

interface DriverNavItemConfig {
  label: string;
  to?: string;
  icon: React.ComponentType<{ className?: string; "aria-hidden"?: boolean }>;
}

function getDriverBreadcrumbLabel(pathname: string): string {
  if (pathname.startsWith("/driver/onboarding")) {
    return "Onboarding & Verification";
  }
  if (pathname.startsWith("/driver/vehicles")) {
    return "Vehicle Management";
  }
  if (pathname.startsWith("/driver/profile")) {
    return "Driver Profile";
  }
  if (pathname === "/driver/earnings" || pathname.startsWith("/driver/earnings/")) {
    return "Earnings & Ledger";
  }
  if (pathname === "/driver/payouts" || pathname.startsWith("/driver/payouts/")) {
    return "Payouts & Methods";
  }
  if (pathname.startsWith("/driver/notifications")) {
    return "Notifications";
  }
  if (pathname === "/driver/trips") {
    return "Trip History";
  }
  if (pathname.startsWith("/driver/trips/")) {
    return "Active Trip";
  }
  return "Dashboard";
}

function getUserInitials(nameOrEmail: string): string {
  const cleaned = nameOrEmail.trim();
  if (!cleaned) {
    return "D";
  }
  const parts = cleaned.split(/\s+/);
  if (parts.length >= 2) {
    return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
  }
  return cleaned.slice(0, 2).toUpperCase();
}

export function DriverLayout() {
  const { user, logout } = useAuth();
  const location = useLocation();
  const navigate = useNavigate();
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [signingOut, setSigningOut] = useState(false);

  const notificationWs = useNotificationWs({
    userId: user?.id,
    recipientRole: user?.role ?? "driver",
    enabled: Boolean(user),
  });
  const unreadPollInterval: number | false =
    notificationWs.connectionStatus === "connected" ? false : 30_000;

  const { data: profile } = useDriverProfileQuery(Boolean(user));
  const { data: vehiclesData } = useDriverVehiclesQuery(false, Boolean(profile));
  const { data: unreadData } = useUnreadNotificationCountQuery(
    Boolean(user),
    unreadPollInterval,
  );

  const { data: activeTrip } = useDriverActiveTripQuery(Boolean(user));
  const unreadCount = unreadData?.unread_count ?? 0;
  const displayName = profile?.full_name || user?.email || "Driver";
  const initials = getUserInitials(displayName);
  const primaryVehicle = vehiclesData?.items.find((v) => v.is_primary);
  const subtitle = primaryVehicle
    ? primaryVehicle.registration_number
    : user?.email ?? "";
  const breadcrumb = getDriverBreadcrumbLabel(location.pathname);

  const navItems: DriverNavItemConfig[] = [
    { label: "Dashboard", to: "/driver", icon: LayoutDashboard },
    { label: "Onboarding", to: "/driver/onboarding", icon: ShieldCheck },
    { label: "Vehicles", to: "/driver/vehicles", icon: Car },
    { label: "Availability", icon: ToggleLeft },
    { label: "Ride Offers", icon: Zap },
    {
      label: "Active Trip",
      to: activeTrip?.id ? `/driver/trips/${activeTrip.id}` : undefined,
      icon: Navigation,
    },
    { label: "Trip History", to: "/driver/trips", icon: Navigation },
    { label: "Earnings", to: "/driver/earnings", icon: ReceiptText },
    { label: "Payouts", to: "/driver/payouts", icon: CreditCard },
    { label: "Notifications", to: "/driver/notifications", icon: Bell },
    { label: "Profile", to: "/driver/profile", icon: User },
  ];

  const handleSignOut = async () => {
    setSigningOut(true);
    try {
      await logout();
      navigate("/login", { replace: true });
    } finally {
      setSigningOut(false);
    }
  };

  const renderSidebarContent = (isMobile: boolean) => (
    <>
      <div>
        <div className="flex h-16 items-center justify-between border-b border-border px-gutter-lg">
          <div className="flex items-center gap-2.5">
            <span className="inline-flex h-8 w-8 items-center justify-center rounded bg-primary text-primary-foreground">
              <Car className="h-[18px] w-[18px]" aria-hidden={true} />
            </span>
            <span className="text-title-md tracking-tight text-foreground">
              RideFlow
            </span>
          </div>
          <div className="flex items-center gap-2">
            <Badge variant="primary">Driver</Badge>
            {isMobile ? (
              <button
                type="button"
                aria-label="Close navigation menu"
                onClick={() => setDrawerOpen(false)}
                className="inline-flex h-8 w-8 items-center justify-center rounded text-secondary-text hover:bg-surface-subtle hover:text-foreground"
              >
                <X className="h-4 w-4" aria-hidden={true} />
              </button>
            ) : null}
          </div>
        </div>

        <nav
          aria-label={isMobile ? "Mobile driver navigation" : "Driver navigation"}
          className="flex flex-col gap-1 p-gutter-md"
        >
          {navItems.map((item) => {
            const Icon = item.icon;
            if (!item.to) {
              return (
                <span
                  key={item.label}
                  aria-disabled="true"
                  title="Coming in upcoming M12.4 phases"
                  className="flex cursor-not-allowed items-center justify-between rounded px-3 py-2 text-label-lg text-secondary-text/60"
                >
                  <span className="flex items-center gap-3">
                    <Icon className="h-5 w-5" aria-hidden={true} />
                    <span>{item.label}</span>
                  </span>
                </span>
              );
            }

            return (
              <NavLink
                key={item.label}
                to={item.to}
                end={item.to === "/driver"}
                onClick={() => setDrawerOpen(false)}
                className={({ isActive }) =>
                  cn(
                    "flex items-center justify-between rounded px-3 py-2 text-label-lg transition-colors duration-state",
                    isActive
                      ? "bg-primary-container text-primary-on-container"
                      : "text-secondary-text hover:bg-surface-subtle hover:text-foreground",
                  )
                }
              >
                <span className="flex items-center gap-3">
                  <Icon className="h-5 w-5" aria-hidden={true} />
                  <span>{item.label}</span>
                </span>
              </NavLink>
            );
          })}
        </nav>
      </div>

      <div className="flex flex-col gap-gutter-sm border-t border-border p-gutter-md">
        <button
          type="button"
          disabled={signingOut}
          onClick={() => {
            void handleSignOut();
          }}
          className="flex w-full items-center gap-3 rounded px-3 py-2 text-left text-label-lg text-secondary-text transition-colors duration-state hover:bg-surface-subtle hover:text-foreground disabled:opacity-50"
        >
          <LogOut className="h-5 w-5" aria-hidden="true" />
          <span>{signingOut ? "Signing out..." : "Sign Out"}</span>
        </button>
      </div>
    </>
  );

  return (
    <div className="flex min-h-screen bg-background text-foreground">
      {/* Desktop Persistent Sidebar (256px) */}
      <aside className="hidden w-64 shrink-0 flex-col justify-between border-r border-border bg-surface lg:flex">
        {renderSidebarContent(false)}
      </aside>

      {/* Mobile Drawer Backdrop + Panel */}
      {drawerOpen ? (
        <div
          className="fixed inset-0 z-40 flex lg:hidden"
          role="dialog"
          aria-modal="true"
          aria-label="Driver navigation drawer"
        >
          <button
            type="button"
            aria-label="Close navigation backdrop"
            onClick={() => setDrawerOpen(false)}
            className="fixed inset-0 bg-foreground/30"
          />
          <aside className="relative z-50 flex w-64 max-w-[85vw] flex-col justify-between border-r border-border bg-surface shadow-popover">
            {renderSidebarContent(true)}
          </aside>
        </div>
      ) : null}

      {/* Main Column */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-20 flex h-16 items-center justify-between gap-gutter-md border-b border-border bg-surface px-gutter-md lg:px-gutter-xl">
          <div className="flex items-center gap-gutter-md">
            <button
              type="button"
              aria-label="Open navigation menu"
              onClick={() => setDrawerOpen(true)}
              className="inline-flex h-9 w-9 items-center justify-center rounded border border-border bg-surface text-foreground hover:bg-surface-subtle lg:hidden"
            >
              <Menu className="h-5 w-5" aria-hidden="true" />
            </button>
            <nav aria-label="Breadcrumb" className="flex items-center gap-2 text-body-sm">
              <span className="text-secondary-text">Driver</span>
              <span className="text-secondary-text" aria-hidden="true">
                /
              </span>
              <span className="text-label-lg text-foreground">{breadcrumb}</span>
            </nav>
          </div>

          <div className="flex items-center gap-gutter-md">
            <Link
              to="/driver/notifications"
              aria-label={`Notifications (${unreadCount} unread)`}
              className="relative inline-flex h-9 w-9 items-center justify-center rounded border border-border bg-surface text-secondary-text transition-colors duration-state hover:bg-surface-subtle hover:text-foreground"
            >
              <Bell className="h-5 w-5" aria-hidden="true" />
              {unreadCount > 0 ? (
                <span className="absolute -right-1 -top-1 inline-flex h-4 min-w-4 items-center justify-center rounded-full bg-primary px-1 text-label-sm tabular-nums text-primary-foreground">
                  {unreadCount}
                </span>
              ) : null}
            </Link>

            <div className="flex items-center gap-2.5 border-l border-border pl-gutter-sm">
              <span
                aria-hidden="true"
                className="inline-flex h-8 w-8 items-center justify-center rounded-full border border-border bg-primary-container text-label-sm text-primary-on-container"
              >
                {initials}
              </span>
              <div className="hidden flex-col sm:flex">
                <span className="text-label-sm text-foreground">{displayName}</span>
                <span className="font-mono text-body-sm text-secondary-text">
                  {subtitle}
                </span>
              </div>
            </div>
          </div>
        </header>

        <main className="mx-auto w-full max-w-[1440px] flex-1 p-gutter-md lg:p-gutter-xl">
          <Outlet context={{ notificationWs }} />
        </main>
      </div>
    </div>
  );
}
