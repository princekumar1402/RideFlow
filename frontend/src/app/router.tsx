import { Suspense, lazy, type ComponentType } from "react";
import {
  Navigate,
  createBrowserRouter,
  type RouteObject,
} from "react-router-dom";
import { useAuth } from "@/auth/AuthContext";
import {
  ProtectedRoute,
  PublicOnlyRoute,
  RoleHomeRedirect,
  SessionLoadingScreen,
  getRoleHomePath,
} from "@/auth/RouteGuards";
import { RootLayout } from "@/layouts/RootLayout";
import { AdminLayout } from "@/layouts/AdminLayout";
import { DriverLayout } from "@/layouts/DriverLayout";
import { PassengerLayout } from "@/layouts/PassengerLayout";
import { HealthPage } from "@/pages/HealthPage";
import { LandingPage } from "@/pages/LandingPage";
import {
  AdminLoginPage,
  ForgotPasswordPage,
  LoginPage,
  RegisterPage,
  ResetPasswordPage,
  VerifyEmailPage,
} from "@/pages/auth";
import {
  DriverActiveTripPage,
  DriverDashboardPage,
  DriverEarningsPage,
  DriverNotificationsPage,
  DriverOnboardingPage,
  DriverPayoutsPage,
  DriverProfilePage,
  DriverTripHistoryPage,
  VehicleManagementPage,
} from "@/pages/driver";
import {
  ActiveTripTrackingPage,
  BookRidePage,
  FindingDriverPage,
  NotificationsPreferencesPage,
  PassengerHomePage,
  PassengerProfilePage,
  PaymentsPage,
  RefundStatusPage,
  RideHistoryPage,
  SavedPlacesPage,
  TripDetailsPage,
} from "@/pages/passenger";

function AdminRouteFallback() {
  return (
    <div
      role="status"
      aria-live="polite"
      className="flex min-h-[240px] items-center justify-center p-6 text-body-sm text-secondary-text"
    >
      Loading admin view...
    </div>
  );
}

function withAdminSuspense(Component: ComponentType) {
  return (
    <Suspense fallback={<AdminRouteFallback />}>
      <Component />
    </Suspense>
  );
}

const AdminDashboardPage = lazy(() =>
  import("@/pages/admin/AdminDashboardPage").then((m) => ({
    default: m.AdminDashboardPage,
  })),
);
const AdminDriversPage = lazy(() =>
  import("@/pages/admin/AdminDriversPage").then((m) => ({
    default: m.AdminDriversPage,
  })),
);
const AdminDriverDetailPage = lazy(() =>
  import("@/pages/admin/AdminDriverDetailPage").then((m) => ({
    default: m.AdminDriverDetailPage,
  })),
);
const AdminVehiclesPage = lazy(() =>
  import("@/pages/admin/AdminVehiclesPage").then((m) => ({
    default: m.AdminVehiclesPage,
  })),
);
const AdminVehicleDetailPage = lazy(() =>
  import("@/pages/admin/AdminVehicleDetailPage").then((m) => ({
    default: m.AdminVehicleDetailPage,
  })),
);
const AdminKycDocumentsPage = lazy(() =>
  import("@/pages/admin/AdminKycDocumentsPage").then((m) => ({
    default: m.AdminKycDocumentsPage,
  })),
);
const AdminDispatchPage = lazy(() =>
  import("@/pages/admin/AdminDispatchPage").then((m) => ({
    default: m.AdminDispatchPage,
  })),
);
const AdminRidesPage = lazy(() =>
  import("@/pages/admin/AdminRidesPage").then((m) => ({
    default: m.AdminRidesPage,
  })),
);
const AdminPaymentsPage = lazy(() =>
  import("@/pages/admin/AdminPaymentsPage").then((m) => ({
    default: m.AdminPaymentsPage,
  })),
);
const AdminPassengersPage = lazy(() =>
  import("@/pages/admin/AdminPassengersPage").then((m) => ({
    default: m.AdminPassengersPage,
  })),
);
const AdminPassengerDetailPage = lazy(() =>
  import("@/pages/admin/AdminPassengerDetailPage").then((m) => ({
    default: m.AdminPassengerDetailPage,
  })),
);
const AdminPayoutsPage = lazy(() =>
  import("@/pages/admin/AdminPayoutsPage").then((m) => ({
    default: m.AdminPayoutsPage,
  })),
);
const AdminReconciliationPage = lazy(() =>
  import("@/pages/admin/AdminReconciliationPage").then((m) => ({
    default: m.AdminReconciliationPage,
  })),
);
const AdminDiscrepanciesPage = lazy(() =>
  import("@/pages/admin/AdminDiscrepanciesPage").then((m) => ({
    default: m.AdminDiscrepanciesPage,
  })),
);
const AdminNotificationsPage = lazy(() =>
  import("@/pages/admin/AdminNotificationsPage").then((m) => ({
    default: m.AdminNotificationsPage,
  })),
);
const AdminAuditLogsPage = lazy(() =>
  import("@/pages/admin/AdminAuditLogsPage").then((m) => ({
    default: m.AdminAuditLogsPage,
  })),
);
const AdminProfilePage = lazy(() =>
  import("@/pages/admin/AdminProfilePage").then((m) => ({
    default: m.AdminProfilePage,
  })),
);
const AdminNotFoundPage = lazy(() =>
  import("@/pages/admin/AdminNotFoundPage").then((m) => ({
    default: m.AdminNotFoundPage,
  })),
);

function LandingEntryRoute() {
  const { status, user } = useAuth();

  if (status === "loading") {
    return <SessionLoadingScreen />;
  }

  if (status === "authenticated" && user) {
    return <Navigate to={getRoleHomePath(user.role)} replace />;
  }

  return <LandingPage />;
}

export const appRoutes: RouteObject[] = [
  {
    path: "/",
    element: <LandingEntryRoute />,
  },
  {
    element: <PublicOnlyRoute />,
    children: [
      {
        path: "/login",
        element: <LoginPage audience="passenger" />,
      },
      {
        path: "/driver/login",
        element: <LoginPage audience="driver" />,
      },
      {
        path: "/register",
        element: <RegisterPage />,
      },
      {
        path: "/admin/login",
        element: <AdminLoginPage />,
      },
      {
        path: "/forgot-password",
        element: <ForgotPasswordPage />,
      },
      {
        path: "/reset-password",
        element: <ResetPasswordPage />,
      },
    ],
  },
  {
    path: "/verify-email",
    element: <VerifyEmailPage />,
  },
  {
    element: <ProtectedRoute allowedRoles={["passenger"]} loginPath="/login" />,
    children: [
      {
        path: "/passenger",
        element: <PassengerLayout />,
        children: [
          {
            index: true,
            element: <PassengerHomePage />,
          },
          {
            path: "book",
            element: <BookRidePage />,
          },
          {
            path: "rides",
            element: <RideHistoryPage />,
          },
          {
            path: "rides/:rideId/finding",
            element: <FindingDriverPage />,
          },
          {
            path: "rides/:rideId/details",
            element: <TripDetailsPage />,
          },
          {
            path: "trips/:tripId",
            element: <ActiveTripTrackingPage />,
          },
          {
            path: "trips/:tripId/details",
            element: <TripDetailsPage />,
          },
          {
            path: "payments",
            element: <PaymentsPage />,
          },
          {
            path: "refunds",
            element: <RefundStatusPage />,
          },
          {
            path: "notifications",
            element: <NotificationsPreferencesPage />,
          },
          {
            path: "profile",
            element: <PassengerProfilePage />,
          },
          {
            path: "saved-places",
            element: <SavedPlacesPage />,
          },
          {
            path: "*",
            element: <PassengerHomePage />,
          },
        ],
      },
    ],
  },
  {
    element: <ProtectedRoute allowedRoles={["driver"]} loginPath="/login" />,
    children: [
      {
        path: "/driver",
        element: <DriverLayout />,
        children: [
          {
            index: true,
            element: <DriverDashboardPage />,
          },
          {
            path: "onboarding",
            element: <DriverOnboardingPage />,
          },
          {
            path: "vehicles",
            element: <VehicleManagementPage />,
          },
          {
            path: "profile",
            element: <DriverProfilePage />,
          },
          {
            path: "trips",
            element: <DriverTripHistoryPage />,
          },
          {
            path: "trips/:tripId",
            element: <DriverActiveTripPage />,
          },
          {
            path: "earnings",
            element: <DriverEarningsPage />,
          },
          {
            path: "payouts",
            element: <DriverPayoutsPage />,
          },
          {
            path: "notifications",
            element: <DriverNotificationsPage />,
          },
          {
            path: "*",
            element: <DriverDashboardPage />,
          },
        ],
      },
    ],
  },
  {
    element: <ProtectedRoute allowedRoles={["admin"]} loginPath="/admin/login" />,
    children: [
      {
        path: "/admin",
        element: <AdminLayout />,
        children: [
          {
            index: true,
            element: withAdminSuspense(AdminDashboardPage),
          },
          {
            path: "drivers",
            element: withAdminSuspense(AdminDriversPage),
          },
          {
            path: "drivers/:driverId",
            element: withAdminSuspense(AdminDriverDetailPage),
          },
          {
            path: "vehicles",
            element: withAdminSuspense(AdminVehiclesPage),
          },
          {
            path: "vehicles/:vehicleId",
            element: withAdminSuspense(AdminVehicleDetailPage),
          },
          {
            path: "documents",
            element: withAdminSuspense(AdminKycDocumentsPage),
          },
          {
            path: "dispatch",
            element: withAdminSuspense(AdminDispatchPage),
          },
          {
            path: "rides",
            element: withAdminSuspense(AdminRidesPage),
          },
          {
            path: "payments",
            element: withAdminSuspense(AdminPaymentsPage),
          },
          {
            path: "passengers",
            element: withAdminSuspense(AdminPassengersPage),
          },
          {
            path: "passengers/:userId",
            element: withAdminSuspense(AdminPassengerDetailPage),
          },
          {
            path: "payouts",
            element: withAdminSuspense(AdminPayoutsPage),
          },
          {
            path: "reconciliation",
            element: withAdminSuspense(AdminReconciliationPage),
          },
          {
            path: "reconciliation/discrepancies",
            element: withAdminSuspense(AdminDiscrepanciesPage),
          },
          {
            path: "notifications",
            element: withAdminSuspense(AdminNotificationsPage),
          },
          {
            path: "audit-logs",
            element: withAdminSuspense(AdminAuditLogsPage),
          },
          {
            path: "profile",
            element: withAdminSuspense(AdminProfilePage),
          },
          {
            path: "*",
            element: withAdminSuspense(AdminNotFoundPage),
          },
        ],
      },
    ],
  },
  {
    path: "/health",
    element: <RootLayout />,
    children: [
      {
        index: true,
        element: <HealthPage />,
      },
    ],
  },
  {
    path: "*",
    element: <RoleHomeRedirect />,
  },
];

export function createAppRouter() {
  return createBrowserRouter(appRoutes);
}

export const appRouter = createAppRouter();
