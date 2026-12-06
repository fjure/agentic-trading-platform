import { DatePipe } from '@angular/common';
import { ChangeDetectionStrategy, Component, DestroyRef, computed, inject, signal } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { Observable, Subscription } from 'rxjs';
import { ExperienceService, type InvestmentActivityPageV1, type InvestmentTaskPageV1 } from '../api/generated/control-api';
import { InvalidPublicDto, projectInvestmentPortfolio, type PortfolioMetric, type PortfolioView } from '../state/public-dto-schema';
import {
  DIRECT, ERRORS, OPEN_DECISIONS, SCOPES, TASK_LABELS, readFailure, readScope, sameScope,
  savedScope, validId, validUtc, type Failure, type PortfolioContext, type ReadState, type Scope,
} from './cockpit-source';
import { activityPage } from './activity-view';

const RESEARCH: Scope<'RESEARCH'> = { context: 'RESEARCH' };

@Component({
  selector: 'atl-personal-dashboard', imports: [DatePipe, MatButtonModule, MatCardModule, RouterLink],
  templateUrl: './personal-dashboard.component.html', styleUrl: './cockpit.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class PersonalDashboardComponent {
  private readonly route = inject(ActivatedRoute);
  private readonly api = inject(ExperienceService);
  private readonly destroy = inject(DestroyRef);
  private requests = new Subscription();

  readonly source = signal<Scope<PortfolioContext> | null>(null);
  readonly demo = signal<Scope<'DEMO'> | null>(null);
  readonly sessionLost = signal(false);
  readonly invalid = signal(false);
  readonly portfolio = signal<ReadState<PortfolioView>>({ state: 'idle' });
  readonly tasks = signal<ReadState<InvestmentTaskPageV1>>({ state: 'idle' });
  readonly activity = signal<ReadState<InvestmentActivityPageV1>>({ state: 'idle' });
  readonly preferencesError = signal<Failure | null>(null);

  readonly activityScope = computed<Scope>(() => this.source() ?? RESEARCH);
  readonly activityPartial = computed(() => {
    const activity = this.activity();
    return activity.state === 'ready' && (!activity.value.coverage?.length ||
      activity.value.coverage.some(source => source.availability === 'UNAVAILABLE'));
  });
  readonly decisions = computed(() => {
    const tasks = this.tasks();
    return tasks.state === 'ready'
      ? tasks.value.items.filter(task => task.capabilityAvailability === 'AVAILABLE' && OPEN_DECISIONS.has(task.displayState))
      : [];
  });
  readonly primary = computed(() => {
    if (this.sessionLost() || this.invalid()) return null;
    const decision = this.decisions()[0];
    if (decision) return { text: 'Offene Aufgabe ansehen', parts: ['/tasks', decision.taskId], query: RESEARCH };
    const portfolio = this.portfolio();
    if (portfolio.state === 'ready' && ['CURRENT', 'STALE'].includes(portfolio.value.quality)) {
      const { context, demoRunId } = portfolio.value.contextReference;
      return { text: 'Portfolio lokal analysieren', parts: ['/portfolio/insights'],
        query: { context, demoRunId, snapshotId: portfolio.value.snapshotId, snapshotVersion: portfolio.value.snapshotVersion } };
    }
    return { text: 'Research-Frage stellen', parts: ['/operations'], query: { researchCompose: 1 } };
  });
  readonly scopes = SCOPES;
  readonly errors = ERRORS;
  readonly taskLabels = TASK_LABELS;
  readonly portfolioQuality = {
    CURRENT: 'Bestätigter Datenstand', STALE: 'Veralteter Datenstand', UNAVAILABLE: 'Datenbasis nicht verfügbar',
    INCONSISTENT: 'Datenstand nicht konsistent',
  } as const;

  constructor() {
    const navigation = this.route.queryParamMap.subscribe(() => this.reload());
    this.destroy.onDestroy(() => {
      navigation.unsubscribe();
      this.requests.unsubscribe();
    });
  }

  reload(): void {
    this.requests.unsubscribe();
    this.requests = new Subscription();
    const requested = readScope(this.route.snapshot.queryParamMap);
    this.invalid.set(requested === undefined || requested?.context === 'RESEARCH');
    this.sessionLost.set(false);
    this.preferencesError.set(null);
    this.source.set(null);
    this.demo.set(null);
    this.portfolio.set({ state: 'idle' });
    this.tasks.set({ state: 'idle' });
    this.activity.set({ state: 'idle' });
    if (this.invalid()) return;
    const explicit = requested && requested.context !== 'RESEARCH'
      ? { context: requested.context, ...(requested.demoRunId ? { demoRunId: requested.demoRunId } : {}) }
      : null;
    if (explicit && explicit.context !== 'DEMO') this.readFinancial(explicit);
    else this.portfolio.set({ state: 'loading' });

    this.tasks.set({ state: 'loading' });
    this.read(this.api.listInvestmentTasks('RESEARCH', undefined, 5, undefined, 'body', false, DIRECT), page => {
      if (page?.schemaVersion !== '1' || !validUtc(page.observedAt) || !validId(page.snapshotId) ||
          !sameScope(page.contextReference, RESEARCH) || !Array.isArray(page.items) ||
          page.items.some(task => !task || !validId(task.taskId) || task.sourceType !== 'RUN' || task.runId !== task.taskId ||
            task.sourceId !== task.taskId || !sameScope(task.contextReference, RESEARCH) || !validUtc(task.updatedAt) ||
            typeof task.title !== 'string' || !Object.hasOwn(TASK_LABELS, task.displayState) || task.displayState !== task.rawState) ||
          new Set(page.items.map(task => task.taskId)).size !== page.items.length) throw new InvalidPublicDto();
      this.tasks.set({ state: 'ready', value: page });
    }, error => this.tasks.set({ state: 'error', error }));

    this.read(this.api.getInvestmentPreferences('body', false, DIRECT), preferences => {
      const saved = savedScope(preferences);
      if (saved?.context === 'DEMO') this.demo.set({ context: 'DEMO', demoRunId: saved.demoRunId });
      if (explicit && explicit.context !== 'DEMO') return;
      if (explicit?.context === 'DEMO' && (saved?.context !== 'DEMO' || saved.demoRunId !== explicit.demoRunId)) {
        this.preferencesError.set('unavailable');
        this.portfolio.set({ state: 'error', error: 'unavailable' });
        this.readActivity(RESEARCH);
      } else if (explicit || saved) {
        this.readFinancial(explicit ?? saved!);
      } else {
        this.portfolio.set({ state: 'idle' });
        this.readActivity(RESEARCH);
      }
    }, error => {
      this.preferencesError.set(error);
      if (!explicit || explicit.context === 'DEMO') {
        this.portfolio.set({ state: 'error', error });
        this.readActivity(RESEARCH);
      }
    });
  }

  metric(metric: PortfolioMetric): string {
    return metric.value === null ? 'Nicht verfügbar'
      : metric.value + ' USD' + (metric.availability === 'STALE' ? ' · veraltet' : '');
  }

  private readFinancial(scope: Scope<PortfolioContext>): void {
    this.source.set(scope);
    this.portfolio.set({ state: 'loading' });
    this.read(this.api.getInvestmentPortfolio(scope.context, scope.demoRunId, 1, undefined, 'body', false, DIRECT), value => {
      const projected = projectInvestmentPortfolio(value);
      if (!sameScope(projected.contextReference, scope)) throw new InvalidPublicDto();
      this.portfolio.set({ state: 'ready', value: projected });
    }, error => this.portfolio.set({ state: 'error', error }));
    this.readActivity(scope);
  }

  private readActivity(scope: Scope): void {
    this.activity.set({ state: 'loading' });
    this.read(this.api.listInvestmentActivity(scope.context, scope.demoRunId, 3, undefined, undefined, undefined, undefined, 'body', false, DIRECT), page => {
      this.activity.set({ state: 'ready', value: activityPage(page, scope) });
    }, error => this.activity.set({ state: 'error', error }));
  }

  private read<T>(request: Observable<T>, accept: (value: T) => void, reject: (error: Failure) => void): void {
    const requests = this.requests;
    if (requests.closed || this.sessionLost()) return;
    requests.add(request.subscribe({
      next: value => {
        if (requests.closed) return;
        try { accept(value); } catch { reject('unavailable'); }
      },
      error: error => {
        if (requests.closed) return;
        const failure = readFailure(error);
        if (failure === 'session') {
          this.sessionLost.set(true);
          this.source.set(null);
          this.demo.set(null);
          this.portfolio.set({ state: 'idle' });
          this.tasks.set({ state: 'idle' });
          this.activity.set({ state: 'idle' });
          requests.unsubscribe();
        } else reject(failure);
      },
    }));
  }
}
