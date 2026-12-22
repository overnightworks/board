<script lang="ts">
    import { resolve } from "$app/paths";
    import { page } from "$app/state";
    import ViewHead from "#lib/ViewHead.svelte";

    const title = $derived(page.url.pathname === resolve("/(signed-in)/agents") ? "agents.title" : "decisions.title");
</script>

<ViewHead title={page.data.words[title]} />
<p role="alert">{page.data.words["error.read"]}</p>
