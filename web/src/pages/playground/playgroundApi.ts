/**
 * Client of the one public route of the Playground (060 §3.1). It sends no identity: no
 * Telegram header, no admin header, no cookie. `session_id` is random and lives in a React
 * state only, so closing the tab ends the conversation.
 */
import { ApiError } from "../../api/client";
import type { ErrorResponse, PlaygroundChatRequest, PlaygroundChatResponse } from "../../types/contracts";

export interface PlaygroundApi {
  chat(body: PlaygroundChatRequest): Promise<PlaygroundChatResponse>;
}

export function createPlaygroundApi(opts: { baseUrl: string; fetch?: typeof fetch }): PlaygroundApi {
  const doFetch = opts.fetch ?? ((input, init) => fetch(input, init));
  const url = `${opts.baseUrl.replace(/\/+$/, "")}/playground/chat`;
  return {
    async chat(body) {
      let res: Response;
      try {
        res = await doFetch(url, {
          method: "POST",
          headers: { Accept: "application/json", "Content-Type": "application/json" },
          credentials: "omit",
          body: JSON.stringify(body),
        });
      } catch {
        throw new ApiError(0, "network");
      }
      if (!res.ok) {
        let err: Partial<ErrorResponse> = {};
        try {
          err = (await res.json()) as Partial<ErrorResponse>;
        } catch {
          // Non-JSON error body: keep the status only.
        }
        throw new ApiError(res.status, typeof err.code === "string" ? err.code : `http_${res.status}`);
      }
      return (await res.json()) as PlaygroundChatResponse;
    },
  };
}

/** 32 hex digits. `crypto.randomUUID` would need HTTPS, which a phone on a LAN does not have. */
export function newSessionId(): string {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join("");
}
