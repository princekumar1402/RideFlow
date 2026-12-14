import { createBrowserRouter, type RouteObject } from "react-router-dom";
import {
  ProtectedRoute,
  PublicOnlyRoute,
  RoleHomeRedirect,
} from "@/auth/RouteGuards";
import { RootLayout } from "@/layouts/RootLayout";
import { DriverLayout } from "@/layouts/DriverLayout";
import { PassengerLayout } from "@/layouts/PassengerLayout";
import { HealthPage } from "@/pages/HealthPage";
import { AdminHomePage } from "@/pages/admin";
import { AdminLoginPage, LoginPage, RegisterPage } from "@/pages/auth";
import {
  DriverActiveTripPage,
  DriverDashboardPage,
  DriverEarningsPage,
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
  TripDetailsPage,
} from "@/pages/passenger";

export const appRoutes: RouteObject[] = [
  {
    path: "/",
    element: <RoleHomeRedirect />,
  },
  {
    element: <PublicOnlyRoute />,
    children: [
      {
        path: "/login",
        element: <LoginPage />,
      },
      {
        path: "/register",
        element: <RegisterPage />,
      },
      {
        path: "/admin/login",
        element: <AdminLoginPage />,
      },
    ],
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
        path: "/admin/*",
        element: <AdminHomePage />,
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
