import { useState } from "react";
import { Props, Row } from "@/types";
import { api, date } from "@/lib/client";
import { Brand } from "./dashboard";
import { Button } from "./ui/button";

export function FacebookEvidence({ proof }: { proof?: Row }) {
  if (!proof) return null;
  return (
    <span className="block text-xs leading-5 mt-1">
      {proof.hidden === false
        ? "Page confirmed · Public post · Reply unhidden"
        : proof.hidden
          ? "Reply hidden on Facebook"
          : "Reply visibility unknown"}
      {" · "}
      {date(proof.checked)}
      <br />
      {proof.customerMissing
        ? "Customer reports reply missing. Do not resend."
        : "Customer view unconfirmed."}{" "}
      {proof.url?.startsWith("https://www.facebook.com/") && (
        <a
          className="underline"
          href={proof.url}
          target="_blank"
          rel="noreferrer"
        >
          Open Facebook reply ↗
        </a>
      )}
    </span>
  );
}

type Controls = Pick<Props, "data" | "run" | "busy">;
export function InboxReply({
  thread,
  run,
  data,
  busy,
}: Controls & { thread: Row }) {
  const [target, set] = useState(0),
    [body, edit] = useState("");
  const options = thread.messages
    .filter((m: Row) => m.sender === "Customer")
    .reverse();
  const msg = options.find((m: Row) => m.id === target);
  return (
    <div className="grid gap-3">
      <select
        aria-label="Reply target"
        value={msg?.id || 0}
        onChange={(e) => {
          set(+e.target.value);
          edit("");
        }}
      >
        <option value={0}>Choose a comment or direct message</option>
        {options.map((m: Row) => (
          <option key={m.id} value={m.id}>
            {m.kind} · {date(m.source_time || m.created)} ·{" "}
            {m.body.slice(0, 80)}
          </option>
        ))}
      </select>
      {msg &&
        (msg.blocked ? (
          <p>{msg.blocked}</p>
        ) : (
          <>
            <small>
              {msg.kind === "Comment" ? "Public reply" : "Private reply"} ·
              Sending takes over this conversation
            </small>
            <textarea
              aria-label="Manual reply"
              maxLength={2000}
              value={body}
              onChange={(e) => edit(e.target.value)}
            />
            <Button
              disabled={busy || !body.trim()}
              onClick={async () => {
                if (
                  await run(
                    () =>
                      api("threads/" + thread.thread, {
                        action: "Reply",
                        message_id: msg.id,
                        text: body,
                      }),
                    data.demo ? "Preview" : "Queued for delivery",
                  )
                )
                  edit("");
              }}
            >
              {data.demo ? "Preview reply" : "Send reply"}
            </Button>
          </>
        ))}
    </div>
  );
}

function Heading({ c }: { c: Row }) {
  return (
    <>
      <div className="flex items-center gap-2 flex-wrap">
        <Brand p={c.customer.platform} />
        {c.picture?.startsWith("https://") && (
          <img
            src={c.picture}
            alt=""
            referrerPolicy="no-referrer"
            className="rounded-full size-8"
          />
        )}
        <b>{c.customer.name}</b>
        {c.customer.platform === "Facebook" && c.customer.identityNote && (
          <small>
            Facebook omitted the public comment author. No Messenger identity
            assumed.
          </small>
        )}
        <small>
          {date(c.timestamp)} · {c.language || "Unknown language"} ·{" "}
          {c.sentiment} · {c.intentLabel} ·{" "}
          {c.visibility === "Hidden" && c.customer.platform === "YouTube"
            ? "Held for review"
            : c.visibility}
        </small>
      </div>
      <p className="text-base whitespace-pre-wrap break-words">{c.text}</p>
      {c.url?.startsWith("https://") && (
        <a className="underline" href={c.url} target="_blank" rel="noreferrer">
          {c.preview || "View original post"} ↗
        </a>
      )}
      {c.permalink?.startsWith("https://www.facebook.com/") && (
        <a
          href={c.permalink}
          target="_blank"
          rel="noreferrer"
          className="underline"
        >
          View Facebook comment ↗
        </a>
      )}
      {c.parent && <small>In reply to {c.parent}</small>}
      {c.nested?.map((v: Row) => (
        <div className="pl-3 border-l" key={v.external}>
          <small>Reply · {date(v.timestamp)}</small>
          <p>{v.text}</p>
        </div>
      ))}
      {c.delivery && (
        <div aria-live="polite" className="rounded-lg p-3 bg-[var(--bg)]">
          <b>Reply · {c.delivery.status}</b>{" "}
          {c.delivery.source_time && date(c.delivery.source_time)}
          <p>{c.reply}</p>
          <small>{c.delivery.external}</small>
          <FacebookEvidence proof={c.delivery.facebookReply} />
          {c.delivery.error && <p role="alert">{c.delivery.error}</p>}
        </div>
      )}
    </>
  );
}
type Card = Controls & { c: Row };
function CommentCard({ c, run, busy, data }: Card) {
  const [body, edit] = useState(""),
    [history, show] = useState<Row>(),
    [notice, set] = useState("");
  const path = "comments/" + c.id;
  return (
    <section className="grid gap-3 min-w-0">
      <Heading c={c} />
      <div className="actions">
        <Button
          disabled={busy}
          variant="outline"
          onClick={async () =>
            show(
              history ? undefined : await run(() => api("threads/" + c.thread)),
            )
          }
        >
          {history ? "Close history" : "Conversation history"}
        </Button>
        {c.media && (
          <a href={"/api/media/" + c.media} target="_blank" rel="noreferrer">
            Preview media ↗
          </a>
        )}
      </div>
      {history?.messages.map((m: Row) => (
        <div key={m.id}>
          <small>
            {date(m.source_time || m.created)} · {m.sender} · {m.status}
          </small>
          <p>{m.body}</p>
        </div>
      ))}
      {data.admin &&
        (c.blocked ? (
          <small>{c.blocked}</small>
        ) : (
          (!c.delivery || c.delivery.status === "Failed") && (
            <>
              {c.suggestion && (
                <div className="border-l-2 border-[var(--accent)] pl-3">
                  <small>{c.source || "Suggested"} draft</small>
                  <p>{c.suggestion}</p>
                  <button
                    onClick={() => edit(c.suggestion)}
                    className="underline"
                  >
                    Use draft
                  </button>
                </div>
              )}
              <textarea
                placeholder="Write a public reply…"
                aria-label="Public reply"
                value={body}
                maxLength={2000}
                onChange={(e) => edit(e.target.value)}
              />
              <div className="actions">
                <Button
                  disabled={busy || !body.trim()}
                  onClick={async () => {
                    if (
                      await run(
                        () => api(path, { action: "Reply", text: body }),
                        data.demo ? "Preview" : "Queued for delivery",
                      )
                    )
                      edit("");
                  }}
                >
                  {data.demo ? "Preview reply" : "Send reply"}
                </Button>
                <Button
                  variant="outline"
                  disabled={busy}
                  onClick={async () => {
                    const r = await run(() => api(path + "/suggest", {}));
                    if (r)
                      set(
                        r.suggestion
                          ? r.source + " draft ready"
                          : "Review manually before replying",
                      );
                  }}
                >
                  Suggest reply
                </Button>
                <small>{notice}</small>
              </div>
            </>
          )
        ))}
    </section>
  );
}

function ReviewCard({ c, run, busy, data }: Card) {
  const yt = c.customer.platform === "YouTube";
  const labels: Record<string, string> = {
    Hide: yt ? "Hold for review" : "Hide on " + c.customer.platform,
    Restore: yt ? "Release" : "Unhide on " + c.customer.platform,
    Approve: "Approve locally",
    Reject: "Reject locally",
    Escalate: "Assign to Complaints",
  };
  return (
    <section className="grid gap-3 min-w-0">
      <div className="flex gap-3 items-center flex-wrap">
        <strong>
          {c.severity} risk · {c.category}
        </strong>
        <small>
          {c.status} ·{" "}
          {c.confidence
            ? Math.round(Number(c.confidence) * 100) + "% confidence"
            : "Confidence unavailable"}
        </small>
      </div>
      <Heading c={c} />
      <small>{c.reason || "Awaiting analysis"}</small>
      {data.admin && !["Deleted", "Queued"].includes(c.status) && (
        <div className="actions">
          <Button
            variant="outline"
            disabled={busy}
            onClick={() => run(() => api("comments/" + c.id + "/suggest", {}))}
          >
            Analyze
          </Button>
          {["Approve", "Reject", "Escalate", ...c.actions].map((action) => (
            <Button
              variant="outline"
              key={action}
              disabled={busy}
              onClick={() => {
                if (
                  c.actions.includes(action) &&
                  !confirm(
                    action === "Delete"
                      ? "Permanently delete this comment? This cannot be undone."
                      : labels[action] +
                          " this comment on " +
                          c.customer.platform +
                          "?",
                  )
                )
                  return;
                run(() =>
                  api("comments/" + c.id, {
                    action,
                    consent: action === "Delete",
                  }),
                );
              }}
            >
              {labels[action] || action}
            </Button>
          ))}
        </div>
      )}
      {c.history.length > 0 && (
        <details open={c.status === "Failed" || c.status === "Review"}>
          <summary>Moderation history ({c.history.length})</summary>
          {c.history.map((v: string, i: number) => (
            <p key={i}>{v}</p>
          ))}
        </details>
      )}
    </section>
  );
}

export function Engagement({ safety, ...props }: Props & { safety: boolean }) {
  const { data, search, run, busy } = props;
  const [platform, platformSet] = useState(""),
    [filter, select] = useState(""),
    [query, change] = useState("");
  const rows = data.comments.filter(
    (c) =>
      (!platform || c.customer.platform === platform) &&
      [search, query].every((q) =>
        [c.customer.name, c.text, c.external, c.category, c.preview]
          .join(" ")
          .toLowerCase()
          .includes(q.toLowerCase()),
      ) &&
      (!filter ||
        (safety
          ? filter === "Flagged"
            ? c.status === "Review"
            : filter === c.severity || filter === c.visibility
          : (filter === "Replied") ===
            ["Sent", "Delivery Verified"].includes(c.delivery?.status))),
  );
  const Item = safety ? ReviewCard : CommentCard;
  return (
    <>
      <div className="heading">
        <h1>{safety ? "Moderation Center" : "Comments"}</h1>
        <small>{rows.length} results</small>
      </div>
      <div className="actions mb-4">
        <input
          type="search"
          aria-label="Search comments"
          placeholder="Search by name or comment"
          value={query}
          onChange={(e) => change(e.target.value)}
        />
        <select
          value={platform}
          aria-label="Platform"
          onChange={(e) => platformSet(e.target.value)}
        >
          <option value="">All platforms</option>
          {["Instagram", "Facebook", "YouTube"].map((p) => (
            <option key={p}>{p}</option>
          ))}
        </select>
        <select
          value={filter}
          aria-label="Filter comments"
          onChange={(e) => select(e.target.value)}
        >
          <option value="">All comments</option>
          {(safety
            ? ["Flagged", "High", "Medium", "Low", "Hidden"]
            : ["Replied", "Unreplied"]
          ).map((p) => (
            <option key={p}>{p}</option>
          ))}
        </select>
        {data.admin &&
          !data.demo &&
          data.accounts
            .filter(
              (a) =>
                a.status === "Connected" &&
                a.platform !== "WhatsApp" &&
                (!platform || a.platform === platform),
            )
            .map((a) => (
              <Button
                key={a.id}
                variant="outline"
                disabled={busy}
                onClick={() =>
                  run(
                    () => api("accounts/" + a.id, { action: "Sync Comments" }),
                    "Sync complete",
                  )
                }
              >
                Sync {a.platform}
              </Button>
            ))}
      </div>
      <div className="grid gap-4">
        {rows.map((c) => (
          <Item key={c.id} c={c} {...props} />
        ))}
        {!rows.length && <section>No matching comments.</section>}
      </div>
    </>
  );
}
