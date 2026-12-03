import type { ThemeChoice } from "overnightworks-design";

const STORAGE_KEY = "theme";
const CHOICES: readonly ThemeChoice[] = ["follow-system", "light", "dark"];

// The member's stored choice on this device; anything else, or no storage, follows the system.
export function storedThemeChoice(): ThemeChoice {
    const stored = localStorage.getItem(STORAGE_KEY);
    return CHOICES.find((choice) => choice === stored) ?? "follow-system";
}

// The kit forces a theme through `data-theme` on the root and follows the device without it.
export function applyThemeChoice(choice: ThemeChoice): void {
    if (choice === "follow-system") {
        delete document.documentElement.dataset.theme;
        localStorage.removeItem(STORAGE_KEY);
    } else {
        document.documentElement.dataset.theme = choice;
        localStorage.setItem(STORAGE_KEY, choice);
    }
}
