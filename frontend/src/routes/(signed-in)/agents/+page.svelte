<script lang="ts">
    import { AgentControl, Marked, type AgentControlProps } from "overnightworks-design";
    import { SvelteSet } from "svelte/reactivity";
    import { invalidate } from "$app/navigation";
    import type { PageProps } from "./$types";
    import { CENTRE_AGENT_CALL_PATH, CENTRE_AGENT_SEND_AWAY_PATH } from "#lib/api/paths.ts";
    import ViewHead from "#lib/ViewHead.svelte";
    import { isSeatRefusal, pressRefusable, VIEW_DEPENDENCY } from "#lib/wire.ts";
    import { VIEW_TITLES } from "../views.ts";

    const { data }: PageProps = $props();

    // A press's own answer takes the place of what was read, until the next read.
    let control = $derived(data.control);
    let refusal: AgentControlProps["refusal"] = $state();
    // A row takes no second press until its first is answered: a second send-away would be refused, though the first worked.
    const unanswered = new SvelteSet<string>();

    async function press(path: typeof CENTRE_AGENT_CALL_PATH | typeof CENTRE_AGENT_SEND_AWAY_PATH, key: string) {
        if (unanswered.has(key)) return;
        unanswered.add(key);
        refusal = undefined;
        const pressed = await pressRefusable(fetch, path, key).catch(() => undefined);
        unanswered.delete(key);
        if (pressed?.status === 200) {
            control = pressed.body;
        } else if (isSeatRefusal(pressed?.body.refusal)) {
            control = { refusal: pressed.body.refusal };
        } else {
            // A press that got no answer did not work either.
            refusal = pressed?.body.refusal ?? "try-again";
            await invalidate(VIEW_DEPENDENCY);
        }
    }

    function forgetRefusalWhenVisible(): void {
        if (document.visibilityState === "visible") refusal = undefined;
    }
</script>

<svelte:document onvisibilitychange={forgetRefusalWhenVisible} />

{#snippet accountLink({ text }: { text: string })}
    <a href={data.account.account_console_url} rel="external">{text}</a>
{/snippet}

<ViewHead title={data.words[VIEW_TITLES["/(signed-in)/agents"]]} gap={data.words["agents.gap"]} />
{#if "refusal" in control}
    <p class="seat"><Marked parts={data.kitWords["seatRefusal.notKnownYes"]} marked={{ switch: accountLink }} /></p>
{:else if control.shown || refusal}
    <div class="panel">
        <AgentControl
            rows={control.rows}
            full={control.full}
            {refusal}
            words={data.kitWords}
            onCall={(key) => void press(CENTRE_AGENT_CALL_PATH, key)}
            onSendAway={(key) => void press(CENTRE_AGENT_SEND_AWAY_PATH, key)}
        />
    </div>
{/if}

<style>
    .panel {
        max-width: 420px;
        padding-top: 4px;
        border: 1px solid var(--border);
        border-radius: 12px;
        background: var(--card-bg);
    }
    .seat {
        max-width: 46ch;
        line-height: 1.5;
    }
    .seat a {
        color: inherit;
    }
</style>
