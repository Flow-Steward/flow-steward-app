import { useEffect } from "react";

import { Pagination } from "@/components/shared/design-system";
import { PAGE_SIZES, type useServerPage } from "@/pages/knowledge-base/use-server-page";

export function ServerPagination({ at, total }: Readonly<{ at: ReturnType<typeof useServerPage>; total: number }>) {
  const last = Math.max(1, Math.ceil(total / at.perPage));
  // The rows of the last page may be gone by the time it is opened.
  useEffect(() => {
    if (at.page > last) at.go({ page: last });
  });
  return <Pagination onPageChange={(page) => at.go({ page })} onPerPageChange={(perPage) => at.go({ perPage })} page={Math.min(at.page, last)} perPage={at.perPage} perPageOptions={PAGE_SIZES} total={total} />;
}
