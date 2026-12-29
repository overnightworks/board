<script lang="ts">
    import { AccountMenu, type ThemeChoice } from "overnightworks-design";
    import { onMount, type Snippet } from "svelte";
    import { afterNavigate, goto, invalidate, preloadCode } from "$app/navigation";
    import { resolve } from "$app/paths";
    import { navigating, page } from "$app/state";
    import type { LayoutProps } from "./$types";
    import { applyThemeChoice, storedThemeChoice } from "#lib/theme.ts";
    import { LOGOUT_PATH } from "#lib/api/paths.ts";
    import { VIEW_TITLES, type View } from "./views.ts";
    import { leaveForSignIn, READ_AGAIN_MILLISECONDS, setReadNow, VIEW_DEPENDENCY } from "#lib/wire.ts";

    const { data, children }: LayoutProps & { children: Snippet } = $props();

    let menuOpen = $state(false);
    let accountButton: HTMLButtonElement;
    let themeChoice: ThemeChoice = $state("follow-system");

    onMount(() => {
        themeChoice = storedThemeChoice();
        applyThemeChoice(themeChoice);
        // Every view's code loads while the session stands: the sign-in gate refuses it once the session ended. Called
        // here, since SvelteKit ignores a preload attribute in a browser that saves data.
        for (const view of Object.keys(VIEW_TITLES) as View[]) void preloadCode(view);
    });

    function chooseTheme(choice: ThemeChoice): void {
        themeChoice = choice;
        applyThemeChoice(choice);
    }

    function closeOnEscape(event: KeyboardEvent): void {
        if (event.key !== "Escape" || !menuOpen) return;
        menuOpen = false;
        accountButton.focus();
    }

    // A view is read when it opens, again whenever the page becomes visible and, on Agents, a while after the last
    // read settled. Only the view's read runs again, so an outage leaves the account read, and with it the rail, as it
    // was. The loop lives here because a failed read replaces the view with its error words.
    let newest = {};
    let next: ReturnType<typeof setTimeout> | undefined;

    function readLater(): void {
        clearTimeout(next);
        if (current("/(signed-in)/agents") === "page" && page.status !== 401) {
            next = setTimeout(() => void readAgain(), READ_AGAIN_MILLISECONDS);
        }
    }

    // Every repeated read runs here, and only the newest plans the next: SvelteKit drops the older of two reads.
    async function readAgain(): Promise<void> {
        if (document.visibilityState !== "visible") return;
        const mine = (newest = {});
        clearTimeout(next);
        await invalidate(VIEW_DEPENDENCY);
        if (mine === newest) readLater();
    }

    function leaveAnEndedSession(): void {
        if (document.visibilityState === "visible" && page.status === 401) void leaveForSignIn();
    }

    // A read a person asked for: only then may an ended session sign in again.
    async function readNow(): Promise<void> {
        await readAgain();
        leaveAnEndedSession();
    }

    setReadNow(readNow);

    afterNavigate(() => {
        leaveAnEndedSession();
        readLater();
    });

    // A click on the entry of the view shown reads that view alone. SvelteKit would read the account too, and an outage
    // would then take the rail and this loop with it. While a switch loads, the read is a navigation of its own, which
    // drops the switch.
    function readInPlace(view: View): (event: MouseEvent) => void {
        return (event) => {
            const opensElsewhere = event.ctrlKey || event.metaKey || event.shiftKey || event.altKey;
            if (opensElsewhere || current(view) === undefined) return;
            event.preventDefault();
            if (navigating.to) void goto(resolve(view), { replace: true, invalidate: [VIEW_DEPENDENCY] });
            else void readNow();
        };
    }

    function current(view: View): "page" | undefined {
        return page.url.pathname === resolve(view) ? "page" : undefined;
    }

    function closeOnOutsideClick(event: MouseEvent): void {
        if (event.target instanceof Element && !event.target.closest(".account")) menuOpen = false;
    }
</script>

<svelte:head>
    <title>{data.words["home.title"]}</title>
</svelte:head>
<svelte:window onkeydown={closeOnEscape} onclick={closeOnOutsideClick} />
<svelte:document onvisibilitychange={() => void readNow()} />

<aside class="rail" aria-label={data.words["brand.name"]}>
    <div class="brand">
        <svg viewBox="0 0 28 28" width="28" height="28" aria-hidden="true">
            <rect width="28" height="28" rx="8" class="logo-bg" />
            <path d="M14 9v4M8.5 19v-2.5a1.5 1.5 0 0 1 1.5-1.5h8a1.5 1.5 0 0 1 1.5 1.5V19" class="logo-line" />
            <circle cx="14" cy="8" r="2.4" class="logo-dot" />
            <circle cx="8.5" cy="20" r="2.4" class="logo-dot" />
            <circle cx="19.5" cy="20" r="2.4" class="logo-dot logo-lead" />
        </svg>
        <b class="wordmark">{data.words["brand.name"]}</b>
    </div>
    <nav class="views" aria-label={data.words["nav.views"]}>
        <a
            class="view"
            href={resolve("/(signed-in)/agents")}
            aria-current={current("/(signed-in)/agents")}
            onclick={readInPlace("/(signed-in)/agents")}
        >
            <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" class="tree">
                <rect x="9" y="3" width="6" height="5" rx="1.3" />
                <rect x="3" y="16" width="6" height="5" rx="1.3" />
                <rect x="15" y="16" width="6" height="5" rx="1.3" />
                <path d="M12 8v4M6 16v-2a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v2" />
            </svg>
            <span>{data.words[VIEW_TITLES["/(signed-in)/agents"]]}</span>
        </a>
        <a
            class="view"
            href={resolve("/(signed-in)")}
            aria-current={current("/(signed-in)")}
            onclick={readInPlace("/(signed-in)")}
        >
            <svg viewBox="0 0 20 20" width="20" height="20" aria-hidden="true">
                <path class="note" d="M3.5 2.5h13a1 1 0 0 1 1 1V12l-5.5 5.5H3.5a1 1 0 0 1-1-1v-13a1 1 0 0 1 1-1z" />
                <path class="mark" d="M7.8 7.2a2.2 2.2 0 1 1 3.2 2c-.6.3-1 .8-1 1.5M10 13.2v.1" />
            </svg>
            <span>{data.words[VIEW_TITLES["/(signed-in)"]]}</span>
        </a>
    </nav>
    <div class="account">
        {#if menuOpen}
            <div class="popover">
                <AccountMenu
                    name={data.account.username}
                    accountHref={data.account.account_console_url}
                    onAccountOpen={() => (menuOpen = false)}
                    appRows={[]}
                    theme={{ choice: themeChoice, onChange: chooseTheme }}
                    legalLinks={[]}
                    logOutAction={LOGOUT_PATH}
                    words={data.kitWords}
                />
            </div>
        {/if}
        <button
            bind:this={accountButton}
            type="button"
            class="me"
            aria-expanded={menuOpen}
            onclick={() => (menuOpen = !menuOpen)}
        >
            <span class="avatar" aria-hidden="true">{data.account.username.slice(0, 2).toUpperCase()}</span>
            <span class="name">{data.account.username}</span>
        </button>
    </div>
</aside>

<main>
    {@render children()}
</main>

<style>
    .rail {
        position: fixed;
        inset: 0 auto 0 0;
        display: flex;
        flex-direction: column;
        gap: 2px;
        width: 248px;
        padding: 14px 10px 10px 12px;
        box-sizing: border-box;
        border-right: 1px solid var(--border);
    }
    .brand {
        display: flex;
        align-items: center;
        gap: 10px;
        height: 32px;
        padding: 0 6px;
        margin-bottom: 12px;
    }
    .logo-bg {
        fill: var(--text);
    }
    .logo-line {
        fill: none;
        stroke: var(--surface);
        stroke-width: 1.6;
        opacity: 0.7;
    }
    .logo-dot {
        fill: var(--surface);
    }
    .logo-lead {
        fill: var(--busy);
    }
    .wordmark {
        font: 700 19px/1 var(--font-display);
        letter-spacing: 0.07em;
    }
    .views {
        display: flex;
        flex-direction: column;
        gap: 2px;
    }
    .view {
        display: flex;
        align-items: center;
        gap: 10px;
        height: 36px;
        padding: 0 8px 0 9px;
        border: 1px solid transparent;
        border-radius: 9px;
        color: var(--text-muted);
        font-weight: 600;
        font-size: 13.5px;
        text-decoration: none;
    }
    .view:hover {
        background: var(--surface-hover);
        color: var(--text);
    }
    .view[aria-current="page"] {
        border-color: var(--border);
        background: var(--card-bg);
        color: var(--text);
    }
    .tree {
        fill: none;
        stroke: currentColor;
        stroke-width: 1.8;
        stroke-linecap: round;
        stroke-linejoin: round;
    }
    .note {
        fill: currentColor;
    }
    .mark {
        fill: none;
        stroke: var(--surface);
        stroke-width: 1.7;
        stroke-linecap: round;
        stroke-linejoin: round;
    }
    .account {
        position: relative;
        margin-top: auto;
        padding-top: 10px;
        border-top: 1px solid var(--border);
    }
    .popover {
        position: absolute;
        bottom: 100%;
        left: 0;
        margin-bottom: 4px;
    }
    .me {
        display: flex;
        align-items: center;
        gap: 9px;
        width: 100%;
        height: 40px;
        padding: 0 8px 0 5px;
        border: 0;
        border-radius: 6px;
        background: none;
        color: var(--text);
        font: inherit;
        font-weight: 600;
        text-align: left;
        cursor: pointer;
    }
    .me:hover,
    .me[aria-expanded="true"] {
        background: var(--surface-hover);
    }
    .avatar {
        display: grid;
        place-items: center;
        flex: none;
        width: 28px;
        height: 28px;
        border-radius: 50%;
        background: var(--text);
        color: var(--surface);
        font-size: 11px;
    }
    .name {
        flex: 1;
        min-width: 0;
        overflow: hidden;
        text-overflow: ellipsis;
        white-space: nowrap;
    }
    main {
        margin-left: 248px;
        padding: 0 24px;
    }
    @media (max-width: 820px) {
        .rail {
            position: static;
            flex-direction: row;
            align-items: center;
            gap: 4px;
            width: auto;
            height: 54px;
            padding: 0 8px 0 14px;
            border-right: 0;
            border-bottom: 1px solid var(--border);
        }
        .brand {
            margin: 0 auto 0 0;
            padding: 0;
        }
        .views {
            position: fixed;
            inset: auto 0 0 0;
            flex-direction: row;
            height: 62px;
            border-top: 1px solid var(--border);
            background: var(--bg);
        }
        .view {
            position: relative;
            flex: 1;
            flex-direction: column;
            justify-content: center;
            gap: 3px;
            height: auto;
            border: 0;
            border-radius: 0;
            background: none;
            font-size: 11px;
        }
        .view[aria-current="page"] {
            border: 0;
            background: none;
        }
        /* The current tab is marked by a line too, not by its colour alone. */
        .view[aria-current="page"]::before {
            content: "";
            position: absolute;
            top: -1px;
            right: 28%;
            left: 28%;
            height: 2px;
            background: var(--text);
        }
        .account {
            max-width: 100%;
            margin: 0;
            padding: 0;
            border-top: 0;
        }
        .me {
            width: auto;
        }
        .popover {
            top: 100%;
            right: 0;
            bottom: auto;
            left: auto;
            margin: 4px 0 0;
        }
        main {
            margin-left: 0;
            padding: 0 14px 78px;
        }
    }
</style>
