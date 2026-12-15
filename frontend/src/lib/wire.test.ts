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

    it("leaves a 401 for the sign-in path with the page as the return address and never settles", async () => {
        const assign = vi.fn();
        vi.stubGlobal("location", { pathname: "/", search: "?view=1", assign });
        const fetch = () => Promise.resolve(Response.json(account, { status: 401 }));
        const settled = vi.fn();

        void readAnswer(fetch, ACCOUNT_PATH).then(settled, settled);
        await vi.waitFor(() => {
            expect(assign).toHaveBeenCalledOnce();
        });

        const [address] = assign.mock.calls[0] as [string];
        const target = new URL(address, "https://board.test");
        expect([target.pathname, target.searchParams.get(SIGN_IN_RETURN_QUERY)]).toEqual([AUTH_START_PATH, "/?view=1"]);
        expect(settled).not.toHaveBeenCalled();
    });
});
