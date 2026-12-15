import type { Words } from "#lib/words/de.ts";

declare global {
    namespace App {
        // What every page's root layout loads, which the error page reads without a page's own data.
        interface PageData {
            words: Words;
        }
    }
}
