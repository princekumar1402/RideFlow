import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

export function AdminPassengersPage() {
  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-h1 font-bold text-primary-text">
            Passenger Management
          </h1>
          <p className="mt-1 text-body-sm text-secondary-text">
            Admin passenger directory and account management status.
          </p>
        </div>
        <Badge variant="warning">Backend API Not Available</Badge>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Capability Notice</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4 text-body-sm text-secondary-text">
          <div
            role="note"
            className="rounded-lg border border-border-default bg-surface-muted p-4"
          >
            <p className="font-semibold text-primary-text">
              Passenger List &amp; Management Endpoints Are Not Implemented
            </p>
            <p className="mt-1">
              The current FastAPI backend does not expose{" "}
              <code className="rounded bg-surface-card px-1.5 py-0.5 font-mono text-caption text-primary-text">
                GET /api/v1/admin/passengers
              </code>{" "}
              or any admin passenger directory, search, suspension, or detail
              endpoint.
            </p>
          </div>

          <p>
            In accordance with strict API contract fidelity, this page does not
            render mock passenger rows or call unrelated endpoints. Once the
            backend exposes admin passenger listing and management APIs, this
            view can be connected without changing the admin navigation shell.
          </p>
        </CardContent>
      </Card>
    </div>
  );
}
