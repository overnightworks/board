import { languages } from "#lib/words/index.ts";
import type { EntryGenerator } from "./login/$types";

// Each sign-in page is prerendered once per language.
export const entries: EntryGenerator = () => languages.map((language) => ({ language }));
