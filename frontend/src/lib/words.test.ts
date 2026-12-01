import { describe, expect, it } from "vitest";
import { pageLanguage } from "./words.ts";

describe("pageLanguage", () => {
    it.each([
        ["an offered tag", "en", "en"],
        ["the source language's tag", "de", "de"],
        ["a tag the app does not offer", "fr", "de"],
        ["no tag", "", "de"],
    ])("answers %s with its own language, else the source language", (_name, tag, expected) => {
        expect(pageLanguage(tag)).toBe(expected);
    });
});
