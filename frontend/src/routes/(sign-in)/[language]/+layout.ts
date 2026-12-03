import { loadKitWords } from "overnightworks-design";
import type { LayoutLoad } from "./$types";
import { pageLanguage } from "#lib/words.ts";

export const load: LayoutLoad = async ({ params }) => ({ kitWords: await loadKitWords(pageLanguage(params.language)) });
