import { Construction } from "lucide-react";
import { EmptyState } from "../components/ui/Feedback";

/** An honest placeholder for areas that are designed but not built yet. */
export function PlannedPage({ title, milestone }: { title: string; milestone: string }) {
  return (
    <div className="mx-auto max-w-3xl">
      <h1 className="mb-6 text-xl font-semibold text-fg">{title}</h1>
      <EmptyState icon={<Construction size={28} />} title="Not built yet" description={`${title} is planned for milestone ${milestone}. See the roadmap (docs/09-roadmap.md).`} />
    </div>
  );
}

export function NotFoundPage() {
  return (
    <div className="mx-auto max-w-3xl">
      <EmptyState title="Page not found" description="This address doesn't match any page." />
    </div>
  );
}
