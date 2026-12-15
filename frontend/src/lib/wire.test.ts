import { isHttpError } from "@sveltejs/kit";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ACCOUNT_PATH, AUTH_START_PATH, SIGN_IN_RETURN_QUERY } from "#lib/api/paths.ts";
import { readAnswer } from "#lib/wire.ts";

const account = { username: "anna", role: "user" } as const;

afterEach(() => {
    vi.unstubAllGlobals();
});

describe("readAnswer", () => {
    it.each([
        { name: "returns the body of an ok answer", status: 200, outcome: account },
        { name: "throws SvelteKit's error with the status of an answer that is not ok", status: 500, outcome: 500 },
    ])("$name", async ({ status, outcome }) => {
        const fetch = () => Promise.resolve(Response.json(account, { status }));

        const read = readAnswer(fetch, ACCOUNT_PATH);

        if (typeof outcome === "number") {
            const refusal: unknown = await read.catch((thrown: unknown) => thrown);
            expect(isHttpError(refusal) && refusal.status).toBe(outcome);
        } else {
            await expect(read).resolves.toEqual(outcome);
        }
    });
});

describe("readAnswer without a session", () => {
    it("leaves the page for sign-in with the address to return to and never settles", async () => {
        const assign = vi.fn();
        vi.stubGlobal("location", { pathname: "/cards", search: "?view=old", assign });
        const fetch = () => Promise.resolve(Response.json(account, { status: 401 }));

        const read = readAnswer(fetch, ACCOUNT_PATH);
        const settled = await Promise.race([
            read.then(() => "settled"),
            new Promise((resolve) => setTimeout(resolve, 0, "pending")),
        ]);

        expect(settled).toBe("pending");
        expect(assign).toHaveBeenCalledWith(`${AUTH_START_PATH}?${SIGN_IN_RETURN_QUERY}=%2Fcards%3Fview%3Dold`);
    });
});
