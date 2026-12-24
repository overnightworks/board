<script lang="ts">
    import type { PageProps } from "./$types";
    import type { components } from "#lib/api/types.ts";
    import AskedCard from "#lib/AskedCard.svelte";
    import ViewHead from "#lib/ViewHead.svelte";
    import { VIEW_TITLES } from "./views.ts";

    const { data }: PageProps = $props();

    function nameOf({ repository, item }: components["schemas"]["Uncovered"]): string {
        const name = repository.slice(repository.indexOf("/") + 1);
        return typeof item === "number" ? `${name}#${String(item)}` : name;
    }

    // What the last report lets the page say about the cards it lists; nothing when they are all there are.
    const known = $derived.by(() => {
        const { report, cards, words, language } = data;
        if (report === "never") {
            return words[cards.length > 0 ? "decisions.unreportedCards" : "decisions.unreported"];
        }
        if (!report.fresh) {
            const format = new Intl.DateTimeFormat(language, { dateStyle: "medium", timeStyle: "short" });
            return words["decisions.old"]({ time: format.format(new Date(report.reported_at)) });
        }
        if (report.incomplete.length > 0) {
            return words["decisions.incomplete"]({ names: report.incomplete.map(nameOf).join(", ") });
        }
        return cards.length > 0 ? undefined : words["decisions.none"];
    });
</script>

<ViewHead title={data.words[VIEW_TITLES["/(signed-in)"]]} gap={data.words["decisions.gap"]} />
{#if known !== undefined}
    <p class="known">{known}</p>
{/if}
{#if data.cards.length > 0}
    <div class="cards">
        {#each data.cards as asked (`${asked.repository}#${String(asked.item)}#${asked.card_hash}`)}
            <AskedCard {asked} words={data.words} language={data.language} />
        {/each}
    </div>
{/if}

<style>
    .known {
        max-width: 72ch;
        margin: 24px 0;
        overflow-wrap: anywhere;
    }
</style>
