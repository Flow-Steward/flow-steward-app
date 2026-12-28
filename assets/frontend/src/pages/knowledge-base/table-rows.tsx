import { useState } from "react";

import { Pagination } from "@/components/shared/design-system";
import { PER_PAGE } from "@/pages/knowledge-base/use-server-page";

/** Apply local pagination only after the table's search and filters. */
export function useTableRows<T>(rows: T[], criteria: unknown) {
  const [perPage, setPerPage] = useState(PER_PAGE);
  const key = JSON.stringify([criteria, perPage]);
  const [position, setPosition] = useState({ key, page: 1 });
  const page = position.key === key ? Math.min(position.page, Math.max(1, Math.ceil(rows.length / perPage))) : 1;
  if (position.key !== key || position.page !== page) setPosition({ key, page });
  const footer = <Pagination onPageChange={next => setPosition({ key, page: next })} onPerPageChange={setPerPage} page={page} perPage={perPage} total={rows.length} />;
  return {
    items: rows.slice((page - 1) * perPage, page * perPage),
    footer,
    /** For a side table that is on the page only while it has rows, usually a few. */
    footerWhenLong: rows.length > PER_PAGE ? footer : null,
  };
}
