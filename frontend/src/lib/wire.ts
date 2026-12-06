import { error } from "@sveltejs/kit";
import type { paths } from "#lib/api/types.ts";

// The answer a path's GET route declares, as the server's OpenAPI document writes it.
export type Answer<Path extends keyof paths> = paths[Path] extends {
    get: { responses: { 200: { content: { "application/json": infer Body } } } };
}
    ? Body
    : never;

// Reads a GET route's answer; the server's response model is the one owner of its shape, so the cast to the generated type is the single trust in this file.
export async function readAnswer<Path extends keyof paths>(
    fetch: typeof globalThis.fetch,
    path: Path,
): Promise<Answer<Path>> {
    const answer = await fetch(path);
    if (!answer.ok) error(answer.status);
    return (await answer.json()) as Answer<Path>;
}
