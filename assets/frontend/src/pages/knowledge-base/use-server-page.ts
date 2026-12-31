import { useState } from "react";
import { useLocation, useSearchParams } from "react-router";

export const PER_PAGE = 20;
export const PAGE_SIZES: readonly number[] = [5, 10, 20, 50];

type Place = { page: number; perPage: number };

/** The page of a table that the server cuts. The address keeps it, so the way back from a card
 * leads to the same rows. */
export function useServerPage() {
  const [params, setParams] = useSearchParams();
  const { state } = useLocation();
  const [place, setPlace] = useState((): Place => {
    const size = Number(params.get("per_page"));
    return { page: Math.max(1, Math.trunc(Number(params.get("page"))) || 1), perPage: PAGE_SIZES.includes(size) ? size : PER_PAGE };
  });
  /** `also` names other parameters of the address that change with the page; an empty one goes. */
  const go = (next: Partial<Place>, also?: Record<string, string>) => {
    const { page, perPage } = { ...place, page: 1, ...next };
    if (page === place.page && perPage === place.perPage && !also) return;
    setPlace({ page, perPage });
    setParams((current) => {
      const changed = new URLSearchParams(current);
      changed.delete("page");
      changed.delete("per_page");
      Object.entries(also ?? {}).forEach(([name, value]) => (value ? changed.set(name, value) : changed.delete(name)));
      if (page > 1) changed.set("page", String(page));
      if (perPage !== PER_PAGE) changed.set("per_page", String(perPage));
      return changed;
    }, { replace: true, state });
  };
  return { ...place, go };
}
