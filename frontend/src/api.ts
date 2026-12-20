export type Status = number | null
export type Body = { data: unknown; limitations: string[] }
type Timed = {
  timestamp: string
  app_version: string
  duration_ms: number
  exception_type: string | null
}
export type Incident = Timed & {
  request_id: string
  service: string
  method: string
  path: string
  observed_status: Status
}
export type Listing = Incident & { replay_blocker: string | null }
type Payloads = { request_body: Body; response_body: Body }
type Dependency = Payloads & {
  sequence: number
  method: string
  host: string | null
  port: Status
  path: string
  status: Status
  duration_ms: number
  exception_type: string | null
}
export type Capsule = Incident &
  Payloads & {
    dependencies: Dependency[]
    replay_blockers: string[]
    excluded: string[]
    privacy_policy: string
    schema_version: string
  }
type Run = Timed & { actual_status: Status; actual_body: Body | null; diagnostics: string[] }
export type Replay = Run & {
  run_id: string
  request_id: string
  original_status: Status
  original_body: Body | null
  matched_count: number
  recorded_count: number
  matched_statuses: number[]
  unconsumed_count: number
  outcome: 'blocked' | 'reproduced' | 'not_reproduced' | 'replay_mismatch' | 'execution_error'
}
export const faults = {
  normal: 'Normal',
  latency: 'Latency',
  timeout: 'Timeout',
  http_error: 'HTTP error',
  malformed_response: 'Malformed response',
}
export type Fault = keyof typeof faults
export type Config =
  | { fault_type: 'latency'; delay_ms: number }
  | { fault_type: Exclude<Fault, 'latency'> }
export type Experiment = Run & {
  experiment_id: string
  capsule_id: string
  config: Config
  injected?: Config | null
  persisted: boolean
  dependency_calls: number
  dependency_status: Status
  dependency_exception: string | null
  outcome: 'completed' | 'blocked' | 'dependency_mismatch' | 'deadline_exceeded' | 'execution_error'
}
export type Suite = {
  results: Experiment[]
  outcomes: Record<string, number>
  observed_statuses: Record<string, number>
  persisted_count: number
}
type Score = {
  passed: number
  failed: number
  inconclusive: number
  execution_errors: number
  denominator: number
  pass_rate_percent: number
}
export type Summary = {
  verification_id: string
  timestamp: string
  capsule_id: string
  baseline_version: string
  candidate_version: string
  baseline: Score
  candidate: Score
  improvement_percentage_points: number
  newly_passing: string[]
  regressions: string[]
  verdict: 'verified' | 'not_verified' | 'inconclusive'
  persisted: boolean
  diagnostics: string[]
}
export type Evaluation = {
  result: Experiment
  assertion: 'passed' | 'failed' | 'execution_error' | 'inconclusive'
  reasons: string[]
}
export type Report = Summary & {
  scenarios: {
    config: Config
    expected: {
      status: number
      detail: string | null
      confirmed: boolean
      dependency_status: Status
      dependency_exception: string | null
      unhandled_exception: false
    }
    baseline: Evaluation
    candidate: Evaluation
  }[]
}

async function request<T>(path: string, method = 'GET', body?: Config): Promise<T> {
  let response: Response
  try {
    response = await fetch('/api' + path, {
      method,
      cache: 'no-store',
      headers: body ? { 'Content-Type': 'application/json' } : undefined,
      body: JSON.stringify(body),
    })
  } catch {
    throw new Error('Cannot reach the local API. Check both servers and retry.')
  }
  const data = await response.json().catch(() => null)
  if (!response.ok || data == null) {
    const detail = data?.detail
    const reason = Array.isArray(detail)
      ? detail.map((e) => e.msg).join(' · ')
      : typeof detail === 'string'
        ? detail
        : 'No valid API response. Check FastAPI on port 8000.'
    throw new Error(response.status + ' · ' + reason)
  }
  return data
}

export const api = {
  storage: () =>
    request<{ backend: 'local' | 's3'; status: 'configured' | 'list_verified' | 'unavailable'; detail?: string }>('/storage'),
  health: () => request<{ status: string; service: string }>('/health'),
  incidents: () => request<Listing[]>('/incidents?limit=100&eligibility=true'),
  incident: (id: string) => request<Capsule>('/incidents/' + id),
  demo: () => request<Listing>('/demo/incident', 'POST'),
  replay: (id: string) => request<Replay>('/replay/' + id, 'POST'),
  fault: (id: string, config: Config) => request<Experiment>('/faults/' + id, 'POST', config),
  suite: (id: string) => request<Suite>('/faults/' + id + '/suite', 'POST'),
  experiments: () => request<Experiment[]>('/experiments?limit=100'),
  experiment: (id: string) => request<Experiment>('/experiments/' + id),
  verify: (id: string) => request<Report>('/verify/' + id, 'POST'),
  reports: () => request<Summary[]>('/verifications?limit=100'),
  report: (id: string) => request<Report>('/verifications/' + id),
}
