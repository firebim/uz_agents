/**
 * 040 REQ-040-23 names `web/src/lib/api.ts` as the single place for request timing.
 * The implementation lives in `web/src/api/client.ts`; this module re-exports it so both
 * paths point at the same code.
 */
export * from "../api/client";
