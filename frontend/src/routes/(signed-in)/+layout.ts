import { loadKitWords } from "overnightworks-design";
import type { LayoutLoad } from "./$types";
import { pageLanguage } from "#lib/words.ts";
import { ACCOUNT_PATH } from "#lib/api/paths.ts";
import { readAnswer } from "#lib/wire.ts";

// A signed-in page renders in the browser, from the shell.
export const ssr = false;

export const load: LayoutLoad = async ({ fetch }) => {
    const language = pageLanguage(document.documentElement.lang);
    const [account, kitWords] = await Promise.all([readAnswer(fetch, ACCOUNT_PATH), loadKitWords(language)]);
    return { account, kitWords, language };
};
