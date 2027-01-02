/** True while a key press belongs to a field, so single-key shortcuts stay out of the way. */
export function isTyping(el: EventTarget | null): boolean {
  const t = el as HTMLElement | null;
  if (!t?.tagName) return false;
  if (t.tagName === "INPUT") return !["radio", "checkbox", "button"].includes((t as HTMLInputElement).type);
  return t.isContentEditable || ["TEXTAREA", "SELECT"].includes(t.tagName);
}

/** Whether a dialog or menu is open. Keys meant for the page then do nothing: what a dialog is about must not
 *  change behind it. */
export const covered = () => !!document.querySelector('[role="dialog"],[role="menu"]');
