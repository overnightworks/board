<script lang="ts">
    import { page } from "$app/state";
    import ViewHead from "#lib/ViewHead.svelte";
    import { VIEW_TITLES, type View } from "./views.ts";

    const title = $derived(VIEW_TITLES[page.route.id as View]);
</script>

<ViewHead title={page.data.words[title]} />
<p role="alert">{page.data.words["error.read"]}</p>
