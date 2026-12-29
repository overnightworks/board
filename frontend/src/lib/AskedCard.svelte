<script lang="ts">
    import { AiMark } from "overnightworks-design";
    import type { components } from "#lib/api/types.ts";
    import { OPTION_LETTERS } from "#lib/api/paths.ts";
    import CardPictures from "#lib/CardPictures.svelte";
    import type { Words } from "#lib/words/de.ts";

    type Props = { asked: components["schemas"]["AskedCard"]; words: Words; language: string };
    const { asked, words, language }: Props = $props();

    const day = $derived(
        new Intl.DateTimeFormat(language, { dateStyle: "medium", timeZone: "UTC" }).format(new Date(asked.asked_on)),
    );
    const options = $derived(
        asked.card.options.map((option, index) => ({ option, letter: OPTION_LETTERS.charAt(index) })),
    );
    const pictures = $derived([
        { name: words["decisions.today"], picture: asked.card.picture, caption: asked.card.caption },
        ...options.map(({ option, letter }) => ({
            name: `${letter} · ${option.name}`,
            picture: option.picture,
            caption: option.caption,
        })),
    ]);
</script>

<details class="asked">
    <summary>
        <span class="who"><AiMark /><span class="desk">{asked.asked_by}</span></span>
        <span class="question">
            <span class="area">{asked.card.area}</span>
            <span class="text">{asked.card.question}</span>
        </span>
        <span class="source">
            <time datetime={asked.asked_on}>{day}</time>
            <span class="item">{asked.repository}#{asked.item}</span>
        </span>
    </summary>
    <div class="detail">
        <p class="problem">{asked.card.problem}</p>
        <CardPictures {pictures} />
        <ol class="options">
            {#each options as { option, letter }, index (index)}
                <li class={["option", { recommended: letter === asked.card.recommended }]}>
                    <span class="letter" aria-hidden="true">{letter}</span>
                    <div class="body">
                        <p class="name">
                            <b>{option.name}</b>
                            {#if letter === asked.card.recommended}
                                <span class="tag">{words["decisions.recommended"]}</span>
                            {/if}
                            {#if option.same_as_today}
                                <span class="tag">{words["decisions.sameAsToday"]}</span>
                            {/if}
                        </p>
                        <dl>
                            <dt>{words["decisions.notice"]}</dt>
                            <dd>{option.notice}</dd>
                            <dt>{words["decisions.cost"]}</dt>
                            <dd>{option.cost}</dd>
                            <dt>{words["decisions.undo"]}</dt>
                            <dd>
                                {option.undo === "final" ? words["decisions.undoNo"] : words["decisions.undoYes"]}
                                {option.undo_how}
                            </dd>
                            {#if letter === asked.card.recommended}
                                <dt>{words["decisions.reason"]}</dt>
                                <dd>{asked.card.reason}</dd>
                            {/if}
                        </dl>
                    </div>
                </li>
            {/each}
        </ol>
    </div>
</details>

<style>
    .asked {
        border-top: 1px solid var(--border);
    }
    .asked:first-child {
        border-top-color: transparent;
    }
    summary {
        display: grid;
        grid-template-columns: minmax(70px, 140px) minmax(0, 1fr) auto;
        align-items: center;
        column-gap: 14px;
        min-height: 62px;
        padding: 10px 12px;
        border-radius: 10px;
        cursor: pointer;
        list-style: none;
    }
    summary::-webkit-details-marker {
        display: none;
    }
    summary:hover,
    .asked[open] > summary {
        background: var(--surface-hover);
    }
    .who {
        display: flex;
        align-items: center;
        gap: 8px;
        min-width: 0;
        font-weight: 600;
        font-size: 13.5px;
    }
    .desk {
        overflow: hidden;
        text-overflow: ellipsis;
        white-space: nowrap;
    }
    .question {
        display: flex;
        flex-direction: column;
        gap: 2px;
        min-width: 0;
    }
    .area {
        color: var(--text-muted);
        font-size: 12px;
    }
    .text {
        font-weight: 600;
        font-size: 14.5px;
        line-height: 20px;
    }
    .source {
        display: flex;
        flex-direction: column;
        align-items: flex-end;
        color: var(--text-muted);
        font-size: 12.5px;
        white-space: nowrap;
    }
    .detail {
        padding: 6px 16px 18px 16px;
    }
    .problem {
        max-width: 72ch;
        margin: 8px 0 0;
        color: var(--text-muted);
        font-size: 14.5px;
        line-height: 22px;
    }
    .options {
        display: grid;
        gap: 0;
        margin: 14px 0 0;
        padding: 0;
        list-style: none;
    }
    .option {
        display: flex;
        gap: 14px;
        padding: 14px 0;
        border-top: 1px solid var(--border);
    }
    .letter {
        display: grid;
        place-items: center;
        flex: none;
        width: 26px;
        height: 26px;
        border: 1px solid var(--border);
        border-radius: 7px;
        color: var(--text-muted);
        font-size: 12.5px;
        font-weight: 600;
    }
    .recommended .letter {
        border-color: var(--text);
        color: var(--text);
    }
    .body {
        flex: 1;
        min-width: 0;
    }
    .name {
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        gap: 6px 8px;
        margin: 0 0 4px;
        font-size: 14.5px;
    }
    .tag {
        padding: 0 8px;
        border: 1px solid var(--border);
        border-radius: 999px;
        font-size: 11px;
        font-weight: 600;
        line-height: 18px;
    }
    dl {
        display: grid;
        grid-template-columns: minmax(110px, max-content) minmax(0, 1fr);
        gap: 4px 14px;
        margin: 0;
        font-size: 13.5px;
        line-height: 20px;
    }
    dt {
        color: var(--text-muted);
        font-weight: 600;
    }
    dd {
        margin: 0;
    }
    @media (max-width: 640px) {
        summary {
            grid-template-columns: minmax(0, 1fr) auto;
            row-gap: 4px;
        }
        .who {
            grid-column: 1;
            grid-row: 1;
        }
        .source {
            grid-column: 2;
            grid-row: 1;
            flex-direction: row;
            gap: 8px;
        }
        .question {
            grid-column: 1 / -1;
            grid-row: 2;
        }
        dl {
            grid-template-columns: minmax(0, 1fr);
            gap: 0;
        }
        dd {
            margin-bottom: 6px;
        }
    }
</style>
