import { DatePipe } from '@angular/common';
import { ChangeDetectionStrategy, Component, DestroyRef, computed, inject, signal } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { ActivatedRoute, ParamMap, Router, RouterLink } from '@angular/router';
import { Subscription } from 'rxjs';
import { ExperienceService, type InvestmentActivityPageV1, type InvestmentActivityV1 } from '../api/generated/control-api';
import { activityPage, eventLink, EVENT_KINDS, sourceStatus } from './activity-view';
import { DIRECT, ERRORS, SCOPES, readFailure, readScope, savedScope, validUtc, type Failure, type Scope } from './cockpit-source';

const DEFAULT: Scope = { context: 'RESEARCH' };
const EXTRA = ['kind', 'from', 'to'] as const;
type Kind = InvestmentActivityV1.KindEnum;
type Criteria = { scope: Scope; kind?: Kind; from?: string; to?: string };
type Draft = { kind: string; from: string; to: string };

function exactCriteria(params: ParamMap): Criteria | null {
  const scope = readScope(params, EXTRA);
  const kind = params.get('kind');
  const from = params.get('from');
  const to = params.get('to');
  if (scope === undefined || (kind !== null && !Object.hasOwn(EVENT_KINDS, kind)) ||
      (from !== null && !validUtc(from)) || (to !== null && !validUtc(to)) ||
      (from !== null && to !== null && Date.parse(from) >= Date.parse(to))) return null;
  return { scope: scope ?? DEFAULT, kind: kind as Kind | null ?? undefined, from: from ?? undefined, to: to ?? undefined };
}

@Component({
  selector: 'atl-activity-timeline', imports: [DatePipe, MatButtonModule, RouterLink],
  templateUrl: './activity-timeline.component.html', styleUrl: './cockpit.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ActivityTimelineComponent {
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  private readonly api = inject(ExperienceService);
  private readonly destroy = inject(DestroyRef);
  private requests = new Subscription();
  private selection: Criteria | null = null;

  readonly scope = signal<Scope>(DEFAULT);
  readonly demo = signal<Scope<'DEMO'> | null>(null);
  readonly page = signal<InvestmentActivityPageV1 | null>(null);
  readonly loading = signal(false);
  readonly invalid = signal(false);
  readonly missingDemo = signal(false);
  readonly failure = signal<Failure | null>(null);
  readonly continuationFailed = signal(false);
  readonly triedMore = signal(false);
  readonly formError = signal('');
  readonly draft = signal<Draft>({ kind: '', from: '', to: '' });

  readonly scopes = SCOPES;
  readonly kinds = EVENT_KINDS;
  readonly kindChoices = Object.entries(EVENT_KINDS);
  readonly errors = ERRORS;
  readonly status = sourceStatus;
  readonly rows = computed(() => this.page()?.items.map(item => ({ item, target: eventLink(item, this.scope()) })) ?? []);
  readonly absent = computed(() => (this.page()?.coverage ?? []).filter(entry => entry.availability === 'UNAVAILABLE'));

  constructor() {
    const navigation = this.route.queryParamMap.subscribe(query => {
      this.selection = exactCriteria(query);
      this.draft.set({ kind: this.selection?.kind ?? '', from: this.selection?.from ?? '', to: this.selection?.to ?? '' });
      this.reload();
    });
    this.destroy.onDestroy(() => {
      navigation.unsubscribe();
      this.requests.unsubscribe();
    });
  }

  reload(): void {
    this.requests.unsubscribe();
    this.requests = new Subscription();
    this.page.set(null);
    this.demo.set(null);
    this.failure.set(null);
    this.formError.set('');
    this.missingDemo.set(false);
    this.continuationFailed.set(false);
    this.triedMore.set(false);
    this.loading.set(false);
    const selection = this.selection;
    this.invalid.set(!selection);
    if (!selection) return;
    this.scope.set(selection.scope);
    if (selection.scope.context === 'DEMO') this.loading.set(true);
    else this.readPage(selection);
    const current = this.requests;
    current.add(this.api.getInvestmentPreferences('body', false, DIRECT).subscribe({
      next: value => {
        if (current.closed) return;
        const saved = savedScope(value);
        if (saved?.context === 'DEMO') this.demo.set({ context: 'DEMO', demoRunId: saved.demoRunId });
        if (selection.scope.context === 'DEMO') {
          if (saved?.context !== 'DEMO' || saved.demoRunId !== selection.scope.demoRunId) {
            this.loading.set(false);
            this.missingDemo.set(true);
          } else this.readPage(selection);
        }
      },
      error: error => {
        if (current.closed) return;
        const failure = readFailure(error);
        if (failure === 'session') this.clearSession();
        else if (selection.scope.context === 'DEMO') {
          this.loading.set(false);
          this.failure.set(failure);
        }
      },
    }));
  }

  scopeQuery(scope: Scope): Record<string, string | undefined> {
    return { ...scope, kind: this.selection?.kind, from: this.selection?.from, to: this.selection?.to };
  }

  setDraft(field: keyof Draft, value: string): void {
    this.draft.update(current => ({ ...current, [field]: value }));
    this.formError.set('');
  }

  applyFilters(): void {
    const { kind, from, to } = this.draft();
    if ((kind && !Object.hasOwn(EVENT_KINDS, kind)) || (from && !validUtc(from)) ||
        (to && !validUtc(to)) || (from && to && Date.parse(from) >= Date.parse(to))) {
      this.formError.set('Geben Sie gültige UTC-Zeitpunkte ein. Der Beginn muss vor dem Ende liegen.');
      return;
    }
    void this.router.navigate(['/activity'], { queryParams: { ...this.scope(), kind: kind || null, from: from || null, to: to || null } });
  }

  nextPage(): void {
    if (this.loading() || !this.selection || !this.page()?.nextCursor) return;
    this.triedMore.set(true);
    this.readPage(this.selection, this.page() ?? undefined);
  }

  private readPage(selection: Criteria, previous?: InvestmentActivityPageV1): void {
    const current = this.requests;
    if (current.closed) return;
    const { scope, kind, from, to } = selection;
    this.loading.set(true);
    this.failure.set(null);
    this.continuationFailed.set(false);
    current.add(this.api.listInvestmentActivity(
      scope.context, scope.demoRunId, 20, previous?.nextCursor ?? undefined, kind, from, to, 'body', false, DIRECT,
    ).subscribe({
      next: value => {
        if (current.closed) return;
        this.loading.set(false);
        try {
          const page = activityPage(value, scope, kind);
          if (previous && (page.snapshotId !== previous.snapshotId || page.nextCursor === previous.nextCursor ||
              !page.items.length || page.items.some(item => previous.items.some(old => old.activityId === item.activityId)))) {
            this.clearCursor();
            return;
          }
          this.page.set(previous ? { ...page, observedAt: previous.observedAt, items: [...previous.items, ...page.items] } : page);
        } catch {
          if (previous) this.clearCursor();
          else this.failure.set('unavailable');
        }
      },
      error: error => {
        if (current.closed) return;
        const failure = readFailure(error);
        this.loading.set(false);
        if (failure === 'session') this.clearSession();
        else if (previous && failure === 'conflict') this.clearCursor();
        else {
          this.failure.set(failure);
          this.continuationFailed.set(!!previous);
        }
      },
    }));
  }

  private clearCursor(): void {
    this.page.set(null);
    this.failure.set('conflict');
    this.continuationFailed.set(false);
    this.triedMore.set(false);
  }

  private clearSession(): void {
    this.requests.unsubscribe();
    this.page.set(null);
    this.demo.set(null);
    this.loading.set(false);
    this.triedMore.set(false);
    this.continuationFailed.set(false);
    this.failure.set('session');
  }
}
