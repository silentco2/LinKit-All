import { Component, computed, effect, inject, signal } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { ActivatedRoute, Router } from '@angular/router';
import { TabItem, Tabs } from '../components/tabs';
import { TPipe } from '../i18n';
import { Shell } from '../shell';
import { ActionsPage } from './actions';
import { ReviewPage } from './review';

type Tab = 'approve' | 'finish' | 'proposals';
const TABS: Tab[] = ['approve', 'finish', 'proposals'];

/** Needs you: jobs waiting for a yes or no (old Review) and applications that stopped on something (old Action Center). */
@Component({
  selector: 'app-needs-you',
  imports: [Tabs, TPipe, ReviewPage, ActionsPage],
  template: `
    <h1>{{ 'needs.title' | t }}</h1>
    @if (active(); as tab) {
      <div class="mt-5">
        <app-tabs [tabs]="tabs()" [active]="tab" prefix="needs" label="needs.tabs" (pick)="pick($event)" />
      </div>
      <div class="folder" role="tabpanel" tabindex="0" [id]="'needs-panel-' + tab" [attr.aria-labelledby]="'needs-tab-' + tab">
        @if (tab === 'approve') { <app-review /> } @else { <app-actions [view]="tab === 'proposals' ? 'proposals' : 'finish'" /> }
      </div>
    }
  `,
})
export class NeedsYouPage {
  private readonly shell = inject(Shell);
  private readonly router = inject(Router);
  private readonly params = toSignal(inject(ActivatedRoute).queryParamMap);
  /** Without `?tab=`, open the tab that has something, finish first; decided once so the page does not jump while you work. */
  private readonly first = signal<Tab | null>(null);

  protected readonly tabs = computed<TabItem[]>(() => {
    return [
      { id: 'approve', label: 'needs.tab.approve', count: this.shell.reviewCount() },
      { id: 'finish', label: 'needs.tab.finish', count: this.shell.finishCount() },
      // gig drafts (CLAUDE.md §5.7): only once Gigs is on or a draft waits
      ...(this.shell.status()?.gigs_on || this.shell.proposalCount() ? [{ id: 'proposals', label: 'needs.tab.proposals', count: this.shell.proposalCount() }] : []),
    ];
  });
  protected readonly active = computed<Tab | null>(() => {
    const asked = this.params()?.get('tab');
    return TABS.includes(asked as Tab) ? (asked as Tab) : this.first();
  });

  constructor() {
    effect(() => {
      const s = this.shell.status();
      if (!s || this.first()) return;
      const gigs = this.shell.workspace() === 'gigs';
      if (gigs && this.shell.proposalCount() > 0) this.first.set('proposals');
      else this.first.set(this.shell.finishCount() > 0 || !this.shell.reviewCount() ? 'finish' : 'approve');
    });
  }

  protected pick(tab: string): void {
    void this.router.navigate([], { queryParams: { tab }, queryParamsHandling: 'merge', replaceUrl: true });
  }
}
