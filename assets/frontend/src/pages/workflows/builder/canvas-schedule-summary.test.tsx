import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fetchWorkflowLinkedProjects } from "../shared/project-context";
import { fetchProjectScheduledJobs } from "@/pages/projects/scheduled-jobs/api";
import { CanvasScheduleSummary } from "./canvas-schedule-summary";
vi.mock("../shared/project-context",()=>({fetchWorkflowLinkedProjects:vi.fn()}));
vi.mock("@/lib/auth/useAuth", () => ({ useAuth: () => ({ session: null }) }));
vi.mock("@/pages/projects/scheduled-jobs/api",()=>({fetchProjectScheduledJobs:vi.fn()}));
function renderSummary(projectHint="") { return render(<QueryClientProvider client={new QueryClient({defaultOptions:{queries:{retry:false}}})}><CanvasScheduleSummary workflowId="safe" projectHint={projectHint}/></QueryClientProvider>); }
beforeEach(()=>vi.clearAllMocks());
it("uses the selected accessible project's actual schedules, timezone and status without input values", async()=>{
 vi.mocked(fetchWorkflowLinkedProjects).mockResolvedValue([{id:"one",name:"One"},{id:"two",name:"Two"}]);
 vi.mocked(fetchProjectScheduledJobs).mockResolvedValue({project_id:"two",timezone_context:{},runs:[],jobs:[{id:"a",workflow_id:"safe",cron_expr:"0 9 * * *",schedule_timezone:"Europe/Berlin",enabled:false,inputs:{token:"NEVER_RENDER"}},{id:"b",workflow_id:"other",cron_expr:"OTHER_SCHEDULE"}]});
 renderSummary("two");
 await waitFor(() => expect(screen.getByText(/0 9 \* \* \* · Europe\/Berlin · Paused/)).toBeVisible());
 expect(fetchProjectScheduledJobs).toHaveBeenCalledWith("two");
 expect(document.body).not.toHaveTextContent(/NEVER_RENDER|OTHER_SCHEDULE/);
});
it("does not guess a project when multiple projects are linked", async()=>{
 vi.mocked(fetchWorkflowLinkedProjects).mockResolvedValue([{id:"one",name:"One"},{id:"two",name:"Two"}]);
 renderSummary();
 await waitFor(() => expect(screen.getByText(/Choose a linked project in Schedules/)).toBeVisible());
 expect(fetchProjectScheduledJobs).not.toHaveBeenCalled();
});
it("keeps unauthorized project hints out of schedule reads", async()=>{
 vi.mocked(fetchWorkflowLinkedProjects).mockResolvedValue([{id:"one",name:"One"}]);
 renderSummary("denied");
 await waitFor(() => expect(screen.getByText(/Choose a linked project in Schedules/)).toBeVisible());
 expect(fetchProjectScheduledJobs).not.toHaveBeenCalled();
});

it("reuses linked projects already read for the same actor by the Builder", async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  client.setQueryData(["workflows", "safe", "hook-projects", JSON.stringify(["", ""])], [{ id: "p", name: "Cached project" }]);
  vi.mocked(fetchProjectScheduledJobs).mockResolvedValue({ project_id: "p", timezone_context: {}, runs: [], jobs: [] });
  render(<QueryClientProvider client={client}><CanvasScheduleSummary workflowId="safe" projectHint="p" /></QueryClientProvider>);
  await waitFor(() => expect(screen.getByText("Cached project")).toBeVisible());
  expect(fetchWorkflowLinkedProjects).not.toHaveBeenCalled();
});
