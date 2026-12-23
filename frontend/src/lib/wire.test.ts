import { isHttpError } from "@sveltejs/kit";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
    ACCOUNT_PATH,
    AUTH_START_PATH,
    CENTRE_AGENT_CALL_PATH,
    CENTRE_AGENTS_PATH,
    SIGN_IN_RETURN_QUERY,
} from "#lib/api/paths.ts";
import { isSeatRefusal, pressRefusable, readAnswer, readRefusable } from "#lib/wire.ts";

const account = { username: "anna", role: "user" } as const;

const navigating = vi.hoisted(() => ({ to: null as { url: URL } | null }));
vi.mock("$app/state", () => ({ navigating }));

afterEach(() => {
    navigating.to = null;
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

describe("a route that may refuse", () => {
    const control = { shown: true, full: false, rows: [] };
    const refusal = { refusal: "try-again" };

    it.each([
        { name: "answers the body of an ok answer", status: 200, body: control },
        { name: "answers the body of a refusal", status: 409, body: refusal },
    ])("$name", async ({ status, body }) => {
        const fetch = () => Promise.resolve(Response.json(body, { status }));

        await expect(readRefusable(fetch, CENTRE_AGENTS_PATH)).resolves.toEqual({ status, body });
    });

    it("throws SvelteKit's error with the status of any other answer", async () => {
        const fetch = () => Promise.resolve(new Response("gone wrong", { status: 500 }));

        const refused: unknown = await readRefusable(fetch, CENTRE_AGENTS_PATH).catch((thrown: unknown) => thrown);

        expect(isHttpError(refused) && refused.status).toBe(500);
    });

    it("presses what the key names with a POST", async () => {
        const fetch = vi.fn(() => Promise.resolve(Response.json(control)));

        await pressRefusable(fetch, CENTRE_AGENT_CALL_PATH, "a/key");

        expect(fetch).toHaveBeenCalledWith("/api/centre/agents/a%2Fkey/call", { method: "POST" });
    });
});

describe("a refusal", () => {
    it.each([
        { name: "of the person takes the control's place", refusal: "not-known-yes", ofTheSeat: true },
        { name: "with a control reason stays with the control", refusal: "try-again", ofTheSeat: false },
        { name: "that never came takes no place", refusal: undefined, ofTheSeat: false },
    ])("$name", ({ refusal, ofTheSeat }) => {
        expect(isSeatRefusal(refusal)).toBe(ofTheSeat);
    });
});

describe("readAnswer without a session", () => {
    it.each([
        { name: "returns to the page shown", target: null, returnTo: "%2Fcards%3Fview%3Dold" },
        {
            name: "returns to the page being navigated to",
            target: "https://board.test/agents?view=new",
            returnTo: "%2Fagents%3Fview%3Dnew",
        },
    ])("leaves the page for sign-in, $name, and never settles", async ({ target, returnTo }) => {
        const assign = vi.fn();
        vi.stubGlobal("location", { pathname: "/cards", search: "?view=old", assign });
        navigating.to = target === null ? null : { url: new URL(target) };
        const fetch = () => Promise.resolve(Response.json(account, { status: 401 }));

        const read = readAnswer(fetch, ACCOUNT_PATH);
        const settled = await Promise.race([
            read.then(() => "settled"),
            new Promise((resolve) => setTimeout(resolve, 0, "pending")),
        ]);

        expect(settled).toBe("pending");
        expect(assign).toHaveBeenCalledWith(`${AUTH_START_PATH}?${SIGN_IN_RETURN_QUERY}=${returnTo}`);
    });
});
