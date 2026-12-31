import { useState } from "react";
import {
  Bell,
  Car,
  CreditCard,
  History,
  LayoutDashboard,
  LogOut,
  MapPin,
  MapPinPlus,
  Menu,
  Navigation,
  ReceiptText,
  User,
  X,
} from "lucide-react";
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "@/auth/AuthContext";
import { Badge } from "@/components/ui/badge";
import {
  useNotificationWs,
  usePassengerProfileQuery,
  useUnreadNotificationCountQuery,
} from "@/hooks/passenger";
import { useActiveRideQuery } from "@/hooks/passenger/usePassengerRides";
import { useActivePassengerTripQuery } from "@/hooks/passenger/usePassengerTrips";
import { cn } from "@/lib/utils";

interface NavItemConfig {
  label: string;
  to?: string;
  icon: React.ComponentType<{ className?: string; "aria-hidden"?: boolean }>;
  badgeCount?: number;
}

function getBreadcrumbLabel(pathname: string): string {
  if (pathname.startsWith("/passenger/profile")) {
    return "Profile";
  }
  if (pathname.startsWith("/passenger/saved-places")) {
    return "Saved Places";
  }
  if (pathname.startsWith("/passenger/book")) {
    return "Book a Ride";
  }
  if (pathname.includes("/finding")) {
    return "Finding a Driver";
  }
  if (pathname.includes("/details")) {
    return "Trip Details";
  }
  if (pathname.startsWith("/passenger/rides")) {
    return "Ride Requests";
  }
  if (pathname.startsWith("/passenger/trips/")) {
    return "Active Trip";
  }
  if (pathname.startsWith("/passenger/payments")) {
    return "Payments";
  }
  if (pathname.startsWith("/passenger/refunds")) {
    return "Refunds";
  }
  if (pathname.startsWith("/passenger/notifications")) {
    return "Notifications";
  }
  return "Dashboard";
}

function getUserInitials(nameOrEmail: string): string {
  const cleaned = nameOrEmail.trim();
  if (!cleaned) {
    return "P";
  }
  const parts = cleaned.split(/\s+/);
  if (parts.length >= 2) {
    return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
  }
  return cleaned.slice(0, 2).toUpperCase();
}

export function PassengerLayout() {
  const { user, logout } = useAuth();
  const location = useLocation();
  const navigate = useNavigate();
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [signingOut, setSigningOut] = useState(false);

  const notificationWs = useNotificationWs({
    userId: user?.id,
    recipientRole: user?.role ?? "passenger",
    enabled: Boolean(user),
  });
  const unreadPollInterval: number | false =
    notificationWs.connectionStatus === "connected" ? false : 30_000;

  const { data: profile } = usePassengerProfileQuery(Boolean(user));
  const { data: activeTrip } = useActivePassengerTripQuery(Boolean(user));
  const { data: activeRide } = useActiveRideQuery(Boolean(user));
  const { data: unreadData } = useUnreadNotificationCountQuery(
    Boolean(user),
    unreadPollInterval,
  );

  const activeTripRoute = activeTrip?.id
    ? `/passenger/trips/${activeTrip.id}`
    : activeRide?.trip_id
      ? `/passenger/trips/${activeRide.trip_id}`
      : activeRide?.id
        ? `/passenger/rides/${activeRide.id}/finding`
        : undefined;

  const unreadCount = unreadData?.unread_count ?? 0;
  const displayName = profile?.full_name || user?.email || "Passenger";
  const initials = getUserInitials(displayName);
  const breadcrumb = getBreadcrumbLabel(location.pathname);

  const navItems: NavItemConfig[] = [
    { label: "Dashboard", to: "/passenger", icon: LayoutDashboard },
    { label: "Book a Ride", to: "/passenger/book", icon: MapPinPlus },
    { label: "Ride Requests", to: "/passenger/rides", icon: History },
    { label: "Active Trip", to: activeTripRoute, icon: Navigation },
    { label: "Payments", to: "/passenger/payments", icon: ReceiptText },
    { label: "Refunds", to: "/passenger/refunds", icon: CreditCard },
    {
      label: "Notifications",
      to: "/passenger/notifications",
      icon: Bell,
      badgeCount: unreadCount > 0 ? unreadCount : undefined,
    },
    { label: "Profile", to: "/passenger/profile", icon: User },
    { label: "Saved Places", to: "/passenger/saved-places", icon: MapPin },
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

  const renderSidebarContent = (isMobile = false) => (
    <>
      <div>
        <div className="flex h-16 items-center justify-between border-b border-border px-gutter-lg">
          <div className="flex items-center gap-2.5">
            <span className="inline-flex h-8 w-8 items-center justify-center rounded bg-primary text-primary-foreground">
              <Car className="h-[18px] w-[18px]" aria-hidden="true" />
            </span>
            <span className="text-title-md tracking-tight text-foreground">
              RideFlow
            </span>
          </div>
          <div className="flex items-center gap-2">
            <Badge variant="primary">Passenger</Badge>
            {isMobile ? (
              <button
                type="button"
                aria-label="Close navigation menu"
                onClick={() => setDrawerOpen(false)}
                className="rounded p-1 text-secondary-text hover:bg-surface-subtle hover:text-foreground"
              >
                <X className="h-5 w-5" aria-hidden="true" />
              </button>
            ) : null}
          </div>
        </div>

        <nav
          aria-label={isMobile ? "Mobile passenger navigation" : "Passenger navigation"}
          className="flex flex-col gap-1 p-gutter-md"
        >
          {navItems.map((item) => {
            const Icon = item.icon;
            if (!item.to) {
              return (
                <span
                  key={item.label}
                  aria-disabled="true"
                  title="Coming in upcoming M12.3 milestones"
                  className="flex cursor-not-allowed items-center justify-between rounded px-3 py-2 text-label-lg text-secondary-text/60"
                >
                  <span className="flex items-center gap-3">
                    <Icon className="h-5 w-5" aria-hidden={true} />
                    <span>{item.label}</span>
                  </span>
                  {item.badgeCount !== undefined ? (
                    <span className="inline-flex h-5 min-w-[20px] items-center justify-center rounded-full bg-surface-subtle px-1.5 text-label-sm tabular-nums text-secondary-text">
                      {item.badgeCount}
                    </span>
                  ) : null}
                </span>
              );
            }

            return (
              <NavLink
                key={item.label}
                to={item.to}
                end={item.to === "/passenger"}
                onClick={() => setDrawerOpen(false)}
                className={({ isActive }) =>
                  cn(
                    "flex items-center justify-between rounded px-3 py-2 text-label-lg transition-colors duration-state",
                    isActive
                      ? "bg-primary-container text-primary-on-container"
                      : "text-secondary-text hover:bg-surface-subtle hover:text-foreground"
                  )
                }
              >
                <span className="flex items-center gap-3">
                  <Icon className="h-5 w-5" aria-hidden={true} />
                  <span>{item.label}</span>
                </span>
                {item.badgeCount !== undefined ? (
                  <span className="inline-flex h-5 min-w-[20px] items-center justify-center rounded-full bg-primary px-1.5 text-label-sm tabular-nums text-primary-foreground">
                    {item.badgeCount}
                  </span>
                ) : null}
              </NavLink>
            );
          })}
        </nav>
      </div>

      <div className="flex flex-col gap-gutter-sm border-t border-border p-gutter-md">
        <button
          type="button"
          disabled={signingOut}
          onClick={handleSignOut}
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
          aria-label="Passenger navigation drawer"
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
              <span className="text-secondary-text">Passenger</span>
              <span className="text-secondary-text" aria-hidden="true">
                /
              </span>
              <span className="text-label-lg text-foreground">{breadcrumb}</span>
            </nav>
          </div>

          <div className="flex items-center gap-gutter-md">
            <Link
              to="/passenger/notifications"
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
                <span className="text-label-sm text-foreground">
                  {displayName}
                </span>
                <span className="text-body-sm text-secondary-text">
                  {user?.email ?? ""}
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
