import { Fragment, useMemo, type PropsWithChildren } from "react";

import { Navigate, useLocation, useParams } from "react-router";

import { RequireAdmin } from "@/lib/auth/guards";
import { sessionAccessKey } from "@/lib/auth/session-state";
import { useAuth } from "@/lib/auth/useAuth";
import { useBuildsWorkflowsInPlaces } from "@/lib/auth/workflow-authoring";
import { useWorkflowAuthoring } from "@/pages/workflows/shared/workflow-authoring";

/**
 * Gate the workflow builder. An administrator opens it as before ({@link RequireAdmin}).
 * A person who builds the workflows of their places (ADR 0076 §8c) opens it for a
 * workflow the server lists with `can_manage`, and is sent to the workflow's page
 * for any other; everyone else is sent there too. The server stays the authority.
 */
export function RequireWorkflowBuilder({ children }: Readonly<PropsWithChildren>) {
  const placeAuthor = useBuildsWorkflowsInPlaces();
  if (!placeAuthor) return <RequireAdmin>{children}</RequireAdmin>;
  return <PlaceWorkflowBuilderGate>{children}</PlaceWorkflowBuilderGate>;
}

function PlaceWorkflowBuilderGate({ children }: Readonly<PropsWithChildren>) {
  const auth = useAuth();
  const accessKey = useMemo(() => sessionAccessKey(auth.session), [auth.session]);
  const location = useLocation();
  const { workflowId = "" } = useParams();
  const authoring = useWorkflowAuthoring(workflowId);

  if (auth.status === "loading" || authoring.pending) {
    return null;
  }
  if (!authoring.canAuthor) {
    const builderSuffix = "/builder";
    const readOnlyPath = location.pathname.endsWith(builderSuffix)
      ? location.pathname.slice(0, -builderSuffix.length)
      : "/registry/workflows";
    return <Navigate replace to={`${readOnlyPath}${location.search}`} />;
  }
  return <Fragment key={accessKey}>{children}</Fragment>;
}
