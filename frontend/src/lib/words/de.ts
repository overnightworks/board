// Generated from the de catalog by design-catalogs. Do not edit.

export const language = "de";
// prettier-ignore
export type Words = {
    readonly "home.title": string;
    readonly "brand.name": string;
    readonly "nav.views": string;
    readonly "agents.title": string;
    readonly "agents.none": string;
    readonly "agents.unread": string;
    readonly "agents.seated": string;
    readonly "decisions.title": string;
    readonly "decisions.gap": string;
    readonly "decisions.none": string;
    readonly "decisions.unreported": string;
    readonly "decisions.unreportedCards": string;
    readonly "decisions.old": (gaps: { readonly time: string }) => string;
    readonly "decisions.incomplete": (gaps: { readonly names: string }) => string;
    readonly "decisions.recommended": string;
    readonly "decisions.reason": string;
    readonly "decisions.notice": string;
    readonly "decisions.cost": string;
    readonly "decisions.undo": string;
    readonly "decisions.undoYes": string;
    readonly "decisions.undoNo": string;
    readonly "decisions.sameAsToday": string;
    readonly "decisions.today": string;
    readonly "logout.button": string;
    readonly "error.read": string;
};
// prettier-ignore
export const words: Words = {
    "home.title": "ACO Zentrale",
    "brand.name": "HQ",
    "nav.views": "Ansichten",
    "agents.title": "Agenten",
    "agents.none": "Gerade ist kein Agent hier, und keiner ist da, den du rufen kannst.",
    "agents.unread": "Das konnte gerade nicht geladen werden. Board versucht es gleich noch einmal.",
    "agents.seated": "Gerade hier",
    "decisions.title": "Entscheidungen",
    "decisions.gap": "Board erfährt deine Antworten noch nicht. Deine Agenten fragen dich weiterhin im Board auf deinem PC.",
    "decisions.none": "Board hält keine Karte für dich",
    "decisions.unreported": "Board hat noch keine Meldung über deine Karten bekommen.",
    "decisions.unreportedCards": "Board weiß noch nicht, ob das alle deine Karten sind.",
    "decisions.old": (gaps: { readonly time: string }) => "Stand: " + gaps.time + ". Neuere Karten können fehlen. Bleibt das so, sieh unter „Agenten“ nach, ob du deinen Agenten neu rufen musst.",
    "decisions.incomplete": (gaps: { readonly names: string }) => "Unvollständig: " + gaps.names + ". Dort kann eine Karte fehlen oder schon beantwortet sein.",
    "decisions.recommended": "Empfohlen",
    "decisions.reason": "Warum",
    "decisions.notice": "Das merkst du",
    "decisions.cost": "Kosten",
    "decisions.undo": "Zurücknehmen",
    "decisions.undoYes": "Ja:",
    "decisions.undoNo": "Nein:",
    "decisions.sameAsToday": "Bleibt wie heute",
    "decisions.today": "So ist es heute",
    "logout.button": "Abmelden",
    "error.read": "Das konnte nicht geladen werden. Bitte lade die Seite neu.",
};
export type Key = keyof Words;
