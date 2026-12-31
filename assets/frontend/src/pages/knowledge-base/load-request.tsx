import type { ReactNode } from "react";
import { Link } from "react-router";

import { AI_AGENTS_PATH } from "@/components/layout/agent-expiry-banner";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n/useI18n";
import { AgentCodeBlock } from "@/pages/settings/account/ai-agents-copy";

import "@/pages/settings/account/ai-agents.css";

/** A request that a person copies and sends to their own assistant. */
function AssistantRequest({ children, detail, note, prompt, title }: Readonly<{ children?: ReactNode; detail: string; note: string; prompt: string; title: string }>) {
  const { t } = useI18n();
  return (
    <section className="fs-card">
      <header className="fs-card-header">
        <h2 className="fs-card-title">{title}</h2>
        <p className="fs-card-description">{detail}</p>
      </header>
      <div className="fs-card-body">
        <AgentCodeBlock label={t("react.knowledge.first_hour_request", "Request for the assistant")} prose text={prompt} />
        <p className="fs-field-helper">{note}</p>
      </div>
      {children ? <footer className="fs-card-footer fs-knowledge-actions">{children}</footer> : null}
    </section>
  );
}

/** The request a person sends to their assistant with an original document. It works without
 * the plugin: everything the assistant has to observe is in the text. */
export function LoadRequest({ detail, name, title }: Readonly<{ detail: string; name: string; title: string }>) {
  const { t } = useI18n();
  const prompt = t(
    "react.knowledge.load_request",
    "Load the attached documents into the Flow Steward knowledge base “{name}”. First read which card types and fields it has, and show me which part or column of the documents goes into which field. If no type fits, propose one. Then prepare 5 to 10 cards and show them to me; load the rest after I agree. Make one card per product, price, service or rule. Copy prices, codes and dates with a program, do not retype them. Do not guess: leave empty what the documents do not say, and list the rows that are unclear. If two documents disagree, make both cards and link them as contradicting. Store the original documents in the knowledge base and name the document, with its page or row, as the source of each card. Save everything as one draft and do not publish it: I will check it and publish it myself. At the end compare the number of rows in the documents, cards in the draft and errors.",
    { name },
  );
  return (
    <AssistantRequest
      detail={detail}
      note={t("react.knowledge.load_privacy", "Your own ChatGPT or Claude reads the documents. When they hold personal data of customers, leave those columns out first.")}
      prompt={prompt}
      title={title}
    />
  );
}

/** The request for the description of a system. It names the plugin, because the skill in it
 * holds the standard that the cards have to follow. */
export function SystemRequest({ name }: Readonly<{ name: string }>) {
  const { t } = useI18n();
  const prompt = t(
    "react.knowledge.system_request",
    "Describe a system for the Flow Steward knowledge base “{name}”. Use the skill “flow-steward-describe-system” from the Flow Steward Developer plugin. If you do not have it, tell me and stop. First ask me which system it is and where its code, database structure, documents or API are, unless you know it already. If the knowledge base already describes the system, study only what changed. Do not guess: write down as a question what you could not find. Do not copy passwords, keys or personal data. If you are connected to Flow Steward, save the cards as one draft in this knowledge base and do not publish it: I will check it and publish it myself. If you are not connected, give me the folder with the description as a ZIP file. At the end tell me how many cards there are, what you left out and what you need to know from me.",
    { name },
  );
  return (
    <AssistantRequest
      detail={t("react.knowledge.system_request_detail", "Send this request to Claude Code, Codex or another assistant that works with files. It studies the system and prepares the cards. If it is connected to Flow Steward, they arrive in this knowledge base by themselves, as a draft.")}
      note={t("react.knowledge.system_request_plugin", "The assistant needs the Flow Steward Developer plugin: it teaches the assistant how to describe a system. A database password is not needed, so do not give it one.")}
      prompt={prompt}
      title={t("react.knowledge.system_request_title", "Let your assistant describe the system")}
    >
      <Button asChild variant="secondary"><Link to={AI_AGENTS_PATH}>{t("react.knowledge.system_plugin", "Get the plugin")}</Link></Button>
    </AssistantRequest>
  );
}
