/**
 * Top-level route table. The user mini app (040) is the default; other apps mount by
 * path prefix. T-16 adds the admin pages (050) here, e.g.
 *
 *   { id: "admin", match: isAdminPath, render: () => <AdminApp /> }
 *
 * with `AdminApp` lazy-loaded from `web/src/pages/admin/`.
 */
import type { ReactNode } from "react";
import { MiniAppEntry } from "./app/MiniAppEntry";

export interface AppRoute {
  id: string;
  match(pathname: string): boolean;
  render(): ReactNode;
}

/** `/admin` and anything below it (reserved for 050). */
export const isAdminPath = (pathname: string) => pathname === "/admin" || pathname.startsWith("/admin/");

export const ROUTES: AppRoute[] = [];

export function resolveRoute(pathname: string, routes: readonly AppRoute[] = ROUTES): AppRoute | null {
  return routes.find((r) => r.match(pathname)) ?? null;
}

export default function App({ pathname = window.location.pathname }: { pathname?: string }) {
  const route = resolveRoute(pathname);
  return route ? <>{route.render()}</> : <MiniAppEntry />;
}
