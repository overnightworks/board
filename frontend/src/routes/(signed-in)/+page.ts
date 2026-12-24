import type { PageLoad } from "./$types";
import { CARDS_PATH } from "#lib/api/paths.ts";
import { readAnswer, VIEW_DEPENDENCY } from "#lib/wire.ts";

export const load: PageLoad = async ({ fetch, depends }) => {
    depends(VIEW_DEPENDENCY);
    const { cards, report } = await readAnswer(fetch, CARDS_PATH);
    return { cards, report };
};
