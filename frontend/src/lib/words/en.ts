// Generated from the en catalog by design-catalogs. Do not edit.

import type { Words } from "./de.js";
// prettier-ignore
const translated = {
    "home.title": "ACO Centre",
    "brand.name": "HQ",
    "nav.views": "Views",
    "agents.title": "Agents",
    "agents.none": "No agent is here right now, and there is none you can call.",
    "agents.unread": "This could not be loaded just now. Board will try again in a moment.",
    "agents.seated": "Here now",
    "decisions.title": "Decisions",
    "decisions.gap": "Board does not learn your answers yet. Your agents still ask you in the board on your PC.",
    "decisions.none": "Board holds no card for you",
    "decisions.unreported": "Board has not had a report about your cards yet.",
    "decisions.unreportedCards": "Board does not know yet whether these are all your cards.",
    "decisions.old": (gaps: { readonly time: string }) => "As of " + gaps.time + ". Newer cards may be missing. If this stays so, look under “Agents” to see whether you need to call your agent again.",
    "decisions.incomplete": (gaps: { readonly names: string }) => "Incomplete: " + gaps.names + ". A card may be missing there or already be answered.",
    "decisions.recommended": "Recommended",
    "decisions.reason": "Why",
    "decisions.notice": "What you notice",
    "decisions.cost": "Costs",
    "decisions.undo": "Undo",
    "decisions.undoYes": "Yes:",
    "decisions.undoNo": "No:",
    "decisions.sameAsToday": "Same as today",
    "decisions.today": "As it is today",
    "logout.button": "Log out",
    "error.read": "This could not be loaded. Please reload the page.",
} satisfies Words;
// A translation that leaves out a gap of its source fails here.
({}) as Words satisfies typeof translated;
export const words: Words = translated;
