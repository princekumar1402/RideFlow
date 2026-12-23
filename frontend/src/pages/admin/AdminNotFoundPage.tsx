import { AlertCircle } from "lucide-react";
import { Link, useLocation } from "react-router-dom";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

export function AdminNotFoundPage() {
  const location = useLocation();

  return (
    <div className="mx-auto max-w-2xl py-8">
      <Card>
        <CardHeader>
          <div className="flex items-center gap-3">
            <AlertCircle className="h-6 w-6 text-warning" aria-hidden={true} />
            <CardTitle>Admin Page Not Found</CardTitle>
          </div>
        </CardHeader>
        <CardContent className="space-y-4 text-body-sm text-secondary-text">
          <p>
            The requested admin route{" "}
            <code className="rounded bg-surface-muted px-1.5 py-0.5 font-mono text-caption text-primary-text">
              {location.pathname}
            </code>{" "}
            does not exist.
          </p>
          <div className="flex flex-wrap gap-3">
            <Link
              to="/admin"
              className="inline-flex items-center justify-center rounded bg-primary px-4 py-2 text-label-md font-medium text-primary-foreground transition-colors hover:bg-primary-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2"
            >
              Back to Operations Dashboard
            </Link>
            <Link
              to="/admin/drivers"
              className="inline-flex items-center justify-center rounded border border-border bg-surface-card px-4 py-2 text-label-md font-medium text-primary-text transition-colors hover:bg-surface-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2"
            >
              Driver Management
            </Link>
            <Link
              to="/admin/dispatch"
              className="inline-flex items-center justify-center rounded border border-border bg-surface-card px-4 py-2 text-label-md font-medium text-primary-text transition-colors hover:bg-surface-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2"
            >
              Dispatch Monitoring
            </Link>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
