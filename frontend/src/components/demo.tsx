import { useRef, useState } from "react";
import { Play, CheckCircle2, UploadCloud, Send } from "lucide-react";
import { Props, Row } from "@/types";
import { api, id, scheduleUTC } from "@/lib/client";
import { Brand } from "./dashboard";
import { Button } from "./ui/button";
export function WhatsApp({ body, label }: { body: string; label: string }) {
  return (
    <div className="wa">
      <b>WhatsApp · {label}</b>
      <pre>
        {body || "The formatted message will appear when a lead qualifies."}
      </pre>
    </div>
  );
}
const examples = [
  ["Sales inquiry", "Bhai iska price kitna hai?"],
  ["Contact via DM", "+1 202-555-0123"],
  ["Returning customer", "My headphones arrived damaged"],
  ["Complaint", "Tumhari service bahut kharab hai."],
  ["Marketing", "Interested in a collaboration"],
  ["Positive feedback", "Amazing product!"],
  ["Spam", "Click here for free money"],
  ["Invalid number", "12345"],
  ["Decline", "No"],
  ["Consent", "Yes"],
];
export function Demo({ data, run, busy, go }: Props) {
  const [form, set] = useState<Row>({
    platform: "Instagram",
    kind: "Comment",
    text: examples[0][1],
    customer: "rahul-demo",
    name: "Rahul Sharma",
    consent: "unknown",
    product: data.products[0]?.id || null,
  });
  const [last, save] = useState<Row>(),
    [result, show] = useState<Row>();
  function send(duplicate = false) {
    const d = duplicate ? last : { ...form, event: id() };
    run(async () => {
      const r = await api("demo", d);
      save(d);
      show(r);
    });
  }
  return (
    <>
      <div className="heading">
        <div>
          <h1>Demo studio</h1>
          <p>Real workflow · {data.provider} · Simulated external actions</p>
        </div>
        <Button onClick={() => go("Create Post")}>Try publishing</Button>
      </div>
      <div className="split equal">
        <section>
          <h2>Simulate an event</h2>
          <p>Try sales, contact via DM, then returning customer.</p>
          <div className="actions my-4">
            {examples.map(([label, text], i) => (
              <Button
                key={label}
                variant="outline"
                onClick={() =>
                  set({
                    ...form,
                    text,
                    kind: [1, 2, 7, 8, 9].includes(i) ? "DM" : "Comment",
                    platform:
                      form.platform === "YouTube" && [1, 2, 7, 8, 9].includes(i)
                        ? "Instagram"
                        : form.platform,
                    consent: i === 1 ? "yes" : "unknown",
                  })
                }
              >
                {label}
              </Button>
            ))}
          </div>
          <div className="two">
            {["platform", "kind", "name", "customer", "product", "consent"].map(
              (k) => (
                <label key={k}>
                  {k === "customer"
                    ? "Customer ID"
                    : k === "consent"
                      ? "Callback consent"
                      : k}
                  {["name", "customer"].includes(k) ? (
                    <input
                      value={form[k]}
                      onChange={(e) => set({ ...form, [k]: e.target.value })}
                    />
                  ) : (
                    <select
                      value={form[k] || ""}
                      onChange={(e) =>
                        set({
                          ...form,
                          [k]:
                            k === "product"
                              ? +e.target.value || null
                              : e.target.value,
                          ...(e.target.value === "YouTube"
                            ? { kind: "Comment" }
                            : {}),
                        })
                      }
                    >
                      {k === "product" ? (
                        <>
                          <option value="">Unknown</option>
                          {data.products.map((p) => (
                            <option key={p.id} value={p.id}>
                              {p.name}
                            </option>
                          ))}
                        </>
                      ) : (
                        (k === "platform"
                          ? ["Instagram", "Facebook", "YouTube"]
                          : k === "kind"
                            ? form.platform === "YouTube"
                              ? ["Comment"]
                              : ["Comment", "DM"]
                            : ["unknown", "yes", "no"]
                        ).map((v) => <option key={v}>{v}</option>)
                      )}
                    </select>
                  )}
                </label>
              ),
            )}
          </div>
          <label>
            Customer message
            <textarea
              value={form.text}
              onChange={(e) => set({ ...form, text: e.target.value })}
            />
          </label>
          <div className="actions">
            <Button disabled={busy} onClick={() => send()}>
              <Play size={15} />
              Run event
            </Button>
            <Button
              variant="outline"
              disabled={!last || busy}
              onClick={() => send(true)}
            >
              Replay duplicate
            </Button>
            <Button
              variant="ghost"
              onClick={() => {
                set({ ...form, customer: id(), consent: "unknown" });
                show(undefined);
                save(undefined);
              }}
            >
              New identity
            </Button>
          </div>
        </section>
        <section>
          <h2>Workflow</h2>
          {!result && <p>Waiting for an event</p>}
          {busy && <p>Processing event…</p>}
          {result?.duplicate && <p>Duplicate ignored. No new actions.</p>}
          {result?.trace?.map(([key, v]: string[], i: number) => (
            <div
              className="step"
              style={{ animationDelay: i * 100 + "ms" }}
              key={key}
            >
              <CheckCircle2 size={16} />
              <b>{key}</b>
              <span>{v}</span>
            </div>
          ))}
          {result?.lead && (
            <Button variant="ghost" onClick={() => go("Leads")}>
              Open {result.lead} →
            </Button>
          )}
          <WhatsApp label="Preview only · unsent" body={result?.preview} />
          {result?.decision && (
            <details>
              <summary>Validated decision</summary>
              <pre>{JSON.stringify(result.decision, null, 2)}</pre>
            </details>
          )}
        </section>
      </div>
    </>
  );
}
export function Composer({ data, busy, go }: Props) {
  const [productSearch, searchProducts] = useState("");
  const [stage, progress] = useState("");
  const [error, report] = useState("");
  const submitting = useRef(false);
  const uploaded = useRef(new WeakMap<File, number>());
  const held = !data.demo && !data.connections?.writes?.includes("publish");
  const [form, set] = useState<Row>({
      caption: "",
      title: "",
      description: "",
      product: null,
      accounts: [],
      due: "",
      request: id(),
    }),
    [files, choose] = useState<File[]>([]),
    [privacy, setPrivacy] = useState("private"),
    [videoTags, setVideoTags] = useState(""),
    [url, preview] = useState(""),
    [tags, tag] = useState("");
  const file = files[0];
  const video =
    file?.type.startsWith("video") || /[.]mp4$/i.test(file?.name || "");
  const [previewOnly, selectPreview] = useState<string[]>([]);
  const [reel, setReel] = useState(false);
  const [scheduled, setScheduled] = useState(false);
  const destinations = ["Instagram", "Facebook", "YouTube"].flatMap(
    (platform) => {
      const accounts = data.accounts.filter(
        (a) => a.platform === platform && a.status === "Connected",
      );
      return accounts.length
        ? accounts.map((a) => ({ platform, account: a as Row | null }))
        : [{ platform, account: null }];
    },
  );
  const selected = destinations.filter(({ platform, account }) =>
    account
      ? form.accounts.includes(account.id)
      : previewOnly.includes(platform),
  );
  const submit = async () => {
    if (submitting.current) return;
    submitting.current = true;
    report("");
    try {
      const due = scheduled ? scheduleUTC(form.due) : "";
      if (scheduled && !due) throw Error("Select a future time in IST.");
      if (!selected.length) throw Error("Select at least one account.");
      if (
        selected.some((d) => !d.account) ||
        selected.length !== form.accounts.length
      )
        throw Error("Connect or deselect any unavailable accounts.");
      if (!file && !form.caption.trim() && !tags.trim())
        throw Error("Add media or enter a caption.");
      if (selected.some((d) => d.platform === "Instagram") && !file)
        throw Error("Instagram requires an image or MP4.");
      if (
        selected.some((d) => d.platform === "YouTube") &&
        (!video || !form.title.trim())
      )
        throw Error("YouTube requires an MP4 video and a title.");
      if (files.some((f) => !f.size || f.size > 100 * 1024 * 1024))
        throw Error("Each file must be nonempty and no larger than 100 MB.");
      if (files.length > 10) throw Error("Choose at most ten items");
      if (
        files.length > 1 &&
        data.accounts.some(
          (a) => form.accounts.includes(a.id) && a.platform !== "Instagram",
        )
      )
        throw Error("Select only Instagram for a carousel");
      const ids: number[] = [];
      for (const file of files) {
        progress(
          "Uploading and checking file " +
            (ids.length + 1) +
            " of " +
            files.length +
            "…",
        );
        let mediaId = uploaded.current.get(file);
        if (!mediaId) {
          const fd = new FormData();
          fd.append("file", file);
          const result = await api("media", fd);
          if (!Number.isInteger(result.id))
            throw Error("Upload could not be verified.");
          mediaId = Number(result.id);
          uploaded.current.set(file, mediaId);
        }
        ids.push(mediaId);
      }
      progress(held ? "Saving for approval…" : "Submitting…");
      const saved = await api("posts", {
        ...form,
        caption: (form.caption + " " + tags).trim(),
        due,
        hold: Boolean(held),
        intent: scheduled ? "schedule" : "now",
        facebook_reel: !!video && reel,
        media: ids[0] || null,
        additional: ids.slice(1),
        visibility: privacy,
        tags: videoTags
          .split(",")
          .map((t) => t.trim())
          .filter(Boolean),
      });
      if (!saved.id)
        throw Error(
          "Save not confirmed. Check Scheduled Posts before retrying.",
        );
      go(held || scheduled ? "Scheduled Posts" : "Published Posts");
    } catch (e) {
      report(
        e instanceof Error ? e.message : "Unable to save post. Please retry.",
      );
    } finally {
      progress("");
      submitting.current = false;
    }
  };
  return (
    <>
      <h1>Create Post</h1>
      <div className="split equal">
        <section>
          <fieldset disabled={!!stage} className="min-w-0">
            <h2>Publish to</h2>
            <div className="destinations">
              {destinations.map(({ platform, account: a }) => (
                <div className="destination" key={a?.id ?? platform}>
                  <label className="check">
                    <input
                      type="checkbox"
                      checked={
                        a
                          ? form.accounts.includes(a.id)
                          : previewOnly.includes(platform)
                      }
                      onChange={(e) => {
                        if (!a) {
                          selectPreview(
                            e.target.checked
                              ? [...previewOnly, platform]
                              : previewOnly.filter((p) => p !== platform),
                          );
                          return;
                        }
                        set({
                          ...form,
                          accounts: e.target.checked
                            ? [...form.accounts, a.id]
                            : form.accounts.filter((n: number) => n !== a.id),
                        });
                      }}
                    />
                    <Brand p={platform} />
                    <span>
                      {platform}
                      <small>{a ? a.name : "Preview only"}</small>
                    </span>
                  </label>
                  {!a && (
                    <a
                      href="#Connected%20Accounts"
                      target="_blank"
                      rel="noopener"
                      aria-label={"Connect " + platform}
                    >
                      Connect ↗
                    </a>
                  )}
                </div>
              ))}
            </div>
            {!data.demo && !data.connections?.writes?.includes("publish") && (
              <small>
                Publishing is locked. Save to Scheduled Posts for approval.
                Nothing will post automatically.
              </small>
            )}
            <label className="drop">
              <UploadCloud />
              {file?.name ||
                "Upload image, MP4, reel or Instagram carousel (2–10 files)"}
              <small>
                Up to 100 MB per file. For video, use MP4 with H.264.
              </small>
              <input
                type="file"
                multiple
                accept="image/jpeg,image/png,image/webp,video/mp4"
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  choose(Array.from(e.target.files ?? []));
                  if (url) URL.revokeObjectURL(url);
                  preview(f ? URL.createObjectURL(f) : "");
                }}
              />
            </label>
            <label>
              Caption
              <textarea
                value={form.caption}
                onChange={(e) => set({ ...form, caption: e.target.value })}
              />
            </label>
            <input
              placeholder="#hashtags"
              value={tags}
              onChange={(e) => tag(e.target.value)}
            />
            <label>
              Product
              <input
                placeholder="Search products"
                value={productSearch}
                onChange={(e) => searchProducts(e.target.value)}
              />
              <select
                value={form.product || ""}
                onChange={(e) =>
                  set({ ...form, product: +e.target.value || null })
                }
              >
                <option value="">No product</option>
                {data.products.filter((p) =>
                  p.id === form.product ||
                  p.name.toLowerCase().includes(productSearch.toLowerCase())
                ).map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
              {(() => {
                const p = data.products.find((item) => item.id === form.product);
                const d = p?.details;
                return d ? (
                  <div>
                    {/^https:\/\//.test(d.image || "") && (
                      <img src={d.image} alt={p?.name || "Product"} width={100} />
                    )}
                    <p>{d.price ? "INR " + d.price : "Price unavailable"}
                      {d.mrp && " · MRP INR " + d.mrp}
                      {d.discount && " · " + d.discount}
                    </p>
                    <small>{d.summary}</small>
                    {d.moq && <p>MOQ · {d.moq}</p>}
                    {d.description && (
                      <details>
                        <summary>Product details</summary>
                        <p>{String(d.description).replace(/<[^>]+>/g, " ")}</p>
                      </details>
                    )}
                  </div>
                ) : null;
              })()}
            </label>
            {files.length > 1 && (
              <p>Carousel · {files.map((f) => f.name).join(" → ")}</p>
            )}
            {video && selected.some((d) => d.platform === "Facebook") && (
              <label>
                Facebook format
                <select
                  value={reel ? "reel" : "video"}
                  onChange={(e) => setReel(e.target.value === "reel")}
                >
                  <option value="video">Page video</option>
                  <option value="reel">Facebook Reel</option>
                </select>
                {reel && (
                  <small>
                    Use a vertical 9:16 clip, 3–90 seconds. Page sharing and
                    remix settings apply.
                  </small>
                )}
              </label>
            )}
            {video && selected.some((d) => d.platform === "YouTube") && (
              <>
                <label>
                  YouTube visibility
                  <select
                    value={privacy}
                    onChange={(e) => setPrivacy(e.target.value)}
                  >
                    {["private", "unlisted", "public"].map((v) => (
                      <option key={v}>{v}</option>
                    ))}
                  </select>
                </label>
                <label>
                  YouTube tags
                  <input
                    value={videoTags}
                    onChange={(e) => setVideoTags(e.target.value)}
                    placeholder="Comma separated"
                  />
                </label>
                <small>
                  Upload a qualifying vertical or square video for YouTube
                  Shorts. YouTube determines eligibility.
                </small>
              </>
            )}
            {video &&
              selected.some((d) => d.platform === "YouTube") &&
              ["title", "description"].map((k) => (
                <label key={k}>
                  YouTube {k}
                  <input
                    value={form[k]}
                    onChange={(e) => set({ ...form, [k]: e.target.value })}
                  />
                </label>
              ))}
            <div
              className="actions my-4"
              role="group"
              aria-label="Publication timing"
            >
              <label className="check">
                <input
                  type="radio"
                  name="timing"
                  checked={!scheduled}
                  onChange={() => setScheduled(false)}
                />
                {held ? "No proposed time" : "Publish now"}
              </label>
              <label className="check">
                <input
                  type="radio"
                  name="timing"
                  checked={scheduled}
                  onChange={() => setScheduled(true)}
                />
                Schedule post
              </label>
            </div>
            {scheduled && (
              <label>
                {held
                  ? "Proposed time in IST"
                  : "Publication time in IST (UTC+05:30)"}
                <input
                  type="datetime-local"
                  value={form.due}
                  onChange={(e) => set({ ...form, due: e.target.value })}
                />
              </label>
            )}
            {!held && !data.demo && selected.length > 0 && (
              <p className="my-3">
                {scheduled
                  ? "Publishes automatically at the selected time."
                  : "Starts publishing immediately."}{" "}
                {selected
                  .map(
                    (d) =>
                      d.platform +
                      " (" +
                      (d.platform === "YouTube" ? privacy : "public") +
                      ")",
                  )
                  .join(" · ")}
              </p>
            )}
          </fieldset>
          {error && (
            <p role="alert" className="my-3 font-medium text-red-600">
              {error}
            </p>
          )}
          <Button
            disabled={busy || !!stage}
            aria-busy={!!stage}
            onClick={submit}
          >
            <Send size={15} />
            {stage ||
              (held
                ? "Save for approval"
                : scheduled
                  ? "Schedule post"
                  : data.demo
                    ? "Simulate publishing"
                    : "Publish now")}
          </Button>
        </section>
        <section>
          <h2>Post preview</h2>
          <div className="actions my-4" aria-live="polite">
            {selected.map(({ platform, account }) => (
              <span className="tag" key={account?.id ?? platform}>
                {platform} · {account?.name ?? "Preview only"}
              </span>
            ))}
          </div>
          {url &&
            (video ? (
              <video controls src={url} />
            ) : (
              <img src={url} alt="Post preview" />
            ))}
          <pre>
            {form.caption} {tags}
          </pre>
          <small>
            {data.demo
              ? "Simulation only · nothing will be published"
              : selected.some((d) => !d.account)
                ? "Connect the selected platforms before publishing."
                : !selected.length
                  ? "Select a platform under Publish to."
                  : "Only selected accounts are included."}
          </small>
        </section>
      </div>
    </>
  );
}
