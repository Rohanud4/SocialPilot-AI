import { useState, useEffect } from "react";
import { Props, Row } from "@/types";
import { api, date, scheduleUTC } from "@/lib/client";
import { Button } from "./ui/button";
import { Activity, Brand } from "./dashboard";
import { Engagement, InboxReply, FacebookEvidence } from "./engagement";
import { WhatsApp } from "./demo";
import { LeadCapture } from "./lead-capture";
import { ReplyControls } from "./reply-controls";
export function Records({
  data: d,
  run,
  go,
  page,
  search,
  busy,
}: Props & { page: string }) {
  const [edit, set] = useState<Row>(),
    [sel, select] = useState(0),
    [hist, history] = useState<Row>(),
    [historyError, setHistoryError] = useState(""),
    [filter, F] = useState(""),
    [dep, D] = useState(0),
    [status, S] = useState(""),
    [changes, C] = useState<Row>({});
  const cfg = { ...d.settings, ...changes };
  const replyAccess = !d.demo && d.connections?.writes?.includes("reply");
  const pending = Object.keys(changes).some(
    (k) => changes[k] !== d.settings[k],
  );
  const call = (path: string, body: Row = {}, msg = "Saved", method?: string) =>
    run(async () => {
      const r = await api(path, body, method);
      if (r.url) location.href = r.url;
      return r;
    }, msg);
  const action = (path: string, a: string, extra: Row = {}) =>
    call(path, { action: a, ...extra });
  const btn = (label: string, fn: () => void) => (
    <Button key={label} disabled={busy} variant="outline" onClick={fn}>
      {label}
    </Button>
  );
  const departments = (
    value: number,
    fn: (n: number) => void,
    placeholder = "All departments",
  ) => (
    <select
      aria-label="Department"
      value={value || 0}
      onChange={(e) => fn(+e.target.value)}
    >
      <option value={0}>{placeholder}</option>
      {d.departments.map((v) => (
        <option key={v.id} value={v.id}>
          {v.name}
        </option>
      ))}
    </select>
  );
  const product = (id: number) =>
    d.products.find((p) => p.id === id)?.name || "Unknown product";
  const match = (r: Row) =>
    JSON.stringify(r).toLowerCase().includes(search.toLowerCase()) &&
    (!filter || [r.platform, r.customer?.platform].includes(filter)) &&
    (!dep || r.department === dep) &&
    (!status || r.status === status);
  const inbox = page === "Unified Inbox";
  const threads = d.threads.filter(match),
    t = threads.find((v) => v.id === sel) || threads[0];
  useEffect(() => {
    const id = t?.id;
    if (!inbox || !id) return;
    let active = true, pending = false;
    setHistoryError("");
    async function refresh() {
      if (pending || document.hidden) return;
      pending = true;
      try {
        const result = await api("threads/" + id);
        if (active) {
          history(result);
          setHistoryError("");
        }
      } catch (error) {
        if (active) setHistoryError(error instanceof Error ? error.message : "History unavailable");
      } finally {
        pending = false;
      }
    }
    void refresh();
    const timer = setInterval(refresh, 2000);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      active = false;
      clearInterval(timer);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [inbox, t?.id]);
  const comments = page === "Comments" || page === "Moderation Center",
    leads = page === "Leads",
    depart = page === "Departments",
    logs = page === "Activity Logs",
    settings = page === "Settings",
    ai = page === "AI Agent Configuration";
  const rows = (
    leads
      ? d.leads
      : depart
        ? d.departments
        : logs
          ? d.activity
          : d.posts.filter((p) =>
              page === "Scheduled Posts"
                ? [
                    "Scheduled",
                    "Awaiting approval",
                    "Processing",
                    "Uploading",
                    "Queued",
                    "Publishing",
                    "Failed",
                    "Review",
                  ].includes(p.status)
                : !["Awaiting approval", "Cancelled"].includes(p.status) &&
                  (p.status !== "Scheduled" || new Date(p.due) <= new Date()),
            )
  ).filter(match);
  const openThread = (a: string, extra: Row = {}) =>
    action("threads/" + t.id, a, extra);
  if (comments)
    return (
      <Engagement
        {...{ data: d, run, busy, search, go }}
        safety={page === "Moderation Center"}
      />
    );
  return (
    <>
      <div className="heading">
        <h1>{page}</h1>
        {depart &&
          btn("New department", () =>
            set({
              name: "",
              description: "",
              keywords: "",
              optin: false,
              enabled: true,
            }),
          )}
      </div>
      {!settings && !ai && !depart && (
        <div className="actions mb-4">
          <select
            value={filter}
            aria-label="Platform"
            onChange={(e) => F(e.target.value)}
          >
            <option value="">All platforms</option>
            {["Instagram", "Facebook", "YouTube", "WhatsApp"].map((p) => (
              <option key={p}>{p}</option>
            ))}
          </select>
          {(inbox || leads) && departments(dep, D)}
          {(inbox || leads || comments) && (
            <select
              value={status}
              aria-label="Status"
              onChange={(e) => S(e.target.value)}
            >
              <option value="">All statuses</option>
              {(inbox
                ? ["Open", "Closed"]
                : Array.from(
                    new Set(
                      (leads ? d.leads : d.comments).map((r) => r.status),
                    ),
                  )
              ).map((s) => (
                <option key={s}>{s}</option>
              ))}
            </select>
          )}
        </div>
      )}
      {inbox ? (
        <div className="split inbox">
          <section className="scroll">
            {threads.length === 0 && "No conversations"}
            {threads.map((v) => (
              <button
                key={v.id}
                className={"line " + (v.id === t?.id ? "selected" : "")}
                onClick={() => {
                  select(v.id);

                  action("threads/" + v.id, "Read");
                }}
              >
                <Brand p={v.customer.platform} />
                <div>
                  <b>
                    {v.customer.name} {v.unread ? "(" + v.unread + ")" : ""}
                  </b>
                  <small>{v.last}</small>
                  <small>
                    {v.owner} · {v.status}
                  </small>
                </div>
              </button>
            ))}
          </section>
          {t && (
            <section>
              <h2>
                {t.customer.picture && (
                  <img
                    alt=""
                    referrerPolicy="no-referrer"
                    className="inline-block rounded-full mr-2"
                    width={32}
                    height={32}
                    src={t.customer.picture}
                  />
                )}
                {t.customer.name} · {t.customer.platform}
              </h2>
              {t.customer.identityNote && (
                <small>{t.customer.identityNote}</small>
              )}
              <p>
                {product(t.product)} · {t.customer.phone || "No contact"} ·
                Consent {t.customer.consent} ·{" "}
                {hist?.thread === t.id && hist?.leads.join(", ")}
              </p>
              {hist?.thread === t.id && hist?.captureStage && (
                <small>
                  Lead capture ·{" "}
                  {hist.captureStage.replaceAll("_", " ").toLowerCase()}
                </small>
              )}
              <div className="actions my-3">
                {[
                  t.owner === "AI" ? "Take over" : "Resume",
                  "Pause",
                  t.status === "Open" ? "Close" : "Open",
                ].map((a) => btn(a, () => openThread(a)))}
                {d.admin &&
                  departments(
                    t.department,
                    (n) => n && openThread("Assign", { department: n }),
                    "Assign",
                  )}
                {d.admin &&
                  btn("Update contact", () => {
                    const text = prompt(
                      "Authorized phone number, or leave blank to revoke",
                    );
                    if (
                      text !== null &&
                      confirm(
                        text
                          ? "Customer consent recorded?"
                          : "Revoke contact permission?",
                      )
                    )
                      openThread("Contact", { text, consent: !!text });
                  })}
              </div>
              <div className="messages">
                {historyError ? <small role="status">{historyError} Retrying…</small>
                  : hist?.thread !== t.id ? <small>Loading conversation…</small>
                  : !hist?.messages.length && <small>No messages yet.</small>}
                {hist?.thread === t.id &&
                  hist?.messages.map((m: Row) => (
                    <div
                      key={m.id}
                      className={m.sender === "Customer" ? "" : "out"}
                    >
                      <small>
                        {m.sender} · {m.kind} ·{" "}
                        {date(m.source_time || m.created)} · {m.status}
                        {m.youtubeMissing
                          ? " · Not returned by YouTube on last sync · reason unknown"
                          : m.moderation &&
                            " · " +
                              m.moderation.visibility +
                              " · " +
                              m.moderation.status +
                              " · " +
                              m.sentiment}
                        {["Facebook", "YouTube"].includes(
                          t.customer.platform,
                        ) &&
                          m.event && (
                            <span>
                              {" "}
                              · {m.sender === "Customer"
                                ? "Event"
                                : "Reply to"}{" "}
                              #{m.event}
                            </span>
                          )}
                        {m.youtubeRoot && (
                          <span>
                            {" "}
                            ·{" "}
                            {m.youtubeRoot === m.external
                              ? "Top-level comment"
                              : "Customer follow-up"}{" "}
                            · Thread {m.youtubeThread || m.youtubeRoot}
                          </span>
                        )}
                        {m.error && (
                          <span
                            style={{
                              display: "block",
                              fontSize: "0.82rem",
                              lineHeight: 1.45,
                              overflowWrap: "anywhere",
                            }}
                            role="status"
                          >
                            {["Draft", "Human", "Review"].includes(m.status)
                              ? "Blocked · "
                              : ""}
                            {m.error}
                          </span>
                        )}
                      </small>
                      {m.body}
                      <FacebookEvidence proof={m.facebookReply} />
                      {d.admin &&
                        m.status === "Failed" &&
                        m.sender !== "Customer" &&
                        m.kind !== "Private reply" && (
                          <Button
                            variant="outline"
                            disabled={busy}
                            onClick={() => {
                              if (
                                confirm(
                                  "Retry this failed reply on the original conversation?",
                                )
                              )
                                call(
                                  "replies/" + m.id + "/retry",
                                  {},
                                  "Retry queued",
                                );
                            }}
                          >
                            Retry reply
                          </Button>
                        )}
                    </div>
                  ))}
              </div>
              {d.admin && hist && hist.thread === t.id && (
                <InboxReply
                  key={t.id}
                  thread={hist}
                  {...{ data: d, run, busy }}
                />
              )}
            </section>
          )}
        </div>
      ) : settings || ai ? (
        <section>
          <h2>
            {ai ? "Response policy · " + d.provider : "Workspace preferences"}
          </h2>
          {ai && (
            <>
              <label className="check">
                <input
                  type="checkbox"
                  checked={cfg.enabled}
                  disabled={busy}
                  onChange={(e) => C({ ...changes, enabled: e.target.checked })}
                />
                Analyze new conversations with AI
              </label>
              <label className="check">
                <input
                  type="checkbox"
                  checked={cfg.fallback}
                  disabled={busy}
                  onChange={(e) =>
                    C({ ...changes, fallback: e.target.checked })
                  }
                />
                Use rules when the model is unavailable
              </label>
              <LeadCapture
                policy={cfg.capture}
                departments={d.departments}
                busy={busy}
                onChange={(capture) => C({ ...changes, capture })}
              />
              <ReplyControls data={d} run={run} busy={busy} />
              <label className="check">
                <input
                  type="checkbox"
                  checked={cfg.private}
                  disabled={busy || (!cfg.private && !replyAccess)}
                  onChange={(e) => C({ ...changes, private: e.target.checked })}
                />
                Send private follow-ups to eligible comments only when both
                channels are verified and enabled
              </label>
              <label className="check">
                <input
                  type="checkbox"
                  checked={cfg.auto_hide}
                  disabled={
                    busy ||
                    (!cfg.auto_hide &&
                      !d.demo &&
                      !d.connections?.writes?.includes("moderate"))
                  }
                  onChange={(e) =>
                    C({ ...changes, auto_hide: e.target.checked })
                  }
                />
                Auto-hide high confidence spam (requires server permission)
              </label>
            </>
          )}
          {!ai && (
            <>
              <p>
                {d.demo ? "Demo mode · synthetic data" : "Live mode"} ·
                Asia/Kolkata
              </p>
              <label>
                Retention in days
                <input
                  type="number"
                  value={cfg.retention}
                  onChange={(e) =>
                    C({ ...changes, retention: +e.target.value })
                  }
                />
              </label>
              <h2>Product catalog</h2>
              {d.products.map((p) => (
                <span key={p.id} className="tag">
                  {p.name}
                </span>
              ))}
              {btn("Add product", () => {
                const text = prompt("Product name");
                if (text) action("products", "Create", { text });
              })}
            </>
          )}
          <div className="actions mt-5">
            <Button
              disabled={busy || !pending}
              onClick={async () => {
                if (
                  cfg.private &&
                  !d.settings.private &&
                  !confirm(
                    "Allow automatic private follow-ups on verified accounts?",
                  )
                )
                  return;
                if (
                  cfg.enabled &&
                  !d.settings.enabled &&
                  d.settings.automation &&
                  !confirm("Resume AI analysis and enabled reply channels?")
                )
                  return;
                const result = await call(
                  "settings",
                  {
                    enabled: cfg.enabled,
                    fallback: cfg.fallback,
                    retention: cfg.retention,
                    auto_hide: cfg.auto_hide,
                    auto_comments: cfg.auto_comments,
                    auto_dms: cfg.auto_dms,
                    private: cfg.private,
                    capture: changes.capture,
                  },
                  "Settings saved",
                  "PUT",
                );
                if (result) C({});
              }}
            >
              Save settings
            </Button>
            {pending && (
              <Button variant="outline" disabled={busy} onClick={() => C({})}>
                Discard changes
              </Button>
            )}
          </div>
        </section>
      ) : logs ? (
        <section>
          <Activity rows={rows} />
        </section>
      ) : (
        <>
          {depart && edit && (
            <section className="mb-5">
              <h2>Department details</h2>
              {["name", "description", "keywords", "phone"].map((k) => (
                <label key={k}>
                  {k}
                  <input
                    placeholder={
                      k === "phone"
                        ? edit.number || "WhatsApp number"
                        : k === "keywords"
                          ? "Comma separated"
                          : ""
                    }
                    value={edit[k] || ""}
                    onChange={(e) =>
                      set({
                        ...edit,
                        [k]: e.target.value,
                        ...(k === "phone" ? { optin: false } : {}),
                      })
                    }
                  />
                </label>
              ))}
              {departments(
                edit.fallback,
                (n) => set({ ...edit, fallback: n || null }),
                "General fallback",
              )}
              {["enabled", "optin"].map((k) => (
                <label className="check" key={k}>
                  <input
                    type="checkbox"
                    checked={edit[k]}
                    onChange={(e) => set({ ...edit, [k]: e.target.checked })}
                  />
                  {k === "enabled" ? "Enabled" : "Meta WhatsApp recipient opted in"}
                </label>
              ))}
              <Button
                onClick={async () => {
                  const {
                    id,
                    name,
                    description,
                    keywords,
                    phone,
                    enabled,
                    optin,
                    fallback,
                  } = edit;
                  if (
                    await call(
                      "departments" + (id ? "/" + id : ""),
                      {
                        name,
                        description,
                        keywords,
                        phone,
                        enabled,
                        optin,
                        fallback,
                      },
                      "Department saved",
                      id ? "PUT" : "POST",
                    )
                  )
                    set(undefined);
                }}
              >
                Save department
              </Button>
              {btn("Cancel", () => set(undefined))}
            </section>
          )}
          <section>
            {!rows.length && <p>No matching records.</p>}
            {rows.map((r) => {
              const path =
                (leads ? "leads" : depart ? "departments" : "posts") +
                "/" +
                r.id;
              const p = r.customer?.platform || r.platform;
              return (
                <div className="record" key={r.id}>
                  <div className="spread">
                    <div className="actions">
                      {p && <Brand p={p} />}
                      <b>{r.customer?.name || r.name || p}</b>
                      {leads && <span>{r.code}</span>}
                      <span className="tag">
                        {depart
                          ? r.enabled
                            ? "Enabled"
                            : "Disabled"
                          : r.providerStatus || r.status}
                      </span>
                    </div>
                    <small>
                      {r.status === "Awaiting approval" && !r.due
                        ? "No time selected"
                        : date(r.published || r.due || r.created)}
                    </small>
                  </div>
                  {depart ? (
                    <>
                      <p>
                        {r.description} · {r.whatsappRoute || r.number || "No destination"} ·{" "}
                        {r.keywords}
                      </p>
                      <div className="actions">
                        {btn("Edit", () => {
                          set(r);
                          window.scrollTo(0, 0);
                        })}
                        {btn("Test notification", () =>
                          call(
                            path + "/test",
                            {},
                            d.demo
                              ? "Test preview only · unsent"
                              : "Test queued",
                          ),
                        )}
                      </div>
                    </>
                  ) : leads ? (
                    <>
                      <p>
                        {r.intent} · {product(r.product)} · {r.query} ·{" "}
                        {r.customer.phone}
                      </p>
                      <div className="actions">
                        <select
                          value={r.status}
                          onChange={(e) => action(path, e.target.value)}
                        >
                          {["New", "Contacted", "Resolved", "Closed"].map(
                            (v) => (
                              <option key={v}>{v}</option>
                            ),
                          )}
                        </select>
                        {d.admin &&
                          departments(
                            r.department,
                            (n) =>
                              n && action(path, "Assign", { department: n }),
                          )}
                        {r.notification === "Failed" &&
                          btn("Retry", () => action(path, "Retry"))}
                      </div>
                      <details>
                        <summary>
                          WhatsApp · {r.notification} {r.error}
                        </summary>
                        <WhatsApp body={r.preview} label={r.notification} />
                      </details>
                    </>
                  ) : (
                    <>
                      <div className="my-2">
                        <b>
                          {r.accountName}{" "}
                          {p === "YouTube"
                            ? " · " + r.visibility
                            : r.reel
                              ? " · Reel"
                              : ""}
                        </b>
                        {r.accepted && (
                          <small>
                            Facebook API accepted · publication confirmation
                            pending
                          </small>
                        )}
                        {r.facebookVisibility && (
                          <p role="status" className="my-2 text-sm">
                            {r.facebookVisibility}
                          </p>
                        )}
                        {r.facebookAliases?.length > 0 && (
                          <details>
                            <summary>Linked Facebook feed records</summary>
                            <small>{r.facebookAliases.join(", ")}</small>
                          </details>
                        )}
                        {r.title && <p>{r.title}</p>}
                        <p>{r.caption}</p>
                        {[
                          "Uploading",
                          "Processing",
                          "Queued",
                          "Publishing",
                        ].includes(r.status) &&
                          (r.progress ? (
                            <div role="status" className="my-2">
                              <progress
                                className="w-full"
                                aria-label="Instagram publishing stage"
                                max={4}
                                value={
                                  r.external
                                    ? 3
                                    : r.status === "Publishing"
                                      ? 2
                                      : r.progress.container
                                        ? 1
                                        : 0
                                }
                              />
                              <small>
                                {r.external
                                  ? "Verifying Instagram permalink"
                                  : r.status === "Publishing"
                                    ? "Publishing on Instagram"
                                    : r.progress.container
                                      ? "Instagram is processing the upload"
                                      : "Checking signed media access and creating container"}
                                {" · Attempt "}
                                {r.progress.attempt} of {r.progress.limit}
                                {r.progress.next &&
                                  " · Next check " +
                                    date(r.progress.next) +
                                    " IST"}
                              </small>
                            </div>
                          ) : (
                            <progress
                              aria-label={p + " " + r.status}
                              className="my-2 w-full"
                            />
                          ))}
                        <small>
                          Updated {date(r.updated)} IST{" "}
                          {r.external && " · ID " + r.external}
                        </small>
                        {r.url?.startsWith("https://") && (
                          <a
                            className="link"
                            href={r.url}
                            target="_blank"
                            rel="noopener noreferrer"
                          >
                            Open on {p} ↗
                          </a>
                        )}
                        {r.error && (
                          <p
                            role="status"
                            className={
                              ["Review", "Failed"].includes(r.status)
                                ? "text-red-600"
                                : ""
                            }
                          >
                            {r.error}
                          </p>
                        )}
                      </div>
                      {r.media && (
                        <a href={"/api/media/" + r.media} target="_blank">
                          View media
                        </a>
                      )}{" "}
                      {r.status === "Awaiting approval" && (
                        <>
                          <p>
                            Saved locally. No publishing job will run without
                            approval.
                          </p>
                          <form
                            className="actions my-3"
                            onSubmit={(e) => {
                              e.preventDefault();
                              const value = new FormData(e.currentTarget).get(
                                "due",
                              );
                              run(
                                () =>
                                  api(path, {
                                    action: "Change time",
                                    text: scheduleUTC(String(value)),
                                  }),
                                "Time updated. Still awaiting approval.",
                              );
                            }}
                          >
                            <input
                              type="datetime-local"
                              aria-label="New proposed time in IST"
                              name="due"
                              required
                            />
                            <Button variant="outline" disabled={busy}>
                              Change time (IST)
                            </Button>
                          </form>
                          {d.connections?.writes?.includes("publish") &&
                            btn("Approve", () => {
                              if (
                                confirm(
                                  "Approve publishing this post on " +
                                    r.platform +
                                    " " +
                                    (r.due
                                      ? "at " + date(r.due) + " IST"
                                      : "now") +
                                    "?",
                                )
                              )
                                action(path, "Approve");
                            })}
                        </>
                      )}
                      {[
                        "Scheduled",
                        "Queued",
                        "Failed",
                        "Awaiting approval",
                      ].includes(r.status) &&
                        btn(
                          r.status === "Failed"
                            ? r.external
                              ? "Recheck status"
                              : "Retry"
                            : "Cancel",
                          () => {
                            if (
                              p === "Instagram" &&
                              r.status === "Failed" &&
                              !r.external &&
                              !window.confirm(
                                "Confirm this post is absent from Instagram. Retry publishing only to Instagram now?",
                              )
                            )
                              return;
                            action(
                              path,
                              r.status === "Failed" ? "Retry" : "Cancel",
                            );
                          },
                        )}
                    </>
                  )}
                </div>
              );
            })}
          </section>
        </>
      )}
    </>
  );
}
