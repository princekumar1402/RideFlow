import { Info, LogOut, ShieldCheck, UserCheck } from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useAuth } from "@/auth/AuthContext";
import { AccountIdentityCard } from "@/components/auth/AccountIdentityCard";
import { AccountSecurityCard } from "@/components/auth/AccountSecurityCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { useAdminStatusQuery } from "@/hooks/admin";

function formatDateTime(iso: string | undefined): string {
  if (!iso) {
    return "—";
  }
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  return date.toLocaleString("en-IN", {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

export function AdminProfilePage() {
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const [signingOut, setSigningOut] = useState(false);

  const { data: adminStatus } = useAdminStatusQuery(Boolean(user));

  const handleSignOut = async () => {
    setSigningOut(true);
    try {
      await logout();
      navigate("/admin/login", { replace: true });
    } finally {
      setSigningOut(false);
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="font-heading text-2xl font-bold text-foreground">
          Admin Profile &amp; Settings
        </h1>
        <p className="text-body-sm text-secondary-text">
          Authenticated administrator account identity and console session controls.
        </p>
      </div>

      <div className="grid gap-6 lg:grid-cols-12">
        <Card className="lg:col-span-7">
          <CardHeader className="flex flex-row items-center justify-between">
            <CardTitle className="flex items-center gap-2">
              <UserCheck className="h-5 w-5 text-primary" aria-hidden={true} />
              Administrator Identity
            </CardTitle>
            <Badge variant="primary">role={user?.role ?? "admin"}</Badge>
          </CardHeader>
          <CardContent className="space-y-4">
            <dl className="grid gap-4 text-body-sm sm:grid-cols-2">
              <div className="rounded border border-border bg-surface-subtle/50 p-3">
                <dt className="text-xs text-secondary-text">Display Name</dt>
                <dd className="mt-1 font-medium text-foreground">
                  {user?.full_name || "Not set"}
                </dd>
              </div>
              <div className="rounded border border-border bg-surface-subtle/50 p-3">
                <dt className="text-xs text-secondary-text">Email Address</dt>
                <dd className="mt-1 font-medium text-foreground">
                  {user?.email ?? "—"}
                </dd>
              </div>
              <div className="rounded border border-border bg-surface-subtle/50 p-3">
                <dt className="text-xs text-secondary-text">Account Status</dt>
                <dd className="mt-1">
                  <Badge variant={user?.is_active ? "success" : "danger"}>
                    {user?.is_active ? "Active" : "Inactive"}
                  </Badge>
                </dd>
              </div>
              <div className="rounded border border-border bg-surface-subtle/50 p-3">
                <dt className="text-xs text-secondary-text">User ID</dt>
                <dd className="mt-1 font-mono text-xs text-foreground">
                  {user?.id ?? "—"}
                </dd>
              </div>
              <div className="rounded border border-border bg-surface-subtle/50 p-3">
                <dt className="text-xs text-secondary-text">Member Since</dt>
                <dd className="mt-1 font-medium text-foreground">
                  {formatDateTime(user?.created_at)}
                </dd>
              </div>
            </dl>

            <div
              role="note"
              className="flex items-start gap-2.5 rounded border border-border bg-surface-subtle p-3 text-body-sm text-secondary-text"
            >
              <Info className="mt-0.5 h-4 w-4 shrink-0 text-primary" aria-hidden={true} />
              <p>
                Granular admin sub-roles remain deferred; administrator access uses single{" "}
                <code className="font-mono">role=admin</code> RBAC with separation-of-duties checks.
              </p>
            </div>
          </CardContent>
        </Card>

        <Card className="lg:col-span-5">
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <ShieldCheck className="h-5 w-5 text-primary" aria-hidden={true} />
              Security &amp; Session
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-4 text-body-sm">
            <div className="flex items-center justify-between rounded border border-border bg-surface-subtle/50 p-3">
              <span className="text-secondary-text">Admin API Verification</span>
              <Badge variant={adminStatus ? "success" : "neutral"}>
                {adminStatus ? `Verified (${adminStatus.status})` : "Pending"}
              </Badge>
            </div>

            <p className="text-secondary-text">
              Signing out revokes your active refresh token via{" "}
              <code className="font-mono">POST /api/v1/auth/logout</code> and returns you to the Admin Login portal.
            </p>

            <Button
              type="button"
              variant="danger"
              className="w-full"
              disabled={signingOut}
              onClick={() => void handleSignOut()}
            >
              <LogOut className="h-4 w-4" aria-hidden={true} />
              {signingOut ? "Signing Out..." : "Sign Out of Console"}
            </Button>
          </CardContent>
        </Card>
      </div>
      <AccountIdentityCard />

      <AccountSecurityCard
        email={user?.email}
        emailVerifiedAt={user?.email_verified_at}
        loginPath="/admin/login"
      />
    </div>
  );
}
