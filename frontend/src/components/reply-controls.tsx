import { Props, Row } from "@/types";
import { api, date } from "@/lib/client";
import { Brand } from "./dashboard";
import { Button } from "./ui/button";

function Toggle({
  label,
  on,
  disabled,
  change,
}: {
  label: string;
  on: boolean;
  disabled: boolean;
  change: () => void;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-label={label}
      aria-checked={on}
      disabled={disabled}
      onClick={change}
      className="flex shrink-0 items-center gap-2 disabled:opacity-60"
    >
      <span className="font-semibold text-xs">{on ? "ON" : "OFF"}</span>
      <span
        className={
          "flex w-11 p-1 rounded-full " +
          (on ? "bg-emerald-700 justify-end" : "bg-slate-500 justify-start")
        }
      >
        <span className="size-4 rounded-full bg-white" />
      </span>
    </button>
  );
}

export function ReplyControls({
  data,
  run,
  busy,
}: Pick<Props, "data" | "run" | "busy">) {
  const channels = data.channels || [];
  const master = !!data.settings.automation;
  const ready =
    data.settings.enabled && data.connections?.writes?.includes("reply");
  const act = (action: string, c?: Row, enabled = false) => {
    if (
      (enabled || action === "test" || action === "first") &&
      !confirm(
        action === "first"
          ? "Send a real reply to the next eligible customer? This channel will turn on after the platform confirms delivery."
          : action === "test"
            ? "Create a 24-hour live test? One matching new message will get a reply. Successful verification will enable this channel."
            : "Enable automatic replies for eligible new messages on the selected channels?",
      )
    )
      return;
    return run(
      () =>
        api("automation", {
          action,
          account: c?.account,
          kind: c?.kind,
          enabled,
        }),
      "Automation settings updated",
    );
  };
  return (
    <div className="my-6">
      <div className="flex items-center justify-between gap-3">
        <div>
          <h3 className="font-semibold text-base">Automatic replies</h3>
          <small>
            {master && ready
              ? channels.filter((c) => c.enabled).length +
                " of " +
                channels.length +
                " channels enabled"
              : "Paused"}{" "}
            · Changes here save immediately
          </small>
        </div>
        <Toggle
          label="Master automation"
          on={master}
          disabled={busy || (!master && !ready)}
          change={() => act("master", undefined, !master)}
        />
      </div>
      <p className="my-3">
        Each channel must pass its own live test. Turning off the master switch
        cancels pending tests. Existing drafts, imports and conversations under
        human control stay manual.
      </p>
      {!ready && (
        <p role="status">Live reply permission and AI analysis are required.</p>
      )}
      <div className="grid gap-3 md:grid-cols-2">
        {channels.map((c) => {
          const label =
            c.platform +
            " " +
            (c.kind === "Comment"
              ? "comments"
              : c.platform === "Facebook"
                ? "Messenger"
                : "DMs");
          const testing = !!c.test || c.firstEligible;
          return (
            <div
              key={c.account + c.kind}
              className="rounded-xl p-4 border border-[var(--edge)] bg-[var(--bg)]"
            >
              <div className="flex gap-2 items-center">
                <Brand p={c.platform} />
                <div className="flex-1 min-w-0">
                  <strong>{label}</strong>
                  <small className="truncate">{c.name}</small>
                </div>
                <Toggle
                  label={label + " · " + c.name}
                  on={c.enabled}
                  disabled={
                    busy ||
                    !c.verified ||
                    (!c.enabled &&
                      (!ready || !master || c.health !== "Connected"))
                  }
                  change={() => act("switch", c, !c.enabled)}
                />
              </div>
              <div className="my-3">
                <small>Connection · {c.health}</small>
                <small>
                  Last sync · {c.synced ? date(c.synced) : "Not yet synced"}
                </small>
              </div>
              <strong className="text-sm">
                {c.result}
                {c.enabled && (!master || !ready) ? " · Paused" : ""}
              </strong>
              {c.verified && <small>Verified {date(c.verified)}</small>}
              {testing && (
                <>
                  {c.firstEligible ? (
                    <p className="mt-2">
                      The first eligible{" "}
                      {c.kind === "DM"
                        ? "DM gets a reply in the same chat"
                        : "comment gets a public reply"}
                      . No code needed. Further replies start after delivery
                      verification.
                    </p>
                  ) : (
                    <>
                      <p className="mt-2">
                        Include this code once in a new test{" "}
                        {c.kind === "DM" ? "message" : "comment"}. A verified
                        reply enables this channel.
                      </p>
                      <code className="block my-2 break-words select-all">
                        {c.test}
                      </code>
                    </>
                  )}
                  {c.firstEligible ? (
                    <small>Active until verified or cancelled</small>
                  ) : (
                    <small>Expires {date(c.deadline)}</small>
                  )}
                </>
              )}
              {!c.verified && (
                <div className="actions mt-3">
                  {testing && (
                    <Button
                      variant="outline"
                      disabled={busy}
                      onClick={() => act("cancel", c)}
                    >
                      Cancel test
                    </Button>
                  )}
                  {!testing && (
                    <Button
                      disabled={
                        busy || !master || !ready || c.health !== "Connected"
                      }
                      onClick={() => act("first", c)}
                    >
                      Start with next customer
                    </Button>
                  )}
                  {(!testing || c.result === "Failed") && (
                    <Button
                      variant="outline"
                      disabled={
                        busy || !master || !ready || c.health !== "Connected"
                      }
                      onClick={() => act("test", c)}
                    >
                      Prepare live test
                    </Button>
                  )}
                </div>
              )}
            </div>
          );
        })}
      </div>
      <details className="mt-4">
        <summary>Recent automation activity</summary>
        {data.activity
          .filter((a) => /reply|verification|automation/i.test(a.action))
          .slice(0, 12)
          .map((a) => (
            <p key={a.id}>
              <small>
                {date(a.created)} · {a.platform} · {a.action}
              </small>
              {a.detail}
            </p>
          ))}
      </details>
    </div>
  );
}
