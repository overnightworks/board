import type { LayoutLoad } from "./$types";
import { pageLanguage } from "#lib/words.ts";
import { loadWords } from "#lib/words/index.ts";

export const prerender = false;

// A sign-in page is prerendered once per language and takes the language of its route; the signed-in pages are one shell
// the server answers at their addresses, in the language it writes into `<html lang>`.
export const load: LayoutLoad = async ({ params }) => ({
    words: await loadWords(pageLanguage(params.language ?? document.documentElement.lang)),
});
