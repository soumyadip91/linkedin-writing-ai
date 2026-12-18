import { CLASSIFICATION_LABELS } from "@/lib/resources";

export function ClassificationPicker({
  value,
  onChange,
  idPrefix,
}: {
  value: string[];
  onChange: (next: string[]) => void;
  idPrefix: string;
}) {
  return (
    <fieldset className="grid gap-2">
      <legend className="mb-1 text-sm font-medium">How should this be used?</legend>
      {Object.entries(CLASSIFICATION_LABELS).map(([key, { label, help }]) => {
        const id = `${idPrefix}-${key}`;
        const checked = value.includes(key);
        return (
          <label key={key} htmlFor={id} className="flex cursor-pointer items-start gap-2 text-sm">
            <input
              id={id}
              type="checkbox"
              className="mt-1"
              checked={checked}
              onChange={() => onChange(checked ? value.filter((v) => v !== key) : [...value, key])}
            />
            <span>
              <span className="font-medium">{label}</span>
              <span className="block text-xs text-muted-foreground">{help}</span>
            </span>
          </label>
        );
      })}
    </fieldset>
  );
}
