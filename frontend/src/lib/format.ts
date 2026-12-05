export function formatDateTime(iso: string): string {
  const d = new Date(iso);
  return d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

export function formatDate(iso: string): string {
  return new Date(iso).toLocaleDateString(undefined, { dateStyle: "medium" });
}

export const ROLE_LABELS: Record<string, string> = {
  admin: "Administrator",
  compliance: "Compliance",
  approver: "Approver",
  sme: "Subject-matter expert",
  viewer: "Viewer",
};

export const SCOPE_KIND_LABELS: Record<string, string> = {
  product: "Product",
  team: "Team",
  business_unit: "Business unit",
  service: "Service",
  other: "Other",
};
