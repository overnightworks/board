<script lang="ts">
    import { SignInPage } from "overnightworks-design";
    import { AUTH_START_PATH } from "#lib/api/paths.ts";
    import type { PageProps } from "./$types";

    const { data }: PageProps = $props();
</script>

<SignInPage
    appName={data.words["home.title"]}
    state={{ page: "login-failed", signInHref: AUTH_START_PATH }}
    legalLinks={[]}
    words={data.kitWords}
/>
