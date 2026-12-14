/**
 * Top-level route table. The user mini app (040) is the default; other apps mount by
 * path prefix. `/admin` is the admin mini app of 050 (dashboard and decision trace),
 * lazy-loaded from `web/src/pages/admin/` so the user bundle does not carry it.
 */
import { lazy, Suspense, type ReactNode } from "react";
import { MiniAppEntry } from "./app/MiniAppEntry";

const AdminEntry = lazy(() => import("./pages/admin/AdminApp"));

export interface AppRoute {
  id: string;
  match(pathname: string): boolean;
  render(): ReactNode;
}

/** `/admin` and anything below it (050 admin mini app). */
export const isAdminPath = (pathname: string) => pathname === "/admin" || pathname.startsWith("/admin/");

export const ROUTES: AppRoute[] = [
  {
    id: "admin",
    match: isAdminPath,
    render: () => (
      <Suspense fallback={null}>
        <AdminEntry />
      </Suspense>
    ),
  },
];

export function resolveRoute(pathname: string, routes: readonly AppRoute[] = ROUTES): AppRoute | null {
  return routes.find((r) => r.match(pathname)) ?? null;
}

export default function App({ pathname = window.location.pathname }: { pathname?: string }) {
  const route = resolveRoute(pathname);
  return route ? <>{route.render()}</> : <MiniAppEntry />;
}
