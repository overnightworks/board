import { error } from "@sveltejs/kit";
import { createContext } from "svelte";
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

// How long after a read of the Agents view settled the next one starts.
export const READ_AGAIN_MILLISECONDS = 5_000;
const READ_DEADLINE_MILLISECONDS = 30_000;

// The signed-in layout's read of the view shown, which a view asks for at once; the next timer read counts from it.
export const [getReadNow, setReadNow] = createContext<() => Promise<void>>();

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
    const { answer, body } = await get(fetch, path);
    if (answer.status === 401) return leaveForSignIn();
    if (!answer.ok) error(answer.status);
    return body as Answer<Path>;
}

// Reads a GET route that may refuse: a refusal is an answer, not a failure. A 401 is thrown as any other failure, since the page may be reading by itself and only a person's own step may sign in again.
export async function readRefusable<Path extends keyof paths>(
    fetch: typeof globalThis.fetch,
    path: Path,
): Promise<Refusable<paths[Path]["get"]>> {
    const { answer, body } = await get(fetch, path);
    return refusableOf(answer, body) as Refusable<paths[Path]["get"]>;
}

// Presses a POST route that may refuse, on what `key` names in its path.
export async function pressRefusable<Path extends keyof paths>(
    fetch: typeof globalThis.fetch,
    path: Path,
    key: string,
): Promise<Refusable<paths[Path]["post"]>> {
    // No deadline: a press may have acted.
    const answer = await fetch(path.replace("{key}", encodeURIComponent(key)), { method: "POST" });
    if (answer.status === 401) return leaveForSignIn();
    return refusableOf(answer, await bodyOf(answer)) as Refusable<paths[Path]["post"]>;
}

// Every GET ends after the deadline, its body included. One without an answer is a 503: for an error that is no answer, SvelteKit would first ask for its version, without a deadline.
async function get(fetch: typeof globalThis.fetch, path: string): Promise<{ answer: Response; body: unknown }> {
    const abort = new AbortController();
    // A timer, not `AbortSignal.timeout`, which a test's fake clock does not drive.
    const deadline = setTimeout(() => {
        abort.abort();
    }, READ_DEADLINE_MILLISECONDS);
    try {
        const answer = await fetch(path, { signal: abort.signal });
        return { answer, body: await bodyOf(answer) };
    } catch {
        error(503);
    } finally {
        clearTimeout(deadline);
    }
}

// Only an ok answer and a refusal hold a body the page reads.
async function bodyOf(answer: Response): Promise<unknown> {
    return answer.ok || answer.status === 409 ? ((await answer.json()) as unknown) : undefined;
}

function refusableOf(answer: Response, body: unknown): { status: number; body: unknown } {
    if (!answer.ok && answer.status !== 409) error(answer.status);
    return { status: answer.status, body };
}

export function leaveForSignIn(): Promise<never> {
    // While a view's load runs, the address bar still names the page being left.
    const { pathname, search } = navigating.to?.url ?? location;
    const returnTo = `${pathname}${search}`;
    location.assign(`${AUTH_START_PATH}?${SIGN_IN_RETURN_QUERY}=${encodeURIComponent(returnTo)}`);
    return new Promise<never>(() => undefined);
}
