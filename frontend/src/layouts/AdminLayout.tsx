import { useState } from "react";
import {
  AlertTriangle,
  Bell,
  Car,
  CreditCard,
  FileCheck2,
  LayoutDashboard,
  LogOut,
  Menu,
  Navigation,
  Route,
  Scale,
  ScrollText,
  ShieldCheck,
  User,
  UserCheck,
  Users,
  Wallet,
  X,
} from "lucide-react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "@/auth/AuthContext";
import { Badge } from "@/components/ui/badge";
import { useAdminStatusQuery } from "@/hooks/admin";
import {
  useNotificationWs,
  useUnreadNotificationCountQuery,
} from "@/hooks/passenger";
import { cn } from "@/lib/utils";

interface AdminNavItemConfig {
  label: string;
  to?: string;
  icon: React.ComponentType<{ className?: string; "aria-hidden"?: boolean }>;
}

function getAdminBreadcrumbLabel(pathname: string): string {
  if (pathname.startsWith("/admin/drivers/")) {
    return "Driver Details & Approval";
  }
  if (pathname.startsWith("/admin/drivers")) {
    return "Driver Management";
  }
  if (pathname.startsWith("/admin/vehicles/")) {
    return "Vehicle Verification";
  }
  if (pathname.startsWith("/admin/vehicles")) {
    return "Vehicle Management";
  }
  if (pathname.startsWith("/admin/documents")) {
    return "KYC Documents";
  }
  if (pathname.startsWith("/admin/dispatch")) {
    return "Dispatch Monitoring";
  }
  if (pathname.startsWith("/admin/rides")) {
    return "Ride & Trip Monitoring";
  }
  if (pathname.startsWith("/admin/payments")) {
    return "Payment Management";
  }
  if (pathname.startsWith("/admin/passengers")) {
    return "Passenger Management";
  }
  if (pathname.startsWith("/admin/payouts")) {
    return "Payout Management";
  }
  if (pathname.startsWith("/admin/reconciliation/discrepancies")) {
    return "Reconciliation Discrepancies";
  }
  if (pathname.startsWith("/admin/reconciliation")) {
    return "Financial Reconciliation";
  }
  if (pathname.startsWith("/admin/notifications")) {
    return "Notification Delivery";
  }
  if (pathname.startsWith("/admin/audit-logs")) {
    return "Audit Logs";
  }
  if (pathname.startsWith("/admin/profile")) {
    return "Profile & Settings";
  }
  if (pathname === "/admin" || pathname === "/admin/") {
    return "Operations Dashboard";
  }
  return "Page Not Found";
}

function getUserInitials(email: string): string {
  const cleaned = email.trim();
  if (!cleaned) {
    return "AD";
  }
  const local = cleaned.split("@")[0] ?? cleaned;
  const parts = local.split(/[._-]+/).filter(Boolean);
  if (parts.length >= 2) {
    return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
  }
  return local.slice(0, 2).toUpperCase();
}

export function AdminLayout() {
  const { user, logout } = useAuth();
  const location = useLocation();
  const navigate = useNavigate();
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [signingOut, setSigningOut] = useState(false);

  const notificationWs = useNotificationWs({
    userId: user?.id,
    enabled: Boolean(user),
  });
  const unreadPollInterval: number | false =
    notificationWs.connectionStatus === "connected" ? false : 30_000;

  const { data: unreadData } = useUnreadNotificationCountQuery(
    Boolean(user),
    unreadPollInterval,
  );
  const { data: adminStatus, isError: isStatusError } = useAdminStatusQuery(
    Boolean(user),
  );

  const unreadCount = unreadData?.unread_count ?? 0;
  const displayEmail = user?.email ?? "admin@rideflow.in";
  const initials = getUserInitials(displayEmail);
  const breadcrumb = getAdminBreadcrumbLabel(location.pathname);

  const navItems: AdminNavItemConfig[] = [
    { label: "Dashboard", to: "/admin", icon: LayoutDashboard },
    { label: "Drivers", to: "/admin/drivers", icon: Users },
    { label: "Vehicles", to: "/admin/vehicles", icon: Car },
    { label: "KYC Documents", to: "/admin/documents", icon: FileCheck2 },
    { label: "Dispatch", to: "/admin/dispatch", icon: Navigation },
    { label: "Rides & Trips", to: "/admin/rides", icon: Route },
    { label: "Payments", to: "/admin/payments", icon: Wallet },
    { label: "Passengers", to: "/admin/passengers", icon: UserCheck },
    { label: "Payouts", to: "/admin/payouts", icon: CreditCard },
    { label: "Reconciliation", to: "/admin/reconciliation", icon: Scale },
    { label: "Discrepancies", to: "/admin/reconciliation/discrepancies", icon: AlertTriangle },
    { label: "Notifications", to: "/admin/notifications", icon: FileCheck2 },
    { label: "Audit Logs", to: "/admin/audit-logs", icon: ScrollText },
    { label: "Profile & Settings", to: "/admin/profile", icon: User },
  ];

  const handleSignOut = async () => {
    setSigningOut(true);
    try {
      await logout();
      navigate("/admin/login", { replace: true });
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
              <ShieldCheck className="h-[18px] w-[18px]" aria-hidden={true} />
            </span>
            <span className="text-title-md tracking-tight text-foreground">
              RideFlow
            </span>
          </div>
          <div className="flex items-center gap-2">
            <Badge variant="primary">Admin</Badge>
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
          aria-label={isMobile ? "Mobile admin navigation" : "Admin navigation"}
          className="flex flex-col gap-1 p-gutter-md"
        >
          {navItems.map((item) => {
            const Icon = item.icon;
            if (!item.to) {
              return (
                <span
                  key={item.label}
                  aria-disabled="true"
                  title="Arriving in upcoming M13.2 phases"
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
                end={item.to === "/admin"}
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
        <div className="flex items-center justify-between rounded bg-surface-subtle px-3 py-2 text-body-sm">
          <span className="text-secondary-text">Console API</span>
          <Badge variant={isStatusError ? "danger" : "success"}>
            {isStatusError
              ? "Error"
              : adminStatus?.status === "ok" || adminStatus?.status === "healthy"
                ? "Connected"
                : adminStatus
                  ? adminStatus.status
                  : "Checking"}
          </Badge>
        </div>

        <button
          type="button"
          onClick={() => void handleSignOut()}
          disabled={signingOut}
          className="flex w-full items-center gap-3 rounded px-3 py-2 text-left text-label-lg text-secondary-text transition-colors duration-state hover:bg-danger-container hover:text-danger-on-container disabled:opacity-50"
        >
          <LogOut className="h-5 w-5" aria-hidden={true} />
          <span>{signingOut ? "Signing out..." : "Sign out"}</span>
        </button>
      </div>
    </>
  );

  return (
    <div className="flex min-h-screen bg-background text-foreground">
      {/* Desktop Sidebar */}
      <aside className="hidden w-64 shrink-0 flex-col justify-between border-r border-border bg-surface lg:flex">
        {renderSidebarContent(false)}
      </aside>

      {/* Mobile Drawer */}
      {drawerOpen ? (
        <div className="fixed inset-0 z-40 flex lg:hidden">
          <div
            className="fixed inset-0 bg-foreground/40"
            aria-hidden={true}
            onClick={() => setDrawerOpen(false)}
          />
          <aside className="relative z-50 flex w-72 max-w-[85vw] flex-col justify-between bg-surface shadow-modal">
            {renderSidebarContent(true)}
          </aside>
        </div>
      ) : null}

      {/* Main Content */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-20 flex h-16 items-center justify-between border-b border-border bg-surface/95 px-gutter-md backdrop-blur lg:px-gutter-lg">
          <div className="flex items-center gap-3">
            <button
              type="button"
              aria-label="Open navigation menu"
              onClick={() => setDrawerOpen(true)}
              className="inline-flex h-9 w-9 items-center justify-center rounded border border-border text-foreground hover:bg-surface-subtle lg:hidden"
            >
              <Menu className="h-5 w-5" aria-hidden={true} />
            </button>
            <div className="flex items-center gap-2 text-body-sm">
              <span className="text-secondary-text">Admin</span>
              <span className="text-secondary-text">/</span>
              <span className="font-medium text-foreground">{breadcrumb}</span>
            </div>
          </div>

          <div className="flex items-center gap-3">
            <div
              className="relative inline-flex h-9 items-center gap-1.5 rounded border border-border px-2.5 text-body-sm text-secondary-text"
              aria-label={`Notifications (${unreadCount} unread)`}
            >
              <Bell className="h-4 w-4" aria-hidden={true} />
              <span className="tabular-nums text-foreground">{unreadCount}</span>
            </div>

            <NavLink
              to="/admin/profile"
              className="flex items-center gap-2.5 rounded border border-border px-2.5 py-1.5 transition-colors duration-state hover:bg-surface-subtle"
            >
              <span className="inline-flex h-7 w-7 items-center justify-center rounded-full bg-primary-container text-label-sm text-primary-on-container">
                {initials}
              </span>
              <span className="hidden text-left sm:block">
                <span className="block text-label-sm text-foreground">
                  {displayEmail}
                </span>
                <span className="block text-[11px] text-secondary-text">
                  Administrator
                </span>
              </span>
            </NavLink>
          </div>
        </header>

        <main className="mx-auto w-full max-w-6xl flex-1 p-gutter-md lg:p-gutter-lg">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
