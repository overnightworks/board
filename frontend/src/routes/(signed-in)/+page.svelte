<script lang="ts">
    import type { PageProps } from "./$types";
    import AskedCard from "#lib/AskedCard.svelte";
    import ViewHead from "#lib/ViewHead.svelte";
    import { VIEW_TITLES } from "./views.ts";

    const { data }: PageProps = $props();
</script>

<ViewHead title={data.words[VIEW_TITLES["/(signed-in)"]]} gap={data.words["decisions.gap"]} />
{#if data.cards.length > 0}
    <div class="cards">
        {#each data.cards as asked (`${asked.repository}#${String(asked.item)}#${asked.card_hash}`)}
            <AskedCard {asked} words={data.words} language={data.language} />
        {/each}
    </div>
{:else}
    <p class="none">{data.words["decisions.none"]}</p>
{/if}

<style>
    .none {
        margin: 24px 0;
    }
</style>
