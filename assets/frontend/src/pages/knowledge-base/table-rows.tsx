import { useState } from "react";

import { Pagination } from "@/components/shared/design-system";

/** Apply local pagination only after the table's search and filters. */
export function useTableRows<T>(rows: T[], criteria: unknown) {
  const [perPage, setPerPage] = useState(20);
  const key = JSON.stringify([criteria, perPage]);
  const [position, setPosition] = useState({ key, page: 1 });
  const page = position.key === key ? Math.min(position.page, Math.max(1, Math.ceil(rows.length / perPage))) : 1;
  if (position.key !== key || position.page !== page) setPosition({ key, page });
  return {
    items: rows.slice((page - 1) * perPage, page * perPage),
    footer: <Pagination onPageChange={next => setPosition({ key, page: next })} onPerPageChange={setPerPage} page={page} perPage={perPage} total={rows.length} />,
  };
}
