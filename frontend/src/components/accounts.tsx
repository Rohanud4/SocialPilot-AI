import { useState } from "react";
import { Props, Row } from "@/types";
import { api, date } from "@/lib/client";
import { Brand } from "./dashboard";
import { Button } from "./ui/button";

export function Accounts({ data, run, busy, search }: Props) {
  const [feedback, report] = useState<Record<string, string>>({});
  const platforms = ["Instagram", "Facebook", "YouTube", "WhatsApp"];
  const act = (platform: string, action: string, a?: Row) =>
    run(async () => {
      const key = a?.id ?? platform;
      if (
        action === "Disconnect" &&
        !confirm("Disconnect this account and clear its local credentials?")
      )
        return;
      report((prev) => ({ ...prev, [key]: action + "…" }));
      try {
        const result = await api(
          a ? "accounts/" + a.id : "accounts/connect",
          a ? { action } : { platform },
        );
        if (result.url) {
          location.assign(result.url);
          return;
        }
        report((prev) => ({
          ...prev,
          [key]: data.demo
            ? "Simulation only · no API calls"
            : action.startsWith("Sync")
              ? result.imported + " new records imported"
              : action + " completed",
        }));
      } catch (e) {
        report((prev) => ({
          ...prev,
          [key]: e instanceof Error ? e.message : "Request failed",
        }));
      }
    });
  return (
    <>
      <div className="heading">
        <div>
          <h1>Connected Accounts</h1>
          <p>
            {data.demo
              ? "Demo workspace · all accounts are simulated. Switch to live mode in backend/.env to authorize real accounts."
              : "Test access and import history. Historical imports never send replies."}
          </p>
        </div>
      </div>
      {data.connections && (
        <section className="mb-5">
          <div className="spread">
            <h2>Authorization setup</h2>
            <span className="tag">
              {data.demo
                ? "Demo only"
                : data.connections.writes.length
                  ? "Enabled · " + data.connections.writes.join(", ")
                  : "Read only"}
            </span>
          </div>
          <p>
            Enter credentials in backend/.env, then restart the API. Keep your
            secrets out of chat.
          </p>
          <details>
            <summary>App credentials and callback URLs</summary>
            <p>
              Meta ·{" "}
              {data.connections.meta
                ? "Client configured"
                : "App ID and secret required"}
            </p>
            <small>
              Facebook Login redirect ·{" "}
              {data.connections.callback || "HTTPS tunnel required"}
            </small>
            <small>
              Meta webhook ·{" "}
              {data.connections.webhook || "HTTPS tunnel required"}
            </small>
            <p>
              Google ·{" "}
              {data.connections.google
                ? "Client configured"
                : "Client ID and secret required"}
            </p>
            <small>Google redirect · {data.connections.googleCallback}</small>
          </details>
        </section>
      )}
      <div className="connections">
        {platforms.map((p) => {
          const accounts = data.accounts.filter((a) => a.platform === p);
          if (
            ![p, ...accounts.map((a) => a.name + " " + a.external)]
              .join(" ")
              .toLowerCase()
              .includes(search.toLowerCase())
          )
            return null;
          return (
            <section key={p}>
              <div className="spread">
                <div className="actions">
                  <Brand p={p} />
                  <h2>{p}</h2>
                </div>
                <Button disabled={busy} onClick={() => act(p, "Connect")}>
                  {data.demo ? "Add demo account" : "Connect account"}
                </Button>
              </div>
              <p>{feedback[p]}</p>
              {!accounts.length && <p>No authorized account</p>}
              {accounts.map((a) => (
                <div key={a.id} className="accountDetail">
                  <div className="spread">
                    <div className="actions">
                      {a.avatar && (
                        <img
                          className="avatar"
                          alt=""
                          referrerPolicy="no-referrer"
                          src={a.avatar}
                        />
                      )}
                      <div>
                        <b>{a.name}</b>
                        <small>{a.external}</small>
                      </div>
                    </div>
                    <span className="tag">
                      {a.status === "Disconnected"
                        ? a.status
                        : data.demo
                          ? "Simulated"
                          : a.expires && Date.parse(a.expires) < Date.now()
                            ? "Expired"
                            : a.status}
                    </span>
                  </div>
                  <dl>
                    {[
                      ["Last sync", date(a.synced)],
                      [
                        "Token expiry",
                        a.expires ? date(a.expires) : "Unavailable",
                      ],
                      [
                        "Features",
                        data.demo
                          ? "Local simulation"
                          : a.features?.join(" · ") || "No verified scopes",
                      ],
                      ["Permissions", a.permissions || "Unavailable"],
                      ...Object.entries(a.stats || {}).filter(
                        ([k]) => k !== "uploads",
                      ),
                    ].map(([k, v]) => (
                      <div key={String(k)}>
                        <dt>{String(k)}</dt>
                        <dd>{String(v)}</dd>
                      </div>
                    ))}
                  </dl>
                  {!data.demo &&
                    a.status !== "Disconnected" &&
                    a.missing?.length > 0 && (
                      <p>Missing permissions · {a.missing.join(", ")}</p>
                    )}
                  {!data.demo &&
                    a.status === "Connected" &&
                    a.messengerUnavailable && (
                      <p>
                        Messenger is off. The optional pages_messaging
                        permission is missing. Your Page remains connected.
                      </p>
                    )}
                  {a.error && <p role="alert">{a.error}</p>}
                  <div className="actions">
                    {(a.status === "Disconnected"
                      ? ["Reconnect"]
                      : [
                          "Test",
                          "Refresh",
                          ...(!data.demo && p !== "WhatsApp"
                            ? ["Sync Posts", "Sync Comments"]
                            : []),
                          ...(!data.demo &&
                          ["Facebook", "Instagram"].includes(p)
                            ? ["Subscribe"]
                            : []),
                          "Reconnect",
                          "Disconnect",
                        ]
                    ).map((label) => (
                      <Button
                        key={label}
                        variant="outline"
                        disabled={busy}
                        onClick={() => act(p, label, a)}
                      >
                        {label === "Test"
                          ? "Test connection"
                          : label === "Refresh"
                            ? "Refresh account"
                            : label === "Subscribe"
                              ? "Subscribe webhooks"
                              : label}
                      </Button>
                    ))}
                  </div>
                  <p aria-live="polite">{feedback[a.id]}</p>
                </div>
              ))}
            </section>
          );
        })}
      </div>
    </>
  );
}
