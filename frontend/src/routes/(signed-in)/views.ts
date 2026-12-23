import type { PageRouteId } from "$app/types";
import type { Words } from "#lib/words/de.ts";

// Each view of the signed-in pages, by its route, with the catalog key of its name.
export const VIEW_TITLES = {
    "/(signed-in)/agents": "agents.title",
    "/(signed-in)": "decisions.title",
} as const satisfies Record<Extract<PageRouteId, `/(signed-in)${string}`>, keyof Words>;

export type View = keyof typeof VIEW_TITLES;
