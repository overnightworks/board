<script lang="ts">
    type Picture = { name: string; picture?: string | undefined; caption?: string | undefined };
    type Props = { pictures: Picture[] };
    const { pictures }: Props = $props();

    // An <img> loads only standalone XML, which inline SVG need not be. The HTML parser reads it into an inert
    // document, so the markup never becomes part of the page's DOM, and an <img> never runs its script or styles.
    function standalone(markup: string): string {
        const { body } = new DOMParser().parseFromString(markup, "text/html");
        return new XMLSerializer().serializeToString(body.firstElementChild ?? body);
    }

    function source(markup: string): string {
        return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(standalone(markup))}`;
    }

    const tiles = $derived(
        pictures.flatMap(({ name, picture, caption }) =>
            picture === undefined ? [] : [{ name, caption, source: source(picture) }],
        ),
    );
</script>

{#if tiles.length > 0}
    <div class="pictures">
        {#each tiles as tile, index (index)}
            <figure>
                <img src={tile.source} alt="" />
                <figcaption>
                    <span class="name">{tile.name}</span>
                    {#if tile.caption !== undefined}
                        <span>{tile.caption}</span>
                    {/if}
                </figcaption>
            </figure>
        {/each}
    </div>
{/if}

<style>
    .pictures {
        display: grid;
        grid-auto-flow: column;
        grid-auto-columns: minmax(0, 240px);
        align-items: start;
        gap: 14px;
        margin: 16px 0 4px;
    }
    figure {
        display: grid;
        gap: 7px;
        margin: 0;
    }
    img {
        box-sizing: border-box;
        width: 100%;
        max-height: 260px;
        padding: 8px;
        border: 1px solid var(--border);
        border-radius: 10px;
        background: light-dark(var(--surface), var(--text));
    }
    figcaption {
        display: grid;
        gap: 2px;
        color: var(--text-muted);
        font-size: 13px;
        line-height: 19px;
        overflow-wrap: anywhere;
    }
    .name {
        font-size: 12.5px;
        font-weight: 600;
    }
    @media (max-width: 640px) {
        .pictures {
            grid-auto-flow: row;
            grid-template-columns: repeat(auto-fill, minmax(min(100%, 200px), 240px));
        }
    }
</style>
