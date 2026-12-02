import { Component } from '@angular/core';
import { TPipe } from '../i18n';
import { SearchesCard } from './live';

/** The Schedule tab on a phone: when searches run by themselves, and a run of chosen steps. */
@Component({
  selector: 'app-schedule',
  imports: [SearchesCard, TPipe],
  template: `
    <h1>{{ 'shell.nav.schedule' | t }}</h1>
    <div class="mt-6 max-w-3xl"><app-searches /></div>
  `,
})
export class SchedulePage {}
