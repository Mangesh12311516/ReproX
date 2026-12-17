import { useState, type ReactNode } from 'react'
import {
  ArrowRight, Check, Copy, Search, ChevronRight, CircleCheck, CircleX,
  CircleAlert, RotateCcw, ShieldCheck, ListChecks, CheckCheck,
} from 'lucide-react'
import {
  faults,
  type Capsule,
  type Experiment,
  type Listing,
  type Replay,
  type Summary,
  type Report,
  type Evaluation,
  type Config,
  type Status,
} from './api'

export const short = (s: string) => s.slice(0, 8)
export const date = (s: string) =>
  new Date(s).toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  })
export const ms = (n: number) => n.toFixed(1) + ' ms'
const label = (s: string) => s.replaceAll('_', ' ')
const scenario = (c: Config) =>
  faults[c.fault_type] + (c.fault_type === 'latency' ? ' · ' + c.delay_ms + ' ms' : '')
export function Badge({ text }: { text: string }) {
  const positive = ['passed', 'verified', 'reproduced', 'eligible', 'saved'].includes(text)
  const negative = ['not_verified', 'failed', 'execution_error', 'deadline_exceeded', 'not_reproduced'].includes(text)
  const color = positive ? 'green' : negative ? 'red' : text === 'completed' ? 'blue' : 'amber'
  const icons: Record<string, typeof Check> = {
    reproduced: RotateCcw,
    verified: ShieldCheck,
    passed: CircleCheck,
    eligible: ListChecks,
    completed: CheckCheck,
  }
  const Icon = icons[text] ?? (negative ? CircleX : CircleAlert)
  return (
    <span className={'badge ' + color}>
      <Icon aria-hidden="true" />
      {label(text)}
    </span>
  )
}

// The HTTP class describes a response independently of the experiment or assertion.
function Http({ value }: { value: Status }) {
  if (value == null) return <span className="muted">Unobserved</span>
  const colors = ['muted', 'muted', 'green', 'blue', 'amber', 'red']
  const color = colors[Math.floor(value / 100)] ?? 'muted'
  return <code className={'http ' + color} title={'HTTP ' + value}>{value}</code>
}

export function Panel({
  title,
  children,
  action,
}: {
  title: string
  children: ReactNode
  action?: ReactNode
}) {
  return (
    <section>
      <header>
        <h2>{title}</h2>
        {action}
      </header>
      {children}
    </section>
  )
}
export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty">{children}</div>
}
export function Table({ columns, children }: { columns: string[]; children: ReactNode }) {
  return (
    <div className="scroll">
      <table>
        <thead>
          <tr>
            {columns.map((c) => (
              <th key={c}>{c}</th>
            ))}
          </tr>
        </thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  )
}
export function Json({ title, data }: { title: string; data: unknown }) {
  const [state, set] = useState('Copy')
  const content = JSON.stringify(data, null, 2)
  async function copy() {
    try {
      await navigator.clipboard.writeText(content)
      set('Copied')
    } catch {
      set('Copy failed')
    }
    setTimeout(() => set('Copy'), 2000)
  }
  return (
    <div className="json">
      <header>
        {title}
        <button className="link" onClick={copy}>
          {state === 'Copied' ? <Check /> : <Copy />}
          {state}
        </button>
      </header>
      <pre tabIndex={0}>{content}</pre>
    </div>
  )
}
export function SearchBox({
  value,
  set,
  placeholder,
}: {
  value: string
  set: (s: string) => void
  placeholder: string
}) {
  return (
    <label className="search">
      <Search />
      <input
        type="search"
        aria-label={placeholder}
        value={value}
        placeholder={placeholder}
        onChange={(e) => set(e.target.value)}
      />
    </label>
  )
}
export function Notes({ messages }: { messages: string[] }) {
  return (
    <>
      {messages.map((m, i) => (
        <p key={i} className="notice">
          {m}
        </p>
      ))}
    </>
  )
}
export function IncidentRows({
  rows,
  open,
  compact = false,
}: {
  rows: Listing[]
  open: (r: Listing) => void
  compact?: boolean
}) {
  if (!rows.length) return <Empty>No incidents to display.</Empty>
  return (
    <Table
      columns={
        compact
          ? ['Request', 'Endpoint', 'HTTP', 'Captured']
          : ['Request ID', 'Captured', 'Service', 'Endpoint', 'HTTP', 'Duration', 'Replay']
      }
    >
      {rows.map((r) => (
        <tr key={r.request_id}>
          <td>
            <button className="link id" onClick={() => open(r)} title={r.request_id}>
              {short(r.request_id)}
              <ChevronRight />
            </button>
          </td>
          {!compact && (
            <>
              <td>{date(r.timestamp)}</td>
              <td>
                {r.service} <code>v{r.app_version}</code>
              </td>
            </>
          )}
          <td>
            <code>
              <b>{r.method}</b> {r.path}
            </code>
          </td>
          <td>
            <Http value={r.observed_status} />
          </td>
          {compact ? (
            <td>{date(r.timestamp)}</td>
          ) : (
            <>
              <td>
                <code>{ms(r.duration_ms)}</code>
              </td>
              <td title={r.replay_blocker ?? ''}>
                <Badge text={r.replay_blocker ? 'blocked' : 'eligible'} />
              </td>
            </>
          )}
        </tr>
      ))}
    </Table>
  )
}
export function IncidentDetail({ data: r, blocker }: { data: Capsule; blocker: string | null }) {
  return (
    <>
      <Panel title={r.method + ' ' + r.path} action={<Http value={r.observed_status} />}>
        <div className="pad">
          <code>{r.request_id}</code>
          <p>
            {r.service} · v{r.app_version} · {date(r.timestamp)} · {ms(r.duration_ms)}
          </p>
          <Notes
            messages={[
              ...new Set([
                ...(blocker ? [blocker] : []),
                ...r.replay_blockers,
                ...(r.exception_type ? [r.exception_type] : []),
              ]),
            ]}
          />
          <div className="pair">
            <Json title="Request" data={r.request_body} />
            <Json title="Response" data={r.response_body} />
          </div>
          <p>
            Schema {r.schema_version} · {r.privacy_policy} · Excluded {r.excluded.join(', ')}
          </p>
        </div>
      </Panel>
      <Panel title={'Dependency calls · ' + r.dependencies.length}>
        {r.dependencies.map((d) => (
          <div className="pad" key={d.sequence}>
            <div className="row">
              <code>
                #{d.sequence} {d.method} {d.host}
                {d.port && ':' + d.port}
                {d.path}
              </code>
              <Http value={d.status} />
              {d.exception_type} · {ms(d.duration_ms)}
            </div>
            <div className="pair">
              <Json title="Dependency request" data={d.request_body} />
              <Json title="Dependency response" data={d.response_body} />
            </div>
          </div>
        ))}
      </Panel>
    </>
  )
}
export function ReplayView({ run: r }: { run: Replay }) {
  return (
    <Panel title="Replay result" action={<Badge text={r.outcome} />}>
      <div className="pad">
        <code>{r.run_id}</code>
        <p>
          v{r.app_version} · {date(r.timestamp)} · {ms(r.duration_ms)}
        </p>
        <div className="row">
          Matched {r.matched_count} / {r.recorded_count} calls · {r.unconsumed_count} unused{' '}
          {r.matched_statuses.map((s, i) => (
            <Http key={i} value={s} />
          ))}
        </div>
        <Notes messages={[...r.diagnostics, ...(r.exception_type ? [r.exception_type] : [])]} />
        <div className="pair">
          {(['original', 'actual'] as const).map((key) => (
            <div key={key}>
              <h3>
                {key === 'original' ? 'Original' : 'Replay'}{' '}
                <Http value={key === 'original' ? r.original_status : r.actual_status} />
              </h3>
              <Json
                title="Sanitized response"
                data={key === 'original' ? r.original_body : r.actual_body}
              />
            </div>
          ))}
        </div>
      </div>
    </Panel>
  )
}
export function ExperimentRows({
  rows,
  open,
}: {
  rows: Experiment[]
  open: (r: Experiment) => void
}) {
  if (!rows.length) return <Empty>No experiments to display.</Empty>
  return (
    <Table
      columns={['Scenario', 'Capsule', 'Payment', 'Checkout', 'Duration', 'Execution', 'Executed']}
    >
      {rows.map((r) => (
        <tr key={r.experiment_id}>
          <td>
            <button className="link" onClick={() => open(r)}>
              {scenario(r.config)}
              <ChevronRight />
            </button>
          </td>
          <td>
            <code>{short(r.capsule_id)}</code>
          </td>
          <td>{r.dependency_exception || <Http value={r.dependency_status} />}</td>
          <td>
            <Http value={r.actual_status} />
          </td>
          <td>
            <code>{ms(r.duration_ms)}</code>
          </td>
          <td>
            <Badge text={r.outcome} />
          </td>
          <td>{date(r.timestamp)}</td>
        </tr>
      ))}
    </Table>
  )
}
export function ExperimentDetail({ data: r }: { data: Experiment }) {
  return (
    <Panel title={scenario(r.config)} action={<Badge text={r.outcome} />}>
      <div className="pad">
        <code>{r.experiment_id}</code>
        <p>
          Capsule {r.capsule_id} · v{r.app_version} · {date(r.timestamp)}
        </p>
        <div className="row">
          Payment {r.dependency_exception || <Http value={r.dependency_status} />} <ArrowRight />{' '}
          Checkout <Http value={r.actual_status} /> {r.exception_type} · {ms(r.duration_ms)} ·{' '}
          {r.dependency_calls} calls · {r.persisted ? 'Saved' : 'Not saved'}
        </div>
        <Notes messages={r.diagnostics} />
        <div className="pair">
          <Json title="Injected configuration" data={r.injected ?? null} />
          <Json title="Application response" data={r.actual_body} />
        </div>
      </div>
    </Panel>
  )
}
export function Rates({ data: r, full = false }: { data: Summary; full?: boolean }) {
  return (
    <div className="pad rates">
      {(['baseline', 'candidate'] as const).map((k) => {
        const s = r[k]
        return (
          <div key={k}>
            <div className="spread">
              <span>
                {k === 'baseline' ? 'Baseline' : 'Candidate'}{' '}
                <code>v{k === 'baseline' ? r.baseline_version : r.candidate_version}</code>
              </span>
              <strong>{s.pass_rate_percent}%</strong>
            </div>
            <progress aria-label={k + ' pass rate'} max={100} value={s.pass_rate_percent} />
            {full && (
              <p>
                {s.passed}/{s.denominator} passed · {s.failed} failed · {s.inconclusive}{' '}
                inconclusive · {s.execution_errors} execution errors
              </p>
            )}
          </div>
        )
      })}
      <div className="spread">
        <span>Pass rate change</span>
        <strong
          className={r.improvement_percentage_points > 0 ? 'green' : r.improvement_percentage_points < 0 ? 'red' : 'muted'}
        >
          {r.improvement_percentage_points > 0 ? '+' : ''}
          {r.improvement_percentage_points} pp
        </strong>
      </div>
    </div>
  )
}
function Assessment({ item }: { item: Evaluation }) {
  return (
    <td>
      <div className="row">
        <Http value={item.result.actual_status} />
        <Badge text={item.assertion} />
      </div>
      <small>{item.result.exception_type}</small>
      {item.reasons.map((reason) => (
        <small key={reason}>{reason}</small>
      ))}
    </td>
  )
}
export function ReportView({ data: r }: { data: Report }) {
  return (
    <>
      <Panel title="Verification report" action={<Badge text={r.verdict} />}>
        <div className="pad">
          <code>{r.verification_id}</code>
          <p>
            Capsule {r.capsule_id} · {date(r.timestamp)} · {r.persisted ? 'Saved' : 'Not saved'}
          </p>
          <Notes messages={r.diagnostics} />
        </div>
        <Rates data={r} full />
        <div className="pad">
          Newly passing · {r.newly_passing.map(label).join(', ') || 'None'}
          <p>Regressions · {r.regressions.map(label).join(', ') || 'None'}</p>
        </div>
      </Panel>
      <Panel title="Scenario assertions">
        <Table columns={['Scenario', 'Expected checkout', 'Baseline · HTTP / assertion', 'Candidate · HTTP / assertion']}>
          {r.scenarios.map((s) => (
            <tr key={s.config.fault_type}>
              <td>{scenario(s.config)}</td>
              <td>
                <Http value={s.expected.status} />
                <small>
                  {s.expected.confirmed ? 'Confirmed, matching payment' : s.expected.detail}
                </small>
              </td>
              <Assessment item={s.baseline} />
              <Assessment item={s.candidate} />
            </tr>
          ))}
        </Table>
        <details>
          <summary>Inspect full report and responses</summary>
          <Json title="Verification JSON" data={r} />
        </details>
      </Panel>
    </>
  )
}
