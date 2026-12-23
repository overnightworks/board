import { error } from "@sveltejs/kit";
import type { PageLoad } from "./$types";
import { CENTRE_AGENTS_PATH } from "#lib/api/paths.ts";
import { isSeatRefusal, readRefusable, VIEW_DEPENDENCY } from "#lib/wire.ts";

export const load: PageLoad = async ({ fetch, depends }) => {
    depends(VIEW_DEPENDENCY);
    // Taken before the read, so the page can tell a read that started before a press's answer from a newer one.
    const startedAt = performance.now();
    const read = await readRefusable(fetch, CENTRE_AGENTS_PATH);
    if (read.status === 200) return { control: read.body, startedAt };
    // The refusal of the person takes the control's place; every other refusal of a read is a read that failed.
    if (!isSeatRefusal(read.body.refusal)) error(read.status);
    return { control: read.body, startedAt };
};
