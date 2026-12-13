import { RoleWorkspacePlaceholder } from "@/components/auth/RoleWorkspacePlaceholder";

export function AdminHomePage() {
  return (
    <RoleWorkspacePlaceholder
      title="Admin Operations Console"
      description="Authenticated administrator area (management consoles arrive in M12.5)."
      logoutRedirectTo="/admin/login"
    />
  );
}
