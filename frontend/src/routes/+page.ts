import { error } from "@sveltejs/kit";
import { loadKitWords } from "overnightworks-design";
import type { PageLoad } from "./$types";
import { pageLanguage } from "#lib/words.ts";
import { ACCOUNT_PATH, type Account } from "#lib/wire.ts";

// The home page renders in the browser, from the shell.
export const ssr = false;

export const load: PageLoad = async ({ fetch }) => {
    const answer = await fetch(ACCOUNT_PATH);
    if (!answer.ok) error(answer.status);
    return {
        account: (await answer.json()) as Account,
        kitWords: await loadKitWords(pageLanguage(document.documentElement.lang)),
    };
};
