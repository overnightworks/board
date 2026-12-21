<script lang="ts">
    import type { Words } from "#lib/words/de.ts";

    type Props = { picture: string | undefined; caption: string | undefined; words: Words; today?: boolean };
    const { picture, caption, words, today = false }: Props = $props();

    // An <img> loads only standalone XML, which inline SVG need not be. The HTML parser reads it into an inert
    // document, so the markup never becomes part of the page's DOM, and an <img> never runs its script or styles.
    function standalone(markup: string): string {
        const { body } = new DOMParser().parseFromString(markup, "text/html");
        return new XMLSerializer().serializeToString(body.firstElementChild ?? body);
    }

    const source = $derived(
        picture === undefined
            ? undefined
            : `data:image/svg+xml;charset=utf-8,${encodeURIComponent(standalone(picture))}`,
    );
</script>

{#if source !== undefined}
    <figure class="picture">
        {#if today}
            <p class="label">{words["decisions.today"]}</p>
        {/if}
        <img src={source} alt="" />
        {#if caption !== undefined}
            <figcaption>{caption}</figcaption>
        {/if}
    </figure>
{/if}

<style>
    .picture {
        display: grid;
        gap: 6px;
        justify-items: start;
        margin: 10px 0 0;
    }
    .label {
        margin: 0;
        color: var(--text-muted);
        font-size: 12px;
        font-weight: 600;
    }
    img {
        max-width: 100%;
        max-height: 260px;
        padding: 8px;
        border: 1px solid var(--border);
        border-radius: 8px;
        background: light-dark(var(--surface), var(--text));
    }
    figcaption {
        max-width: 72ch;
        color: var(--text-muted);
        font-size: 13px;
        line-height: 19px;
    }
</style>
