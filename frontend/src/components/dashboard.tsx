import {
  AreaChart,
  Area,
  CartesianGrid,
  XAxis,
  YAxis,
  Tooltip,
  ResponsiveContainer,
  PieChart,
  Pie,
  Cell,
  BarChart,
  Bar,
} from "recharts";
import {
  Send,
  MessagesSquare,
  Bot,
  ContactRound,
  CalendarDays,
  ChevronDown,
  ArrowRight,
  Plus,
} from "lucide-react";
import { Props, Row } from "@/types";
import { date, day } from "@/lib/client";
import { Button } from "./ui/button";
export const colors: Row = {
  Instagram: "#ff683d",
  Facebook: "#6274ed",
  YouTube: "#20b999",
  WhatsApp: "#18b967",
};
export function Brand({ p }: { p: string }) {
  return (
    <span className={"brand " + p}>
      <svg width="19" height="19" fill="white" viewBox="0 0 24 24">
        {p === "Instagram" ? (
          <g stroke="white" fill="none" strokeWidth="2">
            <rect x="3" y="3" width="18" height="18" rx="5" />
            <circle cx="12" cy="12" r="4" />
            <circle cx="17.5" cy="6.8" r=".5" />
          </g>
        ) : p === "Facebook" ? (
          <path d="M14 24V14h3.4l.6-4h-4V7.5Q14 5 16.6 5H18V1.4Q10 0 10 7v3H7v4h3v10" />
        ) : p === "YouTube" ? (
          <path
            fillRule="evenodd"
            d="M1 9Q1 5 5 5H19Q23 5 23 9V15Q23 19 19 19H5Q1 19 1 15ZM10 9V15L16 12Z"
          />
        ) : (
          <path d="M6 4Q1 8 7 16T20 18L16 14L13 16L8 10L10 7Z" />
        )}
      </svg>
    </span>
  );
}
export function Activity({ rows }: { rows: Row[] }) {
  return (
    <>
      {rows.map((a) => (
        <div className="line" key={a.id}>
          {a.platform ? <Brand p={a.platform} /> : <Bot />}
          <div className="flex-1">
            <b>{a.action}</b>
            <small>{a.detail}</small>
          </div>
          <small>{date(a.created)}</small>
        </div>
      ))}
    </>
  );
}
export function Dashboard({
  data,
  go,
  stats,
  days,
  setDays,
  full,
}: {
  stats: Row;
  days: number;
  setDays: (n: number) => void;
  full: boolean;
} & Props) {
  const m = stats.metrics || {},
    daily: Row[] = stats.daily || [],
    total = Object.values<number>(stats.platforms || {}).reduce(
      (a, b) => a + b,
      0,
    );
  const platforms = Object.keys(colors).slice(0, 3),
    pie = platforms.map((name) => ({
      name,
      value: stats.platforms?.[name] || 0,
    }));
  const cards = [
    ["Published posts", Send, "#ff663d", "Published Posts"],
    ["Comments", MessagesSquare, "#6674ea", "Comments"],
    ["AI replies", Bot, "#11ad8b", "Unified Inbox"],
    ["Leads", ContactRound, "#9963e9", "Leads"],
  ] as const;
  const tip = {
    contentStyle: {
      borderRadius: 12,
      border: "1px solid var(--edge)",
      background: "var(--card)",
      fontSize: 12,
    },
  };
  return (
    <>
      <div className="heading">
        <div>
          <h1>{full ? "Analytics" : "Overview"}</h1>
          <p>
            {full
              ? "Explore channel and team performance."
              : "Here’s what’s happening across your channels."}
          </p>
        </div>
        <div className="actions">
          <label className="period">
            <CalendarDays size={16} />
            Last {days} days
            <ChevronDown size={14} />
            <select
              aria-label="Date range"
              value={days}
              onChange={(e) => setDays(+e.target.value)}
            >
              {[7, 14, 30, 90].map((n) => (
                <option key={n} value={n}>
                  Last {n} days
                </option>
              ))}
            </select>
          </label>
          <Button onClick={() => go("Create Post")}>
            <Plus size={17} />
            Create post
          </Button>
        </div>
      </div>
      <div className="cards">
        {cards.map(([name, Icon, color, target], i) => {
          const field = ["Published", "Comments", "Replies", "Leads"][i];
          const series = daily.map((d) => ({ v: d[field] ?? 0 }));
          const count = series.reduce((v, d) => v + d.v, 0);
          return (
            <button className="panel kpi" key={name} onClick={() => go(target)}>
              <div className="flex items-center gap-3">
                <span
                  className="tile"
                  style={{ color, background: color + "17" }}
                >
                  <Icon size={19} />
                </span>
                {
                  [
                    "Published posts",
                    "Total comments",
                    "AI replies",
                    "New leads",
                  ][i]
                }
              </div>
              <div className="spread">
                <strong>{m[name] || 0}</strong>
                <div style={{ height: 45, width: "49%" }}>
                  <ResponsiveContainer>
                    <AreaChart data={series}>
                      <defs>
                        <linearGradient id={field} x1="0" x2="0" y1="0" y2="1">
                          <stop stopColor={color} stopOpacity={0.3} />
                          <stop
                            offset="100%"
                            stopColor={color}
                            stopOpacity={0}
                          />
                        </linearGradient>
                      </defs>
                      <Area
                        isAnimationActive={false}
                        dataKey="v"
                        stroke={color}
                        fill={"url(#" + field + ")"}
                        strokeWidth={2.1}
                        type="monotone"
                      />
                    </AreaChart>
                  </ResponsiveContainer>
                </div>
              </div>
              <small>
                <em>+{count}</em> in the last {days} days
              </small>
            </button>
          );
        })}
      </div>
      <div className="split">
        <section>
          <div className="spread">
            <h2>Engagement trends</h2>
            <small>Incoming interactions</small>
          </div>
          <div className="legend">
            {platforms.map((p) => (
              <span key={p}>
                <i style={{ background: colors[p] }} />
                {p}
              </span>
            ))}
          </div>
          <div style={{ height: 230 }}>
            <ResponsiveContainer>
              <AreaChart
                data={daily}
                margin={{ top: 8, right: 12, left: -22, bottom: 0 }}
              >
                <CartesianGrid
                  stroke="var(--edge)"
                  strokeDasharray="4 4"
                  vertical={false}
                />
                <XAxis
                  dataKey="date"
                  tickFormatter={day}
                  minTickGap={12}
                  axisLine={false}
                  tickLine={false}
                  dy={8}
                />
                <YAxis axisLine={false} tickLine={false} />
                <Tooltip {...tip} />
                {platforms.map((p) => (
                  <defs key={p}>
                    <linearGradient id={p} x1="0" x2="0" y1="0" y2="1">
                      <stop stopColor={colors[p]} stopOpacity={0.2} />
                      <stop
                        offset="100%"
                        stopColor={colors[p]}
                        stopOpacity={0}
                      />
                    </linearGradient>
                  </defs>
                ))}
                {platforms.map((p) => (
                  <Area
                    key={p}
                    dataKey={p}
                    type="monotone"
                    strokeWidth={2.6}
                    stroke={colors[p]}
                    fill={"url(#" + p + ")"}
                  />
                ))}
              </AreaChart>
            </ResponsiveContainer>
          </div>
        </section>
        <section>
          <h2>Platform breakdown</h2>
          <div className="donut">
            <PieChart width={174} height={174}>
              <Pie
                data={pie}
                innerRadius={59}
                outerRadius={78}
                paddingAngle={3}
                dataKey="value"
                startAngle={90}
                endAngle={-270}
                stroke="none"
                cornerRadius={4}
              >
                {pie.map((p) => (
                  <Cell key={p.name} fill={colors[p.name]} />
                ))}
              </Pie>
            </PieChart>
            <div>
              <strong>{total}</strong>
              <small>Interactions</small>
            </div>
          </div>
          {pie.map(({ name, value }) => (
            <div className="legendrow" key={name}>
              <i style={{ background: colors[name] }} />
              {name}
              <b>{value}</b>
              <small>{total ? Math.round((value * 100) / total) : 0}%</small>
            </div>
          ))}
        </section>
      </div>
      {full && (
        <div className="cards">
          {[
            "Daily leads",
            "AI replies",
            "Department inquiries",
            "Publishing outcomes",
          ].map((title, i) => (
            <section key={title}>
              <h2>{title}</h2>
              <ResponsiveContainer width="100%" height={190}>
                <BarChart
                  data={
                    i < 2
                      ? daily.map((d) => ({
                          name: day(d.date),
                          value: d[i ? "Replies" : "Leads"],
                        }))
                      : Object.entries(
                          i === 2
                            ? stats.departments || {}
                            : stats.publishing || {},
                        ).map(([name, value]) => ({ name, value }))
                  }
                >
                  <XAxis dataKey="name" hide />
                  <Tooltip {...tip} />
                  <Bar
                    dataKey="value"
                    fill={cards[i][2]}
                    radius={[5, 5, 0, 0]}
                  />
                </BarChart>
              </ResponsiveContainer>
              {i === 3 && (
                <p>
                  {m["Published posts"] || 0} successful ·{" "}
                  {Math.round(
                    (100 * (m["Published posts"] || 0)) /
                      Math.max(
                        1,
                        (m["Published posts"] || 0) +
                          (stats.publishing?.Failed || 0),
                      ),
                  )}
                  % {data.demo ? "simulated" : ""}
                </p>
              )}
            </section>
          ))}
        </div>
      )}
      <div className="split lower">
        <section>
          <div className="spread">
            <h2>Recent activity</h2>
            <button className="link" onClick={() => go("Activity Logs")}>
              View all <ArrowRight size={14} />
            </button>
          </div>
          <Activity rows={data.activity.slice(0, 5)} />
        </section>
        <section>
          <div className="spread">
            <h2>Latest leads</h2>
            <button className="link" onClick={() => go("Leads")}>
              View all <ArrowRight size={14} />
            </button>
          </div>
          {data.leads.slice(0, 5).map((l) => (
            <div key={l.id} className="line">
              <span className="avatar">
                {l.customer.name
                  .split(" ")
                  .map((s: string) => s[0])
                  .join("")
                  .slice(0, 2)}
              </span>
              <div className="flex-1">
                <b>{l.customer.name}</b>
                <small>{l.customer.platform}</small>
              </div>
              <span className="tag">{l.intent}</span>
            </div>
          ))}
        </section>
      </div>
      <section>
        <h2>Workspace totals</h2>
        <div className="metrics">
          {[
            "Direct messages",
            "Sales leads",
            "Complaints",
            "Pending",
            "Moderated",
            "WhatsApp accepted",
            "Failed",
            "Previews",
            "Connected",
          ].map((k) => (
            <div key={k}>
              {k}
              <b>{m[k] || 0}</b>
            </div>
          ))}
        </div>
      </section>
    </>
  );
}
