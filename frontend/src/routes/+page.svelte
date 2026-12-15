<script lang="ts">
    import { AccountMenu, type ThemeChoice } from "overnightworks-design";
    import { onMount } from "svelte";
    import type { PageProps } from "./$types";
    import { applyThemeChoice, storedThemeChoice } from "#lib/theme.ts";
    import { LOGOUT_PATH } from "#lib/api/paths.ts";

    const { data }: PageProps = $props();

    let menuOpen = $state(false);
    let themeChoice: ThemeChoice = $state("follow-system");

    onMount(() => {
        themeChoice = storedThemeChoice();
        applyThemeChoice(themeChoice);
    });

    function chooseTheme(choice: ThemeChoice): void {
        themeChoice = choice;
        applyThemeChoice(choice);
    }

    function closeOnEscape(event: KeyboardEvent): void {
        if (event.key === "Escape") menuOpen = false;
    }

    function closeOnOutsideClick(event: MouseEvent): void {
        if (event.target instanceof Element && !event.target.closest(".account")) menuOpen = false;
    }
</script>

<svelte:head>
    <title>{data.words["home.title"]}</title>
</svelte:head>
<svelte:window onkeydown={closeOnEscape} onclick={closeOnOutsideClick} />

<nav class="rail" aria-label={data.words["home.title"]}>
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
            type="button"
            class="me"
            aria-haspopup="menu"
            aria-expanded={menuOpen}
            onclick={() => (menuOpen = !menuOpen)}
        >
            <span class="avatar" aria-hidden="true">{data.account.username.slice(0, 2).toUpperCase()}</span>
            <span class="name">{data.account.username}</span>
        </button>
    </div>
</nav>

<main>
    <h1>{data.words["home.title"]}</h1>
    <p>{data.words["home.lead"]}</p>
</main>

<style>
    .rail {
        position: fixed;
        inset: 0 auto 0 0;
        display: flex;
        flex-direction: column;
        justify-content: flex-end;
        width: 248px;
        padding: 8px;
        box-sizing: border-box;
        border-right: 1px solid var(--border);
    }
    .account {
        position: relative;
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
            justify-content: flex-end;
            align-items: center;
            width: auto;
            height: 54px;
            border-right: 0;
            border-bottom: 1px solid var(--border);
        }
        .account {
            max-width: 100%;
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
            padding: 0 14px;
        }
    }
</style>
