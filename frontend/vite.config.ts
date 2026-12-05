import adapter from "@sveltejs/adapter-static";
import { sveltekit } from "@sveltejs/kit/vite";
import { defineConfig } from "vitest/config";

export default defineConfig(({ mode }) => ({
    build: {
        // The maps feed the browser coverage report; the bundle carries no pointer to them and the image ships none.
        sourcemap: "hidden",
    },
    // Svelte's mount needs its browser build under Vitest; the page build resolves as before.
    resolve: mode === "test" ? { conditions: ["browser"] } : undefined,
    test: {
        sequence: { shuffle: true },
        environment: "node",
        include: ["src/**/*.test.ts"],
        coverage: {
            provider: "v8",
            include: ["src/lib/**/*.ts"],
            // The words loader and the per-language word modules are generated; wire.ts holds the wire paths and
            // types the pages read, which the render pass proves.
            exclude: ["src/lib/words/*.ts", "src/lib/wire.ts", "**/*.test.ts"],
            reporter: [
                ["text", { skipFull: false }],
                ["lcov", { projectRoot: ".." }],
            ],
            thresholds: { branches: 100, lines: 100, functions: 100, statements: 100 },
        },
    },
    plugins: [
        sveltekit({
            adapter: adapter({
                pages: "../src/board/web/build",
                assets: "../src/board/web/build",
                fallback: "index.html",
            }),
            // Absolute asset paths: the shell is served at every address the server answers.
            paths: { relative: false },
            // The pages link to the sign-in routes, which are not pages; each page is listed in `entries`.
            prerender: { crawl: false },
            dynamicCompileOptions: ({ filename }) => (filename.includes("node_modules") ? undefined : { runes: true }),
        }),
    ],
}));
