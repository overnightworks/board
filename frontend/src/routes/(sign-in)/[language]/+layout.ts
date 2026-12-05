import { loadKitWords } from "overnightworks-design";
import type { LayoutLoad } from "./$types";
import { pageLanguage } from "#lib/words.ts";
import { loadWords } from "#lib/words/index.ts";

export const load: LayoutLoad = async ({ params }) => {
    const language = pageLanguage(params.language);
    return {
        words: await loadWords(language),
        kitWords: await loadKitWords(language),
    };
};
