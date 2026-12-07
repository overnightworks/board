import type { KitLanguage } from "overnightworks-design/words";
import { languages, sourceLanguage, type Language } from "./words/index.ts";

// The kit must speak every language the app offers; a language it lacks fails the type check.
export const kitLanguages = languages satisfies readonly KitLanguage[];

// The language the page speaks: the tag of `<html lang>` when the app offers it, else the source language.
export function pageLanguage(tag: string): Language {
    return languages.find((each) => each === tag) ?? sourceLanguage;
}
