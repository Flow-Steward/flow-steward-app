import { useI18n } from "@/lib/i18n/useI18n";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { DsAlert, DsPageHeader } from "@/components/shared/design-system";
import { fetchJobApproval, submitApprovalDecision } from "./api";
import {
  approvalGateFromResponse,
  reviewWorkspaceFromApprovalGate,
  ReviewWorkspacePanel,
} from "./job-detail-review-panels";

/**
 * The approval alone, for an assigned approver whose places do not reach the run
 * (ADR 0076 section 8c, 2026-12-16): the run itself cannot be read, but the gate the
 * person is listed on can, and they decide it here. Nothing else of the run, its
 * workflow or its history is shown. Drawn only while the gate says they may decide.
 */
export function ApprovalOnlyPanel({ jobId }: Readonly<{ jobId: string }>) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const query = useQuery({
    queryKey: ["jobs", jobId, "approval-only"],
    queryFn: () => fetchJobApproval(jobId),
    enabled: Boolean(jobId),
    retry: false,
  });
  const mutation = useMutation({
    mutationFn: ({ threadId, payload }: { threadId: string; payload: Parameters<typeof submitApprovalDecision>[1] }) =>
      submitApprovalDecision(threadId, payload),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["jobs", jobId, "approval-only"] }),
  });
  const gate = approvalGateFromResponse(query.data);
  if (query.isLoading || gate.can_decide !== true) return null;
  const workspace = reviewWorkspaceFromApprovalGate(gate, true, t);
  return (
    <>
      <DsPageHeader
        description={t("react.jobs.approval_only_description", "You decide this approval. The run and its workflow are not shown to you.")}
        eyebrow={t("react.jobs.approval_only_eyebrow", "Approval")}
        title={String(gate.task_summary || t("react.jobs.approval_only_title", "Approval request"))}
      />
      {mutation.isError ? (
        <DsAlert title={mutation.error instanceof Error ? mutation.error.message : t("react.jobs.approval_only_failed", "The decision was not saved.")} tone="danger" />
      ) : null}
      {mutation.isSuccess ? <DsAlert title={t("react.jobs.approval_only_done", "Decision sent.")} tone="success" /> : null}
      <ReviewWorkspacePanel
        approvalGate={gate}
        canMutate
        isLoading={query.isFetching}
        onSubmit={async (threadId, payload) => {
          await mutation.mutateAsync({ threadId, payload });
        }}
        submitting={mutation.isPending}
        workspace={workspace}
      />
    </>
  );
}
