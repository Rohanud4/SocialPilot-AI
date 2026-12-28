"use client";
import { useEffect, useState } from "react";
import { api, date } from "@/lib/client";
import { Props, Row } from "@/types";
import { Button } from "./ui/button";

const switches: Record<string, string> = {
  enabled: "Process new Meta comments",
  manual: "Review moderation and unsolicited follow-ups",
  replies: "Public replies",
  leads: "Capture sales inquiries",
  extract: "Validate mobile numbers",
  products: "Identify products",
  dedup: "Group related inquiries",
  negative: "Detect negative experiences",
  tickets: "Create complaint tickets",
  assign: "Route to departments",
  apology: "Send apology DMs",
  callbackDM: "Privately acknowledge explicit callbacks on verified channels",
  consentDM: "Ask privately for callback consent",
  hide: "Hide eligible violations",
};
const states = [
  "New",
  "Pending Information",
  "Assigned",
  "In Progress",
  "Resolved",
  "Closed",
];

export function CommentCases({
  data,
  run,
  busy,
  go,
  initial = "",
}: Props & { initial?: string }) {
  const [config, setConfig] = useState<Row>(),
    [result, setResult] = useState<Row>(),
    [error, fail] = useState(""),
    [filters, set] = useState<Row>({ kind: initial, page: 1 }),
    [version, reload] = useState(0);
  useEffect(() => {
    if (data.admin)
      api("comment-policy")
        .then(setConfig)
        .catch((e) => fail(e.message));
  }, [data.admin]);
  useEffect(() => {
    let active = true;
    const { search = "", ...rest } = filters;
    async function load() {
      try {
        const response = await api(
          "comment-cases/search?" +
            new URLSearchParams(
              Object.entries(rest)
                .filter(([, v]) => v !== "")
                .map(([k, v]) => [k, String(v)]),
            ),
          { search },
        );
        if (active) {
          setResult(response);
          fail("");
        }
      } catch (e: any) {
        if (active) fail(e.message);
      }
    }
    const once = setTimeout(load, 250),
      timer = setInterval(() => {
        if (!document.hidden) load();
      }, 7000);
    return () => {
      active = false;
      clearTimeout(once);
      clearInterval(timer);
    };
  }, [filters, version]);
  const p = config?.policy;
  const update = (key: string, value: any) =>
    setConfig({ ...config, policy: { ...p, [key]: value } });
  const filter = (key: string, value: string) =>
    set({ ...filters, [key]: value, page: 1 });
  const refresh = () => reload((i) => i + 1);
  function change(row: Row, patch: Row) {
    run(
      () => api("complaints/" + row.id, { status: row.status, ...patch }),
      "Ticket updated",
    ).then(refresh);
  }
  return (
    <div className="grid gap-4">
      {error && <p role="alert">{error}</p>}
      {p && (
        <details className="card p-5">
          <summary className="cursor-pointer font-semibold">
            Comment automation ·{" "}
            {p.enabled ? (p.manual ? "Review mode" : "Active") : "Off"}
          </summary>
          <p className="my-3">
            Negative feedback goes to Complaints for review. Eligible customers
            receive a private apology only. A verified private reply is required
            before deleting a complaint. Applies to new Facebook and Instagram
            comments. Existing channel permissions and human takeover still
            apply. Other private follow-ups{" "}
            {config?.private ? "enabled" : "locked"} · Callback DMs{" "}
            {p.callbackDM ? "enabled on verified channels" : "off"} · Live
            hiding {config?.hide ? "enabled" : "locked"} · Policy deletion{" "}
            {p.deleteViolations && config?.hide ? "enabled" : "off"} · WhatsApp{" "}
            {config?.whatsapp ? "enabled" : "off"}.
          </p>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {Object.entries(switches).map(([key, label]) => (
              <label key={key} className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={p[key]}
                  onChange={(e) => update(key, e.target.checked)}
                />
                {label}
              </label>
            ))}
            {Object.entries({
              threshold: "Confidence (0.75–1)",
              hourly: "Private replies per hour",
              cooldown: "DM cooldown in minutes",
              retries: "Temporary failure retries",
              signature: "Signature",
            }).map(([k, v]) => (
              <label key={k}>
                {v}
                <input
                  type={typeof p[k] === "number" ? "number" : "text"}
                  step="any"
                  value={p[k]}
                  onChange={(e) =>
                    update(
                      k,
                      typeof p[k] === "number"
                        ? Number(e.target.value)
                        : e.target.value,
                    )
                  }
                />
              </label>
            ))}
            {Object.entries({
              language: ["Auto", "English", "Hindi", "Marathi", "Hinglish"],
              tone: ["Professional", "Warm"],
            }).map(([k, values]) => (
              <label key={k}>
                Private reply {k}
                <select
                  value={p[k]}
                  onChange={(e) => update(k, e.target.value)}
                >
                  {values.map((v) => (
                    <option key={v}>{v}</option>
                  ))}
                </select>
              </label>
            ))}
          </div>
          <fieldset className="my-4 flex flex-wrap gap-3">
            <legend>Eligible hide categories</legend>
            {[
              "Spam",
              "Scam",
              "Abusive language",
              "Harassment",
              "Threatening content",
            ].map((v) => (
              <label key={v}>
                <input
                  type="checkbox"
                  checked={p.categories.includes(v)}
                  onChange={(e) =>
                    update(
                      "categories",
                      e.target.checked
                        ? [...p.categories, v]
                        : p.categories.filter((k: string) => v !== k),
                    )
                  }
                />{" "}
                {v}
              </label>
            ))}
          </fieldset>
          <fieldset className="my-4 rounded-lg border p-3">
            <legend>Permanent deletion after verified apology</legend>
            <label>
              <input
                type="checkbox"
                checked={!!p.deleteViolations}
                onChange={(e) => update("deleteViolations", e.target.checked)}
              />{" "}
              Authorize automatic deletion for selected categories
            </label>
            <p className="my-2 text-sm">
              Saving this policy authorizes permanent removal without individual
              approval for new matching violations. Genuine product feedback
              stays in review. Requires live moderation, complaint tickets,
              private apologies and at least 90% confidence.
            </p>
            <div className="flex flex-wrap gap-3">
              {[
                "Spam",
                "Scam",
                "Abusive language",
                "Harassment",
                "Threatening content",
                "Negative product feedback",
              ].map((v) => (
                <label key={v}>
                  <input
                    type="checkbox"
                    disabled={!p.deleteViolations}
                    checked={(p.deleteCategories || []).includes(v)}
                    onChange={(e) =>
                      update(
                        "deleteCategories",
                        e.target.checked
                          ? [...(p.deleteCategories || []), v]
                          : p.deleteCategories.filter(
                              (name: string) => name !== v,
                            ),
                      )
                    }
                  />{" "}
                  {v}
                </label>
              ))}
            </div>
            {p.deleteCategories?.includes("Negative product feedback") && (
              <label className="block mt-3">
                Eligible post or Reel IDs, separated by commas
                <input
                  value={p.feedbackScope || ""}
                  onChange={(e) => update("feedbackScope", e.target.value)}
                />
                <small>
                  Only explicit requests from the commenter to remove their own
                  product feedback qualify. Damage and refund reports stay in
                  review. Select only posts where removal is permitted.
                </small>
              </label>
            )}
            {p.deleteViolations &&
              (!config?.hide ||
                p.manual ||
                !config?.private ||
                !p.apology ||
                !p.negative ||
                !p.tickets ||
                !p.enabled) && (
                <p role="alert">
                  Paused. Check moderation, review mode, private replies and
                  complaint settings.
                </p>
              )}
          </fieldset>
          <Button
            disabled={
              busy || (p.deleteViolations && !p.deleteCategories?.length)
            }
            onClick={() =>
              run(() => api("comment-policy", p), "Comment policy saved").then(
                (r) => {
                  if (r) {
                    setConfig(r);
                    refresh();
                  }
                },
              )
            }
          >
            Save policy
          </Button>
          <details className="mt-4">
            <summary>Verified product information</summary>
            {data.products.map((product) => (
              <form
                className="grid gap-2 my-3 sm:grid-cols-2"
                key={product.id}
                onSubmit={(e) => {
                  e.preventDefault();
                  const values = Object.fromEntries(
                    new FormData(e.currentTarget),
                  );
                  run(
                    () =>
                      api(
                        "products/" + product.id + "/details",
                        {
                          ...values,
                          image: values.image || null,
                          url: values.url || null,
                        },
                        "PUT",
                      ),
                    "Catalogue updated",
                  ).then(refresh);
                }}
              >
                <strong>{product.name}</strong>
                {["price", "currency", "description", "url", "image"].map(
                  (k) => (
                    <label key={k}>
                      {k}
                      <input
                        type={["url", "image"].includes(k) ? "url" : "text"}
                        name={k}
                        defaultValue={
                          product.details?.[k] ??
                          (k === "currency" ? "INR" : "")
                        }
                      />
                    </label>
                  ),
                )}
                <Button type="submit" disabled={busy}>
                  Save product
                </Button>
              </form>
            ))}
          </details>
        </details>
      )}
      <div className="card p-5 grid gap-4">
        <div className="actions">
          {["", "Lead", "Complaint", "Review", "Feedback"].map((k) => (
            <Button
              key={k}
              variant={filters.kind === k ? "default" : "outline"}
              onClick={() => set({ kind: k, page: 1 })}
            >
              {k || "All comments"}
            </Button>
          ))}
        </div>
        <div className="grid sm:grid-cols-3 lg:grid-cols-4 gap-2">
          {Object.entries({
            search: "Customer or phone",
            product: "Product",
            start: "From (IST)",
            end: "To (IST)",
          }).map(([k, v]) => (
            <label key={k}>
              {v}
              <input
                type={["start", "end"].includes(k) ? "date" : "search"}
                value={filters[k] || ""}
                onChange={(e) => filter(k, e.target.value)}
              />
            </label>
          ))}
          {Object.entries({
            platform: ["Instagram", "Facebook"],
            department: data.departments.map((d) => d.name),
            status: [
              ...states,
              "Pending Consent",
              "Confirmed",
              "Declined",
              "Review",
              "Retained",
            ],
          }).map(([k, values]) => (
            <label key={k}>
              {k}
              <select
                value={filters[k] || ""}
                onChange={(e) => filter(k, e.target.value)}
              >
                <option value="">All</option>
                {values.map((v) => (
                  <option key={v}>{v}</option>
                ))}
              </select>
            </label>
          ))}
          <label>
            Order
            <select
              value={filters.oldest || "false"}
              onChange={(e) => filter("oldest", e.target.value)}
            >
              <option value="false">Newest first</option>
              <option value="true">Oldest first</option>
            </select>
          </label>
        </div>
        {result && (
          <>
            <div className="flex flex-wrap gap-3">
              {Object.entries(result.totals).map(([k, v]) => (
                <span key={k} className="crmState">
                  {k} · {String(v)}
                </span>
              ))}
            </div>
            <details>
              <summary>Products and departments</summary>
              {[result.products, result.teams].map((group, i) => (
                <p key={i}>
                  {Object.entries(group)
                    .map(([k, v]) => k + " (" + v + ")")
                    .join(" · ")}
                </p>
              ))}
            </details>
          </>
        )}
      </div>
      {!result && !error && <p>Loading cases…</p>}
      {result?.total === 0 && (
        <p>
          No matching cases. New comments appear here when comment processing is
          enabled.
        </p>
      )}
      {result?.rows.map((r: Row) => (
        <article className="card p-5 grid gap-3" key={r.id}>
          <div className="spread">
            <strong>
              #{r.id} · {r.name} · {r.platform}
            </strong>
            <span className="crmState">
              {r.kind} · {r.status}
            </span>
          </div>
          <small>
            {date(r.time || r.created)} · {r.team} · {r.priority} priority ·{" "}
            {r.product} · {r.category}
          </small>
          <p>{r.text || "Content expired"}</p>
          <small>
            {r.language} · {r.sentiment} · {r.provider} · {r.visibility} ·
            {r.phone && "Contact captured · "}
            {r.consent === "yes"
              ? "Consent granted"
              : r.consent === "no"
                ? "Consent declined"
                : "Pending consent"}{" "}
            {r.phone}
            {r.lead && " · Lead #" + r.lead}{" "}
            {r.parent && " · Follow-up to #" + r.parent}
          </small>
          <p>
            Public reply ·{" "}
            {r.publicStatus === "Delivery Verified"
              ? "Verified by provider"
              : r.publicStatus === "Sent"
                ? "Submitted · verification pending"
                : r.publicStatus}{" "}
            {r.publicError}
          </p>
          {r.followUp && (
            <b>Manual follow-up required · Private DM blocked or unconfirmed</b>
          )}
          {r.dm && (
            <div className="border-l-2 pl-3">
              <b>
                Private reply ·{" "}
                {r.dmStatus === "Sent"
                  ? "API accepted"
                  : r.dmStatus === "Delivery Verified"
                    ? "Provider readback"
                    : r.dmStatus}
              </b>
              <p>{r.dm}</p>
              <small>{r.dmError}</small>
            </div>
          )}
          <details>
            <summary>Source and moderation</summary>
            <p>{r.caption}</p>
            <p>{r.details?.description}</p>
            {r.details?.url && (
              <a href={r.details.url} target="_blank" rel="noreferrer">
                Product page
              </a>
            )}
            {r.details?.image && (
              <a href={r.details.image} target="_blank" rel="noreferrer">
                {" "}
                · Product image
              </a>
            )}
            <p>
              {r.username} · {r.platformId} · Post {r.post} · Comment{" "}
              {r.external} · Thread #{r.thread}
            </p>
            <p>
              {r.reason} · {r.confidence || "No score"} · {r.moderation}
            </p>
            {r.resolved && <p>Resolved {date(r.resolved)}</p>}
            {/^https:\/\//.test(r.url) && (
              <a href={r.url} target="_blank" rel="noreferrer">
                View post
              </a>
            )}
          </details>
          <div className="actions">
            {r.kind === "Complaint" && !r.parent && (
              <>
                <select
                  aria-label="Ticket status"
                  disabled={busy}
                  value={r.status}
                  onChange={(e) => change(r, { status: e.target.value })}
                >
                  {states.map((v) => (
                    <option key={v}>{v}</option>
                  ))}
                </select>
                {data.admin && (
                  <select
                    aria-label="Assign department"
                    value=""
                    disabled={busy}
                    onChange={(e) =>
                      change(r, {
                        department: Number(e.target.value),
                        status: "Assigned",
                      })
                    }
                  >
                    <option value="" disabled>
                      Assign department
                    </option>
                    {data.departments
                      .filter((d) => d.enabled)
                      .map((d) => (
                        <option key={d.id} value={d.id}>
                          {d.name}
                        </option>
                      ))}
                  </select>
                )}
              </>
            )}
            <button className="link" onClick={() => go("Unified Inbox")}>
              Unified Inbox
            </button>
            {data.admin && (
              <button className="link" onClick={() => go("Moderation Center")}>
                Moderation Center
              </button>
            )}
          </div>
        </article>
      ))}
      {result && (
        <div className="actions">
          <Button
            disabled={filters.page <= 1}
            variant="outline"
            onClick={() => set({ ...filters, page: filters.page - 1 })}
          >
            Previous
          </Button>
          Page {filters.page} · {result.total} results
          <Button
            variant="outline"
            disabled={filters.page * 20 >= result.total}
            onClick={() => set({ ...filters, page: filters.page + 1 })}
          >
            Next
          </Button>
        </div>
      )}
    </div>
  );
}
