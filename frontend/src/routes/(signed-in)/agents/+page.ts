import { error } from "@sveltejs/kit";
import type { PageLoad } from "./$types";
import { CENTRE_AGENTS_PATH } from "#lib/api/paths.ts";
import { readRefusable, VIEW_DEPENDENCY } from "#lib/wire.ts";

export const load: PageLoad = async ({ fetch, depends }) => {
    depends(VIEW_DEPENDENCY);
    const read = await readRefusable(fetch, CENTRE_AGENTS_PATH);
    if (read.status === 200) return { control: read.body };
    // The refusal of the person takes the control's place; every other refusal of a read is a read that failed.
    if (read.body.refusal !== "not-known-yes") error(read.status);
    return { control: read.body };
};
