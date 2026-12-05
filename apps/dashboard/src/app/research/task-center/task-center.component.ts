import { ChangeDetectionStrategy, Component, DestroyRef, computed, inject, signal } from '@angular/core';
import { HttpErrorResponse } from '@angular/common/http';
import { DatePipe } from '@angular/common';
import { ActivatedRoute, ParamMap, RouterLink } from '@angular/router';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { combineLatest, Subscription } from 'rxjs';
import {
  AgentResearchService, AgentRunEventV1, ExperienceService, InvestmentTaskActionV1, InvestmentTaskContextV1,
  InvestmentTaskPageV1, InvestmentTaskViewV1,
} from '../../api/generated/control-api';

const STATES: Readonly<Record<string, string>> = {
  CREATED: 'Angelegt', QUEUED: 'Eingeplant', RUNNING: 'In Bearbeitung',
  WAITING_FOR_INPUT: 'Rückfrage offen', WAITING_FOR_PROCESSING_DECISION: 'Daten- oder Kostenentscheidung offen',
  WAITING_FOR_APPROVAL: 'Experimentfreigabe offen', WAITING_FOR_BATCH: 'Experiment wird abgewartet',
  COMPLETED: 'Abgeschlossen', BLOCKED: 'Blockiert', FAILED: 'Fehlgeschlagen', CANCELLED: 'Abgebrochen',
  TIMED_OUT: 'Frist überschritten', BUDGET_EXHAUSTED: 'Budget ausgeschöpft',
};
const CONTEXTS: Record<InvestmentTaskContextV1, string> = {
  RESEARCH: 'Research', DEMO: 'Gewähltes Demo-Portfolio', FAKE: 'Übungsportfolio', ALPACA_PAPER: 'Alpaca Paper',
};
const NAMESPACES: Record<InvestmentTaskContextV1, string> = {
  RESEARCH: 'research', DEMO: 'demo', FAKE: 'fake', ALPACA_PAPER: 'alpaca-paper',
};
const DECISIONS = new Set(['WAITING_FOR_INPUT', 'WAITING_FOR_PROCESSING_DECISION', 'WAITING_FOR_APPROVAL']);
const ACTIVE = new Set(['CREATED', 'QUEUED', 'RUNNING', 'WAITING_FOR_BATCH']);
const timestamp = (value: unknown) => typeof value === 'string' && value.endsWith('Z') && Number.isFinite(Date.parse(value));
const nonnegative = (value: unknown) => value === null || (typeof value === 'string' && /^[0-9]+(?:\.[0-9]+)?$/.test(value));
const REASONS: Readonly<Record<string, string>> = {
  BUDGET_EXHAUSTED: 'Das verfügbare Budget ist ausgeschöpft.',
  PROVIDER_UNAVAILABLE: 'Der Modellanbieter steht für diesen Auftrag derzeit nicht zur Verfügung.',
  CAPABILITY_UNAVAILABLE: 'Die benötigte Fähigkeit oder der gespeicherte Zustand konnte nicht bestätigt werden.',
  PROCESSING_GRANT_REQUIRED: 'Prüfen Sie die konkrete Daten- und Kostenentscheidung im Research-Dialog.',
  APPROVAL_REQUIRED: 'Prüfen Sie die konkrete Experimentfreigabe.',
  DEADLINE_EXCEEDED: 'Die gespeicherte Frist ist überschritten.',
  PROVIDER_OUTCOME_UNKNOWN: 'Der Ausgang des externen Versands ist ungeklärt.',
  CANCELLED_BY_OPERATOR: 'Der Abbruch wurde bestätigt.',
};
const ID = /^[A-Za-z0-9._:-]{1,128}$/;
const VERSION = (value: unknown): value is number => Number.isSafeInteger(value) && Number(value) > 0;
type Context = { context: InvestmentTaskContextV1; demoRunId?: string };
type Selection = { id: string | null; context: Context | null };
type Cancel = { id: string; version: number; key: string };

function exactQuery(query: ParamMap): Context | null | undefined {
  if (query.keys.some(key => !['context', 'demoRunId'].includes(key) || query.getAll(key).length !== 1)) return;
  const context = query.get('context');
  const demo = query.get('demoRunId');
  if (context === null && demo === null) return null;
  if (context === null || !Object.hasOwn(CONTEXTS, context) || (context === 'DEMO') !== (demo !== null)) return;
  if (demo !== null && !ID.test(demo)) return;
  return { context: context as InvestmentTaskContextV1, ...(demo === null ? {} : { demoRunId: demo }) };
}

function sameContext(actual: InvestmentTaskViewV1['contextReference'], required: Context | null): boolean {
  if (!actual || !Object.hasOwn(CONTEXTS, actual.context)) return false;
  const demo = 'demoRunId' in actual ? actual.demoRunId : undefined;
  if (actual.namespace !== NAMESPACES[actual.context] ||
      (actual.context === 'DEMO' ? (typeof demo !== 'string' || !ID.test(demo)) : demo !== undefined)) return false;
  return !required || (required.context === actual.context && required.demoRunId === demo);
}

@Component({
  selector: 'atl-task-center', imports: [DatePipe, RouterLink, MatButtonModule, MatCardModule],
  templateUrl: './task-center.component.html', styleUrl: './task-center.component.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class TaskCenterComponent {
  private readonly route = inject(ActivatedRoute);
  private readonly api = inject(ExperienceService);
  private readonly agent = inject(AgentResearchService);
  private readonly destroy = inject(DestroyRef);
  private read?: Subscription;
  private preferences?: Subscription;
  private auditRead?: Subscription;
  private write?: Subscription;
  private selection?: Selection;

  readonly detail = signal<InvestmentTaskViewV1 | null>(null);
  readonly page = signal<InvestmentTaskPageV1 | null>(null);
  readonly listing = signal(true);
  readonly source = signal<Context>({ context: 'RESEARCH' });
  readonly demoSource = signal<Context | null>(null);
  readonly filter = signal<'all' | 'decision' | 'active' | 'finished'>('all');
  readonly loading = signal(false);
  readonly error = signal<string | null>(null);
  readonly actionError = signal<string | null>(null);
  readonly cancelIntent = signal<Cancel | null>(null);
  readonly cancelling = signal(false);
  readonly ambiguous = signal(false);
  readonly audit = signal<{ items: AgentRunEventV1[]; cursor: string | null } | null>(null);
  readonly auditLoading = signal(false);
  readonly auditError = signal<string | null>(null);
  readonly contexts = CONTEXTS;
  readonly reasons = REASONS;
  readonly visible = computed(() => {
    const filter = this.filter();
    const rank = (state: string) => DECISIONS.has(state) ? 0 : ACTIVE.has(state) ? 1 : 2;
    const group = { all: -1, decision: 0, active: 1, finished: 2 }[filter];
    return (this.page()?.items ?? []).filter(task => group < 0 || rank(task.rawState) === group)
      .sort((left, right) => rank(left.rawState) - rank(right.rawState));
  });
  readonly actions = computed(() => {
    const task = this.detail();
    if (!task || !this.valid(task, null) || task.capabilityAvailability !== 'AVAILABLE' ||
        !Object.hasOwn(STATES, task.rawState) || !Array.isArray(task.taskActions)) return [];
    return task.taskActions.filter(item => item && typeof item.id === 'string' && ID.test(item.id));
  });

  constructor() {
    const navigation = combineLatest([this.route.paramMap, this.route.queryParamMap]).subscribe(([params, query]) => {
      this.read?.unsubscribe();
      this.preferences?.unsubscribe();
      this.resetAudit();
      this.write?.unsubscribe();
      this.cancelIntent.set(null);
      this.cancelling.set(false);
      this.ambiguous.set(false);
      this.actionError.set(null);
      this.page.set(null);
      this.detail.set(null);
      this.selection = undefined;
      this.demoSource.set(null);
      this.filter.set('all');
      const id = params.get('taskId');
      this.listing.set(id === null);
      const context = exactQuery(query);
      if (context === undefined || (id && !ID.test(id))) {
        this.loading.set(false);
        this.error.set('Der Link enthält keine eindeutige Auftrags- oder Quellenbindung.');
        return;
      }
      this.selection = { id, context };
      this.source.set(context ?? { context: 'RESEARCH' });
      if (id === null) this.findDemo(context);
      this.reload();
    });
    this.destroy.onDestroy(() => {
      navigation.unsubscribe();
      this.read?.unsubscribe();
      this.preferences?.unsubscribe();
      this.auditRead?.unsubscribe();
      this.write?.unsubscribe();
    });
  }

  reload(cursor?: string): void {
    const selected = this.selection;
    if (!selected || this.cancelling()) return;
    this.read?.unsubscribe();
    this.resetAudit();
    const prior = cursor ? this.page() : null;
    this.page.set(null);
    this.detail.set(null);
    this.loading.set(true);
    this.error.set(null);
    const context = selected.context ?? { context: 'RESEARCH' };
    if (selected.id) {
      this.read = this.api.getInvestmentTask(selected.id, selected.context?.context, selected.context?.demoRunId)
        .subscribe({ next: item => {
          this.loading.set(false);
          if (!this.valid(item, selected.context) || item.taskId !== selected.id) {
            this.error.set('Die bestätigte Auftragsbindung stimmt nicht überein.');
            return;
          }
          this.detail.set(item);
          const target = item.contextReference!;
          this.source.set({ context: target.context, ...('demoRunId' in target ? { demoRunId: target.demoRunId } : {}) });
        }, error: e => this.failed(e) });
      return;
    }
    this.read = this.api.listInvestmentTasks(context.context, context.demoRunId, 20, cursor)
      .subscribe({ next: page => {
        this.loading.set(false);
        if (page?.schemaVersion !== '1' || !timestamp(page.observedAt) || !sameContext(page.contextReference, context) ||
            (prior && prior.snapshotId !== page.snapshotId) || !Array.isArray(page.items) ||
            page.items.some(item => !this.valid(item, context))) {
          this.error.set('Der bestätigte Listenstand hat sich geändert. Bitte neu laden.');
          return;
        }
        this.page.set({ ...page, items: [...(prior?.items ?? []), ...page.items] });
      }, error: e => this.failed(e) });
  }

  status(task: InvestmentTaskViewV1): string {
    return Object.hasOwn(STATES, task.displayState) ? STATES[task.displayState] : 'Status nicht bestätigt';
  }

  openLabel(task: InvestmentTaskViewV1): string {
    if (DECISIONS.has(task.rawState)) return 'Offene Entscheidung ansehen';
    if (task.resultAvailability === 'AVAILABLE') return 'Auftrag und Ergebnis ansehen';
    return 'Auftrag ansehen';
  }

  link(item: InvestmentTaskActionV1): { path: string; query: Record<string, string | number> } | null {
    const task = this.detail();
    if (!task || !ID.test(item.id)) return null;
    switch (item.action) {
      case 'OPEN_ANALYSIS':
        if (task.sourceType !== 'PORTFOLIO_ANALYSIS' || item.id !== task.sourceId || item.version !== task.sourceVersion) return null;
        const snapshot = task.sourceReferences?.find(reference => reference.kind === 'SNAPSHOT' &&
          ID.test(reference.id) && VERSION(reference.version));
        return snapshot && VERSION(snapshot.version) ? { path: '/portfolio/insights', query: {
          ...this.source(), analysisId: item.id, snapshotId: snapshot.id, snapshotVersion: snapshot.version,
        } } : null;
      case 'OPEN_DIALOGUE':
        return item.relatedId && ID.test(item.relatedId) && VERSION(item.version) && task.runId && VERSION(task.statusVersion)
          ? { path: '/operations', query: { researchIdea: item.relatedId, researchDialogue: item.id,
              researchDialogueVersion: item.version, taskRun: task.runId, taskRunVersion: task.statusVersion } } : null;
      case 'OPEN_APPROVAL':
        return task.runId && VERSION(item.version) && VERSION(task.statusVersion)
          ? { path: '/operations', query: { researchApproval: item.id, researchApprovalVersion: item.version,
              taskRun: task.runId, taskRunVersion: task.statusVersion } } : null;
      case 'OPEN_BATCH':
        return { path: '/operations', query: { quantBatch: item.id } };
      case 'OPEN_REPORT':
        return VERSION(item.version) ? { path: '/operations', query: { researchReport: item.id, researchReportVersion: item.version } } : null;
      default: return null;
    }
  }

  beginCancel(item: InvestmentTaskActionV1): void {
    const task = this.detail();
    if (this.cancelIntent() || item.action !== 'CANCEL_RUN' || task?.runId !== item.id ||
        !VERSION(item.version) || item.version !== task.statusVersion) return;
    this.actionError.set(null);
    this.cancelIntent.set({ id: item.id, version: item.version, key: crypto.randomUUID() });
  }

  dismissCancel(): void {
    if (this.cancelling() || this.ambiguous()) return;
    this.cancelIntent.set(null);
  }

  confirmCancel(): void {
    const command = this.cancelIntent();
    if (!command || this.cancelling()) return;
    this.cancelling.set(true);
    this.actionError.set(null);
    this.write = this.agent.cancelAgentRun(command.id, command.key, { expectedVersion: command.version })
      .subscribe({ next: response => {
        this.cancelling.set(false);
        if (response?.runId !== command.id || response.state !== 'CANCELLED' ||
            !VERSION(response.runVersion) || response.runVersion <= command.version) {
          this.uncertainCancel();
          return;
        }
        this.cancelIntent.set(null);
        this.ambiguous.set(false);
        this.reload();
      }, error: (error: HttpErrorResponse) => {
        this.cancelling.set(false);
        if (error.status === 0 || error.status >= 500) { this.uncertainCancel(); return; }
        this.cancelIntent.set(null);
        this.ambiguous.set(false);
        this.detail.set(null);
        this.failed(error);
      } });
  }

  readAudit(cursor?: string): void {
    const task = this.detail();
    if (!task?.runId || !VERSION(task.statusVersion) || this.auditLoading()) return;
    const previous = cursor ? this.audit()?.items ?? [] : [];
    const version = task.statusVersion;
    this.auditError.set(null);
    this.auditLoading.set(true);
    this.auditRead = this.agent.listAgentRunEvents(task.runId, cursor, 20).subscribe({
      next: page => {
        this.auditLoading.set(false);
        if (!Array.isArray(page?.items) || page.items.some(event => event.runId !== task.runId ||
            !VERSION(event.runVersion) || event.runVersion > version || !timestamp(event.occurredAt))) {
          this.audit.set(null);
          this.auditError.set('Die Prüfhistorie hat einen neueren Stand. Lesen Sie den Auftrag erneut.');
          return;
        }
        this.audit.set({ items: [...previous, ...page.items], cursor: page.nextCursor ?? null });
      },
      error: (error: HttpErrorResponse) => {
        this.auditLoading.set(false);
        this.audit.set(null);
        if (error.status === 401) { this.detail.set(null); this.failed(error); return; }
        this.auditError.set('Die Prüfhistorie ist derzeit nicht verfügbar.');
      },
    });
  }

  private valid(item: InvestmentTaskViewV1, context: Context | null): boolean {
    return item?.schemaVersion === '1' && typeof item.title === 'string' && typeof item.taskId === 'string' && ID.test(item.taskId) &&
      item.taskId === item.sourceId && VERSION(item.statusVersion) && item.statusVersion === item.sourceVersion &&
      (item.intentVersion === undefined || VERSION(item.intentVersion)) &&
      timestamp(item.createdAt) && timestamp(item.updatedAt) && timestamp(item.observedAt) &&
      (item.deadlineAt === null || timestamp(item.deadlineAt)) && Array.isArray(item.reasonCodes) &&
      item.displayState === item.rawState && item.boundedProgress && Number.isSafeInteger(item.boundedProgress.completed) &&
      item.budgetSummary?.currency === 'USD' && nonnegative(item.budgetSummary.reserved) && nonnegative(item.budgetSummary.settled) &&
      sameContext(item.contextReference, context) && (item.sourceType === 'RUN' ?
        item.runId === item.taskId && item.contextReference?.context === 'RESEARCH' :
        item.sourceType === 'PORTFOLIO_ANALYSIS' && item.runId === null && item.contextReference?.context !== 'RESEARCH');
  }

  private findDemo(selected: Context | null): void {
    if (selected?.context === 'DEMO') { this.demoSource.set(selected); return; }
    this.preferences = this.api.getInvestmentPreferences('body', false, { transferCache: false }).subscribe({
      next: value => {
        const reference = value?.contextReference;
        if (value?.schemaVersion === '1' && reference?.context === 'DEMO' && sameContext(reference, null)) {
          this.demoSource.set({ context: 'DEMO', demoRunId: reference.demoRunId });
        }
      },
      error: () => this.demoSource.set(null),
    });
  }

  private resetAudit(): void {
    this.auditRead?.unsubscribe();
    this.audit.set(null);
    this.auditLoading.set(false);
    this.auditError.set(null);
  }

  private failed(error: HttpErrorResponse): void {
    this.loading.set(false);
    if (error.status === 401) this.demoSource.set(null);
    this.error.set(({ 401: 'Die lokale Sitzung fehlt oder ist abgelaufen. Aktivieren Sie sie unter „Daten und Betrieb“.',
      403: 'Die Auftragsquelle ist für diese Sitzung nicht zugänglich.', 404: 'Der Auftrag ist in dieser Quelle nicht verfügbar.',
      409: 'Der bestätigte Stand hat sich geändert. Laden Sie den Auftrag oder die Liste neu.',
      0: 'Die lokale Verbindung ist unterbrochen.',
    } as Record<number, string>)[error.status] ?? 'Die Aufgabenquelle ist derzeit nicht verfügbar.');
  }

  private uncertainCancel(): void {
    this.ambiguous.set(true);
    this.actionError.set('Die Bestätigung fehlt. Sie können denselben Abbruch mit derselben Bindung erneut prüfen.');
  }
}
