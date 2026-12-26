import { DsSearchInput } from "@/components/ui/search-input";
import { useI18n } from "@/lib/i18n/useI18n";

export function NameSearch({ value, onChange }: Readonly<{ value: string; onChange: (value: string) => void }>) {
  const { t } = useI18n();
  const label = t("react.knowledge.search_name", "Search by name");
  return <DsSearchInput aria-label={label} onValueChange={onChange} placeholder={label} value={value} />;
}
