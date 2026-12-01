<script lang="ts">
    import type { PageProps } from "./$types";

    const { data }: PageProps = $props();
</script>

<svelte:head>
    <title>{data.words["home.title"]}</title>
</svelte:head>

<main>
    <h1>{data.words["home.title"]}</h1>
    <p>{data.words["home.lead"]}</p>
</main>
