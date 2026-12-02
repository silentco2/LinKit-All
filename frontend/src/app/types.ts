import { I18n, Params } from './i18n';
import { fmtNum, localeOf } from './locale';

export type Tier = 'high' | 'mid' | 'low';
export const STAGES = ['discover', 'enrich', 'rank', 'score', 'apply'] as const;
export type Stage = (typeof STAGES)[number];
/** What "Find new jobs" runs, and what "Apply to N jobs" runs. */
export const SEARCH_STAGES: Stage[] = ['discover', 'enrich', 'rank', 'score'];
export const APPLY_STAGES: Stage[] = ['apply'];
export type Provider = 'codex_cli' | 'claude_cli' | 'litellm' | 'free';
/** One free provider the user added; list order = fallback order. `key` comes back masked. */
export type FreeKey = { id: string; key: string; account_id: string; enabled: boolean };

export interface RunState {
  running: boolean;
  /** Cancel was asked; the worker is finishing its current step. */
  stopping?: boolean;
  run_id: number | null;
  stages: Stage[];
  stage: Stage | null;
  started_at: string | null;
  error: string | null;
  /** Why the run stopped or paused, as a stable code the UI words itself (`run.reason.<code>`). */
  reason_code?: string | null;
  reason_params?: Record<string, unknown>;
  /** The socket's last `run` event: started | stopping | finished | failed | paused | cancelled. */
  status?: string;
  results: Record<string, Record<string, unknown>>;
}

/** What a run did, from its stages: titles say "Search 3", "Applying 4" or "Search and apply 5". */
export const runKind = (stages: readonly string[]): 'search' | 'apply' | 'mixed' => {
  const apply = stages.includes('apply');
  const search = stages.some((s) => s !== 'apply');
  return apply && search ? 'mixed' : apply ? 'apply' : 'search';
};

/** GET /tools/libreoffice. */
export interface LibreOfficeStatus {
  installed: boolean;
  path: string | null;
  installing: boolean;
  progress: number;
  error: string | null;
  /** False when no download fits this computer (hosted bundle is Windows x64 only): then only "Get LibreOffice" and "No thanks" make sense. */
  available: boolean;
}

/** What first-run setup still needs; the server computes it once (`/status`). */
export interface SetupState {
  cv: boolean;
  ai: boolean;
  profile: boolean;
  roles: boolean;
  where: boolean;
  required_done: boolean;
  next_step: 'cv' | 'ai' | 'profile' | 'roles' | 'where' | null;
}

/** How many of the 4 first-run steps are done (CV, AI, profile, roles + where as one step). */
export const setupDone = (s: SetupState): number => [s.cv, s.ai, s.profile, s.roles && s.where].filter(Boolean).length;

export interface Status {
  /** Non-personal facts a bug report starts with (footer "Report a problem"). */
  about?: { version: string; os: string; python: string; ai: string };
  setup: SetupState;
  profile_ready: boolean;
  cv_ready: boolean;
  search_ready: boolean;
  ai_ready: boolean;
  libreoffice: boolean;
  vault: { initialized: boolean; unlocked: boolean };
  states: Record<string, number>;
  actions_open: number;
  /** Open gig proposal drafts (included in actions_open); absent on older servers. */
  proposals_open?: number;
  /** The Gigs workspace has a platform switched on. */
  gigs_on?: boolean;
  /** Gig counts by state (the trash left out), like `states` for jobs. */
  gig_states?: Record<string, number>;
  /** LinkedIn hiring posts stopped on a Google check (a Needs you card; absent on older servers). */
  google_check?: boolean;
  apply_live: boolean;
  /** Jobs the next apply stage would pick; practised jobs are excluded in practice mode. */
  ready_to_apply: number;
  /** Jobs practised so far (a form was filled, nothing sent). */
  practiced: number;
  run: RunState;
  /** The headed Chrome window opened from the Action Center, if any. */
  app_browser: { open: boolean; item_id: number | null };
  /** Modified time (epoch seconds) of the newest live screenshot, null when none is fresh. */
  live_shot: number | null;
  next_run: string | null;
}

/** GET /golive: what the "Ready to apply for real?" card shows. */
export interface GoLive {
  eligible: boolean;
  live: boolean;
  samples: { job_id: number; title: string; company: string; screenshots: string[]; tailored: boolean }[];
  /** A job whose CV was really tailored, for "See how your CV was tailored". */
  tailored_example: { job_id: number; title: string; company: string } | null;
  checklist: {
    cv_ready: { ok: boolean; detail: 'ready' | 'needs_approval' | 'no_cv' };
    tailoring: { ok: boolean; mode: 'tailor' | 'original' | 'undecided'; libreoffice: boolean };
    answers_reviewed: { ok: boolean };
    open_items: { ok: boolean; count: number };
    confirm_each: { ok: boolean };
    caps_set: { ok: boolean; daily_cap_per_site: number };
  };
}

export interface Profile {
  full_name: string;
  email: string;
  phone: string;
  /** Derived on the server from the home city and country. */
  location: string;
  address: string;
  postal_code: string;
  home_city: string;
  /** State, governorate or province. */
  home_state: string;
  /** ISO2 */
  home_country: string;
  skills: string[];
  /** Not edited in the UI: the server keeps them when a save leaves them out. */
  locked_facts: string[];
  cv_name?: string | null;
  cv_source_format?: 'docx' | 'odt' | 'pdf' | 'tex';
  /** False when the program that renders this CV (LibreOffice, or Tectonic for LaTeX) is missing. */
  cv_renderer_ok?: boolean;
  /** False for a converted PDF until the user approves it; tailoring refuses until then. */
  cv_approved?: boolean;
}

export interface Segment {
  id: number;
  text: string;
}

export type WorkMode = 'remote' | 'hybrid' | 'onsite';

/** One query per alternative: "React/Next.JS Developer" -> "React Developer", "Next.JS Developer". Mirrors the server. */
export function expandQueries(queries: string[]): string[] {
  const seen = new Map<string, string>();
  for (const q of queries) {
    let out = [''];
    for (const word of q.split(/\s+/).filter(Boolean)) {
      const alts = word.includes('/') ? word.split('/') : [word];
      out = out.flatMap((prefix) => alts.map((a) => `${prefix} ${a}`.trim()));
    }
    for (const e of out) if (e && !seen.has(e.toLowerCase())) seen.set(e.toLowerCase(), e);
  }
  return [...seen.values()];
}

/** A place you would work: `allowed` = you may work there, `visa` = you would need a visa, `ask` = not answered (never assumed). `country` is ISO2. */
export interface Place { label: string; city: string; country: string; work: 'allowed' | 'visa' | 'ask' }

export interface SearchConfig {
  search: { queries: string[]; locations: string[]; places: Place[]; remote: boolean; posted_within_hours: number | null; max_results_per_query: number };
  sources: { companies: string[]; /** Added page -> "Stripe · Greenhouse" (display only; absent on older servers) */ company_labels?: Record<string, string>; jobspy: string[]; jobspy_country: string; regional: string[]; enabled: string[]; telegram_channels: string[]; use_discovered_boards: boolean; boards_per_run: number; linkedin_window: 'day' | 'week'; linkedin_max_posts: number };
  filters: {
    title_include: string[];
    title_exclude: string[];
    locations: string[];
    /** A job in a city this many km from one of your cities counts as there; 0 = that city only. */
    radius_km: number;
    work_modes: WorkMode[];
    seniority: string[];
    salary_floor_monthly: number;
    salary_currency: string;
    skip_below_expectation: boolean;
    company_blacklist: string[];
    one_per_company: boolean;
    /** Most years of experience a job may ask for; null = not checked. */
    max_years_required: number | null;
    years_action: 'label' | 'drop';
    dealbreakers: string[];
  };
  trust: TrustSection;
  matching: { ai_max_jobs: number; tier_high: number; tier_mid: number; batch_size: number; auto_apply_low: boolean };
  ai: { provider: Provider | null; model: string | null; api_base: string | null; api_key?: string | null; free_keys?: FreeKey[] };
  apply: ApplySection;
  email: { imap_host: string; imap_user: string; timeout_s: number; poll_s: number; read_replies: boolean };
  schedule: ScheduleSection;
  /** Daily database copies: '' = <data dir>/backups. */
  backup: { folder: string };
  gig_search: GigSearch;
}

/** GET /api/presets: the Pace and Pickiness presets and the field defaults (a whole SearchConfig). */
export interface Presets {
  pace: Record<string, Record<string, number>>;
  pickiness: Record<string, Record<string, number>>;
  defaults: SearchConfig;
}

export interface TrustSection {
  enabled: boolean;
  scam_threshold: number;
  ghost_threshold: number;
  filter_ghost: boolean;
  allow_companies: string[];
}

export type TrustBand = 'low' | 'medium' | 'high';

export interface TrustSignal { code: string; weight: number; evidence: string }
export interface TrustVerdict { score: number; band: TrustBand; signals: TrustSignal[] }
export interface Trust {
  scam: TrustVerdict;
  ghost: TrustVerdict;
  ghost_demoted?: boolean;
  checked_at?: string;
}

export const SCAM_MEDIUM = 35;
export const SCAM_HIGH = 65;
export const GHOST_MEDIUM = 35;
export const GHOST_HIGH = 50;

export interface ScheduleSection {
  enabled: boolean;
  /** 0 = Monday .. 6 = Sunday */
  days: number[];
  /** "HH:MM", 24 h, local time */
  times: string[];
  new_run: boolean;
}

export interface ApplySection {
  live: boolean;
  google_signin: boolean;
  submit_without_asking: boolean;
  max_per_run: number;
  daily_cap_per_site: number;
  headless: boolean;
  min_pause_s: number;
  max_pause_s: number;
  parallel_sites: number;
  generic_agent: boolean;
  email_daily_cap: number;
  followup_days: number;
  /** null = not decided yet, true = tailor the CV per job, false = send the CV as uploaded. */
  tailor_cv: boolean | null;
}

/** Null / empty means "ask me in the Action Center" for the sensitive fields. */
export interface ApplicationAnswers {
  name_other: string;
  city: string;
  country: string;
  current_company: string;
  current_title: string;
  linkedin: string;
  github: string;
  portfolio: string;
  years_experience: number | null;
  notice_period: string;
  heard_about: string;
  willing_to_relocate: boolean | null;
  authorized_countries: string[];
  /** Derived from the places on the Jobs page. */
  visa_countries: string[];
  needs_sponsorship: boolean | null;
  military_status: 'completed' | 'postponed' | 'exempted' | 'not_applicable' | 'decline' | null;
  /** ISO2 */
  nationality: string;
  /** ISO date, empty = ask */
  date_of_birth: string;
  marital_status: 'single' | 'married' | 'divorced' | 'widowed' | 'decline' | null;
  salary_expectation: string;
  salary_currency: string;
  gig_hourly_rate: number | null;
  gig_rate_currency: string;
  eeo_gender: string | null;
  eeo_race: string | null;
  eeo_hispanic: string | null;
  eeo_veteran: string | null;
  eeo_disability: string | null;
  acknowledge_privacy: boolean | null;
  acknowledge_legal: boolean | null;
  marketing_opt_in: boolean;
}

export type Outcome = 'no_reply' | 'rejected' | 'interview' | 'offer' | 'hired' | 'declined';
export const OUTCOMES: Outcome[] = ['no_reply', 'rejected', 'interview', 'offer', 'hired', 'declined'];

export interface JobRow {
  id: number;
  title: string;
  company: string;
  location: string;
  source: string;
  state: string;
  tier: Tier | null;
  score: number | null;
  /** What happened after applying (applied jobs only); null until you or a reply say. */
  outcome?: Outcome | null;
  rank: number | null;
  remote: string | null;
  posted_at: string | null;
  ai: AIScore | null;
  scam_score?: number | null;
  ghost_score?: number | null;
  /** ISO2 of the visa sponsor list the employer is on (core/sponsors.py), when the job is in one of your visa countries. */
  sponsor?: string | null;
  /** Gigs only: what the list shows beside the title. */
  gig?: GigFacts | null;
  /** Plain-words why this job is where it is (filtered, low); null when there is nothing to say. */
  reason?: string | null;
  reason_code?: string | null;
  reason_params?: Record<string, unknown>;
}

export interface AIScore {
  score: number;
  reasons: string[];
  missing_skills: string[];
  red_flags: string[];
  legit?: 'ok' | 'suspicious' | 'scam';
  trust_flags?: string[];
  /** What the posting asks for and whether the CV shows it (absent on scores from older versions). */
  requirements?: Requirement[];
}

export interface Requirement {
  text: string;
  importance: 'critical' | 'high' | 'meaningful' | 'preferred';
  basis: 'stated' | 'structural' | 'inferred';
  met: 'yes' | 'partial' | 'no';
}

/** Years of experience read from the description: `above` = more than the limit in Settings. */
export interface YearsRequired { label: string; kind: 'required' | 'preferred' | 'skill'; above: boolean }

export interface TailorPatch {
  segment_id: number;
  old_text: string;
  new_text: string;
  /** Why it was made; for a rejected patch, why it was refused. */
  reason: string;
}

export interface Tailoring {
  created_at: string;
  status: 'tailored' | 'unchanged' | 'rolled_back';
  patches: TailorPatch[];
  rejected: TailorPatch[];
  verify: { ok: boolean; pages: [number, number]; min_ssim: number; reason: string } | null;
}

/** An earlier application at the same company (same name rule as one-per-company). */
export interface AppliedBefore { id: number; title: string; company: string; outcome: Outcome | null; applied_at: string }

export interface JobDetail extends JobRow {
  tailoring: Tailoring | null;
  /** Your earlier applications at this company, newest first (at most 5). */
  applied_before?: AppliedBefore[];
  /** How far to trust the AI score; it never changes the tier. */
  confidence?: 'low' | 'medium' | 'high' | null;
  years_required?: YearsRequired | null;
  trust?: Trust | null;
  url: string;
  description: string;
  /** Source-specific facts; for linkedin_posts: urn, author, author_url, headline, apply_method, apply_email. */
  extra?: Record<string, unknown>;
  email_sent?: { to: string; message_id: string; sent_at: string } | null;
  ats: string | null;
  apply_url: string | null;
  salary: { min: number | null; max: number | null; currency: string | null; interval: string | null };
  events: { at: string; from: string | null; to: string; message: string; code?: string | null; params?: Record<string, unknown> | null }[];
}

export interface LiveEvent {
  at: string;
  type: 'log' | 'stage' | 'run' | 'live_shot';
  level?: string;
  message?: string;
  /** Log lines and stopped stages: a stable code and its params (`log.<code>` / `run.reason.<code>`). */
  code?: string;
  params?: Record<string, unknown>;
  reason_code?: string | null;
  reason_params?: Record<string, unknown>;
  stage?: Stage;
  status?: string;
  error?: string;
  result?: Record<string, unknown>;
  /** live_shot only: the job the newest browser frame belongs to. */
  job_id?: number;
  title?: string;
  company?: string;
  version?: number;
  url?: string;
}

/** The newest frame of the browser that is applying, and the job it shows. */
export interface LiveShot {
  job_id: number;
  title: string;
  company: string;
  version: number;
  url: string;
}

/** "a\nb" <-> ["a", "b"] for one-per-line list fields. */
export const lines = (text: string): string[] => text.split('\n').map((l) => l.trim()).filter(Boolean);
export const unlines = (list: string[]): string => list.join('\n');

export type ActionKind = 'unknown_question' | 'confirm_submit' | 'confirm_email' | 'captcha' | 'validation_error' | 'login_issue' | 'two_factor'
  | 'apply_by_hand' | 'apply_in_browser' | 'knockout' | 'send_proposal';
export type ActionDecision = 'answer' | 'confirm' | 'retry' | 'applied_by_hand' | 'sent' | 'skip' | 'closed';
export type AnswerValue = string | boolean | string[];

export type AnswerScope = 'general' | 'role' | 'company';

export interface AnswerEntry {
  id: number;
  question: string;
  answer: AnswerValue;
  source: 'user' | 'ai';
  sensitive: boolean;
  scope: AnswerScope;
  scope_name: string;
  uses: number;
  updated_at: string;
}

export interface ActionQuestion {
  label: string;
  kind: string; // text, textarea, email, tel, number, url, date, select, radio, combobox, yesno, checkbox, multi, file
  options: string[];
  required: boolean;
  reason: string;
  /** Stable code of the reason (`park.<code>`): not_in_profile, own_answer, no_option, file_missing, ... */
  reason_code?: string | null;
  reason_params?: Record<string, unknown>;
  sensitive: boolean;
  /** Server's sensitive category (acknowledge_privacy, acknowledge_legal, eeo_gender, ...), null for ordinary questions. */
  category?: string | null;
}

/** One question asked by several waiting applications (GET /actions/groups). */
export interface ActionGroup {
  label: string;
  sensitive: boolean;
  kind: string | null;
  options: string[];
  item_ids: number[];
  count: number;
}

/** Profile answers an answer card may keep for every later application (POST /actions/{id} `remember`). */
export type Remember = Record<string, string | boolean>;

export interface EmailDraft { to: string; subject: string; body: string; attachment: string }

export type GigPlatform = 'upwork' | 'freelancer' | 'mostaql' | 'khamsat' | 'ureed' | 'bahr';

/** The Gigs workspace's own search (core/search.py GigSearchSection); no platform = Gigs off. */
export interface GigSearch {
  skills: string[];
  min_fixed_usd: number;
  min_hourly_usd: number;
  pay: ('fixed' | 'hourly')[];
  languages: string[];
  platforms: GigPlatform[];
  max_proposals: number;
  block_client_countries: string[];
  min_rank: number;
  daily_drafts: number;
}

export interface GigFacts {
  budget_min: number | null;
  budget_max: number | null;
  currency: string | null;
  pay: 'fixed' | 'hourly' | null;
  duration: string;
  proposals: number | null;
  client_country: string;
  difficulty: 'easy' | 'mid' | 'hard' | null;
  est_hours: number | null;
}

/** A gig's proposal draft (gigs/proposal.py); `text` is empty when the check refused what the AI wrote. */
export interface ProposalDraft {
  text: string;
  problem: 'arabic' | 'unchecked_claims' | null;
  bid: { amount?: number; currency?: string };
  arabic: boolean;
  /** The user changed the text on the card. */
  edited?: boolean;
}

export interface ActionItem {
  id: number;
  kind: ActionKind;
  status: string;
  message: string;
  /** Stable id of the park reason (`park.<code>` in the dictionary); null on old rows. */
  code?: string | null;
  params?: Record<string, unknown> | null;
  questions: ActionQuestion[];
  /** What was filled: label -> value and where it came from (profile, sensitive, bank, ai, file). */
  answers: Record<string, { value: unknown; source: string }>;
  screenshots: number;
  created_at: string;
  email_draft?: EmailDraft;
  proposal?: ProposalDraft | null;
  job: { id: number; title: string; company: string; location: string; score: number | null; url: string; apply_url: string; kind?: 'job' | 'gig'; source?: string };
}

export interface VaultEntry {
  id: number;
  kind: string;
  site: string;
  username: string;
  meta: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface VaultState {
  initialized: boolean;
  unlocked: boolean;
  entries: VaultEntry[];
}

export interface EmailState {
  imap_host: string;
  imap_user: string;
  connected: boolean;
  microsoft?: boolean; // Outlook sign-in available (LINKIT_MS_CLIENT_ID set)
  vault: { initialized: boolean; unlocked: boolean };
}

/** One opt-in job source from GET /sources; `enabled` there is the saved state, the page edits `sources.enabled`. */
export interface JobSource {
  name: string;
  kind: 'aggregator' | 'board' | 'company' | 'telegram';
  label: string;
  region: string;
  needs_key: string | null;
  key_configured: boolean;
  description: string;
  enabled: boolean;
}

export interface SourceList {
  ats_count: number;
  sources: JobSource[];
}

export interface ApiKeyProvider {
  name: string;
  label: string;
  fields: { name: string; label: string; secret: boolean }[];
  signup_url: string;
  note: string;
  configured: boolean;
  /** Saved non-secret values; secret fields appear only as a masked hint. */
  current: Partial<Record<string, string>>;
}

export interface OutcomeRow {
  name: string;
  found: number;
  applied: number;
  failed: number;
  skipped: number;
  needs_user: number;
}

export interface Report {
  funnel: { step: string; count: number }[];
  tiers: Record<string, number>;
  states: Record<string, number>;
  sources: Record<string, Partial<Record<string, number>>>;
  per_platform: { source: OutcomeRow[]; ats: OutcomeRow[] };
  per_board: OutcomeRow[];
  per_run: (Omit<OutcomeRow, 'name'> & { run_id: number; status: string; started_at: string })[];
  over_time: { date: string; applied: number; failed: number; skipped: number; needs_user: number }[];
  filter: { run_id: number | null; since: string | null };
  /** Interview-or-better per applied job; `rate` is null under `min_sample` applications. */
  calibration?: { min_sample: number; by_band: CalibrationRow[]; by_ats: CalibrationRow[]; by_source: CalibrationRow[] };
}

export interface CalibrationRow {
  name: string;
  applied: number;
  interviews: number;
  rate: number | null;
  enough: boolean;
}

/** One guess from the CV: `check` means the rule is unsure; `level` says whether it is used as is or must be confirmed. */
export interface InferredValue {
  value: unknown;
  source: 'cv' | 'country' | 'roles' | 'years' | 'default' | 'ai';
  level: 'auto' | 'suggest' | 'ask';
  check: boolean;
  /** A caveat the UI words itself, e.g. `under_one_year`. */
  note?: string;
}

/** `GET /infer`, `POST /infer/ai-fill`. A key is missing when the CV says nothing about it. */
export interface InferPayload {
  values: Record<string, InferredValue>;
  country: { name: string; jobspy: string; currency: string; region: string };
  sources: { jobspy: string[]; regional: string[]; enabled: string[]; telegram_channels: string[] };
  has_cv: boolean;
}

/** Where the setting behind a filter reason lives: the Settings section and the field (an element id) to scroll to. */
const REASON_SETTING: Record<string, { section: string; focus: string }> = {
  title_not_included: { section: 'jobs', focus: 'role-add' },
  title_excluded: { section: 'jobs', focus: 'exc' },
  work_mode: { section: 'jobs', focus: 'fld-modes' },
  location: { section: 'jobs', focus: 'place-add' },
  seniority: { section: 'jobs', focus: 'fld-level' },
  too_old: { section: 'jobs', focus: 'fld-posted' },
  salary: { section: 'jobs', focus: 'salary' },
  blacklist: { section: 'jobs', focus: 'black' },
  dealbreaker: { section: 'jobs', focus: 'dealbreak' },
  years: { section: 'jobs', focus: 'years-max' },
  one_per_company: { section: 'advanced', focus: 'adv-one' },
  one_per_company_better: { section: 'advanced', focus: 'adv-one' },
  scam: { section: 'advanced', focus: 'adv-scam' },
  ghost: { section: 'advanced', focus: 'adv-ghost' },
  low_score: { section: 'advanced', focus: 'adv-high' },
  low_rank: { section: 'advanced', focus: 'adv-high' },
};

/** The Settings field that decides a job's reason (`reason_code`), or null when none does (a job you reported, an unknown code). */
export const reasonSetting = (code: string | null | undefined): { section: string; focus: string } | null => (code ? REASON_SETTING[code] ?? null : null);

/** A job that is out of the running (filtered out or a weak match): its reason reads "why was this left out". */
export const isLeftOut = (j: { state: string; tier: Tier | null }): boolean => j.state === 'filtered_out' || j.state === 'below_threshold' || j.tier === 'low';

/** Why a job sits where it is, in the UI language: `reason.<code>` with the server's params, else its English `reason`. */
export function reasonText(i18n: I18n, j: { reason?: string | null; reason_code?: string | null; reason_params?: Record<string, unknown> }): string {
  const key = j.reason_code ? `reason.${j.reason_code}` : '';
  if (!key || i18n.t(key) === key) return j.reason ?? ''; // `other`, or a code this UI does not know yet
  const loc = localeOf(i18n.lang());
  const params: Params = {};
  for (const [k, v] of Object.entries(j.reason_params ?? {})) params[k] = typeof v === 'number' ? fmtNum(loc, v) : String(v ?? '');
  if (j.reason_code === 'too_old' && params['days'] !== undefined) return i18n.t('reason.too_old_days', params);
  return i18n.t(key, params);
}
