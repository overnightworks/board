import { loadKitWords } from "overnightworks-design";
import type { PageLoad } from "./$types";
import { pageLanguage } from "#lib/words.ts";
import { ACCOUNT_PATH, CARDS_PATH } from "#lib/api/paths.ts";
import { readAnswer } from "#lib/wire.ts";

// The home page renders in the browser, from the shell.
export const ssr = false;

export const load: PageLoad = async ({ fetch }) => {
    const language = pageLanguage(document.documentElement.lang);
    const [account, decisions, kitWords] = await Promise.all([
        readAnswer(fetch, ACCOUNT_PATH),
        readAnswer(fetch, CARDS_PATH),
        loadKitWords(language),
    ]);
    return { account, cards: decisions.cards, kitWords, language };
};
