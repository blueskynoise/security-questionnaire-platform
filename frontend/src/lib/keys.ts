/** True while a key press belongs to a field, so single-key shortcuts stay out of the way. */
export function isTyping(el: EventTarget | null): boolean {
  const t = el as HTMLElement | null;
  if (!t?.tagName) return false;
  if (t.tagName === "INPUT") return !["radio", "checkbox", "button"].includes((t as HTMLInputElement).type);
  return t.isContentEditable || ["TEXTAREA", "SELECT"].includes(t.tagName);
}
