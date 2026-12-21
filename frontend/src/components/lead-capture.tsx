import type { Row } from "@/types";

const flags = [
  ["enabled", "Intelligent lead capture"],
  ["instagram", "Instagram lead capture"],
  ["messenger", "Facebook Messenger lead capture"],
  ["recognition", "Recognize returning customers"],
  ["assign", "Assign departments automatically"],
  ["handover", "Human handover on customer request"],
] as const;

export function LeadCapture({
  policy,
  departments,
  busy,
  onChange,
}: {
  policy: Row;
  departments: Row[];
  busy: boolean;
  onChange: (value: Row) => void;
}) {
  if (!policy) return null;
  const update = (field: string, value: unknown) =>
    onChange({ ...policy, [field]: value });
  return (
    <fieldset
      disabled={busy}
      className="my-5 rounded-xl border border-slate-300 p-4"
    >
      <legend className="px-2 font-semibold">Private lead capture</legend>
      <p>
        Ask for a callback only in private conversations. A refusal stops
        requests. Only a validated number and affirmative consent qualify a
        lead.
      </p>
      <div className="grid gap-x-5 md:grid-cols-2">
        {flags.map(([key, label]) => (
          <label key={key} className="check">
            <input
              type="checkbox"
              checked={policy[key]}
              onChange={(e) => update(key, e.target.checked)}
            />
            {label}
          </label>
        ))}
        <label>
          Contact request timing
          <select
            value={policy.timing}
            onChange={(e) => update("timing", Number(e.target.value))}
          >
            <option value={1}>First relevant reply</option>
            <option value={2}>Second relevant reply</option>
          </select>
        </label>
        <label>
          Contact request retry limit
          <select
            value={policy.retries}
            onChange={(e) => update("retries", Number(e.target.value))}
          >
            {[0, 1, 2, 3].map((n) => (
              <option key={n} value={n}>
                {n === 0
                  ? "No reminders"
                  : n === 1
                    ? "1 reminder"
                    : n + " reminders"}
              </option>
            ))}
          </select>
        </label>
      </div>
      <small>
        Recognition uses the same platform account and sender ID. Unassigned
        leads stay available to administrators. Human handover pauses AI replies
        until you resume the conversation.
      </small>
      <details className="mt-4">
        <summary className="cursor-pointer font-medium">
          Department response instructions
        </summary>
        <p>
          Choose the clarification to use when details are needed or the
          customer prefers chat. Wording follows the conversation language.
        </p>
        <div className="grid gap-3 md:grid-cols-2">
          {departments.map((d) => (
            <label key={d.id}>
              {d.name}
              <select
                value={policy.instructions?.[d.id] || "default"}
                onChange={(e) =>
                  update("instructions", {
                    ...policy.instructions,
                    [d.id]: e.target.value,
                  })
                }
              >
                <option value="default">Use the enquiry context</option>
                <option value="model">Ask which product or model</option>
                <option value="issue">Ask what went wrong</option>
                <option value="quantity">Ask how many units</option>
                <option value="city">Ask which city</option>
              </select>
            </label>
          ))}
        </div>
      </details>
    </fieldset>
  );
}
