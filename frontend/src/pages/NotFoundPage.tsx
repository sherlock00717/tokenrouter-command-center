import { Link } from "react-router-dom";
import { ArrowLeft, Compass } from "lucide-react";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/shared/EmptyState";
import { PageHeader } from "@/components/shared/PageHeader";

/** Fallback route rendered inside AppShell for unknown authenticated paths. */
export function NotFoundPage() {
  return (
    <div className="space-y-6">
      <PageHeader
        icon={Compass}
        eyebrow="404"
        title="Page not found"
        description="That route doesn't exist in TokenRouter Command Center."
      />
      <EmptyState
        icon={Compass}
        title="Nothing routed here"
        description="The address you opened doesn't match any console screen. Use the navigation or head back to the live dashboard."
        action={
          <Button asChild>
            <Link to="/">
              <ArrowLeft className="h-4 w-4" aria-hidden="true" />
              Back to Dashboard
            </Link>
          </Button>
        }
      />
    </div>
  );
}

export default NotFoundPage;
