<script lang="ts">
    import { SignInPage } from "overnightworks-design";
    import { LOGOUT_PATH } from "#lib/api/paths.ts";
    import type { PageProps } from "./$types";

    const { data }: PageProps = $props();
</script>

<SignInPage
    appName={data.words["home.title"]}
    state={{ page: "no-access", logOutAction: LOGOUT_PATH }}
    legalLinks={[]}
    words={data.kitWords}
/>
