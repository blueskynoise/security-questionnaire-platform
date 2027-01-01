/** The modifier key's name on this computer, for shortcut hints. Both Ctrl and ⌘ work everywhere. */
export const MOD_KEY = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform) ? "⌘" : "Ctrl";
