import { error } from "@sveltejs/kit";
import { navigating } from "$app/state";
import type { components, paths } from "#lib/api/types.ts";
import { AUTH_START_PATH, SIGN_IN_RETURN_QUERY } from "#lib/api/paths.ts";

// The answer a path's GET route declares, as the server's OpenAPI document writes it.
export type Answer<Path extends keyof paths> = paths[Path] extends {
    get: { responses: { 200: { content: { "application/json": infer Body } } } };
}
    ? Body
    : never;

type SeatRefusal = components["schemas"]["SeatRefusal"];

// The refusal of the person, which takes the control's place; every other refusal is a reason of the control.
export function isSeatRefusal(refusal: string | undefined): refusal is SeatRefusal {
    return refusal === ("not-known-yes" satisfies SeatRefusal);
}

// The id a view's load depends on, so that the view alone is read again.
export const VIEW_DEPENDENCY = "board:view";

type Json<Body> = { content: { "application/json": Body } };

// An answer a route declares to give or to refuse with: the status and the body of that status.
export type Refusable<Operation> = Operation extends { responses: { 200: Json<infer Body>; 409: Json<infer Refusal> } }
    ? { status: 200; body: Body } | { status: 409; body: Refusal }
    : never;

// The server's response models are the one owner of an answer's shape, so the casts to the generated types are the single trust in this file. A 401 leaves the page for sign-in, which returns to it, and the read never settles.
export async function readAnswer<Path extends keyof paths>(
    fetch: typeof globalThis.fetch,
    path: Path,
): Promise<Answer<Path>> {
    const answer = await answerOf(fetch, path);
    if (!answer.ok) error(answer.status);
    return (await answer.json()) as Answer<Path>;
}

// Reads a GET route that may refuse: a refusal is an answer, not a failure.
export async function readRefusable<Path extends keyof paths>(
    fetch: typeof globalThis.fetch,
    path: Path,
): Promise<Refusable<paths[Path]["get"]>> {
    return refusableOf<Refusable<paths[Path]["get"]>>(await answerOf(fetch, path));
}

// Presses a POST route that may refuse, on what `key` names in its path.
export async function pressRefusable<Path extends keyof paths>(
    fetch: typeof globalThis.fetch,
    path: Path,
    key: string,
): Promise<Refusable<paths[Path]["post"]>> {
    const pressed = await answerOf(fetch, path.replace("{key}", encodeURIComponent(key)), { method: "POST" });
    return refusableOf<Refusable<paths[Path]["post"]>>(pressed);
}

async function answerOf(fetch: typeof globalThis.fetch, path: string, init?: RequestInit): Promise<Response> {
    const answer = await fetch(path, init);
    if (answer.status === 401) return leaveForSignIn();
    return answer;
}

async function refusableOf<Read>(answer: Response): Promise<Read> {
    if (!answer.ok && answer.status !== 409) error(answer.status);
    return { status: answer.status, body: (await answer.json()) as unknown } as Read;
}

function leaveForSignIn(): Promise<never> {
    // While a view's load runs, the address bar still names the page being left.
    const { pathname, search } = navigating.to?.url ?? location;
    const returnTo = `${pathname}${search}`;
    location.assign(`${AUTH_START_PATH}?${SIGN_IN_RETURN_QUERY}=${encodeURIComponent(returnTo)}`);
    return new Promise<never>(() => undefined);
}
