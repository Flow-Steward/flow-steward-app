import { useI18n } from "@/lib/i18n/useI18n";
import { AgentCodeBlock } from "@/pages/settings/account/ai-agents-copy";

import "@/pages/settings/account/ai-agents.css";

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
    <section className="fs-card">
      <header className="fs-card-header">
        <h2 className="fs-card-title">{title}</h2>
        <p className="fs-card-description">{detail}</p>
      </header>
      <div className="fs-card-body">
        <AgentCodeBlock label={t("react.knowledge.first_hour_request", "Request for the assistant")} prose text={prompt} />
        <p className="fs-field-helper">{t("react.knowledge.load_privacy", "Your own ChatGPT or Claude reads the documents. When they hold personal data of customers, leave those columns out first.")}</p>
      </div>
    </section>
  );
}
