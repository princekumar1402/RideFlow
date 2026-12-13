import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { env } from "@/lib/env";

export function HealthPage() {
  return (
    <div className="space-y-gutter-lg">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-headline-lg text-foreground">
            Frontend Foundation Ready
          </h1>
          <p className="text-body-md text-secondary-text">
            RideFlow M12.1B application shell, design tokens, router, and providers
            are initialized.
          </p>
        </div>
        <Badge variant="success">Foundation Healthy</Badge>
      </div>

      <div className="grid grid-cols-1 gap-gutter-lg md:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Environment Endpoints</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3 text-body-sm">
            <div className="flex flex-col gap-1">
              <span className="text-label-sm text-secondary-text">
                REST API Base URL
              </span>
              <code className="rounded bg-surface-subtle px-2.5 py-1.5 font-mono text-mono-sm text-foreground">
                {env.apiBaseUrl}
              </code>
            </div>
            <div className="flex flex-col gap-1">
              <span className="text-label-sm text-secondary-text">
                WebSocket Base URL
              </span>
              <code className="rounded bg-surface-subtle px-2.5 py-1.5 font-mono text-mono-sm text-foreground">
                {env.wsBaseUrl}
              </code>
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Module Scaffolding</CardTitle>
          </CardHeader>
          <CardContent className="space-y-2 text-body-sm text-surface-on-subtle">
            <p>Prepared role modules pending M12.2+ implementation:</p>
            <div className="flex flex-wrap gap-2 pt-1">
              <Badge variant="primary">auth</Badge>
              <Badge variant="neutral">passenger</Badge>
              <Badge variant="neutral">driver</Badge>
              <Badge variant="neutral">admin</Badge>
            </div>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
