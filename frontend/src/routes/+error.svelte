<script lang="ts">
    import { page } from "$app/state";
</script>

<main>
    <h1>{page.data.words["brand.name"]}</h1>
    <p role="alert">{page.data.words["error.read"]}</p>
</main>

<style>
    main {
        padding: 0 14px;
    }
</style>
