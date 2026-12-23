<script lang="ts">
    const { title, gap }: { title: string; gap?: string } = $props();
</script>

<h1>{title}</h1>
{#if gap !== undefined}
    <p class="gap">{gap}</p>
{/if}

<style>
    .gap {
        max-width: 72ch;
        margin: 0 0 16px;
        color: var(--text-muted);
        font-size: 13.5px;
    }
</style>
