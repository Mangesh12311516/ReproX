import { useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import {
  Activity,
  ArrowRight,
  ArrowLeft,
  Boxes,
  CheckCheck,
  ChevronRight,
  CircleDot,
  FlaskConical,
  History,
  LayoutDashboard,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Server,
  ShieldCheck,
  TriangleAlert,
  X,
} from 'lucide-react'
import {
  api,
  faults,
  type Capsule,
  type Experiment,
  type Listing,
  type Replay,
  type Summary,
  type Report,
  type Fault,
  type Suite,
} from './api'
import {
  Panel,
  Empty,
  IncidentRows,
  IncidentDetail,
  ReplayView,
  ExperimentRows,
  ExperimentDetail,
  ReportView,
  Rates,
  SearchBox,
  Badge,
  Table,
  date,
  short,
} from './views'
import './style.css'

const nav = {
  Overview: LayoutDashboard,
  Incidents: CircleDot,
  BugReplay: RotateCcw,
  FaultLab: FlaskConical,
  'Fix Verification': ShieldCheck,
  Experiments: History,
}
type Page = keyof typeof nav
const pages = Object.keys(nav) as Page[]
const descriptions: Record<Page, string> = {
  Overview: 'Recent activity from your local workspace.',
  Incidents: 'Search captured requests and inspect sanitized failure capsules.',
  BugReplay: 'Run the original checkout against recorded payment responses.',
  FaultLab: 'Inject one controlled payment behavior or run all five in sequence.',
  'Fix Verification':
    'Compare two checkout versions against five defined scenarios. Results apply only to these checks.',
  Experiments: 'Inspect saved FaultLab runs and their observed application behavior.',
}
const text = (e: unknown) => (e instanceof Error ? e.message : 'Unexpected request failure')
const matches = (q: string, ...fields: unknown[]) =>
  fields.join(' ').toLowerCase().includes(q.trim().toLowerCase())
function App() {
  const [page, setPage] = useState<Page>('Overview')
  const [incidents, setIncidents] = useState<Listing[]>([])
  const [reports, setReports] = useState<Summary[]>([])
  const [experiments, setExperiments] = useState<Experiment[]>([])
  const [storage, setStorage] = useState('Storage unknown')
  const [health, setHealth] = useState('Checking')
  const [updated, setUpdated] = useState('')
  const [busy, setBusy] = useState('')
  const lock = useRef(false)
  const [error, setError] = useState('')
  const [issues, setIssues] = useState<string[]>([])
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState('')
  const [outcome, setOutcome] = useState('')
  const [id, setId] = useState('')
  const [detail, setDetail] = useState<Capsule>()
  const [exam, setExam] = useState<Experiment>()
  const [report, setReport] = useState<Report>()
  const [replay, setReplay] = useState<Replay>()
  const [runs, setRuns] = useState<Experiment[]>([])
  const [suite, setSuite] = useState<Suite>()
  const [fault, setFault] = useState<Fault>('normal')
  const [delay, setDelay] = useState('1000')
  const selected = incidents.find((i) => i.request_id === id)
  const latest = reports[0]
  const disabled = !!busy
  const validDelay = fault !== 'latency' || (/^\d+$/.test(delay) && +delay <= 2500)
  function choose(key: string) {
    if (key !== id) {
      setReplay(undefined)
      setRuns([])
      setSuite(undefined)
      setReport(undefined)
    }
    setId(key)
    setDetail(undefined)
    setExam(undefined)
  }
  function go(p: Page) {
    setPage(p)
    setQuery('')
    setFilter('')
    setOutcome('')
    setDetail(undefined)
    setExam(undefined)
    setError('')
    window.scrollTo(0, 0)
  }
  async function load(preferred?: string) {
    setStorage('Checking storage…')
    const errors: string[] = []
    async function read<T>(name: string, fetcher: () => Promise<T>, apply: (data: T) => void) {
      try {
        apply(await fetcher())
      } catch (e) {
        if (name === 'Storage') setStorage('Storage unknown')
        if (name === 'Health') setHealth('Offline')
        errors.push(name + ' · ' + text(e))
      }
    }
    await Promise.all([
      read('Health', api.health, (h) =>
        setHealth(h.status === 'healthy' ? 'Connected' : 'Unhealthy'),
      ),
      read('Storage', api.storage, (s) => {
        setStorage(s.backend === 'local' ? 'Local storage' :
          s.status === 'list_verified' ? 'S3 · List verified' : 'S3 · Unverified')
        if (s.detail) errors.push(s.detail)
      }),
      read('Incidents', api.incidents, (rows) => {
        setIncidents(rows)
        const key = preferred ?? id
        if (!key)
          choose(rows.find((r) => !r.replay_blocker)?.request_id ?? rows[0]?.request_id ?? '')
      }),
      read('Experiments', api.experiments, setExperiments),
      read('Verification', api.reports, setReports),
    ])
    setIssues(errors)
    if (!errors.length) setUpdated(new Date().toLocaleTimeString())
  }
  async function task(name: string, job: () => Promise<void>) {
    if (lock.current) return
    lock.current = true
    setBusy(name)
    setError('')
    try {
      await job()
    } catch (e) {
      setError(text(e))
      if (storage.startsWith('S3') && text(e).includes('503')) setStorage('S3 · Unverified')
    } finally {
      setBusy('')
      lock.current = false
    }
  }
  const refresh = () => task('Refreshing workspace', () => load())
  useEffect(() => {
    void refresh()
  }, [])
  useEffect(() => {
    document.title = 'ReproX · ' + page
  }, [page])
  function showIncident(r: Listing) {
    void task('Loading capsule', async () => {
      const c = await api.incident(r.request_id)
      go('Incidents')
      choose(r.request_id)
      setDetail(c)
    })
  }
  function showReport(r: Summary) {
    void task('Loading verification', async () => {
      const full = await api.report(r.verification_id)
      go('Fix Verification')
      choose(full.capsule_id)
      setReport(full)
    })
  }
  function showExperiment(r: Experiment) {
    void task('Loading experiment', async () => {
      const full = await api.experiment(r.experiment_id)
      if (page !== 'Experiments') go('Experiments')
      setExam(full)
    })
  }
  const demo = () =>
    task('Capturing demo checkout', async () => {
      const row = await api.demo()
      choose(row.request_id)
      go('Incidents')
      await load(row.request_id)
      setDetail(await api.incident(row.request_id))
    })
  const runReplay = () =>
    task('Replaying checkout', async () => {
      setReplay(undefined)
      setReplay(await api.replay(id))
    })
  const runFault = (all: boolean) =>
    task(all ? 'Running five scenarios' : 'Running experiment', async () => {
      setExam(undefined)
      setRuns([])
      setSuite(undefined)
      if (all) {
        const value = await api.suite(id)
        if (value.persisted_count !== value.results.length) setError('Some experiment results were not saved.')
        setSuite(value)
        setRuns(value.results)
      } else {
        const r = await api.fault(
          id,
          fault === 'latency' ? { fault_type: fault, delay_ms: +delay } : { fault_type: fault },
        )
        if (!r.persisted) setError('Experiment result was not saved.')
        setRuns([r])
        setExam(r)
      }
      await load()
    })
  const verify = () =>
    task('Comparing versions · 10 sequential runs', async () => {
      setReport(undefined)
      const result = await api.verify(id)
      if (!result.persisted) setError('Verification report was not saved.')
      setReport(result)
      await load()
    })
  const tool = page === 'BugReplay' || page === 'FaultLab' || page === 'Fix Verification'
  const incidentList = incidents.filter((i) =>
    matches(
      query,
      i.request_id,
      i.service,
      i.method,
      i.path,
      i.app_version,
      i.observed_status,
      date(i.timestamp),
      i.replay_blocker ? 'blocked' : 'eligible',
    ),
  )
  const experimentList = experiments.filter(
    (e) =>
      (!filter || filter === e.config.fault_type) &&
      (!outcome || outcome === e.outcome) &&
      matches(query, e.experiment_id, e.capsule_id, e.exception_type, e.actual_status),
  )
  const more = (p: Page) => (
    <button className="link" onClick={() => go(p)}>
      View all <ArrowRight />
    </button>
  )
  const counts = [
    { name: 'Incidents', n: incidents.length, Icon: CircleDot },
    { name: 'Experiments', n: experiments.length, Icon: FlaskConical },
    { name: 'Fix Verification', n: reports.length, Icon: CheckCheck },
  ] as const
  return (
    <div className="shell">
      <aside>
        <div className="brand">
          <Boxes />
          Repro<span>X</span>
        </div>
        <nav aria-label="Workspace">
          {pages.map((p, i) => {
            const Icon = nav[p]
            return (
              <div key={p}>
                {(i === 0 || i === 2 || i === 5) && (
                  <h4>{i === 0 ? 'Workspace' : i === 2 ? 'Testing' : 'History'}</h4>
                )}
                <button
                  aria-current={p === page ? 'page' : undefined}
                  onClick={() => go(p)}
                  disabled={disabled}
                >
                  <Icon />
                  {p}
                </button>
              </div>
            )
          })}
        </nav>
        <div className="server">
          <Server />
          <div>
            Local API<code>127.0.0.1:8000</code>
          </div>
        </div>
      </aside>
      <main>
        <div className="bar">
          <span>Workspace</span>
          <ChevronRight />
          {page}
          <div className="push" />
          <small title="S3 status checks list access on refresh. Writes are reported per operation.">
            {storage}
          </small>
          <span className={'connection ' + (health === 'Connected' ? 'green' : 'amber')}>
            <i />
            {health}
          </span>
          <button
            disabled={disabled}
            onClick={refresh}
            aria-label="Refresh workspace"
            title={'Refresh · Last full sync ' + (updated || 'pending')}
          >
            <RefreshCw />
          </button>
        </div>
        <div className="workspace">
          <div className="spread title">
            <div>
              <h1>{page}</h1>
              <p>{descriptions[page]}</p>
            </div>
            {(page === 'Overview' || page === 'Incidents') && (
              <button className="primary" disabled={disabled} onClick={demo}>
                <Plus />
                Generate Demo Incident
              </button>
            )}
          </div>
          <div role="status">
            {busy && (
              <div className="progress">
                <Activity />
                {busy}…
              </div>
            )}
          </div>
          {error && (
            <div role="alert">
              <TriangleAlert />
              {error}
              <button className="link" onClick={() => setError('')} aria-label="Dismiss">
                <X />
              </button>
            </div>
          )}
          {issues.length > 0 && (
            <div role="alert">
              <span>Some records may be stale. {issues.join(' · ')}</span>
              <button disabled={disabled} onClick={refresh}>
                Retry
              </button>
            </div>
          )}
          <fieldset disabled={disabled}>
            {page === 'Overview' && (
              <>
                <div className="spread">
                  <h4>Loaded records</h4>
                  <small>Latest 100 per collection{updated && ' · ' + updated}</small>
                </div>
                <div className="counts">
                  {counts.map(({ name, n, Icon }) => (
                    <button key={name} onClick={() => go(name)}>
                      <Icon />
                      <span>{name === 'Fix Verification' ? 'Verifications' : name}</span>
                      <strong>{updated || n ? n : '–'}</strong>
                      <ChevronRight />
                    </button>
                  ))}
                </div>
                <div className="overview">
                  <Panel title="Recent incidents" action={more('Incidents')}>
                    {incidents.length ? (
                      <IncidentRows rows={incidents.slice(0, 5)} compact open={showIncident} />
                    ) : (
                      <Empty>
                        {busy
                          ? 'Loading incidents…'
                          : 'No captures loaded. Generate a demo incident to start.'}
                      </Empty>
                    )}
                  </Panel>
                  <Panel
                    title="Latest verification"
                    action={latest && <Badge text={latest.verdict} />}
                  >
                    {latest ? (
                      <>
                        <Rates data={latest} />
                        <footer>
                          <button className="link" onClick={() => showReport(latest)}>
                            Report {short(latest.verification_id)} <ArrowRight />
                          </button>
                          <small>{date(latest.timestamp)}</small>
                        </footer>
                      </>
                    ) : (
                      <Empty>
                        No reports loaded.
                        <br />
                        <button className="link" onClick={() => go('Fix Verification')}>
                          Open verification <ArrowRight />
                        </button>
                      </Empty>
                    )}
                  </Panel>
                </div>
                <Panel title="Recent experiments" action={more('Experiments')}>
                  <ExperimentRows rows={experiments.slice(0, 5)} open={showExperiment} />
                </Panel>
              </>
            )}
            {page === 'Incidents' &&
              (detail ? (
                <>
                  <div className="row">
                    <button onClick={() => setDetail(undefined)}>
                      <ArrowLeft />
                      All incidents
                    </button>
                    {pages.slice(2, 5).map((p) => (
                      <button
                        key={p}
                        onClick={() => {
                          setReport(undefined)
                          go(p)
                        }}
                      >
                        {p}
                        <ArrowRight />
                      </button>
                    ))}
                  </div>
                  <IncidentDetail data={detail} blocker={selected?.replay_blocker ?? null} />
                </>
              ) : (
                <>
                  <div className="row">
                    <SearchBox
                      value={query}
                      set={setQuery}
                      placeholder="Search ID, service, route, status or eligibility"
                    />
                    {incidentList.length} of {incidents.length} loaded
                  </div>
                  <Panel title="Failure capsules">
                    <IncidentRows rows={incidentList} open={showIncident} />
                  </Panel>
                </>
              ))}
            {tool && (
              <section className="pad controls">
                <label>
                  Failure capsule
                  <select
                    value={id}
                    onChange={(e) => choose(e.target.value)}
                    disabled={!incidents.length}
                  >
                    {!id && !incidents.length && <option value="">No incidents loaded</option>}
                    {id && !selected && (
                      <option value={id} disabled>
                        {id} · Outside loaded incidents
                      </option>
                    )}
                    {incidents.map((r) => (
                      <option key={r.request_id} value={r.request_id}>
                        {short(r.request_id)} · {r.method} {r.path} · {date(r.timestamp)}{' '}
                        {r.replay_blocker ? '· Blocked' : ''}
                      </option>
                    ))}
                  </select>
                </label>
                {page === 'FaultLab' && (
                  <>
                    <label>
                      Scenario
                      <select value={fault} onChange={(e) => setFault(e.target.value as Fault)}>
                        {Object.entries(faults).map(([k, v]) => (
                          <option key={k} value={k}>
                            {v}
                          </option>
                        ))}
                      </select>
                    </label>
                    {fault === 'latency' && (
                      <label>
                        Delay (0–2500 ms)
                        <input
                          aria-invalid={!validDelay}
                          type="number"
                          min="0"
                          max="2500"
                          step="1"
                          value={delay}
                          onChange={(e) => setDelay(e.target.value)}
                        />
                      </label>
                    )}
                    <button
                      disabled={!selected || !validDelay}
                      className="primary"
                      onClick={() => runFault(false)}
                    >
                      <Play />
                      Run experiment
                    </button>
                    <button disabled={!selected} onClick={() => runFault(true)}>
                      Run suite
                    </button>
                  </>
                )}
                {page === 'BugReplay' && (
                  <button disabled={!selected} className="primary" onClick={runReplay}>
                    <Play />
                    Run replay
                  </button>
                )}
                {page === 'Fix Verification' && (
                  <button disabled={!selected} className="primary" onClick={verify}>
                    <ShieldCheck />
                    Verify fix
                  </button>
                )}
                {selected ? (
                  <div className="row wide">
                    <Badge text={selected.replay_blocker ? 'blocked' : 'eligible'} />
                    {selected.replay_blocker || selected.service + ' · v' + selected.app_version}
                    <button className="link" onClick={() => showIncident(selected)}>
                      Inspect capsule <ArrowRight />
                    </button>
                  </div>
                ) : id ? (
                  <small className="wide">
                    This capsule is outside the loaded list. Select a loaded incident to run a test.
                  </small>
                ) : (
                  <button className="link" onClick={demo}>
                    Generate Demo Incident
                  </button>
                )}
              </section>
            )}
            {page === 'BugReplay' &&
              (replay ? (
                <ReplayView run={replay} />
              ) : (
                <Empty>Replay results appear here for this session only.</Empty>
              ))}
            {page === 'FaultLab' && (
              <>
                {!validDelay && <p role="alert">Enter a whole number from 0 to 2500.</p>}
                <Panel title={suite ? 'Suite observations' : 'Experiment observations'}>
                  {suite && (
                    <p className="pad">
                      {Object.entries(suite.outcomes)
                        .map(([k, n]) => n + ' ' + k)
                        .join(' · ')}{' '}
                      · {suite.persisted_count}/{runs.length} saved
                    </p>
                  )}
                  {runs.length ? (
                    <ExperimentRows rows={runs} open={setExam} />
                  ) : (
                    <Empty>Select a scenario or run the suite with its default delay.</Empty>
                  )}
                  <footer>
                    Completed means the experiment ran. Assertions are evaluated in Fix
                    Verification.
                  </footer>
                </Panel>
                {exam && <ExperimentDetail data={exam} />}
              </>
            )}
            {page === 'Fix Verification' && (
              <>
                {report && <ReportView data={report} />}
                <Panel title={'Report history · ' + reports.length + ' loaded'}>
                  {reports.length ? (
                    <Table
                      columns={[
                        'Report',
                        'Capsule',
                        'Executed',
                        'Baseline',
                        'Candidate',
                        'Verdict',
                      ]}
                    >
                      {reports.map((r) => (
                        <tr key={r.verification_id}>
                          <td>
                            <button className="link id" onClick={() => showReport(r)}>
                              {short(r.verification_id)}
                              <ChevronRight />
                            </button>
                          </td>
                          <td>
                            <code>{short(r.capsule_id)}</code>
                          </td>
                          <td>{date(r.timestamp)}</td>
                          <td>{r.baseline.pass_rate_percent}%</td>
                          <td>{r.candidate.pass_rate_percent}%</td>
                          <td>
                            <Badge text={r.verdict} />
                          </td>
                        </tr>
                      ))}
                    </Table>
                  ) : (
                    <Empty>No reports loaded.</Empty>
                  )}
                </Panel>
              </>
            )}
            {page === 'Experiments' && (
              <>
                {exam ? (
                  <>
                    <div>
                      <button onClick={() => setExam(undefined)}>
                        <ArrowLeft />
                        Back to history
                      </button>
                    </div>
                    <ExperimentDetail data={exam} />
                  </>
                ) : (
                  <>
                    <div className="row">
                      <SearchBox
                        value={query}
                        set={setQuery}
                        placeholder="Search experiment, capsule, HTTP or exception"
                      />
                      <select
                        aria-label="Scenario filter"
                        value={filter}
                        onChange={(e) => setFilter(e.target.value)}
                      >
                        <option value="">All scenarios</option>
                        {Object.entries(faults).map(([k, v]) => (
                          <option key={k} value={k}>
                            {v}
                          </option>
                        ))}
                      </select>
                      <select
                        aria-label="Outcome filter"
                        value={outcome}
                        onChange={(e) => setOutcome(e.target.value)}
                      >
                        <option value="">All outcomes</option>
                        {[...new Set(experiments.map((e) => e.outcome))].map((k) => (
                          <option key={k}>{k}</option>
                        ))}
                      </select>
                    </div>
                    <Panel
                      title={
                        'Experiment history · ' +
                        experimentList.length +
                        ' of ' +
                        experiments.length +
                        ' loaded'
                      }
                    >
                      <ExperimentRows rows={experimentList} open={showExperiment} />
                    </Panel>
                  </>
                )}
              </>
            )}
          </fieldset>
        </div>
      </main>
    </div>
  )
}
createRoot(document.getElementById('root')!).render(<App />)
