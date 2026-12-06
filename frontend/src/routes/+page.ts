import { loadKitWords } from "overnightworks-design";
import type { PageLoad } from "./$types";
import { pageLanguage } from "#lib/words.ts";
import { ACCOUNT_PATH } from "#lib/api/paths.ts";
import { readAnswer } from "#lib/wire.ts";

// The home page renders in the browser, from the shell.
export const ssr = false;

export const load: PageLoad = async ({ fetch }) => {
    return {
        account: await readAnswer(fetch, ACCOUNT_PATH),
        kitWords: await loadKitWords(pageLanguage(document.documentElement.lang)),
    };
};
