import { useMemo, useState, type CSSProperties, type ReactNode } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { AlertTriangle, CheckCircle2, CircleDashed, OctagonAlert, Table2 } from "lucide-react";
import { useQualityReport, type DriftLevel, type QualityReport } from "@/hooks/api";
import { getApiErrorMessage } from "@/lib/errors";
import { cn } from "@/lib/utils";

/*
 * Chart tokens. The app is dark-only, so these are the dark-mode steps, validated
 * against the card surface (#2E2E2E): the series blue passes lightness, chroma and
 * 3:1 contrast. Brand green is deliberately not used for data, because it is also
 * the app's "success" status color.
 */
const VIZ_STYLE = {
  "--viz-series": "#338ced",
  "--viz-surface": "var(--surface)",
  "--viz-grid": "var(--border)",
  "--viz-text": "var(--muted-foreground)",
} as CSSProperties;

const WINDOWS = [7, 30, 90] as const;

const pct = (v: number | null | undefined, digits = 0) => (v == null ? "-" : `${(v * 100).toFixed(digits)}%`);
const ms = (v: number | null | undefined) =>
  v == null ? "-" : v >= 1000 ? `${(v / 1000).toFixed(1)} s` : `${Math.round(v)} ms`;
// Compact axis ticks: "3 s", "500 ms".
const axisMs = (v: number) => (v >= 1000 ? `${+(v / 1000).toFixed(1)} s` : `${Math.round(v)} ms`);
const num = (v: number | null | undefined, digits = 2) => (v == null ? "-" : v.toFixed(digits));
const shortDate = (iso: string) =>
  new Date(`${iso}T00:00:00Z`).toLocaleDateString(undefined, { month: "short", day: "numeric", timeZone: "UTC" });

export function QualityTab({ workspaceId }: { workspaceId: string }) {
  const [days, setDays] = useState<number>(30);
  const [showTable, setShowTable] = useState(false);
  const { data, isLoading, error } = useQualityReport(workspaceId, days);
  const forbidden = (error as any)?.response?.status === 403;

  return (
    <div className="mx-auto w-full max-w-6xl space-y-6" style={VIZ_STYLE}>
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h2 className="text-lg font-semibold">AI quality</h2>
          <p className="text-sm text-muted-foreground">
            How the assistant is performing. Aggregates only: no question or answer text is shown.
          </p>
        </div>
        <div className="inline-flex rounded-md border border-border bg-surface p-0.5" role="group" aria-label="Time range">
          {WINDOWS.map((w) => (
            <button
              key={w}
              type="button"
              aria-pressed={days === w}
              onClick={() => setDays(w)}
              className={cn(
                "rounded px-3 py-1.5 text-xs font-medium transition-base",
                days === w ? "bg-background text-foreground" : "text-muted-foreground hover:text-foreground",
              )}
            >
              Last {w} days
            </button>
          ))}
        </div>
      </div>

      {forbidden && <Notice>Only workspace owners can view quality metrics.</Notice>}
      {!forbidden && error && <Notice>{getApiErrorMessage(error, "Could not load quality metrics")}</Notice>}
      {isLoading && <Notice>Loading…</Notice>}
      {data && data.summary.questions === 0 && (
        <Notice>No questions in this period yet. Metrics appear here once people use AI Chat.</Notice>
      )}
      {data && data.summary.questions > 0 && (
        <>
          <KpiRow report={data} />
          <DriftSection report={data} />
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <ChartCard title="Questions per day">
              <DailyBars data={data.daily} />
            </ChartCard>
            <ChartCard title="Response time per day (p95)">
              <DailyLine data={data.daily} field="latency_p95_ms" format={ms} />
            </ChartCard>
            <ChartCard
              title="Average best match per day"
              subtitle="Similarity between questions and the closest passage. A falling line means questions drift away from the documents."
            >
              <DailyLine data={data.daily} field="mean_best_similarity" format={(v) => num(v)} domain={[0, 1]} />
            </ChartCard>
            <ChartCard title="Questions declined per day" subtitle="Answered with “not in the documents”.">
              <DailyLine data={data.daily} field="declined_rate" format={(v) => pct(v)} domain={[0, 1]} percent />
            </ChartCard>
          </div>
          <div>
            <button
              type="button"
              onClick={() => setShowTable((v) => !v)}
              aria-expanded={showTable}
              className="inline-flex items-center gap-2 rounded-md border border-border px-3 py-2 text-xs text-foreground transition-base hover:border-brand/60"
            >
              <Table2 size={14} /> {showTable ? "Hide" : "Show"} daily table
            </button>
            {showTable && <DailyTable data={data.daily} />}
          </div>
        </>
      )}
    </div>
  );
}

function Notice({ children }: { children: ReactNode }) {
  return (
    <div className="rounded-xl border border-border bg-surface px-5 py-10 text-center text-sm text-muted-foreground">
      {children}
    </div>
  );
}

/* ------------------------------- KPI tiles ------------------------------- */

function KpiRow({ report }: { report: QualityReport }) {
  const s = report.summary;
  const rated = s.feedback_up + s.feedback_down;
  const tiles = [
    { label: "Questions", value: s.questions.toLocaleString(), note: `${pct(s.follow_up_rate)} were follow-ups` },
    { label: "From documents", value: pct(s.answered_from_documents_rate), note: "answers with cited sources" },
    { label: "Declined", value: pct(s.declined_rate), note: `${pct(s.gated_rate)} had no similar passage` },
    {
      label: "Response time (p95)",
      value: ms(s.latency_p95_ms),
      note: `retrieval ${ms(s.retrieval_p95_ms)} · answer ${ms(s.generation_p95_ms)}`,
    },
    {
      label: "Rated helpful",
      value: pct(s.satisfaction),
      note: rated ? `${s.feedback_up} up · ${s.feedback_down} down` : "no ratings yet",
    },
    { label: "Errors", value: pct(s.error_rate, 1), note: `${s.errors} failed requests` },
  ];
  return (
    <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
      {tiles.map((t) => (
        <div key={t.label} className="rounded-xl border border-border bg-surface px-4 py-3">
          <div className="text-xs text-muted-foreground">{t.label}</div>
          <div className="mt-1 text-2xl font-semibold text-foreground">{t.value}</div>
          <div className="mt-1 truncate text-xs text-muted-foreground" title={t.note}>
            {t.note}
          </div>
        </div>
      ))}
    </div>
  );
}

/* --------------------------------- Drift --------------------------------- */

const LEVELS: Record<DriftLevel, { label: string; icon: typeof CheckCircle2; className: string }> = {
  stable: { label: "Stable", icon: CheckCircle2, className: "text-success" },
  moderate: { label: "Moderate shift", icon: AlertTriangle, className: "text-warning" },
  significant: { label: "Significant shift", icon: OctagonAlert, className: "text-destructive" },
  insufficient_data: { label: "Not enough data", icon: CircleDashed, className: "text-muted-foreground" },
};

function LevelBadge({ level }: { level: DriftLevel }) {
  const { label, icon: Icon, className } = LEVELS[level];
  // Status color always travels with an icon and a text label, never alone.
  return (
    <span className="inline-flex items-center gap-1.5 text-xs font-medium text-foreground">
      <Icon size={14} className={className} aria-hidden />
      {label}
    </span>
  );
}

function DriftSection({ report }: { report: QualityReport }) {
  const { question_similarity: q, decline_rate: d, content: c } = report.drift;
  const r = report.recent_days;
  const needs = `Needs 20 in both the last ${r} days and the period before.`;
  const cards = [
    {
      title: "Question match",
      level: q.level,
      body:
        q.level === "insufficient_data"
          ? `${q.recent_samples} recent and ${q.baseline_samples} earlier questions. ${needs}`
          : `Best-match similarity ${num(q.baseline_mean)} → ${num(q.recent_mean)} (PSI ${num(q.psi)}, KS ${num(q.ks)}).`,
      hint: "Are people asking about things the documents do not cover?",
    },
    {
      title: "Decline rate",
      level: d.level,
      body:
        d.level === "insufficient_data"
          ? needs
          : `${pct(d.baseline_rate)} → ${pct(d.recent_rate)} (${d.change_points! > 0 ? "+" : ""}${d.change_points} points).`,
      hint: "Is the assistant saying “not in the documents” more often?",
    },
    {
      title: "New content",
      level: c.level,
      body:
        c.level === "insufficient_data"
          ? `${c.recent_chunks} recent and ${c.baseline_chunks} earlier passages. Needs 20 of each.`
          : `New passages are ${num(c.similarity)} similar to existing ones (1.00 = same topics).`,
      hint: "Are recent uploads about different topics than before?",
    },
  ];
  return (
    <div>
      <h3 className="mb-2 text-sm font-semibold">Drift: last {r} days vs. the rest of the period</h3>
      <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
        {cards.map((card) => (
          <div key={card.title} className="rounded-xl border border-border bg-surface px-4 py-3">
            <div className="flex items-center justify-between gap-2">
              <span className="text-sm font-medium">{card.title}</span>
              <LevelBadge level={card.level} />
            </div>
            <p className="mt-2 text-sm text-foreground">{card.body}</p>
            <p className="mt-1 text-xs text-muted-foreground">{card.hint}</p>
          </div>
        ))}
      </div>
    </div>
  );
}

/* --------------------------------- Charts -------------------------------- */

type Daily = QualityReport["daily"];

function ChartCard({ title, subtitle, children }: { title: string; subtitle?: string; children: ReactNode }) {
  return (
    <div className="rounded-xl border border-border bg-surface px-4 pb-2 pt-3">
      <div className="text-sm font-medium">{title}</div>
      {subtitle && <div className="text-xs text-muted-foreground">{subtitle}</div>}
      {/* Height includes the x-axis band so labels never scroll inside the card. */}
      <div className="mt-2 h-[190px]">{children}</div>
    </div>
  );
}

const axisProps = {
  axisLine: false,
  tickLine: false,
  tick: { fill: "var(--viz-text)", fontSize: 11 },
} as const;

function ChartTooltip({ active, payload, label, format }: any) {
  if (!active || !payload?.length) return null;
  const value = payload[0].value;
  return (
    <div className="rounded-md border border-border bg-background px-2.5 py-1.5 text-xs shadow-sm">
      <div className="text-muted-foreground">{shortDate(label)}</div>
      <div className="font-medium text-foreground">{value == null ? "No data" : format(value)}</div>
    </div>
  );
}

function DailyBars({ data }: { data: Daily }) {
  return (
    <ResponsiveContainer width="100%" height="100%">
      <BarChart data={data} margin={{ top: 4, right: 4, bottom: 0, left: 0 }} barCategoryGap="20%">
        <CartesianGrid vertical={false} stroke="var(--viz-grid)" strokeWidth={1} />
        <XAxis dataKey="date" tickFormatter={shortDate} minTickGap={24} {...axisProps} />
        <YAxis allowDecimals={false} width={40} {...axisProps} />
        <Tooltip
          cursor={{ fill: "var(--viz-grid)", opacity: 0.4 }}
          content={<ChartTooltip format={(v: number) => `${v} questions`} />}
        />
        <Bar dataKey="questions" fill="var(--viz-series)" maxBarSize={24} radius={[4, 4, 0, 0]} isAnimationActive={false} />
      </BarChart>
    </ResponsiveContainer>
  );
}

function DailyLine({
  data,
  field,
  format,
  domain,
  percent = false,
}: {
  data: Daily;
  field: "latency_p95_ms" | "mean_best_similarity" | "declined_rate";
  format: (v: number) => string;
  domain?: [number, number];
  percent?: boolean;
}) {
  const hasPoints = useMemo(() => data.some((d) => d[field] != null), [data, field]);
  if (!hasPoints) {
    return <div className="flex h-full items-center justify-center text-xs text-muted-foreground">No data yet</div>;
  }
  return (
    <ResponsiveContainer width="100%" height="100%">
      <LineChart data={data} margin={{ top: 6, right: 8, bottom: 0, left: 0 }}>
        <CartesianGrid vertical={false} stroke="var(--viz-grid)" strokeWidth={1} />
        <XAxis dataKey="date" tickFormatter={shortDate} minTickGap={24} {...axisProps} />
        <YAxis
          width={52}
          domain={domain ?? ["auto", "auto"]}
          tickFormatter={(v: number) => (percent ? `${Math.round(v * 100)}%` : field === "latency_p95_ms" ? axisMs(v) : v.toFixed(2))}
          {...axisProps}
        />
        <Tooltip
          cursor={{ stroke: "var(--viz-text)", strokeWidth: 1 }}
          content={<ChartTooltip format={format} />}
        />
        <Line
          // Straight segments: smoothing would invent values between days.
          type="linear"
          dataKey={field}
          stroke="var(--viz-series)"
          strokeWidth={2}
          strokeLinecap="round"
          strokeLinejoin="round"
          dot={false}
          // Days without questions stay gaps instead of being drawn as zero.
          connectNulls={false}
          activeDot={{ r: 4, fill: "var(--viz-series)", stroke: "var(--viz-surface)", strokeWidth: 2 }}
          isAnimationActive={false}
        />
      </LineChart>
    </ResponsiveContainer>
  );
}

function DailyTable({ data }: { data: Daily }) {
  const rows = data.filter((d) => d.questions > 0).reverse();
  return (
    <div className="mt-3 overflow-x-auto rounded-xl border border-border bg-surface">
      <table className="w-full text-sm">
        <thead>
          <tr className="text-xs uppercase tracking-wide text-muted-foreground">
            {["Date", "Questions", "Errors", "p95 response", "Best match", "Declined", "Helpful / not"].map((h) => (
              <th key={h} className="px-4 py-2.5 text-left font-medium">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="tabular-nums">
          {rows.length === 0 && (
            <tr>
              <td colSpan={7} className="px-4 py-6 text-center text-muted-foreground">
                No questions in this period.
              </td>
            </tr>
          )}
          {rows.map((d) => (
            <tr key={d.date} className="border-t border-border">
              <td className="px-4 py-2">{shortDate(d.date)}</td>
              <td className="px-4 py-2">{d.questions}</td>
              <td className="px-4 py-2">{d.errors}</td>
              <td className="px-4 py-2">{ms(d.latency_p95_ms)}</td>
              <td className="px-4 py-2">{num(d.mean_best_similarity)}</td>
              <td className="px-4 py-2">{pct(d.declined_rate)}</td>
              <td className="px-4 py-2">
                {d.feedback_up} / {d.feedback_down}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
