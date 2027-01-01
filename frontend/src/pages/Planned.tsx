import { Construction } from "lucide-react";
import { Link } from "react-router-dom";
import { Card, PageHeader } from "../components/ui/Page";
import { EmptyState } from "../components/ui/Feedback";

/** An honest placeholder for areas that are designed but not built yet. */
export function PlannedPage({ title }: { title: string }) {
  return (
    <div className="mx-auto flex max-w-3xl flex-col gap-6">
      <PageHeader title={title} />
      <Card>
        <EmptyState icon={<Construction size={22} />} title="Not built yet" description={`${title} is designed and on the roadmap. Nothing you do elsewhere depends on it.`} />
      </Card>
    </div>
  );
}

export function NotFoundPage() {
  return (
    <div className="mx-auto max-w-3xl">
      <EmptyState
        title="Page not found"
        description="This address doesn't match any page."
        action={
          <Link to="/" className="text-sm font-medium text-accent hover:underline">
            Go to the overview
          </Link>
        }
      />
    </div>
  );
}
