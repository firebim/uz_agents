/** Shared state and actions of the running mini app (screens read only this). */
import { createContext, useContext } from "react";
import type { ApiClient } from "../api/client";
import type { Sleep } from "../lib/calendar";
import type { TelegramPort } from "../telegram/port";
import type {
  ConfigResponse,
  Lang,
  MeResponse,
  NotifyStatus,
  Opportunity,
  ProfileInput,
} from "../types/contracts";
import type { FieldErrors } from "./flows";

export type Route =
  | { screen: "home" }
  | { screen: "notice"; noticeId: string }
  | { screen: "profile" }
  | { screen: "fraud" }
  | { screen: "onboarding" };

export interface AppState {
  port: TelegramPort;
  api: ApiClient;
  config: ConfigResponse;
  wait: Sleep;
  me: MeResponse;
  lang: Lang;
  /** `GET /opportunities` (default `include_closed=false`), `null` = not loaded or dropped. */
  opportunities: Opportunity[] | null;
  notify: NotifyStatus | null;
  /** Bumped when profile changes so screens drop and re-read server data (REQ-040-13). */
  dataVersion: number;
}

export interface AppActions {
  navigate(route: Route): void;
  back(): void;
  /** Replace the stack with the home screen (REQ-040-19). */
  goHome(): void;
  /** Central error handling: 401 → gate, 409 `profile_required` → onboarding, else flash. */
  fail(err: unknown): void;
  flash(key: string): void;
  setOpportunities(list: Opportunity[] | null): void;
  updateOpportunity(next: Opportunity): void;
  setNotify(status: NotifyStatus | null): void;
  /** `PUT /me/profile`; returns field errors or `null` on success. */
  saveProfile(input: ProfileInput, from: "onboarding" | "profile"): Promise<FieldErrors | null>;
  changeLanguage(lang: Lang): Promise<void>;
}

export const AppContext = createContext<(AppState & AppActions) | null>(null);

export function useApp(): AppState & AppActions {
  const ctx = useContext(AppContext);
  if (!ctx) throw new Error("useApp outside <MiniApp>");
  return ctx;
}
