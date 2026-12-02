import { ScrollingModule } from '@angular/cdk/scrolling';
import { NgTemplateOutlet } from '@angular/common';
import { Component, computed, DestroyRef, effect, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { toSignal } from '@angular/core/rxjs-interop';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { Api } from '../api';
import { I18n, SourcePipe, TPipe } from '../i18n';
import { Live } from '../live';
import { DtPipe, fmtNum, localeOf } from '../locale';
import { Shell } from '../shell';
import { AppliedBefore, GHOST_HIGH, GHOST_MEDIUM, JobRow, reasonSetting, reasonText, SCAM_HIGH, SCAM_MEDIUM } from '../types';

interface Risk { key: string; cls: string }
interface AddResult { url: string; status: 'added' | 'brought_back' | 'duplicate' | 'unreadable' | 'needs_text'; job_id: number | null; title: string; company?: string; applied_before?: AppliedBefore[] }
const RISK_RED = 'bg-rose-100 text-rose-800 dark:bg-rose-950 dark:text-rose-300';
const RISK_AMBER = 'bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300';
const RISK_GREY = 'bg-slate-200 text-slate-700 dark:bg-slate-800 dark:text-slate-300';

/** The one trust badge a row shows: scam outranks ghost, high outranks medium. */
function riskOf(j: JobRow): Risk | null {
  const scam = j.scam_score ?? 0;
  const ghost = j.ghost_score ?? 0;
  if (scam >= SCAM_HIGH) return { key: 'scam.high', cls: RISK_RED };
  if (scam >= SCAM_MEDIUM) return { key: 'scam.medium', cls: RISK_AMBER };
  if (ghost >= GHOST_HIGH) return { key: 'ghost.high', cls: RISK_AMBER };
  if (ghost >= GHOST_MEDIUM) return { key: 'ghost.medium', cls: RISK_GREY };
  return null;
}
import { JobDetailPanel } from './job-detail';

/** A pseudo-state in the URL for several states at once (the server filters one state at a time). */
const GROUPS: Record<string, Set<string>> = {
  // ranked or later: what Home calls "passed filters"
  passed: new Set(['ranked', 'scored', 'below_threshold', 'awaiting_review', 'queued_apply', 'tailored', 'applying', 'needs_user', 'applied', 'failed', 'skipped']),
  // the steps LinKit does by itself: nothing for the user to look at, so one line in the filter
  processing: new Set(['discovered', 'enriched', 'ranked', 'scored', 'tailored']),
};
/** The state filter in plain words: where a job is for the user. The internal steps are one "Being processed" line. */
/** Outcomes get a rubber stamp in the list; everything else is plain text. */
const STAMP: Record<string, string> = { applied: 'stamp', needs_user: 'stamp stamp-stop', failed: 'stamp stamp-stop' };
const STATES = ['filtered_out', 'below_threshold', 'awaiting_review', 'queued_apply', 'applying', 'needs_user', 'failed', 'skipped'];

@Component({
  selector: 'app-jobs',
  host: { '(document:keydown.escape)': 'select(null)' },
  imports: [ScrollingModule, FormsModule, NgTemplateOutlet, RouterLink, JobDetailPanel, SourcePipe, TPipe, DtPipe],
  template: `
    <div class="flex items-baseline gap-3">
      <h1>{{ (gigs() ? 'gigs.title' : 'jobs.title') | t }}</h1>
      <span class="ms-auto text-sm text-slate-500">{{ 'jobs.shown' | t: { n: num(rows().length) } }}</span>
      @if (!gigs()) {
        <button type="button" class="btn" aria-controls="add-job" [attr.aria-expanded]="adding()" (click)="adding.set(!adding())">{{ 'jobs.add.open' | t }}</button>
      }
    </div>

    @if (adding() && !gigs()) {
      <form id="add-job" class="card mt-4 space-y-3" (submit)="addJobs($event)">
        <div>
          <label class="label" for="add-links">{{ 'jobs.add.links' | t }}</label>
          <textarea id="add-links" name="links" dir="ltr" class="input" rows="3" autocomplete="off" [ngModel]="links()" (ngModelChange)="links.set($event)"></textarea>
          <p class="hint">{{ 'jobs.add.hint' | t }}</p>
        </div>
        <details [open]="pasteOpen()">
          <summary class="cursor-pointer text-sm">{{ 'jobs.add.paste' | t }}</summary>
          <label class="label mt-2" for="add-pdf">{{ 'jobs.add.pdf' | t }}</label>
          <input id="add-pdf" type="file" accept="application/pdf,.pdf" class="text-sm" [disabled]="busy()" (change)="readPdf($event)">
          <div class="mt-2 grid gap-3 sm:grid-cols-2">
            <div><label class="label" for="add-title">{{ 'jobs.add.jobTitle' | t }}</label><input id="add-title" name="title" class="input" dir="auto" [ngModel]="title()" (ngModelChange)="title.set($event)"></div>
            <div><label class="label" for="add-company">{{ 'jobs.add.company' | t }}</label><input id="add-company" name="company" class="input" dir="auto" [ngModel]="company()" (ngModelChange)="company.set($event)"></div>
          </div>
          <label class="label mt-3" for="add-text">{{ 'jobs.add.text' | t }}</label>
          <textarea id="add-text" name="text" class="input" dir="auto" rows="6" [ngModel]="text()" (ngModelChange)="text.set($event)"></textarea>
        </details>
        @if (addError()) { <div class="alert alert-error" role="alert" dir="auto">{{ addError() }}</div> }
        @if (added().length) {
          <ul class="space-y-1 text-sm" role="status">
            @for (r of added(); track r.url) {
              <li class="flex flex-wrap gap-x-2"><bdi class="min-w-0 break-all font-medium">{{ r.title || r.url }}</bdi><span class="text-slate-600 dark:text-slate-400">{{ 'jobs.add.status.' + r.status | t }}</span>
                @if (r.applied_before?.length) {
                  <span class="w-full text-amber-800 dark:text-amber-300" dir="auto">{{ 'jobs.add.before' | t: { company: r.company ?? '', title: r.applied_before![0].title } }} {{ r.applied_before![0].applied_at | dt: 'date' }}</span>
                }
              </li>
            }
          </ul>
          @if (fresh()) {
            <p class="flex flex-wrap items-center gap-2 text-sm">{{ (scoring() ? 'jobs.add.scoring' : 'jobs.add.next') | t }}
              @if (!scoring()) { <button type="button" class="btn" (click)="scoreNow()">{{ 'jobs.add.scoreNow' | t }}</button> }
            </p>
          }
        }
        <div class="flex gap-2">
          <button type="submit" class="btn btn-primary" [disabled]="busy()">{{ 'jobs.add.submit' | t }}</button>
          <button type="button" class="btn" (click)="adding.set(false)">{{ 'jobs.add.cancel' | t }}</button>
        </div>
      </form>
    }

    <div class="mt-4 flex flex-wrap gap-3" role="search">
      <input class="input max-w-xs" type="search" [placeholder]="'jobs.searchPh' | t" [attr.aria-label]="'jobs.searchLabel' | t"
             [ngModel]="qText()" (ngModelChange)="search($event)">
      <select class="input w-44" [attr.aria-label]="'jobs.filter.state' | t" [ngModel]="state()" (ngModelChange)="setFilter('state', $event)">
        <option value="">{{ 'jobs.filter.allStates' | t }}</option>
        <option value="passed">{{ 'jobs.filter.passed' | t }}</option>
        <option value="processing">{{ 'jobs.filter.processing' | t }}</option>
        @for (s of states; track s) { <option [value]="s">{{ 'common.state.' + s | t }}</option> }
      </select>
      <select class="input w-36" [attr.aria-label]="'jobs.filter.tier' | t" [ngModel]="tier()" (ngModelChange)="setFilter('tier', $event)">
        <option value="">{{ 'jobs.filter.allTiers' | t }}</option>
        <option value="high">{{ 'common.tier.high' | t }}</option>
        <option value="mid">{{ 'common.tier.mid' | t }}</option>
        <option value="low">{{ 'common.tier.low' | t }}</option>
      </select>
      <select class="input w-40" [attr.aria-label]="'jobs.filter.source' | t" [ngModel]="source()" (ngModelChange)="setFilter('source', $event)">
        <option value="">{{ 'jobs.filter.allSources' | t }}</option>
        @for (s of sources(); track s) { <option [value]="s">{{ s | src }}</option> }
      </select>
      <label class="flex items-center gap-2 text-sm"><input type="checkbox" [ngModel]="hideRisky()" (ngModelChange)="hideRisky.set($event)">{{ 'jobs.filter.hideRisky' | t }}</label>
    </div>

    @if (error()) { <div class="alert alert-error mt-4" dir="auto">{{ error() }}</div> }

    <div class="mt-4" [class]="selected() !== null ? 'xl:pe-[36rem]' : ''">
      <div class="card p-0">
        <div [class]="compact() ? 'grid-cols-[2.5rem_minmax(0,1fr)]' : 'grid-cols-[3rem_minmax(0,1fr)_7rem_5rem]'" class="grid gap-3 border-b border-slate-200 px-4 py-2.5 text-xs font-medium text-slate-500 dark:border-slate-800">
          <span>{{ 'jobs.col.score' | t }}</span><span>{{ 'jobs.col.job' | t }}</span>@if (!compact()) { <span>{{ 'jobs.col.state' | t }}</span><span class="text-end">{{ 'jobs.col.match' | t }}</span> }
        </div>
        @if (rows().length) {
          <cdk-virtual-scroll-viewport [itemSize]="rowHeight()" class="h-[calc(100vh-260px)]">
            <div *cdkVirtualFor="let j of rows(); trackBy: trackId" role="button" tabindex="0" (click)="select(j.id)" (keydown.enter)="select(j.id)" (keydown.space)="select(j.id); $event.preventDefault()"
                    [style.height.px]="rowHeight()"
                    [class]="compact() ? 'grid-cols-[2.5rem_minmax(0,1fr)]' : 'grid-cols-[3rem_minmax(0,1fr)_7rem_5rem]'"
                    class="grid w-full cursor-pointer items-center gap-3 border-b border-slate-100 px-4 text-start hover:bg-slate-50 dark:border-slate-800 dark:hover:bg-slate-800/50"
                    [class.is-picked]="selected() === j.id" [attr.aria-pressed]="selected() === j.id">
              <span>
                @if (j.score) { <span class="badge tier-{{ j.tier }}">{{ num(j.score) }}</span> } @else { <span class="text-slate-500">–</span> }
              </span>
              <span class="min-w-0">
                <span [class]="compact() ? 'line-clamp-2' : 'block truncate'" class="text-sm font-medium break-words" dir="auto">{{ j.title }}</span>
                @if (!wide() && reasonOf(j); as why) {
                  <span class="mt-0.5 block"><ng-container *ngTemplateOutlet="chip; context: { $implicit: j, why: why, wrap: true }" /></span>
                }
                <span class="block truncate text-xs text-slate-500" dir="auto">@if (wide() && reasonOf(j); as why) { <ng-container *ngTemplateOutlet="chip; context: { $implicit: j, why: why, wrap: false }" /> }@if (risk(j); as r) { <span class="badge me-1.5 px-1.5 py-0 text-[11px] leading-4 {{ r.cls }}">{{ 'trust.badge.' + r.key | t }}</span> }@if (j.sponsor) { <span class="badge tier-high me-1.5 px-1.5 py-0 text-[11px] leading-4">{{ 'sponsor.short' | t }}</span> }@if (compact()) { <span>{{ 'common.state.' + j.state | t }}<span class="gap-dot"></span></span> }<bdi>{{ j.company }}</bdi><span class="gap-dot"></span>@if (j.gig) { <bdi>{{ gigLine(j) }}</bdi> } @else { <bdi>{{ j.location }}</bdi> }<span class="gap-dot"></span><bdi>{{ j.source | src }}</bdi></span>
              </span>
              @if (!compact()) {
                <span class="min-w-0 text-xs text-slate-600 dark:text-slate-400">@if (stampOf[j.state]; as cls) { <span [class]="cls">{{ 'common.state.' + j.state | t }}</span> } @else { <span class="block truncate">{{ 'common.state.' + j.state | t }}</span> }</span>
                <span class="text-end text-xs text-slate-500">{{ j.rank === null ? '' : num(j.rank, { style: 'percent', maximumFractionDigits: 0 }) }}</span>
              }
            </div>
          </cdk-virtual-scroll-viewport>
        } @else if (!loading() && gigs() && !shell.status()?.gigs_on) {
          <p class="p-8 text-center text-sm text-slate-500">{{ 'gigs.empty.off' | t }} <a routerLink="/settings/gigs">{{ 'gigs.empty.turnOn' | t }}</a></p>
        } @else if (!loading()) {
          <p class="p-8 text-center text-sm text-slate-500">{{ 'jobs.empty.a' | t }}<a routerLink="/home">{{ 'shell.nav.home' | t }}</a>{{ 'jobs.empty.b' | t }}</p>
        }
      </div>

      @if (selected(); as id) {
        <button type="button" tabindex="-1" aria-hidden="true" class="fixed inset-0 z-10 cursor-default bg-slate-900/30 xl:hidden" (click)="select(null)"></button>
        <aside class="fixed inset-y-0 end-0 z-20 w-full max-w-xl overflow-auto border-s border-slate-200 bg-white p-6 shadow-2xl dark:border-slate-800 dark:bg-slate-900" [attr.aria-label]="'common.drawer.label' | t">
          <button type="button" class="btn float-end ms-3 px-2 py-1" [attr.aria-label]="'common.drawer.close' | t" (click)="select(null)"><svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" /></svg></button>
          <app-job-detail [jobId]="id" (changed)="load()" />
        </aside>
      }
    </div>

    <!-- The reason chip. A reason with a setting behind it is a link to that setting; a click on it does not open the drawer. -->
    <ng-template #chip let-j let-why="why" let-wrap="wrap">
      @if (settingOf(j); as tg) {
        <a [routerLink]="['/settings', tg.section]" [fragment]="tg.focus" (click)="$event.stopPropagation()" (keydown.enter)="$event.stopPropagation()" (keydown.space)="$event.stopPropagation()"
           [attr.title]="'fix.openSetting' | t" dir="auto"
           [class]="'badge tier-low me-1.5 px-1.5 py-0 align-middle text-[11px] leading-4 no-underline hover:underline max-sm:min-h-8 max-sm:py-1 ' + (wrap ? 'max-w-full whitespace-normal' : 'inline-block max-w-[55%] truncate')">{{ why }}</a>
      } @else {
        <span [class]="'badge tier-low me-1.5 px-1.5 py-0 align-middle text-[11px] leading-4 ' + (wrap ? 'max-w-full whitespace-normal' : 'inline-block max-w-[55%] truncate')" [attr.title]="why" dir="auto">{{ why }}</span>
      }
    </ng-template>
  `,
})
export class JobsPage {
  private readonly api = inject(Api);
  private readonly live = inject(Live);
  private readonly i18n = inject(I18n);
  private readonly router = inject(Router);
  protected readonly shell = inject(Shell);
  /** The Gigs workspace: the same list, of gigs, with budget and bids where a job shows its place. */
  protected readonly gigs = computed(() => this.shell.workspace() === 'gigs');
  /** The filters live in the URL (`?state=&tier=&source=&q=`), so Home's numbers and a reload both land on the same list. */
  private readonly params = toSignal(inject(ActivatedRoute).queryParamMap);
  private readonly loc = computed(() => localeOf(this.i18n.lang()));
  protected readonly states = STATES;
  protected readonly stampOf = STAMP;
  private readonly all = signal<JobRow[]>([]);
  protected readonly hideRisky = signal(false);
  /** "Hide likely ghost/scam" drops the high bands only (a medium band is a hint, not a verdict). */
  protected readonly rows = computed(() =>
    this.hideRisky() ? this.all().filter((j) => (j.scam_score ?? 0) < SCAM_HIGH && (j.ghost_score ?? 0) < GHOST_HIGH) : this.all());
  protected readonly risk = riskOf;
  protected readonly reasonOf = (j: JobRow): string => reasonText(this.i18n, j);
  protected readonly settingOf = (j: JobRow) => reasonSetting(j.reason_code);
  protected readonly q = computed(() => this.params()?.get('q') ?? '');
  protected readonly state = computed(() => this.params()?.get('state') ?? '');
  protected readonly tier = computed(() => this.params()?.get('tier') ?? '');
  protected readonly source = computed(() => this.params()?.get('source') ?? '');
  /** What the search box shows: ahead of `q` while the user types. */
  protected readonly qText = signal('');
  /** The open job lives in the URL (`?job=12`), so a reload or a shared link opens the same drawer. */
  protected readonly selected = computed(() => Number(this.params()?.get('job')) || null);
  protected readonly loading = signal(false);
  protected readonly error = signal('');
  protected readonly sources = signal<string[]>([]);
  /** Phones, and the list narrowed beside the open drawer (xl+), show title + score only on two-line rows. */
  protected readonly wide = signal(true);
  private readonly xl = signal(true);
  protected readonly compact = computed(() => !this.wide() || (this.xl() && this.selected() !== null));
  /** A phone row has room for the reason chip on its own line, wrapped over two lines at most. */
  protected readonly rowHeight = computed(() => (this.compact() ? (!this.wide() && this.rows().some(this.reasonOf) ? 116 : 76) : 60));
  private timer?: ReturnType<typeof setTimeout>;
  /** "Add a job" (`POST /jobs/add`): links, or one link plus the pasted posting. */
  protected readonly adding = signal(false);
  protected readonly links = signal('');
  protected readonly title = signal('');
  protected readonly company = signal('');
  protected readonly text = signal('');
  protected readonly busy = signal(false);
  protected readonly addError = signal('');
  protected readonly added = signal<AddResult[]>([]);
  protected readonly scoring = signal(false);
  /** Some links could not be read: the paste fields open by themselves. */
  protected readonly pasteOpen = computed(() => this.added().some((r) => r.status === 'unreadable' || r.status === 'needs_text'));
  protected readonly fresh = computed(() => this.added().some((r) => r.status === 'added' || r.status === 'brought_back'));

  constructor() {
    if (typeof matchMedia === 'function') {
      for (const [query, sig] of [['(min-width: 640px)', this.wide], ['(min-width: 1280px)', this.xl]] as const) {
        const mq = matchMedia(query);
        sig.set(mq.matches);
        const onChange = (e: MediaQueryListEvent) => sig.set(e.matches);
        mq.addEventListener('change', onChange);
        inject(DestroyRef).onDestroy(() => mq.removeEventListener('change', onChange));
      }
    }
    effect(() => {
      this.live.changed(); // new jobs or new scores after each stage
      this.load(); // also runs when a filter in the URL changes
    });
    effect(() => {
      const q = this.q(); // a link or a back step changed the URL: follow it, unless the user is mid-word
      if (this.timer === undefined) this.qText.set(q);
    });
    effect(() => {
      const kind = this.shell.kind();
      this.api.get<{ sources: Record<string, unknown> }>(`/report?kind=${kind}`).then((r) => this.sources.set(Object.keys(r.sources).sort()));
    });
  }

  /** "250–750 USD · 12 proposals · easy · ~8 h": what a freelancer weighs before opening a gig. */
  protected gigLine(j: JobRow): string {
    const g = j.gig!;
    const t = (k: string, p?: Record<string, string>) => this.i18n.t(k, p);
    const parts: string[] = [];
    const lo = g.budget_min ?? g.budget_max;
    const hi = g.budget_max ?? g.budget_min;
    if (lo !== null && hi !== null) {
      const span = lo === hi ? this.num(lo) : `${this.num(lo)}–${this.num(hi)}`;
      parts.push(`${span} ${g.currency ?? ''}`.trim() + (g.pay === 'hourly' ? t('gigs.perHour') : ''));
    }
    if (g.proposals !== null) parts.push(this.i18n.plural('gigs.bids', g.proposals));
    if (g.difficulty) parts.push(t('gigs.diff.' + g.difficulty));
    if (g.est_hours !== null) parts.push(t('gigs.hours', { n: this.num(g.est_hours) }));
    return parts.join(' · ');
  }

  trackId = (_: number, j: JobRow) => j.id;
  protected num = (n: number | null, o?: Intl.NumberFormatOptions): string => fmtNum(this.loc(), n, o);

  search(value: string): void {
    this.qText.set(value);
    clearTimeout(this.timer);
    this.timer = setTimeout(() => {
      this.timer = undefined;
      this.setFilter('q', value);
    }, 250);
  }

  /** Open a job in the drawer (or close it with null) by changing the URL; closing replaces the entry so Back does not reopen it. */
  protected select(id: number | null): void {
    if (id === null && this.selected() === null) return;
    void this.router.navigate([], { queryParams: { job: id }, queryParamsHandling: 'merge', replaceUrl: id === null });
  }

  protected setFilter(key: 'q' | 'state' | 'tier' | 'source', value: string): void {
    void this.router.navigate([], { queryParams: { [key]: value || null }, queryParamsHandling: 'merge', replaceUrl: true });
  }

  async addJobs(e: Event): Promise<void> {
    e.preventDefault();
    const links = this.links().split(/\s+/).filter(Boolean);
    this.busy.set(true);
    this.addError.set('');
    try {
      const r = await this.api.post<{ results: AddResult[] }>('/jobs/add', { links, text: this.text(), title: this.title(), company: this.company() });
      this.added.set(r.results);
      this.scoring.set(false);
      if (this.fresh()) {
        this.links.set(r.results.filter((x) => x.status === 'unreadable' || x.status === 'needs_text').map((x) => x.url).join('\n'));
        if (this.text()) for (const s of [this.title, this.company, this.text]) s.set('');
        void this.load();
      }
    } catch (err) {
      this.addError.set((err as Error).message);
    } finally {
      this.busy.set(false);
    }
  }

  /** A posting saved as PDF: its text (and first line as the title) goes into the paste fields to check. */
  async readPdf(e: Event): Promise<void> {
    const input = e.target as HTMLInputElement;
    const file = input.files?.[0];
    if (!file) return;
    this.busy.set(true);
    this.addError.set('');
    try {
      const r = await this.api.upload<{ text: string; title: string }>('/jobs/pdf-text', file);
      this.text.set(r.text);
      if (!this.title()) this.title.set(r.title);
    } catch (err) {
      this.addError.set((err as Error).message);
    } finally {
      this.busy.set(false);
      input.value = '';
    }
  }

  /** Rank and score now instead of on the next search. */
  async scoreNow(): Promise<void> {
    try {
      await this.api.post('/runs', { stages: ['rank', 'score'] });
      this.scoring.set(true);
    } catch (err) {
      this.addError.set((err as Error).message);
    }
  }

  async load(): Promise<void> {
    const params = new URLSearchParams();
    const group = GROUPS[this.state()];
    for (const [k, v] of [['q', this.q()], ['state', group ? '' : this.state()], ['tier', this.tier()], ['source', this.source()], ['kind', this.shell.kind()]]) {
      if (v) params.set(k, v);
    }
    this.loading.set(true);
    try {
      const rows = await this.api.get<JobRow[]>(`/jobs?${params}`);
      this.all.set(group ? rows.filter((j) => group.has(j.state)) : rows);
      this.error.set('');
    } catch (e) {
      this.error.set((e as Error).message);
    } finally {
      this.loading.set(false);
    }
  }
}
