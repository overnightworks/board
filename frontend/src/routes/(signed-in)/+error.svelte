<script lang="ts">
    import { page } from "$app/state";
    import ViewHead from "#lib/ViewHead.svelte";
    import { VIEW_TITLES, type View } from "./views.ts";

    const title = $derived(VIEW_TITLES[page.route.id as View]);
    // Board reads the Agents view again by itself, except on an ended session, which a reload leads out of.
    const words = $derived(
        page.route.id === "/(signed-in)/agents" && page.status !== 401 ? "agents.unread" : "error.read",
    );
</script>

<ViewHead title={page.data.words[title]} />
<p role="alert">{page.data.words[words]}</p>
