import { useState } from "react";
import { LogOut } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { useAuth } from "@/auth/AuthContext";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

interface RoleWorkspacePlaceholderProps {
  title: string;
  description: string;
  logoutRedirectTo?: string;
}

export function RoleWorkspacePlaceholder({
  title,
  description,
  logoutRedirectTo = "/login",
}: RoleWorkspacePlaceholderProps) {
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const [signingOut, setSigningOut] = useState(false);

  const handleLogout = async () => {
    setSigningOut(true);
    try {
      await logout();
      navigate(logoutRedirectTo, { replace: true });
    } finally {
      setSigningOut(false);
    }
  };

  return (
    <div className="min-h-screen bg-background p-gutter-lg">
      <div className="mx-auto flex max-w-2xl flex-col gap-gutter-lg">
        <Card>
          <CardHeader className="flex flex-row items-center justify-between gap-4">
            <div className="flex flex-col gap-1">
              <CardTitle>{title}</CardTitle>
              <p className="text-body-sm text-secondary-text">{description}</p>
            </div>
            {user ? <Badge variant="primary">{user.role}</Badge> : null}
          </CardHeader>
          <CardContent className="flex flex-col gap-gutter-md sm:flex-row sm:items-center sm:justify-between">
            <div className="text-body-sm text-surface-on-subtle">
              Signed in as{" "}
              <span className="font-mono text-mono-sm text-foreground">
                {user?.email ?? "unknown"}
              </span>
            </div>
            <Button
              type="button"
              variant="secondary"
              disabled={signingOut}
              onClick={handleLogout}
            >
              <LogOut className="h-4 w-4" aria-hidden="true" />
              <span>{signingOut ? "Signing out..." : "Sign Out"}</span>
            </Button>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
