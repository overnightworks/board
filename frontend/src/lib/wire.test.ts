import { isHttpError } from "@sveltejs/kit";
import { describe, expect, it } from "vitest";
import { ACCOUNT_PATH } from "#lib/api/paths.ts";
import { readAnswer } from "#lib/wire.ts";

const account = { username: "anna", role: "user" } as const;

describe("readAnswer", () => {
    it.each([
        { name: "returns the body of an ok answer", status: 200, outcome: account },
        { name: "throws SvelteKit's error with the status of an answer that is not ok", status: 401, outcome: 401 },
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
