import type { ThemeChoice } from "overnightworks-design";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { applyThemeChoice, storedThemeChoice } from "./theme";

let storage: Map<string, string>;
let root: { dataset: Record<string, string> };

beforeEach(() => {
    storage = new Map();
    root = { dataset: {} };
    vi.stubGlobal("localStorage", {
        getItem: (key: string) => storage.get(key) ?? null,
        setItem: (key: string, value: string) => storage.set(key, value),
        removeItem: (key: string) => storage.delete(key),
    });
    vi.stubGlobal("document", { documentElement: root });
});

afterEach(() => {
    vi.unstubAllGlobals();
});

describe("storedThemeChoice", () => {
    it.each<[string, string | null, ThemeChoice]>([
        ["a stored light choice", "light", "light"],
        ["a stored dark choice", "dark", "dark"],
        ["a stored follow-system choice", "follow-system", "follow-system"],
        ["an unknown stored value follows the system", "sepia", "follow-system"],
        ["no stored value follows the system", null, "follow-system"],
    ])("reads %s", (_name, stored, expected) => {
        if (stored !== null) storage.set("theme", stored);

        expect(storedThemeChoice()).toBe(expected);
    });
});

describe("applyThemeChoice", () => {
    it.each<ThemeChoice>(["light", "dark"])("forces and stores the %s choice", (choice) => {
        applyThemeChoice(choice);

        expect([root.dataset.theme, storage.get("theme")]).toEqual([choice, choice]);
    });

    it("clears the forced theme and the stored choice when the choice follows the system", () => {
        storage.set("theme", "dark");
        root.dataset.theme = "dark";

        applyThemeChoice("follow-system");

        expect([root.dataset.theme, storage.has("theme")]).toEqual([undefined, false]);
    });
});
