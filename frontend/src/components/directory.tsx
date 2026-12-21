import { useEffect, useState } from "react";
import { Props, Row } from "@/types";
import { api, date } from "@/lib/client";
import { Brand } from "./dashboard";
import { Button } from "./ui/button";
import { Download, ChevronRight, UsersRound, Copy } from "lucide-react";

const stages = [
  "New",
  "Assigned",
  "In progress",
  "Contacted",
  "Resolved",
  "Converted",
  "Closed",
];
const blank = {
  search: "",
  department: null as number | null,
  platform: "",
  status: "",
  start: null as string | null,
  end: null as string | null,
  page: 1,
};
function CopyPhone({ value }: { value: string }) {
  const [result, setResult] = useState("");
  if (!value) return <span>Unavailable</span>;
  return (
    <div className="crmPhone">
      <b>{value}</b>
      <button
        type="button"
        onClick={async (e) => {
          e.stopPropagation();
          try {
            await navigator.clipboard.writeText(value);
            setResult("Copied");
          } catch {
            setResult("Select and copy manually");
          }
          setTimeout(() => setResult(""), 2500);
        }}
      >
        <Copy size={13} />
        <span aria-live="polite">{result || "Copy number"}</span>
      </button>
    </div>
  );
}
export function ContactCard({ v, open }: { v: Row; open: () => void }) {
  return (
    <article className="intakeCard">
      <div className="spread">
        <div className="flex items-center gap-3">
          <Brand p={v.platform} />
          <div>
            <h3>{v.name}</h3>
            <small>
              {v.platform}
              {v.username && v.username !== v.name ? " · " + v.username : ""}
            </small>
          </div>
        </div>
        <span className="crmState">{v.intake}</span>
      </div>
      <div className="spread">
        <CopyPhone value={v.phone} />
        <small>
          Callback consent ·{" "}
          {v.consent === "yes"
            ? "Granted"
            : v.consent === "no"
              ? "Declined"
              : "Pending"}
        </small>
      </div>
      <div>
        <b>{v.product || "Product not specified"}</b>
        <p>{v.query || "Awaiting inquiry details"}</p>
      </div>
      <dl>
        {[
          ["Inquiry", v.intent],
          ["Department", v.team],
          ["Lead ID", v.code],
          ["WhatsApp", v.whatsapp],
        ]
          .filter(([, value]) => value)
          .map(([key, value]) => (
            <div key={key}>
              <dt>{key}</dt>
              <dd>{value}</dd>
            </div>
          ))}
      </dl>
      <div className="spread">
        <small>{v.ist}</small>
        <Button variant="outline" onClick={open}>
          Details & history <ChevronRight size={15} />
        </Button>
      </div>
    </article>
  );
}
export function Directory({
  mode,
  data,
  search,
  run,
  busy,
}: Props & { mode: "contacts" | "leads" }) {
  const leads = mode === "leads";
  const [filters, set] = useState(blank),
    [list, show] = useState<Row>(),
    [chosen, choose] = useState<Row>(),
    [history, messages] = useState<Row>(),
    [error, fail] = useState(""),
    [version, refresh] = useState(0);
  const [name, rename] = useState(""),
    [phone, number] = useState(""),
    [consent, decide] = useState("keep");
  function filter(fields: Row) {
    set((old) => ({ ...old, ...fields, page: 1 }));
    choose(undefined);
  }
  const query = JSON.stringify({
    ...filters,
    mode,
    search: filters.search || search,
  });
  useEffect(() => {
    let active = true;
    async function load() {
      try {
        const result = await api("crm/search", JSON.parse(query));
        if (active) {
          show(result);
          fail("");
        }
      } catch (e: any) {
        if (active) {
          fail(e.message);
          show(undefined);
        }
      }
    }
    const timer = setTimeout(load, 200),
      loop = setInterval(() => {
        if (!document.hidden) load();
      }, 15000);
    return () => {
      active = false;
      clearTimeout(timer);
      clearInterval(loop);
    };
  }, [query, version]);
  function select(row: Row) {
    choose(row);
    messages(undefined);
    rename(row.editName || "");
    number("");
    decide("keep");
  }
  useEffect(() => {
    let live = true;
    if (chosen)
      api("threads/" + chosen.thread)
        .then((r) => {
          if (live) messages(r);
        })
        .catch((e) => {
          if (live) fail(e.message);
        });
    return () => {
      live = false;
    };
  }, [chosen, version]);
  const r =
    chosen &&
    list?.rows.find((row: Row) =>
      leads ? row.lead === chosen.lead : row.id === chosen.id,
    );
  async function save(path: string, body: Row, method = "POST") {
    const ok = await run(() => api(path, body, method), "Changes saved");
    if (ok) {
      choose(undefined);
      refresh((n) => n + 1);
    }
  }
  async function download() {
    const result = await run(
      () => api("crm/export", JSON.parse(query)),
      "CSV exported",
    );
    if (!result) return;
    const url = URL.createObjectURL(
      new Blob(["\ufeff", result.csv], { type: "text/csv;charset=utf-8" }),
    );
    const link = document.createElement("a");
    link.href = url;
    link.download = mode + ".csv";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  const departments = data.departments.map((d) => (
    <option key={d.id} value={d.id} disabled={!d.enabled}>
      {d.name}
    </option>
  ));
  return (
    <div className="crm">
      <div className="spread mb-5">
        <div>
          <h1>{leads ? "Leads" : "Customer Contacts"}</h1>
          <small>
            {list?.total ?? "…"} {leads ? "inquiries" : "customers"} · Times in
            IST
          </small>
        </div>
        {data.admin && (
          <Button
            variant="outline"
            disabled={busy || !list?.total}
            onClick={download}
          >
            <Download size={16} />
            Export CSV
          </Button>
        )}
      </div>
      <section>
        <div className="crmFilters">
          <label>
            Search
            <input
              type="search"
              value={filters.search}
              placeholder={search || "Name, phone, lead or query"}
              onChange={(e) => filter({ search: e.target.value })}
            />
          </label>
          <label>
            Platform
            <select
              value={filters.platform}
              onChange={(e) => filter({ platform: e.target.value })}
            >
              <option value="">All platforms</option>
              {["Instagram", "Facebook", "YouTube"].map((p) => (
                <option key={p}>{p}</option>
              ))}
            </select>
          </label>
          <label>
            Department
            <select
              value={filters.department || ""}
              onChange={(e) => filter({ department: +e.target.value || null })}
            >
              <option value="">All departments</option>
              {departments}
            </select>
          </label>
          <label>
            {leads ? "Lead status" : "Status"}
            <select
              value={filters.status}
              onChange={(e) => filter({ status: e.target.value })}
            >
              <option value="">All statuses</option>
              {(leads
                ? stages
                : [
                    ...stages,
                    "Awaiting consent",
                    "Awaiting phone number",
                    "Collecting information",
                    "Ready for handover",
                  ]
              ).map((s) => (
                <option key={s}>{s}</option>
              ))}
            </select>
          </label>
          {(["start", "end"] as const).map((k) => (
            <label key={k}>
              {k === "start" ? "From" : "Through"}
              <input
                type="date"
                value={filters[k] || ""}
                onChange={(e) => filter({ [k]: e.target.value || null })}
              />
            </label>
          ))}
          <Button variant="ghost" onClick={() => filter(blank)}>
            Clear
          </Button>
        </div>
        {error && <p role="alert">{error}</p>}
        {list?.rows.length ? (
          !leads ? (
            <div className="intakeGrid">
              {list.rows.map((v: Row) => (
                <ContactCard key={v.id} v={v} open={() => select(v)} />
              ))}
            </div>
          ) : (
            <div className="crmScroll">
              <table>
                <thead>
                  <tr>
                    {[
                      "Customer",
                      "Phone & consent",
                      "Product & query",
                      "Department",
                      "Lead",
                      "WhatsApp",
                      leads ? "Created" : "Last activity",
                      "",
                    ].map((k) => (
                      <th key={k}>{k}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {list.rows.map((v: Row) => (
                    <tr key={leads ? v.lead : v.id} onClick={() => select(v)}>
                      <td>
                        <button
                          className="flex items-center gap-2"
                          onClick={(e) => {
                            e.stopPropagation();
                            select(v);
                          }}
                        >
                          <Brand p={v.platform} />
                          <span>
                            <b>{v.name}</b>
                            <small>
                              {v.platform}
                              {v.username ? " · " + v.username : ""}
                            </small>
                          </span>
                        </button>
                      </td>
                      <td>
                        <CopyPhone value={v.phone} />
                        <small
                          className={
                            v.consent === "yes" ? "text-emerald-600" : ""
                          }
                        >
                          {v.consent === "yes"
                            ? "Granted"
                            : v.consent === "no"
                              ? "Declined"
                              : "Not recorded"}
                        </small>
                      </td>
                      <td>
                        <b>{v.product || "—"}</b>
                        <small className="line-clamp-2">{v.query}</small>
                      </td>
                      <td>{v.team || "Unassigned"}</td>
                      <td>
                        {v.code || "—"}
                        <small>{v.status}</small>
                      </td>
                      <td>
                        <span className="crmState">{v.whatsapp || "—"}</span>
                      </td>
                      <td>{v.ist}</td>
                      <td>
                        <ChevronRight size={15} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )
        ) : (
          !error && (
            <div className="py-12 text-center">
              <UsersRound className="mx-auto mb-3" />
              {!list
                ? "Loading records…"
                : leads
                  ? "No matching leads. Consented inquiries will appear here."
                  : "No matching contacts."}
            </div>
          )
        )}
        <div className="actions mt-4">
          <Button
            variant="outline"
            disabled={filters.page === 1}
            onClick={() => set({ ...filters, page: filters.page - 1 })}
          >
            Previous
          </Button>{" "}
          Page {filters.page} of{" "}
          {Math.max(1, Math.ceil((list?.total || 0) / 15))}
          <Button
            variant="outline"
            disabled={!list || filters.page * 15 >= list.total}
            onClick={() => set({ ...filters, page: filters.page + 1 })}
          >
            Next
          </Button>
        </div>
      </section>
      {r && (
        <div className="crmBackdrop" onClick={() => choose(undefined)}>
          <section
            className="crmPanel"
            role="dialog"
            aria-modal="true"
            aria-label="Customer details"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="spread">
              <h2>{r.name}</h2>
              <Button variant="outline" onClick={() => choose(undefined)}>
                Close
              </Button>
            </div>
            <p>
              {r.platform} · {r.username || "Username unavailable"} · {r.ist}
            </p>
            <CopyPhone value={r.phone} />
            <p>
              Callback consent ·{" "}
              {r.consent === "yes"
                ? "Granted"
                : r.consent === "no"
                  ? "Declined"
                  : "Pending"}
            </p>
            {r.consentAt && (
              <small>Consent updated · {date(r.consentAt)}</small>
            )}
            <p>
              Conversation #{r.thread} · {r.language || "Language unknown"}
            </p>
            {r.platformCustomerId && (
              <small>Platform ID · {r.platformCustomerId}</small>
            )}
            <p>Intake · {r.intake}</p>
            {r.captureStage && (
              <small>
                Lead capture ·{" "}
                {r.captureStage.replaceAll("_", " ").toLowerCase()}
              </small>
            )}
            {r.code && (
              <p>
                {r.code} · {r.status}
              </p>
            )}
            <p>Department · {r.team || "Unassigned"}</p>
            <p>
              {r.product || "Product not specified"} · {r.intent}
            </p>
            <p>{r.query}</p>
            {r.summary && <p>Summary · {r.summary}</p>}
            <p>WhatsApp · {r.whatsapp || "No notification"}</p>
            {r.reason && <small>{r.reason}</small>}
            {leads ? (
              <div className="actions my-4">
                {data.admin && (
                  <label>
                    Assign department
                    <select
                      value={r.department || ""}
                      onChange={(e) =>
                        save("leads/" + r.lead, {
                          action: "Assign",
                          department: +e.target.value,
                        })
                      }
                    >
                      {departments}
                    </select>
                  </label>
                )}
                <label>
                  Update stage
                  <select
                    value={r.status}
                    onChange={(e) =>
                      save("leads/" + r.lead, { action: e.target.value })
                    }
                  >
                    {stages.map((s) => (
                      <option key={s}>{s}</option>
                    ))}
                  </select>
                </label>
                {r.whatsapp === "Failed" &&
                  data.admin &&
                  data.connections?.writes?.includes("notify") && (
                    <Button
                      disabled={busy}
                      onClick={() =>
                        save("leads/" + r.lead, { action: "Retry" })
                      }
                    >
                      Retry failed notification
                    </Button>
                  )}
              </div>
            ) : (
              data.admin && (
                <form
                  className="my-5"
                  onSubmit={(e) => {
                    e.preventDefault();
                    save(
                      "crm/contacts/" + r.id,
                      {
                        name,
                        consent,
                        phone: consent === "grant" ? phone : null,
                      },
                      "PUT",
                    );
                  }}
                >
                  <label>
                    Contact name
                    <input
                      placeholder={r.name}
                      value={name}
                      onChange={(e) => rename(e.target.value)}
                    />
                  </label>
                  <label>
                    Callback consent
                    <select
                      value={consent}
                      onChange={(e) => decide(e.target.value)}
                    >
                      <option value="keep">Keep current details</option>
                      <option value="grant">
                        Customer explicitly agreed to a callback
                      </option>
                      <option value="revoke">
                        Revoke consent and remove phone
                      </option>
                    </select>
                  </label>
                  {consent === "grant" && (
                    <label>
                      Phone including country code
                      <input
                        required
                        type="tel"
                        value={phone}
                        onChange={(e) => number(e.target.value)}
                      />
                    </label>
                  )}
                  <Button disabled={busy}>Save contact</Button>
                </form>
              )
            )}
            <h3>Conversation history</h3>
            {history?.messages.map((m: Row) => (
              <div key={m.id} className="py-3 border-b border-[var(--edge)]">
                <small>
                  {m.sender} · {m.kind} · {date(m.source_time || m.created)} ·{" "}
                  {m.status}
                </small>
                {m.body}
              </div>
            ))}
          </section>
        </div>
      )}
    </div>
  );
}
