"use client";
import { useEffect, useState } from "react";
import {
  LayoutDashboard,
  SquarePen,
  CalendarClock,
  Send,
  Link2,
  Inbox,
  MessagesSquare,
  ShieldCheck,
  ContactRound,
  Users,
  Network,
  Bot,
  ChartNoAxesCombined,
  History,
  Settings,
  PanelLeft,
  Search,
  Moon,
  Sun,
  Bell,
  ChevronDown,
  LogOut,
  FlaskConical,
  Orbit,
  Menu,
  X,
} from "lucide-react";
import { Demo, Composer } from "@/components/demo";
import { Dashboard } from "@/components/dashboard";
import { Accounts } from "@/components/accounts";
import { Directory } from "@/components/directory";
import { CommentCases } from "@/components/comment-cases";
import { Records } from "@/components/records";
import { api } from "@/lib/client";
import { Workspace, Row } from "@/types";
import { Button } from "@/components/ui/button";
const groups = [
  [
    "Workspace",
    "Overview",
    "Create Post",
    "Scheduled Posts",
    "Published Posts",
    "Connected Accounts",
  ],
  ["Engagement", "Unified Inbox", "Comments", "Moderation Center"],
  ["Customers", "Customer Contacts", "Leads", "Departments"],
  [
    "Intelligence",
    "AI Agent Configuration",
    "Analytics",
    "Activity Logs",
    "Settings",
  ],
  ["Customer care", "Comment cases", "Complaints"],
];
const icons = [
  LayoutDashboard,
  SquarePen,
  CalendarClock,
  Send,
  Link2,
  Inbox,
  MessagesSquare,
  ShieldCheck,
  ContactRound,
  Users,
  Network,
  Bot,
  ChartNoAxesCombined,
  History,
  Settings,
  MessagesSquare,
  ShieldCheck,
];
const names = groups.flatMap((g) => g.slice(1));
function Logo() {
  return (
    <div className="logo">
      <span>
        <Send size={21} strokeWidth={2.4} />
      </span>
      <b>
        SocialPilot <em>AI</em>
      </b>
    </div>
  );
}
export default function App() {
  const [data, set] = useState<Workspace>(),
    [stats, summary] = useState<Row>({}),
    [days, range] = useState(7),
    [page, P] = useState("Overview"),
    [small, toggle] = useState(false),
    [mobile, M] = useState(false),
    [dark, theme] = useState(false),
    [search, Q] = useState(""),
    [busy, B] = useState(false),
    [message, notify] = useState(""),
    [logged, L] = useState(true),
    [offset, move] = useState(0),
    [popup, pop] = useState("");
  function go(s: string) {
    move(0);
    P(s);
    Q("");
    M(false);
    pop("");
    location.hash = encodeURIComponent(s);
    window.scrollTo(0, 0);
  }
  async function load() {
    try {
      const d = await api("workspace?limit=120&offset=" + offset);
      set(d);
      if (d.admin && (page === "Overview" || page === "Analytics"))
        summary(await api("analytics?days=" + days));
      L(true);
      if (!d.admin && page === "Overview") P("Unified Inbox");
    } catch (e: any) {
      if (e.message === "Sign in required") L(false);
      else notify(e.message);
    }
  }
  async function run(fn: () => Promise<any>, msg = "") {
    B(true);
    try {
      const r = await fn();
      await load();
      notify(msg);
      return r;
    } catch (e: any) {
      notify(e.message);
    } finally {
      B(false);
    }
  }
  useEffect(() => {
    theme(localStorage.theme === "dark");
    function change() {
      const name = decodeURIComponent(location.hash.slice(1));
      if ([...names, "Demo Studio"].includes(name)) P(name);
    }
    change();
    addEventListener("hashchange", change);
    return () => removeEventListener("hashchange", change);
  }, []);
  useEffect(() => {
    let refreshing = false;
    async function refresh() {
      if (refreshing) return;
      refreshing = true;
      try { await load(); } finally { refreshing = false; }
    }
    void refresh();
    const timer = setInterval(
      () => {
        if (logged && !document.hidden) void refresh();
      },
      page.includes("Posts") ||
        [
          "Comments",
          "Moderation Center",
          "Unified Inbox",
          "AI Agent Configuration",
        ].includes(page)
        ? 2000
        : 10000,
    );
    return () => clearInterval(timer);
  }, [days, logged, page, offset]);
  useEffect(() => {
    if (message) {
      const i = setTimeout(() => notify(""), 4500);
      return () => clearTimeout(i);
    }
  }, [message]);
  const props = { go, run, busy, search, data: data! };
  const toast = message && (
    <button className="toast" onClick={() => notify("")}>
      {message} ×
    </button>
  );
  if (!logged || !data)
    return (
      <div className="login">
        <section>
          <Logo />
          {!logged ? (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                const d = Object.fromEntries(new FormData(e.currentTarget));
                run(() => api("auth/login", d));
              }}
            >
              <h1>Welcome back</h1>
              <label>
                Username
                <input name="name" defaultValue="admin" />
              </label>
              <label>
                Password
                <input type="password" name="password" />
              </label>
              <Button disabled={busy}>Sign in</Button>{" "}
              <Button
                type="button"
                variant="outline"
                onClick={() => run(() => api("auth/login", {}))}
              >
                Open local demo
              </Button>
            </form>
          ) : (
            <p>Loading workspace…</p>
          )}
        </section>
        {toast}
      </div>
    );
  const unread = data.threads.reduce((n, t) => n + t.unread, 0);
  return (
    <div
      className={
        "shell " +
        (small ? "small " : "") +
        (dark ? "dark " : "") +
        (mobile ? "mobile" : "")
      }
    >
      {mobile && <button className="overlay" onClick={() => M(false)} />}
      <aside>
        <Logo />
        <nav>
          {groups.map(([title, ...items]) => (
            <div key={title}>
              <h4>{title}</h4>
              {items
                .filter(
                  (n) =>
                    data.admin ||
                    [5, 6, 8, 9, 13, 15, 16].includes(names.indexOf(n)),
                )
                .map((n) => {
                  const Icon = icons[names.indexOf(n)];
                  return (
                    <button
                      key={n}
                      title={n}
                      className={page === n ? "active" : ""}
                      onClick={() => go(n)}
                    >
                      <Icon size={18} />
                      <span>
                        {n === "AI Agent Configuration"
                          ? "AI Agent Configuration"
                          : n}
                      </span>
                      {n === "Unified Inbox" && unread > 0 && <em>{unread}</em>}
                    </button>
                  );
                })}
            </div>
          ))}
        </nav>
        {data.demo && data.admin && (
          <button
            className="studio"
            title="Demo Studio"
            onClick={() => go("Demo Studio")}
          >
            <FlaskConical size={18} />
            <b>Demo Studio</b>
          </button>
        )}
      </aside>
      <main>
        <header>
          <button
            className="desk"
            aria-label="Collapse sidebar"
            onClick={() => toggle(!small)}
          >
            <PanelLeft size={19} />
          </button>
          <button className="hamb" onClick={() => M(true)}>
            <Menu />
          </button>
          <div className="search">
            <Search size={17} />
            <input
              placeholder="Search workspace…"
              value={search}
              onChange={(e) => Q(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && search && page === "Overview") {
                  P("Unified Inbox");
                }
              }}
            />
            {search && (
              <button onClick={() => Q("")}>
                <X size={15} />
              </button>
            )}
          </div>
          <div className="right">
            {data.demo && (
              <button
                className="demo"
                onClick={() => data.admin && go("Demo Studio")}
              >
                <i />
                Demo mode
              </button>
            )}
            <button
              aria-label="Theme"
              onClick={() => {
                theme(!dark);
                localStorage.theme = dark ? "light" : "dark";
              }}
            >
              {dark ? <Sun size={19} /> : <Moon size={19} />}
            </button>
            <button
              className="bell"
              aria-label="Notifications"
              onClick={() => pop(popup === "bell" ? "" : "bell")}
            >
              <Bell size={19} />
              {data.activity.length > 0 && <i />}
            </button>
            <button
              className="profile"
              onClick={() => pop(popup === "user" ? "" : "user")}
            >
              <span className="avatar">
                {data.user.slice(0, 2).toUpperCase()}
              </span>
              <b>{data.admin ? "Admin" : data.user}</b>
              <ChevronDown size={14} />
            </button>
          </div>
          {popup && (
            <section className="popup">
              {popup === "bell" ? (
                <>
                  <h2>Notifications</h2>
                  {data.activity.slice(0, 5).map((a) => (
                    <p key={a.id}>
                      {a.action} · {a.detail}
                    </p>
                  ))}
                  <button className="link" onClick={() => go("Activity Logs")}>
                    Activity logs
                  </button>
                </>
              ) : (
                <Button
                  variant="ghost"
                  onClick={async () => {
                    await api("auth/logout", {});
                    L(false);
                    set(undefined);
                    pop("");
                  }}
                >
                  <LogOut size={16} />
                  Sign out
                </Button>
              )}
            </section>
          )}
        </header>
        <article>
          {search && page === "Overview" ? (
            <Records {...props} page="Unified Inbox" />
          ) : page === "Overview" || page === "Analytics" ? (
            <Dashboard
              {...props}
              stats={stats}
              days={days}
              setDays={range}
              full={page === "Analytics"}
            />
          ) : page === "Demo Studio" && data.demo && data.admin ? (
            <Demo {...props} />
          ) : page === "Connected Accounts" && data.admin ? (
            <Accounts {...props} />
          ) : page === "Create Post" ? (
            <Composer {...props} />
          ) : page === "Comment cases" || page === "Complaints" ? (
            <CommentCases
              key={page}
              {...props}
              initial={page === "Complaints" ? "Complaint" : ""}
            />
          ) : page === "Customer Contacts" || page === "Leads" ? (
            <>
              {page === "Leads" && (
                <details className="mb-4">
                  <summary className="cursor-pointer font-semibold">
                    Comment leads and pending consent
                  </summary>
                  <CommentCases {...props} initial="Lead" />
                </details>
              )}
              <Directory
                key={page}
                mode={page === "Leads" ? "leads" : "contacts"}
                {...props}
              />
            </>
          ) : (
            <Records key={page} page={page} {...props} />
          )}
          {[
            "Unified Inbox",
            "Comments",
            "Moderation Center",
            "Activity Logs",
            "Scheduled Posts",
            "Published Posts",
          ].includes(page) && (
            <div className="actions mt-4">
              <Button
                variant="outline"
                disabled={!offset}
                onClick={() => {
                  move(Math.max(0, offset - 120));
                  window.scrollTo(0, 0);
                }}
              >
                Previous
              </Button>
              Page {1 + offset / 120}
              <Button
                variant="outline"
                disabled={
                  (page === "Leads"
                    ? data.leads
                    : page === "Activity Logs"
                      ? data.activity
                      : page.includes("Posts")
                        ? data.posts
                        : ["Comments", "Moderation Center"].includes(page)
                          ? data.comments
                          : data.threads
                  ).length < 120
                }
                onClick={() => {
                  move(offset + 120);
                  window.scrollTo(0, 0);
                }}
              >
                Next
              </Button>
            </div>
          )}
          <footer>
            {data.demo
              ? "Synthetic demo data · External actions are simulated"
              : "Live integration mode"}{" "}
            · Times in IST
          </footer>
        </article>
      </main>
      {toast}
    </div>
  );
}
