// Each view of the signed-in pages, by its route, with the catalog key of its name.
export const VIEW_TITLES = {
    "/(signed-in)/agents": "agents.title",
    "/(signed-in)": "decisions.title",
} as const;

export type View = keyof typeof VIEW_TITLES;
