import { languages, sourceLanguage, type Language } from "./words/index.ts";

// The language the page speaks: the tag of `<html lang>` when the app offers it, else the source language.
export function pageLanguage(tag: string): Language {
    return languages.find((each) => each === tag) ?? sourceLanguage;
}
