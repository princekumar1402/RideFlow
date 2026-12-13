import { Link } from "react-router-dom";
import { useAuth } from "@/auth/AuthContext";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

export function PassengerHomePage() {
  const { user } = useAuth();

  return (
    <div className="mx-auto flex max-w-2xl flex-col gap-gutter-lg">
      <Card>
        <CardHeader className="flex flex-row items-center justify-between gap-4">
          <div className="flex flex-col gap-1">
            <CardTitle>Passenger Workspace</CardTitle>
            <p className="text-body-sm text-secondary-text">
              Authenticated passenger area (dashboard workflows arrive in M12.3B+).
            </p>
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
          <Link
            to="/passenger/profile"
            className="inline-flex h-10 items-center justify-center rounded border border-border bg-surface px-4 py-2 text-label-lg text-foreground transition-colors duration-state hover:bg-surface-subtle"
          >
            Manage Profile
          </Link>
        </CardContent>
      </Card>
    </div>
  );
}
