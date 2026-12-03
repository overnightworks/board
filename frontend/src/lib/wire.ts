// Where the sign-in pages send the browser: the fleet's start and log-out paths, which the server's sign-in routes answer.
export const AUTH_START_PATH = "/auth/start";
export const LOGOUT_PATH = "/logout";

// The signed-in account's own address and its answer, as the server's account route writes them.
export const ACCOUNT_PATH = "/api/account";
export type Account = { readonly username: string; readonly role: "admin" | "user" };
