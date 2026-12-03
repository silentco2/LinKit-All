import { NgTemplateOutlet } from '@angular/common';
import { Component, computed, effect, inject, input, signal, viewChildren } from '@angular/core';
import { Api } from '../api';
import { AllClear } from '../components/all-clear';
import { AnswerSheet } from '../components/answer-sheet';
import { EmailConnect, EmailConnected } from '../components/email-connect';
import { MenuItem, MoreMenu } from '../components/more-menu';
import { Toast } from '../components/toast';
import { VaultGate, VaultReady } from '../components/vault-gate';
import { I18n, MsgPipe, TPipe } from '../i18n';
import { Live } from '../live';
import { fmtNum, labelOr, localeOf } from '../locale';
import { apiSrc } from '../net';
import { REMOTE } from '../remote';
import { Shell } from '../shell';
import { ActionDecision, ActionGroup, ActionItem, ActionKind, ActionQuestion, AnswerValue, Remember, Status } from '../types';

/** Kinds the user finishes in their own browser: the app opens the page, the user applies there. */
const OWN_BROWSER_KINDS: ActionKind[] = ['apply_by_hand', 'apply_in_browser', 'send_proposal'];

/** Kinds where signing in / solving it by hand in a real Chrome window can unblock the job. */
const BROWSER_KINDS: ActionKind[] = ['captcha', 'login_issue', 'two_factor', 'validation_error', 'unknown_question'];

/** Park codes that mean "set something up once": they get one card at the top instead of one card per job. */
const VAULT_CODES = ['needs_vault', 'vault_locked'];
const EMAIL_CODES = ['needs_email'];
const EEO_KEYS = ['eeo_gender', 'eeo_race', 'eeo_hispanic', 'eeo_veteran', 'eeo_disability'];
const FACT_KEYS = ['military_status', 'nationality', 'marital_status', 'date_of_birth'];
// what a form option says -> the value the profile stores; null = not recognised, so it is not saved
const FACT_VALUES: Record<string, [string, RegExp][]> = {
  military_status: [
    ['not_applicable', /not applicable|n\/a|لا ينطبق/i], ['completed', /(?<!not )(?<!un)complet|served|fulfil|أديت|أنهيت/i], ['postponed', /(?<!not )postpon|defer|مؤجل/i],
    ['exempted', /(?<!not )(?<!non-)exempt|معفى|معفي/i], ['decline', /prefer not|decline|rather not|أفضل عدم/i],
  ],
  marital_status: [
    ['single', /single|unmarried|أعزب|عزباء/i], ['married', /(?<!not )(?<!un)married|متزوج/i], ['divorced', /(?<!not )divorc|مطلق/i], ['widowed', /(?<!not )widow|أرمل/i],
    ['decline', /prefer not|decline|rather not|أفضل عدم/i],
  ],
};
const EEO_DECLINE: Remember = Object.fromEntries(EEO_KEYS.map((k) => [k, 'decline']));
const ACK_CATEGORIES = ['acknowledge_privacy', 'acknowledge_legal'];
const DECLINE = /decline|prefer not|do(?:n'?t| not) wish|not to (?:say|answer|disclose|identify|specify)|choose not|rather not/i;
const AGREE = /^\s*(?:yes|i\s*(?:agree|accept|acknowledge|consent|understand|certify|confirm)|agree|accept|acknowledge|consent)/i;

/** A question asked by several waiting applications, ready to draw like a single question. */
interface GroupCard {
  g: ActionGroup;
  q: ActionQuestion;
  /** Key of its typed answer in `draft`; stable while the group's first item stays open. */
  key: string;
}

const SOURCES: Record<string, string> = {
  profile: 'tier-high',
  sensitive: 'tier-mid',
  bank: 'tier-low',
  ai: 'alert-info',
  file: 'tier-low',
};

@Component({
  selector: 'app-actions',
  imports: [AllClear, AnswerSheet, EmailConnect, MoreMenu, MsgPipe, NgTemplateOutlet, Toast, TPipe, VaultGate],
  template: `
    <p class="text-sm text-slate-500">{{ 'actions.intro' | t }}</p>

    <!-- One answer control, drawn for a single item or for a group; k is the key of its typed answer in the draft. -->

    <!-- "Rewrite with AI" under a free-text answer or the email body: an optional wish, the button, Undo. Never on sensitive questions. -->
    <ng-template #rw let-item="item" let-k="k" let-label="label" let-a="a">
      @let id = rwId(k, label);
      @let now = label === null ? bodyOf(a) : text(k, label);
      <div class="mt-2 flex flex-wrap items-center gap-2">
        <input class="input h-9 min-w-40 max-w-xs flex-1 py-1 text-sm" dir="auto" maxlength="300" [placeholder]="'actions.rw.wish' | t" [attr.aria-label]="'actions.rw.wish' | t" [value]="wish()[id] ?? ''" (input)="setWish(id, val($event))">
        <button type="button" class="btn text-sm" [disabled]="rewriting() !== null" (click)="rewrite(item, k, label, a)">{{ (rewriting() === id ? 'actions.rw.working' : (now.trim() ? 'actions.rw.rewrite' : 'actions.rw.draft')) | t }}</button>
        @if (undo()[id] !== undefined) { <button type="button" class="text-sm text-brand-700 underline dark:text-brand-100" (click)="undoRewrite(k, label, a)">{{ 'actions.rw.undo' | t }}</button> }
      </div>
      @if (rwError()[id]; as e) { <p class="mt-1 text-sm text-rose-700 dark:text-rose-400" role="alert" dir="auto">{{ e }}</p> }
    </ng-template>
    <ng-template #ctl let-k="k" let-q="q" let-i="i" let-item="item">
      <label class="label" [attr.for]="'q' + k + '-' + i" dir="auto">
        {{ q.label }} @if (q.required) { <span class="text-rose-600 dark:text-rose-400" [title]="'actions.required' | t">*</span> }
      </label>
      @switch (widget(q)) {
        @case ('textarea') {
          <textarea class="input" rows="4" [id]="'q' + k + '-' + i" [value]="text(k, q.label)"
                    (input)="set(k, q.label, val($event))"></textarea>
          @if (!q.sensitive && !q.category) { <ng-container *ngTemplateOutlet="rw; context: { item: item, k: k, label: q.label, a: null }" /> }
        }
        @case ('multi') {
          <div class="space-y-1" role="group" [attr.aria-label]="q.label">
            @for (o of q.options; track o) {
              <label class="flex items-center gap-2 text-sm">
                <input type="checkbox" [checked]="isOn(k, q.label, o)" (change)="toggle(k, q.label, o)"> <span dir="auto">{{ o }}</span>
              </label>
            }
          </div>
        }
        @case ('radio') {
          <div class="space-y-1" role="radiogroup" [attr.aria-label]="q.label">
            @for (o of choices(q); track o) {
              <label class="flex items-center gap-2 text-sm">
                <input type="radio" [name]="'q' + k + '-' + i" [checked]="draft()[k]?.[q.label] === o"
                       (change)="set(k, q.label, o)"> <span dir="auto">{{ optLabel(q, o) }}</span>
              </label>
            }
          </div>
        }
        @case ('checkbox') {
          <!-- never pre-ticked: the user picks Yes or No explicitly -->
          <select class="input" [id]="'q' + k + '-' + i" (change)="setBool(k, q.label, val($event))">
            <option value="" [selected]="draft()[k]?.[q.label] === undefined">{{ 'actions.choose' | t }}</option>
            <option value="yes" [selected]="draft()[k]?.[q.label] === true">{{ 'common.yes' | t }}</option>
            <option value="no" [selected]="draft()[k]?.[q.label] === false">{{ 'common.no' | t }}</option>
          </select>
        }
        @case ('select') {
          <select class="input" [id]="'q' + k + '-' + i" (change)="set(k, q.label, val($event))">
            <option value="" [selected]="!text(k, q.label)">{{ 'actions.choose' | t }}</option>
            @for (o of q.options; track o) { <option [value]="o" [selected]="text(k, q.label) === o">{{ o }}</option> }
          </select>
        }
        @default {
          <input class="input" [type]="inputType(q.kind)" [id]="'q' + k + '-' + i" [value]="text(k, q.label)"
                 (input)="set(k, q.label, val($event))">
          @if (q.kind === 'text' && !q.sensitive && !q.category) { <ng-container *ngTemplateOutlet="rw; context: { item: item, k: k, label: q.label, a: null }" /> }
        }
      }
      @if (q.reason) { <p class="hint" dir="auto">{{ why(q) }}</p> }
      @if (q.sensitive || q.category) {
        <p class="hint !text-amber-700 dark:!text-amber-400">{{ 'actions.sensitive' | t }}</p>
      } @else {
        <p class="hint">{{ 'fin.remembers' | t }}</p>
      }
    </ng-template>

    <!-- One-time "always" choices that depend on the question: kept in the profile, never guessed. -->
    <ng-template #extras let-k="k" let-q="q" let-a="a" let-c="c">
      @if (isNotice(q)) {
        <label class="mt-2 flex items-center gap-2 text-sm">
          <input type="checkbox" [checked]="kept(k, q)" (change)="keep(k, q, checked($event))"> {{ 'fin.keep' | t }}
        </label>
      }
      @if (isRelocate(q)) {
        <label class="mt-2 flex items-center gap-2 text-sm">
          <input type="checkbox" [checked]="kept(k, q)" (change)="keep(k, q, checked($event))"> {{ 'fin.keepRelocate' | t }}
        </label>
      }
      @if (isProfileFact(q)) {
        <label class="mt-2 flex items-center gap-2 text-sm">
          <input type="checkbox" [checked]="kept(k, q)" (change)="keep(k, q, checked($event))"> {{ 'fin.keepFact' | t }}
        </label>
      }
      @if (isEeo(q) && declineOf(q); as d) {
        <button type="button" class="btn mt-2" [disabled]="busy()" (click)="declineAll(q, d, a, c)">{{ 'fin.eeo.decline' | t }}</button>
      }
    </ng-template>

    <div class="mt-5 max-w-4xl space-y-5">
      @if (googleCheck() && view() === 'finish') {
        <section class="card" aria-labelledby="fin-google">
          <h2 id="fin-google">{{ 'fin.google.title' | t }}</h2>
          <p class="mt-1 text-sm text-slate-600 dark:text-slate-400">{{ 'fin.google.why' | t }}</p>
          <div class="mt-4 flex flex-wrap gap-2">
            <button type="button" class="btn btn-primary" [disabled]="busy()" (click)="openGoogle()">{{ 'fin.google.open' | t }}</button>
            <button type="button" class="btn" [disabled]="busy()" (click)="googleDone()">{{ 'fin.google.done' | t }}</button>
          </div>
          <p class="hint mt-2">{{ 'fin.google.hint' | t }}</p>
        </section>
      }

      @if (vaultItems().length) {
        <section class="card" aria-labelledby="fin-vault">
          <h2 id="fin-vault">{{ plural('fin.vault', vaultItems().length) }}</h2>
          @if (sites(vaultItems()); as s) { <p class="mt-1 text-sm text-slate-600 dark:text-slate-400">{{ 'fin.sites' | t }} <bdi dir="ltr">{{ s }}</bdi></p> }
          <div class="mt-4">
            <app-vault-gate reason="fin.vault.why" (ready)="onVault($event)">
              <button type="button" class="btn btn-primary" [disabled]="busy()" (click)="retryCodes(VAULT_CODES)">{{ 'actions.retry' | t }}</button>
            </app-vault-gate>
          </div>
          <button type="button" class="btn mt-4" [attr.aria-expanded]="shown().vault" (click)="toggleShown('vault')">{{ (shown().vault ? 'fin.hide' : 'fin.show') | t }}</button>
        </section>
      }

      @if (emailItems().length) {
        <section class="card" aria-labelledby="fin-email">
          <h2 id="fin-email">{{ plural('fin.email', emailItems().length) }}</h2>
          @if (sites(emailItems()); as s) { <p class="mt-1 text-sm text-slate-600 dark:text-slate-400">{{ 'fin.sites' | t }} <bdi dir="ltr">{{ s }}</bdi></p> }
          <div class="mt-4">
            <app-vault-gate reason="fin.email.vaultFirst" (ready)="onVault($event)">
              <p class="mb-3 text-sm text-slate-700 dark:text-slate-300">{{ 'fin.email.why' | t }}</p>
              <app-email-connect (connected)="onEmail($event)" />
            </app-vault-gate>
          </div>
          <button type="button" class="btn mt-4" [attr.aria-expanded]="shown().email" (click)="toggleShown('email')">{{ (shown().email ? 'fin.hide' : 'fin.show') | t }}</button>
        </section>
      }

      @for (c of groupCards(); track c.key) {
        <section class="card" [attr.aria-label]="c.g.label">
          <h2><span>{{ plural('fin.group.asks', c.g.count) }}</span>&ngsp;<bdi dir="auto" class="font-semibold">{{ c.g.label }}</bdi></h2>
          @if (companies(c.g); as co) { <p class="mt-1 text-sm text-slate-500" dir="auto">{{ co }}</p> }
          <div class="mt-4">
            <ng-container *ngTemplateOutlet="ctl; context: { k: c.key, q: c.q, i: 0, item: c.g.item_ids[0] }" />
            <ng-container *ngTemplateOutlet="extras; context: { k: c.key, q: c.q, a: null, c: c }" />
          </div>
          @if (errors()[c.key]; as err) { <div class="alert alert-error mt-4" role="alert" dir="auto">{{ err }}</div> }
          <footer class="mt-5 border-t border-slate-100 pt-4 dark:border-slate-800">
            @if (ackOf(c.q); as ack) {
              <p class="mb-2 text-sm font-medium">{{ 'fin.ack.' + ack | t }}</p>
              <div class="flex flex-wrap gap-3">
                <button type="button" class="btn btn-primary" [disabled]="busy() || !hasValue(c.key, c.g.label)" (click)="answerGroup(c)">{{ 'fin.ack.once' | t }}</button>
                @if (acceptValue(c.q) !== null) {
                  <button type="button" class="btn" [disabled]="busy()" (click)="acceptAlways(c.q, ack, null, c)">{{ 'fin.ack.always' | t }}</button>
                }
                <button type="button" class="btn" [disabled]="busy() || !hasValue(c.key, c.g.label)" (click)="answerGroup(c)">{{ 'fin.ack.ask' | t }}</button>
              </div>
            } @else {
              <button type="button" class="btn btn-primary" [disabled]="busy() || !hasValue(c.key, c.g.label)" (click)="answerGroup(c)">{{ 'fin.group.answerAll' | t: { n: num(c.g.count) } }}</button>
            }
          </footer>
        </section>
      }

      @for (a of visible(); track a.id) {
        <section class="card" [attr.aria-label]="a.job.title">
          <header class="flex items-start justify-between gap-3">
            <div class="min-w-0">
              <div class="truncate text-lg font-semibold text-slate-900 dark:text-white" dir="auto">{{ a.job.title }}</div>
              <div class="truncate text-sm text-slate-500" dir="auto"><bdi>{{ a.job.company }}</bdi> <span class="gap-dot"></span><bdi>{{ a.job.location }}</bdi></div>
            </div>
            <div class="flex shrink-0 flex-col items-end gap-1">
              @if (a.job.score) { <span class="text-xs text-slate-500"><bdi>{{ 'actions.score' | t: { n: a.job.score, out: 10 } }}</bdi></span> }
              <span class="text-xs text-slate-500">{{ when(a.created_at) }}</span>
            </div>
          </header>

          <!-- what happened, then why, then one main button -->
          <h3 class="mt-4 text-base font-semibold text-slate-900 dark:text-white">{{ 'actions.kind.' + a.kind | t }}</h3>
          @if (a.message) { <p class="mt-1 text-sm text-slate-700 dark:text-slate-300" dir="auto">{{ a | msg }}</p> }
          @if (hasHelp(a.kind)) { <div class="alert alert-info mt-3">{{ 'actions.help.' + a.kind | t }}</div> }

          @if (a.kind === 'unknown_question') {
            <div class="alert alert-info mt-4">{{ 'actions.unknown.info' | t }}</div>
            <div class="mt-4 space-y-5">
              @for (q of a.questions; track q.label; let i = $index) {
                <div>
                  <ng-container *ngTemplateOutlet="ctl; context: { k: a.id, q: q, i: i, item: a.id }" />
                  <ng-container *ngTemplateOutlet="extras; context: { k: a.id, q: q, a: a, c: null }" />
                </div>
              }
            </div>
          }

          @if (a.kind === 'confirm_submit' || (ownBrowser(a.kind) && entries(a).length)) {
            <h4 class="mt-5 font-semibold">{{ 'actions.filled.title' | t }}</h4>
            <div class="overflow-x-auto">
              <table class="mt-2 w-full text-sm">
                <tbody>
                  @for (row of entries(a); track row.label) {
                    <tr class="border-t border-slate-100 align-top dark:border-slate-800">
                      <th scope="row" class="w-2/5 py-2 pe-3 text-start font-medium text-slate-600 dark:text-slate-400" dir="auto">{{ row.label }}</th>
                      <td class="py-2 pe-3 break-words" dir="auto">{{ show(row.value) }}</td>
                      <td class="py-2 text-end"><span class="badge {{ sourceClass(row.source) }}">{{ sourceLabel(row.source) }}</span></td>
                    </tr>
                  } @empty {
                    <tr><td class="py-2 text-slate-500">{{ 'actions.filled.empty' | t }}</td></tr>
                  }
                </tbody>
              </table>
            </div>
          }

          @if (a.kind === 'confirm_email' && a.email_draft; as d) {
            <dl class="mt-4 grid gap-x-4 gap-y-2 text-sm sm:grid-cols-[auto_1fr]">
              <dt class="font-medium text-slate-600 dark:text-slate-400">{{ 'actions.email.to' | t }}</dt>
              <dd class="break-words" dir="ltr"><bdi>{{ d.to }}</bdi></dd>
              <dt class="font-medium text-slate-600 dark:text-slate-400">{{ 'actions.email.attachment' | t }}</dt>
              <dd class="break-words"><bdi>{{ d.attachment }}</bdi></dd>
            </dl>
            <div class="mt-4 space-y-4">
              <div>
                <label class="label" [attr.for]="'es' + a.id">{{ 'actions.email.subject' | t }}</label>
                <input class="input" [id]="'es' + a.id" dir="auto" maxlength="200" [value]="subjectOf(a)" (input)="editEmail(a, 'subject', val($event))">
              </div>
              <div>
                <label class="label" [attr.for]="'eb' + a.id">{{ 'actions.email.body' | t }}</label>
                <textarea class="input" rows="10" dir="auto" maxlength="10000" [id]="'eb' + a.id" [value]="bodyOf(a)" (input)="editEmail(a, 'body', val($event))"></textarea>
                <ng-container *ngTemplateOutlet="rw; context: { item: a.id, k: a.id, label: null, a: a }" />
              </div>
            </div>
            @if (emailSaved()[a.id]) { <div class="alert alert-ok mt-3" role="status">{{ 'actions.email.saved' | t }}</div> }
          }

          @if (a.kind === 'send_proposal' && a.proposal; as p) {
            @if (p.arabic) { <div class="alert alert-warn mt-3">{{ 'gigs.draft.arabic' | t }}</div> }
            @if (p.problem) { <div class="alert alert-warn mt-3">{{ 'gigs.draft.problem.' + p.problem | t }}</div> }
            @if (a.params?.['credits']) { <p class="mt-3 text-sm text-slate-600 dark:text-slate-400">{{ 'gigs.draft.credits' | t }}</p> }
            <label class="label mt-4" [attr.for]="'pd' + a.id">{{ 'gigs.draft.label' | t }}</label>
            <textarea class="input" rows="8" dir="ltr" maxlength="5000" [id]="'pd' + a.id" [value]="proposalOf(a)" (input)="editProposal(a, val($event))" (change)="saveProposal(a)"></textarea>
            <div class="mt-2 flex flex-wrap items-center gap-3 text-sm">
              <button type="button" class="btn" [disabled]="!proposalOf(a).trim()" (click)="copyProposal(a)">{{ (copied() === a.id ? 'sheet.copied' : 'sheet.copy') | t }}</button>
              @if (proposalSaved() === a.id) { <span class="text-emerald-700 dark:text-emerald-400" role="status">{{ 'gigs.draft.saved' | t }}</span> }
              <span class="text-slate-600 dark:text-slate-400">
                @if (p.bid.amount !== undefined) { {{ 'gigs.draft.bid' | t: { amount: num(p.bid.amount), cur: p.bid.currency ?? '' } }} } @else { {{ 'gigs.draft.noBid' | t }} }
              </span>
            </div>
          }

          @if (errors()[a.id]; as err) { <div class="alert alert-error mt-4" role="alert" dir="auto">{{ err }}</div> }

          <!-- one main button for the kind of card; everything quiet is under "More" -->
          <footer class="mt-5 flex flex-wrap items-center gap-3 border-t border-slate-100 pt-4 dark:border-slate-800">
            @if (a.kind === 'unknown_question' && ackQuestion(a); as ack) {
              <p class="w-full text-sm font-medium">{{ 'fin.ack.' + ack.category | t }}</p>
              <button type="button" class="btn btn-primary" [disabled]="busy()" (click)="send(a, 'answer')">{{ 'fin.ack.once' | t }}</button>
              @if (acceptValue(ack) !== null) {
                <button type="button" class="btn" [disabled]="busy()" (click)="acceptAlways(ack, ack.category!, a, null)">{{ 'fin.ack.always' | t }}</button>
              }
              <button type="button" class="btn" [disabled]="busy()" (click)="send(a, 'answer')">{{ 'fin.ack.ask' | t }}</button>
            }
            @if (primary(a); as p) {
              <button type="button" [class]="p.go ? 'btn btn-go' : 'btn btn-primary'"
                      [disabled]="busy() || browserBusy() || !p.ok" (click)="p.run()">{{ p.label }}</button>
            }
            @if (ownBrowser(a.kind)) {
              @if (remote) {
                <button type="button" class="btn" [attr.aria-expanded]="sheetFor() === a.id" (click)="sheetFor.set(sheetFor() === a.id ? 0 : a.id)">{{ 'sheet.button' | t }}</button>
              }
              @if (a.kind === 'send_proposal') {
                <button type="button" class="btn" [disabled]="busy()" (click)="sentProposal(a)">{{ 'gigs.sent' | t }}</button>
              } @else {
                <button type="button" class="btn" [disabled]="busy()" (click)="send(a, 'applied_by_hand')">{{ 'actions.applied' | t }}</button>
              }
            }
            @if (browser().open && browser().item_id === a.id) { <span class="badge tier-high">{{ 'actions.browser.open' | t }}</span> }
            <app-more-menu class="ms-auto" [items]="moreItems()[a.id]" [context]="a.job.title" (picked)="more(a, $event)" />
          </footer>
          @if (sheetFor() === a.id) {
            <app-answer-sheet [url]="a.job.apply_url || a.job.url" [cvs]="cvsFor(a.job.id)" [title]="a.job.title"
                              [filled]="sheetRows(a)" />
          }
          @if (browserKind(a.kind) && primaryOpensBrowser(a)) {
            <p class="hint mt-2">{{ 'actions.browser.hint' | t }}</p>
            @if (browser().open && browser().item_id !== a.id) { <p class="hint mt-1">{{ 'actions.browser.other' | t }}</p> }
          }
        </section>
      }

      @if (loaded() && !items().length && !(googleCheck() && view() === 'finish')) {
        <app-all-clear />
      } @else if (!loaded()) {
        <div class="card text-center text-sm text-slate-500">{{ 'common.loading' | t }}</div>
      }
    </div>

    @if (toast()) { <app-toast [text]="toast()" /> }
  `,
})
export class ActionsPage {
  private readonly api = inject(Api);
  private readonly live = inject(Live);
  private readonly shell = inject(Shell);
  private readonly i18n = inject(I18n);
  private readonly loc = computed(() => localeOf(this.i18n.lang()));
  protected readonly VAULT_CODES = VAULT_CODES;
  protected readonly remote = REMOTE;
  /** The card whose answer sheet is open ("Apply on this phone"); 0 = none. */
  protected readonly sheetFor = signal(0);
  protected readonly cvsFor = (job: number): string[] => [`/api/jobs/${job}/tailored.pdf`, '/api/profile/cv/pdf'];
  protected readonly sheetRows = (a: ActionItem) => this.entries(a).map((r) => ({ label: r.label, value: this.show(r.value) }));
  private readonly gates = viewChildren(VaultGate);
  /** Needs you has two trays of cards: applications to finish, and gig proposals to send. */
  readonly view = input<'finish' | 'proposals'>('finish');
  /** The proposal text as the user edited it here (copied from this box; the extension fills the saved draft). */
  protected readonly proposalEdits = signal<Record<number, string>>({});
  protected readonly copied = signal(0);
  protected readonly proposalSaved = signal(0);
  protected readonly items = signal<ActionItem[]>([]);
  protected readonly groups = signal<ActionGroup[]>([]);
  protected readonly loaded = signal(false);
  protected readonly busy = signal(false);
  protected readonly browserBusy = signal(false);
  protected readonly browser = signal<Status['app_browser']>({ open: false, item_id: null });
  /** Edited email subject / body per action id; absent until the user types. */
  protected readonly emailEdits = signal<Record<number, { subject?: string; body?: string }>>({});
  protected readonly emailSaved = signal<Record<number, boolean>>({});
  protected readonly errors = signal<Record<string, string>>({});
  /** Typed-in answers per card key (an action id, or a group's key), then question label. Survives reloads of the list. */
  protected readonly draft = signal<Record<string, Record<string, AnswerValue>>>({});
  /** "Use this for every application" boxes that are ticked, by card key and label. */
  private readonly keepOn = signal<Record<string, boolean>>({});
  /** Whether the individual cards behind each setup card are listed too. */
  protected readonly shown = signal({ vault: false, email: false });
  protected readonly toast = signal('');
  private toastTimer: ReturnType<typeof setTimeout> | undefined;

  /** LinkedIn hiring posts stopped on a Google check: one card the user solves in the app browser. */
  protected readonly googleCheck = computed(() => !!this.shell.status()?.google_check);
  protected readonly vaultItems = computed(() => this.items().filter((a) => VAULT_CODES.includes(a.code ?? '')));
  protected readonly emailItems = computed(() => this.items().filter((a) => EMAIL_CODES.includes(a.code ?? '')));
  /** The cards listed one by one: setup items only when asked for. */
  protected readonly visible = computed(() =>
    this.items().filter((a) => !(VAULT_CODES.includes(a.code ?? '') && !this.shown().vault) && !(EMAIL_CODES.includes(a.code ?? '') && !this.shown().email)),
  );
  /** Questions that two or more waiting applications ask: answer them once. */
  protected readonly groupCards = computed<GroupCard[]>(() =>
    this.groups()
      .filter((g) => g.count >= 2)
      .map((g) => {
        const first = this.items().find((a) => a.id === g.item_ids[0])?.questions.find((q) => q.label.trim() === g.label);
        const q: ActionQuestion = {
          label: g.label,
          kind: g.kind ?? 'text',
          options: g.options,
          required: true,
          reason: '',
          sensitive: g.sensitive,
          category: first?.category ?? null,
        };
        return { g, q, key: `g${g.item_ids[0]}` };
      }),
  );

  constructor() {
    effect(() => {
      this.live.changed();
      this.load();
    });
  }

  async load(): Promise<void> {
    const view = this.view(); // read before the await: the effect reloads when the tray changes
    try {
      const [items, status, groups] = await Promise.all([
        this.api.get<ActionItem[]>('/actions?status=open'),
        this.api.get<Status>('/status'),
        this.api.get<ActionGroup[]>('/actions/groups').catch(() => [] as ActionGroup[]),
      ]);
      const proposals = view === 'proposals';
      this.items.set(items.filter((a) => (a.kind === 'send_proposal') === proposals));
      this.groups.set(proposals ? [] : groups);
      this.browser.set(status.app_browser);
    } catch (e) {
      // keep what we have; the live socket triggers another load on reconnect
      console.error(e);
    } finally {
      this.loaded.set(true);
    }
  }

  // ---- setup cards ---------------------------------------------------------------------------------------

  protected plural = (base: string, n: number): string => this.i18n.plural(base, n);
  /** Why a question was parked, in the UI language (the server sends a code like `not_in_profile` and its params). */
  protected why = (q: ActionQuestion): string => this.i18n.msg({ message: q.reason, code: q.reason_code, params: q.reason_params });
  protected isSetup = (a: ActionItem): boolean => VAULT_CODES.includes(a.code ?? '') || EMAIL_CODES.includes(a.code ?? '');
  /** The first three sites the waiting applications are for, then "+N". */
  protected sites(list: ActionItem[]): string {
    const names = [...new Set(list.map((a) => String(a.params?.['site'] ?? '')).filter(Boolean))];
    return names.slice(0, 3).join(', ') + (names.length > 3 ? ` +${this.num(names.length - 3)}` : '');
  }
  protected toggleShown(which: 'vault' | 'email'): void {
    this.shown.update((s) => ({ ...s, [which]: !s[which] }));
  }

  /** Google opens on the searches' own Chrome profile; the user answers the check there. Nothing is typed for them. */
  protected async openGoogle(): Promise<void> {
    this.busy.set(true);
    try {
      await this.api.post('/linkedin/google-check');
      this.showToast(this.i18n.t('fin.google.opened'));
    } catch (e) {
      this.showToast((e as Error).message);
    } finally {
      this.busy.set(false);
    }
  }

  protected async googleDone(): Promise<void> {
    this.busy.set(true);
    try {
      await this.api.delete('/linkedin/google-check');
      await this.shell.refresh();
    } catch (e) {
      this.showToast((e as Error).message);
    } finally {
      this.busy.set(false);
    }
  }

  protected showToast(text: string): void {
    clearTimeout(this.toastTimer);
    this.toast.set(text);
    this.toastTimer = setTimeout(() => this.toast.set(''), 6000);
  }

  private continued(n: number): void {
    if (n > 0) this.showToast(this.plural('fin.continue', n));
    this.live.changed.update((c) => c + 1); // reloads this list
    void this.shell.refresh(); // and the nav badge, the tab counts and Home
  }

  protected onVault(r: VaultReady): void {
    for (const g of this.gates()) void g.refresh(); // the other card's gate must notice the vault is open now
    this.continued(r.needs_vault + r.vault_locked);
  }

  protected onEmail(r: EmailConnected): void {
    this.continued(r.count);
  }

  /** The vault is open already but applications still wait for it: put them back in the queue. */
  protected async retryCodes(codes: string[]): Promise<void> {
    this.busy.set(true);
    try {
      let n = 0;
      for (const code of codes) n += (await this.api.post<{ count: number }>('/actions/retry-code', { code })).count;
      this.continued(n);
    } catch (e) {
      this.showToast(e instanceof Error ? e.message : String(e));
    } finally {
      this.busy.set(false);
    }
  }

  // ---- answers: one control, one-time choices ------------------------------------------------------------------

  protected isNotice = (q: ActionQuestion): boolean => !q.sensitive && !q.category && /notice/i.test(q.label);
  protected isRelocate = (q: ActionQuestion): boolean => !q.sensitive && !q.category && /relocat/i.test(q.label);
  /** Personal details the profile can hold (never guessed): military, nationality, marital status, date of birth. */
  protected isProfileFact = (q: ActionQuestion): boolean => FACT_KEYS.includes(q.category ?? '');
  protected isEeo = (q: ActionQuestion): boolean => !!q.category && EEO_KEYS.includes(q.category);
  /** The "I'd rather not say" option of an option list, if the form has one. */
  protected declineOf = (q: ActionQuestion): string | null => q.options.find((o) => DECLINE.test(o)) ?? null;
  /** The first privacy or legal agreement this item asks. */
  protected ackQuestion = (a: ActionItem): ActionQuestion | undefined => a.questions.find((q) => ACK_CATEGORIES.includes(q.category ?? ''));
  protected ackOf = (q: ActionQuestion): string | null => (ACK_CATEGORIES.includes(q.category ?? '') ? q.category! : null);

  /** What "yes, I accept" means for this control, or null when we cannot tell (then there is no "Always accept"). */
  protected acceptValue(q: ActionQuestion): AnswerValue | null {
    if (q.kind === 'checkbox') return true;
    if (q.kind === 'yesno') return 'Yes';
    if (q.kind === 'multi') return q.options.length ? [...q.options] : null;
    if (q.kind === 'radio' || q.kind === 'select' || q.kind === 'combobox') return q.options.find((o) => AGREE.test(o)) ?? null;
    return null;
  }

  private keepKey = (k: string | number, q: ActionQuestion): string => `${k}|${q.label}`;
  protected kept = (k: string | number, q: ActionQuestion): boolean => !!this.keepOn()[this.keepKey(k, q)];
  protected keep(k: string | number, q: ActionQuestion, on: boolean): void {
    this.keepOn.update((m) => ({ ...m, [this.keepKey(k, q)]: on }));
  }

  /** What to keep in the profile for later applications: only what the user ticked, from what they typed. */
  private keepRemember(k: string | number, qs: ActionQuestion[]): Remember {
    const r: Remember = {};
    for (const q of qs) {
      if (!this.kept(k, q)) continue;
      const v = this.draft()[k]?.[q.label];
      if (this.isNotice(q) && typeof v === 'string' && v.trim()) r['notice_period'] = v.trim();
      if (this.isProfileFact(q) && typeof v === 'string' && v.trim()) {
        const cat = q.category!;
        const t = v.trim();
        const val = FACT_VALUES[cat]?.find(([, re]) => re.test(t))?.[0] ?? (cat === 'date_of_birth' ? (/^\d{4}-\d{2}-\d{2}$/.test(t) ? t : null) : cat === 'nationality' ? t : null);
        if (val) r[cat] = val;
      }
      if (this.isRelocate(q)) {
        const b = typeof v === 'boolean' ? v : typeof v === 'string' ? (/^(yes|true)/i.test(v) ? true : /^(no|false)/i.test(v) ? false : null) : null;
        if (b !== null) r['willing_to_relocate'] = b;
      }
    }
    return r;
  }

  protected hasValue(k: string | number, label: string): boolean {
    const v = this.draft()[k]?.[label];
    return typeof v === 'string' ? !!v.trim() : Array.isArray(v) ? v.length > 0 : typeof v === 'boolean';
  }

  /** "Always accept": answer this agreement with its accept value and keep the choice in the profile. */
  protected acceptAlways(q: ActionQuestion, category: string, a: ActionItem | null, c: GroupCard | null): Promise<void> {
    this.set(a ? a.id : c!.key, q.label, this.acceptValue(q)!);
    return a ? this.send(a, 'answer', { [category]: true }) : this.answerGroup(c!, { [category]: true });
  }

  /** "Prefer not to say for all demographic questions": decline this one and keep that for all five. */
  protected declineAll(q: ActionQuestion, option: string, a: ActionItem | null, c: GroupCard | null): Promise<void> {
    this.set(a ? a.id : c!.key, q.label, option);
    return a ? this.send(a, 'answer', EEO_DECLINE) : this.answerGroup(c!, EEO_DECLINE);
  }

  /** One answer for every application in the group; the server says how many continued and how many still need you. */
  async answerGroup(c: GroupCard, extra: Remember = {}): Promise<void> {
    if (!this.hasValue(c.key, c.g.label)) return;
    this.busy.set(true);
    this.errors.update(({ [c.key]: _drop, ...rest }) => rest);
    try {
      const remember = { ...this.keepRemember(c.key, [c.q]), ...extra };
      const r = await this.api.post<{ resolved: number; still_open: number }>('/actions/answer-group', {
        item_ids: c.g.item_ids,
        label: c.g.label,
        value: this.draft()[c.key][c.g.label],
        ...(Object.keys(remember).length ? { remember } : {}),
      });
      this.draft.update(({ [c.key]: _drop, ...rest }) => rest);
      this.showToast(this.groupDone(r.resolved, r.still_open));
      this.live.changed.update((n) => n + 1);
      void this.shell.refresh();
    } catch (e) {
      this.errors.update((m) => ({ ...m, [c.key]: e instanceof Error ? e.message : String(e) }));
    } finally {
      this.busy.set(false);
    }
  }

  /** "4 continue, 1 still needs you": each half is a plural of its own noun, and an empty half is left out. */
  private groupDone(resolved: number, still: number): string {
    const parts = [resolved > 0 ? this.plural('fin.group.resolved', resolved) : '', still > 0 ? this.plural('fin.group.still', still) : ''].filter(Boolean);
    return parts.join(this.i18n.t('fin.group.sep')) || this.plural('fin.group.resolved', 0);
  }

  protected companies(g: ActionGroup): string {
    const names = g.item_ids.map((id) => this.items().find((a) => a.id === id)?.job.company).filter((n): n is string => !!n);
    return names.slice(0, 3).join(', ') + (names.length > 3 ? ` +${this.num(names.length - 3)}` : '');
  }

  // ---- "Rewrite with AI" -------------------------------------------------------------------------------------

  protected readonly rewriting = signal<string | null>(null);
  protected readonly wish = signal<Partial<Record<string, string>>>({});
  /** The text before the last rewrite, per field: Undo puts it back. */
  protected readonly undo = signal<Partial<Record<string, string>>>({});
  protected readonly rwError = signal<Record<string, string>>({});

  protected rwId(k: string | number, label: string | null): string {
    return `${k}|${label ?? '@email'}`;
  }

  protected setWish(id: string, value: string): void {
    this.wish.update((w) => ({ ...w, [id]: value }));
  }

  /** Rewrite the typed answer for this job (or draft one when the box is empty); nothing is saved until the card's own button. */
  protected async rewrite(item: number, k: string | number, label: string | null, a: ActionItem | null): Promise<void> {
    const id = this.rwId(k, label);
    const before = label === null ? this.bodyOf(a!) : this.text(k, label);
    this.rewriting.set(id);
    this.rwError.update(({ [id]: _drop, ...rest }) => rest);
    try {
      const r = await this.api.post<{ text: string }>(`/actions/${item}/rewrite`, { label, text: before, wish: this.wish()[id] ?? '' });
      this.undo.update((u) => ({ ...u, [id]: before }));
      if (label === null) this.editEmail(a!, 'body', r.text);
      else this.set(k, label, r.text);
    } catch (e) {
      this.rwError.update((m) => ({ ...m, [id]: (e as Error).message }));
    } finally {
      this.rewriting.set(null);
    }
  }

  protected undoRewrite(k: string | number, label: string | null, a: ActionItem | null): void {
    const id = this.rwId(k, label);
    const before = this.undo()[id];
    if (before === undefined) return;
    if (label === null) this.editEmail(a!, 'body', before);
    else this.set(k, label, before);
    this.undo.update(({ [id]: _drop, ...rest }) => rest);
  }

  // ---- email drafts ----------------------------------------------------------------------------------------

  subjectOf = (a: ActionItem): string => this.emailEdits()[a.id]?.subject ?? a.email_draft?.subject ?? '';
  bodyOf = (a: ActionItem): string => this.emailEdits()[a.id]?.body ?? a.email_draft?.body ?? '';
  emailDirty = (a: ActionItem): boolean => this.subjectOf(a) !== (a.email_draft?.subject ?? '') || this.bodyOf(a) !== (a.email_draft?.body ?? '');
  emailValid = (a: ActionItem): boolean => !!this.subjectOf(a).trim() && !!this.bodyOf(a).trim();
  editEmail(a: ActionItem, field: 'subject' | 'body', value: string): void {
    this.emailEdits.update((m) => ({ ...m, [a.id]: { ...m[a.id], [field]: value } }));
    this.emailSaved.update(({ [a.id]: _drop, ...rest }) => rest);
  }

  /** PUT the edited subject and body; the server keeps them as the text that will be sent. */
  async saveDraft(a: ActionItem): Promise<boolean> {
    this.busy.set(true);
    this.errors.update(({ [a.id]: _drop, ...rest }) => rest);
    try {
      await this.api.put(`/actions/${a.id}/email-draft`, { subject: this.subjectOf(a).trim(), body: this.bodyOf(a) });
      this.emailEdits.update(({ [a.id]: _drop, ...rest }) => rest);
      this.emailSaved.update((m) => ({ ...m, [a.id]: true }));
      await this.load();
      return true;
    } catch (e) {
      this.errors.update((m) => ({ ...m, [a.id]: e instanceof Error ? e.message : String(e) }));
      return false;
    } finally {
      this.busy.set(false);
    }
  }

  /** Confirming sends the stored draft, so unsaved edits are saved first. */
  async confirmEmail(a: ActionItem): Promise<void> {
    if (this.emailDirty(a) && !(await this.saveDraft(a))) return;
    await this.send(a, 'confirm');
  }

  // ---- helpers for the template ----------------------------------------------------------------------------

  /** Email applications have no page to open: the job's apply_url is a mailto: link. */
  hasPage = (a: ActionItem): boolean => a.kind !== 'confirm_email' && !a.job.apply_url.toLowerCase().startsWith('mailto:');
  browserKind = (k: ActionKind): boolean => BROWSER_KINDS.includes(k);
  ownBrowser = (k: ActionKind): boolean => OWN_BROWSER_KINDS.includes(k);
  hasHelp = (k: ActionKind): boolean => k !== 'unknown_question' && k !== 'confirm_submit';
  /** This card's Chrome window is open now. */
  windowOpenFor = (a: ActionItem): boolean => this.browser().open && this.browser().item_id === a.id;
  /** Cards whose main button opens the page in the app browser (CAPTCHA, sign-in, code, rejected form). */
  primaryOpensBrowser = (a: ActionItem): boolean => !this.isSetup(a) && this.browserKind(a.kind) && a.kind !== 'unknown_question';

  /** Enough is typed to save: every required question, or at least one answer when none is required. */
  private canSave(a: ActionItem): boolean {
    const has = (q: ActionQuestion) => this.hasValue(a.id, q.label);
    const need = a.questions.filter((q) => q.required);
    return !a.questions.length || (need.length ? need.every(has) : a.questions.some(has));
  }

  /** The one main button of a card, by kind; null when the card has its own answer buttons (agreements). */
  protected primary(a: ActionItem): { label: string; run: () => void; ok: boolean; go?: boolean } | null {
    const t = (key: string) => this.i18n.t(key);
    if (this.isSetup(a)) return { label: t('actions.retry'), run: () => void this.send(a, 'retry'), ok: true };
    switch (a.kind) {
      case 'unknown_question':
        return this.ackQuestion(a) ? null : { label: t('actions.saveRetry'), run: () => void this.send(a, 'answer'), ok: this.canSave(a) };
      case 'confirm_submit':
        return { label: t('actions.submit'), run: () => void this.send(a, 'confirm'), ok: true, go: true };
      case 'knockout':
        return { label: t('actions.applyAnyway'), run: () => void this.send(a, 'confirm'), ok: true };
      case 'confirm_email':
        return { label: t('actions.email.send'), run: () => void this.confirmEmail(a), ok: this.emailValid(a), go: true };
      case 'apply_by_hand':
      case 'apply_in_browser':
      case 'send_proposal':
        // a plain new tab: it opens in the user's own browser, where they are signed in (and the extension runs)
        return { label: t('actions.openMine'), run: () => void window.open(a.job.apply_url || a.job.url, '_blank', 'noopener'), ok: true, go: true };
      default:
        if (this.windowOpenFor(a)) return { label: t('actions.doneRetry'), run: () => void this.doneRetry(a), ok: true };
        return { label: t(a.kind === 'validation_error' ? 'actions.fixInPage' : 'actions.openPage'), run: () => void this.openBrowser(a), ok: !this.browser().open };
    }
  }

  /** The quiet actions of each card, under "More". A computed: a new array on every check would make Angular think the input keeps changing. */
  protected readonly moreItems = computed<Record<number, MenuItem[]>>(() => {
    const t = (key: string, p?: Record<string, number>) => this.i18n.t(key, p);
    const out: Record<number, MenuItem[]> = {};
    for (const a of this.items()) {
      const list: MenuItem[] = [];
      if (a.kind === 'confirm_email' && a.email_draft) list.push({ id: 'saveDraft', label: t('actions.email.save'), disabled: !this.emailDirty(a) || !this.emailValid(a) });
      if (!this.isSetup(a)) list.push({ id: 'retry', label: t('actions.retry') });
      if (this.hasPage(a) && !this.primaryOpensBrowser(a) && !this.ownBrowser(a.kind)) list.push({ id: 'page', label: t('actions.openPage'), href: a.job.apply_url });
      if (this.windowOpenFor(a)) list.push({ id: 'closeBrowser', label: t('actions.browser.close') });
      else if (this.browserKind(a.kind) && !this.primaryOpensBrowser(a) && !this.isSetup(a)) list.push({ id: 'browser', label: t('actions.browser.openBtn'), disabled: this.browser().open });
      for (const n of this.range(a.screenshots)) list.push({ id: `shot${n}`, label: t('actions.viewShot', { n: n + 1 }), href: REMOTE ? undefined : this.shot(a.id, n) });
      if (!this.ownBrowser(a.kind)) list.push({ id: 'byHand', label: t('actions.byHand') });
      list.push({ id: 'closed', label: t('actions.markClosed') });
      list.push({ id: 'skip', label: t('actions.skip'), danger: true });
      out[a.id] = list;
    }
    return out;
  });

  protected more(a: ActionItem, id: string): void {
    if (id.startsWith('shot')) this.openShot(a, Number(id.slice(4))); // the phone: through the tunnel
    else if (id === 'saveDraft') void this.saveDraft(a);
    else if (id === 'retry') void this.send(a, 'retry');
    else if (id === 'browser') void this.openBrowser(a);
    else if (id === 'closeBrowser') void this.closeBrowser(a);
    else if (id === 'byHand') void this.send(a, 'applied_by_hand');
    else if (id === 'closed') void this.send(a, 'closed');
    else if (id === 'skip') void this.send(a, 'skip');
  }

  /** Done in the page: close the window (the profile is busy while it is open), then try the application again. */
  private async doneRetry(a: ActionItem): Promise<void> {
    await this.closeBrowser(a);
    if (!this.errors()[a.id]) await this.send(a, 'retry');
  }

  num = (n: number | null): string => fmtNum(this.loc(), n);
  sourceLabel = (s: string): string => labelOr(this.i18n, 'common.answerSource.', s || 'unknown');
  range = (n: number): number[] => Array.from({ length: n }, (_, i) => i);
  shot = (id: number, n: number): string => `/api/actions/${id}/screenshot/${n}`;

  /** Open the window now (still the tap's gesture), fill it once the image came through the tunnel. */
  private openShot(a: ActionItem, n: number): void {
    const w = window.open('', '_blank');
    void apiSrc(this.shot(a.id, n)).then((src) => (w ? (w.location.href = src) : undefined));
  }
  when = (iso: string): string => new Date(iso).toLocaleString(this.loc());
  sourceClass = (s: string): string => SOURCES[s] ?? 'tier-low';
  val = (e: Event): string => (e.target as HTMLInputElement).value;

  protected proposalOf = (a: ActionItem): string => this.proposalEdits()[a.id] ?? a.proposal?.text ?? '';

  protected editProposal(a: ActionItem, text: string): void {
    this.proposalEdits.update((e) => ({ ...e, [a.id]: text }));
    if (this.proposalSaved() === a.id) this.proposalSaved.set(0);
  }

  /** "I sent it": an unsaved edit is kept first (it is what the user sent). */
  protected async sentProposal(a: ActionItem): Promise<void> {
    await this.saveProposal(a);
    await this.send(a, 'sent');
  }

  /** On leaving the box: the edited text becomes the draft LinKit Fill types into the site. */
  protected async saveProposal(a: ActionItem): Promise<void> {
    const text = this.proposalEdits()[a.id];
    if (text === undefined || text === (a.proposal?.text ?? '')) return;
    this.errors.update(({ [a.id]: _drop, ...rest }) => rest);
    try {
      await this.api.put(`/actions/${a.id}/proposal`, { text });
      this.proposalSaved.set(a.id);
      await this.load();
      this.proposalEdits.update(({ [a.id]: _drop, ...rest }) => rest);
    } catch (e) {
      this.errors.update((m) => ({ ...m, [a.id]: e instanceof Error ? e.message : String(e) }));
    }
  }

  protected async copyProposal(a: ActionItem): Promise<void> {
    try {
      await navigator.clipboard.writeText(this.proposalOf(a));
      this.copied.set(a.id);
      setTimeout(() => this.copied.update((id) => (id === a.id ? 0 : id)), 2000);
    } catch {
      // no clipboard (an insecure page or a refusal): the text stays selectable in the box
    }
  }
  checked = (e: Event): boolean => (e.target as HTMLInputElement).checked;
  /** Which control to draw: radios and yes/no -> radio, dropdowns with options -> select, the rest as typed. */
  widget(q: ActionQuestion): string {
    if (q.kind === 'radio' || q.kind === 'yesno') return 'radio';
    if (q.kind === 'select' || q.kind === 'combobox') return q.options.length ? 'select' : 'text';
    return q.kind === 'textarea' || q.kind === 'multi' || q.kind === 'checkbox' ? q.kind : 'text';
  }
  inputType = (kind: string): string => (['email', 'tel', 'number', 'url', 'date'].includes(kind) ? kind : 'text');
  // 'Yes' / 'No' are the values sent to the server; only their labels are translated.
  choices = (q: ActionQuestion): string[] => (q.options.length ? q.options : q.kind === 'yesno' ? ['Yes', 'No'] : []);
  optLabel = (q: ActionQuestion, o: string): string =>
    q.options.length ? o : o === 'Yes' ? this.i18n.t('common.yes') : o === 'No' ? this.i18n.t('common.no') : o;
  entries = (a: ActionItem) => Object.entries(a.answers).map(([label, v]) => ({ label, ...v }));

  show(v: unknown): string {
    if (typeof v === 'boolean') return this.i18n.t(v ? 'common.yes' : 'common.no');
    if (Array.isArray(v)) return v.join(', ');
    return v == null ? '' : String(v);
  }

  text(k: string | number, label: string): string {
    const v = this.draft()[k]?.[label];
    return typeof v === 'string' ? v : '';
  }

  set(k: string | number, label: string, value: AnswerValue): void {
    this.draft.update((d) => ({ ...d, [k]: { ...d[k], [label]: value } }));
  }

  setBool(k: string | number, label: string, v: string): void {
    this.draft.update((d) => {
      const { [label]: _drop, ...rest } = d[k] ?? {};
      return { ...d, [k]: v ? { ...rest, [label]: v === 'yes' } : rest };
    });
  }

  isOn(k: string | number, label: string, option: string): boolean {
    const v = this.draft()[k]?.[label];
    return Array.isArray(v) && v.includes(option);
  }

  toggle(k: string | number, label: string, option: string): void {
    const v = this.draft()[k]?.[label];
    const cur = Array.isArray(v) ? v : [];
    this.set(k, label, cur.includes(option) ? cur.filter((x) => x !== option) : [...cur, option]);
  }

  /** Open or close the app's Chrome window for this item; server errors (409, 503) are shown as they come. */
  async toggleBrowser(a: ActionItem, open: boolean): Promise<void> {
    this.browserBusy.set(true);
    this.errors.update(({ [a.id]: _drop, ...rest }) => rest);
    try {
      if (open) await this.api.post(`/actions/${a.id}/browser`);
      else await this.api.delete(`/actions/${a.id}/browser`);
    } catch (e) {
      this.errors.update((m) => ({ ...m, [a.id]: e instanceof Error ? e.message : String(e) }));
    } finally {
      this.browserBusy.set(false);
      await this.load();
    }
  }
  openBrowser = (a: ActionItem): Promise<void> => this.toggleBrowser(a, true);
  closeBrowser = (a: ActionItem): Promise<void> => this.toggleBrowser(a, false);

  /** `extra`: profile answers to keep for good ("Always"), added to what the user ticked on the card. */
  async send(a: ActionItem, decision: ActionDecision, extra: Remember = {}): Promise<void> {
    this.busy.set(true);
    this.errors.update(({ [a.id]: _drop, ...rest }) => rest);
    try {
      const answers = decision === 'answer' ? (this.draft()[a.id] ?? {}) : {};
      const remember = decision === 'answer' ? { ...this.keepRemember(a.id, a.questions), ...extra } : {};
      await this.api.post(`/actions/${a.id}`, { decision, answers, ...(Object.keys(remember).length ? { remember } : {}) });
      this.draft.update(({ [a.id]: _drop, ...rest }) => rest);
      // bumping `changed` reloads this list; the shell refresh keeps the nav badge, the tab counts and Home in step
      this.live.changed.update((n) => n + 1);
      void this.shell.refresh();
    } catch (e) {
      this.errors.update((m) => ({ ...m, [a.id]: e instanceof Error ? e.message : String(e) }));
    } finally {
      this.busy.set(false);
    }
  }
}
