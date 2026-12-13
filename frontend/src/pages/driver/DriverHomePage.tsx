import { RoleWorkspacePlaceholder } from "@/components/auth/RoleWorkspacePlaceholder";

export function DriverHomePage() {
  return (
    <RoleWorkspacePlaceholder
      title="Driver Workspace"
      description="Authenticated driver area (onboarding and trip workflows arrive in M12.4)."
      logoutRedirectTo="/login"
    />
  );
}
