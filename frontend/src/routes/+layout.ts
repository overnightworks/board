import type { LayoutLoad } from "./$types";
import { pageLanguage } from "#lib/words.ts";
import { loadWords } from "#lib/words/index.ts";

// The page is one shell the server answers at every address, in the language it writes into `<html lang>`.
export const ssr = false;
export const prerender = false;

export const load: LayoutLoad = async () => ({ words: await loadWords(pageLanguage(document.documentElement.lang)) });
