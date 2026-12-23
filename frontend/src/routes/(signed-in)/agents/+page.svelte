<script lang="ts">
    import { AgentControl, AiMark, Marked, type AgentControlProps } from "overnightworks-design";
    import { SvelteSet } from "svelte/reactivity";
    import { invalidate } from "$app/navigation";
    import type { PageProps } from "./$types";
    import { CENTRE_AGENT_CALL_PATH, CENTRE_AGENT_SEND_AWAY_PATH } from "#lib/api/paths.ts";
    import ViewHead from "#lib/ViewHead.svelte";
    import { isSeatRefusal, pressRefusable, VIEW_DEPENDENCY } from "#lib/wire.ts";
    import { VIEW_TITLES } from "../views.ts";

    const { data }: PageProps = $props();

    // A press's own answer takes the place of what was read, until a read that started after it.
    let pressed: { control: PageProps["data"]["control"]; answeredAt: number } | undefined = $state.raw();
    const control = $derived(pressed && pressed.answeredAt >= data.startedAt ? pressed.control : data.control);
    const seated = $derived("refusal" in control ? [] : control.seated);
    let refusal: AgentControlProps["refusal"] = $state();
    // A row takes no second press until its first is answered: a second send-away would be refused, though the first worked.
    const unanswered = new SvelteSet<string>();

    async function press(path: typeof CENTRE_AGENT_CALL_PATH | typeof CENTRE_AGENT_SEND_AWAY_PATH, key: string) {
        if (unanswered.has(key)) return;
        unanswered.add(key);
        refusal = undefined;
        const answer = await pressRefusable(fetch, path, key).catch(() => undefined);
        unanswered.delete(key);
        if (answer?.status === 200) {
            pressed = { control: answer.body, answeredAt: performance.now() };
        } else if (isSeatRefusal(answer?.body.refusal)) {
            pressed = { control: { refusal: answer.body.refusal }, answeredAt: performance.now() };
        } else {
            // A press that got no answer did not work either.
            refusal = answer?.body.refusal ?? "try-again";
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
<!-- Below the control, so an agent that arrives moves no button, and always there, so its arrival is read out. -->
<section aria-live="polite">
    {#if seated.length > 0}
        <h2>{data.words["agents.seated"]}</h2>
        <ul>
            {#each seated as agent (agent.key)}
                <li>
                    <span class="who">
                        <AiMark />
                        <span class="name">{agent.name}</span>
                    </span>
                    {#if agent.keep_days !== null}
                        <span class="keeps">{data.kitWords["aiMark.keeps"](agent.keep_days)}</span>
                    {/if}
                </li>
            {/each}
        </ul>
    {/if}
</section>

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
    section {
        max-width: 420px;
    }
    h2 {
        margin: 20px 0 4px;
        font-size: 13.5px;
    }
    ul {
        margin: 0;
        padding: 0;
        list-style: none;
    }
    li {
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        gap: 2px 10px;
        padding: 6px 0;
        font-size: 14px;
    }
    .who {
        display: flex;
        align-items: center;
        gap: 10px;
        min-width: 0;
    }
    .name {
        min-width: 0;
        overflow-wrap: anywhere;
    }
    .keeps {
        margin-left: auto;
        color: var(--text-muted);
    }
</style>
