import { Component, inject } from '@angular/core';
import { TagInput } from '../../components/tag-input';
import { TPipe } from '../../i18n';
import { GigPlatform } from '../../types';
import { Field } from './saved';
import { SettingsStore } from './store';

/** The gig sites LinKit searches (sources/gigs). Upwork needs sign-in: it is never searched; gigs come from pages you save. */
const PLATFORMS: GigPlatform[] = ['mostaql', 'khamsat', 'freelancer', 'ureed', 'bahr'];

/** Settings > Gigs: which sites, what gigs to skip, and the rate proposals bid with. Everything saves as you edit. */
@Component({
  selector: 'app-settings-gigs',
  imports: [Field, TagInput, TPipe],
  template: `
    <div class="space-y-6">
      <section class="card space-y-4">
        <h2>{{ 'settings.gigs.sites' | t }}</h2>
        <p class="hint !mt-0">{{ 'settings.gigs.sitesHint' | t }}</p>
        <app-field key="gig_search.platforms" [label]="'settings.gigs.platforms' | t">
          <div class="flex flex-wrap gap-x-6 gap-y-2" role="group" [attr.aria-label]="'settings.gigs.platforms' | t">
            @for (p of platforms; track p) {
              <label class="flex min-h-10 items-center gap-2 text-sm">
                <input type="checkbox" [checked]="gs().platforms.includes(p)" (change)="toggle('gig_search.platforms', p, checked($event))"> {{ 'settings.gigs.site.' + p | t }}
              </label>
            }
          </div>
        </app-field>
        <p class="hint !mt-0">{{ 'settings.gigs.upwork' | t }}</p>
        <app-field key="gig_search.skills" for="gig-skills" [label]="'settings.gigs.skills' | t" [hint]="'settings.gigs.skillsHint' | t">
          <app-tag-input inputId="gig-skills" [values]="gs().skills" (changed)="store.update('gig_search.skills', $event)" />
        </app-field>
      </section>

      <section class="card space-y-4">
        <h2>{{ 'settings.gigs.which' | t }}</h2>
        <app-field key="gig_search.pay" [label]="'settings.gigs.pay' | t">
          <div class="flex flex-wrap gap-x-6 gap-y-2" role="group" [attr.aria-label]="'settings.gigs.pay' | t">
            @for (p of pays; track p) {
              <label class="flex min-h-10 items-center gap-2 text-sm">
                <input type="checkbox" [checked]="gs().pay.includes(p)" (change)="toggle('gig_search.pay', p, checked($event))"> {{ 'settings.gigs.pay.' + p | t }}
              </label>
            }
          </div>
        </app-field>
        <app-field key="gig_search.languages" [label]="'settings.gigs.languages' | t">
          <div class="flex flex-wrap gap-x-6 gap-y-2" role="group" [attr.aria-label]="'settings.gigs.languages' | t">
            @for (l of langs; track l) {
              <label class="flex min-h-10 items-center gap-2 text-sm">
                <input type="checkbox" [checked]="gs().languages.includes(l)" (change)="toggle('gig_search.languages', l, checked($event))"> {{ 'settings.gigs.lang.' + l | t }}
              </label>
            }
          </div>
        </app-field>
        <div class="grid gap-4 sm:grid-cols-2">
          <app-field key="gig_search.min_fixed_usd" for="gig-fixed" [label]="'settings.gigs.minFixed' | t" [hint]="'settings.gigs.zeroAny' | t">
            <input id="gig-fixed" type="number" min="0" step="10" dir="ltr" class="input !w-32" [value]="gs().min_fixed_usd" (change)="setInt('gig_search.min_fixed_usd', $event)">
          </app-field>
          <app-field key="gig_search.min_hourly_usd" for="gig-hourly" [label]="'settings.gigs.minHourly' | t" [hint]="'settings.gigs.zeroAny' | t">
            <input id="gig-hourly" type="number" min="0" step="1" dir="ltr" class="input !w-32" [value]="gs().min_hourly_usd" (change)="setInt('gig_search.min_hourly_usd', $event)">
          </app-field>
          <app-field key="gig_search.max_proposals" for="gig-bids" [label]="'settings.gigs.maxBids' | t" [hint]="'settings.gigs.zeroAny' | t">
            <input id="gig-bids" type="number" min="0" step="1" dir="ltr" class="input !w-32" [value]="gs().max_proposals" (change)="setInt('gig_search.max_proposals', $event)">
          </app-field>
          <app-field key="gig_search.daily_drafts" for="gig-drafts" [label]="'settings.gigs.dailyDrafts' | t" [hint]="'settings.gigs.dailyDraftsHint' | t">
            <input id="gig-drafts" type="number" min="0" step="1" dir="ltr" class="input !w-32" [value]="gs().daily_drafts" (change)="setInt('gig_search.daily_drafts', $event)">
          </app-field>
        </div>
        <app-field key="gig_search.block_client_countries" for="gig-block" [label]="'settings.gigs.blockCountries' | t">
          <app-tag-input inputId="gig-block" [values]="gs().block_client_countries" (changed)="store.update('gig_search.block_client_countries', $event)" />
        </app-field>
      </section>

      <section class="card space-y-4">
        <h2>{{ 'settings.gigs.rate' | t }}</h2>
        <p class="hint !mt-0">{{ 'settings.gigs.rateHint' | t }}</p>
        <div class="grid gap-4 sm:grid-cols-2">
          <app-field key="answers.gig_hourly_rate" for="gig-rate" [label]="'settings.gigs.rateLabel' | t">
            <input id="gig-rate" type="number" min="0" step="1" dir="ltr" class="input !w-32" [value]="store.answers.gig_hourly_rate ?? ''" (change)="setRate($event)">
          </app-field>
          <app-field key="answers.gig_rate_currency" for="gig-cur" [label]="'setup.filters.currency' | t">
            <input id="gig-cur" maxlength="3" dir="ltr" class="input !w-24 uppercase" [value]="store.answers.gig_rate_currency" (change)="store.update('answers.gig_rate_currency', val($event).trim().toUpperCase())">
          </app-field>
        </div>
      </section>
    </div>
  `,
})
export class GigsSection {
  protected readonly store = inject(SettingsStore);
  protected readonly platforms = PLATFORMS;
  protected readonly pays = ['fixed', 'hourly'] as const;
  protected readonly langs = ['en', 'ar'] as const;
  protected readonly gs = () => this.store.cfg.gig_search;

  protected checked = (e: Event): boolean => (e.target as HTMLInputElement).checked;
  protected val = (e: Event): string => (e.target as HTMLInputElement).value;

  /** Add or drop one value of a list setting. */
  protected toggle(key: string, value: string, on: boolean): void {
    const now: string[] = this.store.get(key);
    this.store.update(key, on ? [...new Set([...now, value])] : now.filter((v) => v !== value));
  }

  /** An empty or bad box means 0 (no limit), never a typo saved as a number. */
  protected setInt(key: string, e: Event): void {
    const n = Math.round((e.target as HTMLInputElement).valueAsNumber);
    this.store.update(key, Number.isFinite(n) && n > 0 ? n : 0);
  }

  /** No rate = proposals go without a bid (never a guessed price). */
  protected setRate(e: Event): void {
    const n = (e.target as HTMLInputElement).valueAsNumber;
    this.store.update('answers.gig_hourly_rate', Number.isFinite(n) && n > 0 ? n : null);
  }
}
