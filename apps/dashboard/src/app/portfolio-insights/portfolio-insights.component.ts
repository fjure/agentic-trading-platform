import { NgTemplateOutlet } from '@angular/common';
import { ChangeDetectionStrategy, Component, DestroyRef, OnInit, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatCheckboxModule } from '@angular/material/checkbox';
import { ActivatedRoute, ParamMap, Router, RouterLink } from '@angular/router';
import { Observable, Subscription, map } from 'rxjs';
import { ExperienceService } from '../api/generated/control-api/api/experience.service';
import { InvestmentContextV1 as Context } from '../api/generated/control-api/model/investmentContextV1';
import type { InvestmentContextReferenceV1 as Source } from '../api/generated/control-api/model/investmentContextReferenceV1';
import type { InvestmentReasonCodeV1 as Reason } from '../api/generated/control-api/model/investmentReasonCodeV1';
import {
  InsightsView, InvalidPublicDto, PortfolioAnalysis, PortfolioMetric,
  projectInvestmentInsights, projectPortfolioAnalysis,
} from '../state/public-dto-schema';
import { httpStatus } from '../state/supervisor-api';
import { PortfolioExplanationComponent } from './portfolio-explanation.component';

const ID = /^(?!\.{1,2}$)[A-Za-z0-9._:-]{1,128}$/;
const NAMESPACES = { FAKE: 'fake', DEMO: 'demo', ALPACA_PAPER: 'alpaca-paper' } as const;
const QUERY_KEYS = ['context', 'demoRunId', 'snapshotId', 'snapshotVersion', 'analysisId'] as const;
const DIRECT = { transferCache: false };
type Snapshot = { contextReference: Source; snapshotId: string; snapshotVersion: number };
type Selection = { snapshot?: Snapshot; analysisId?: string };
type Failure = 'invalid-link' | 'unavailable' | 'unauthorized' | 'offline' | 'conflict';

function readSelection(params: ParamMap): Selection | null {
  if (QUERY_KEYS.some(key => params.getAll(key).length > 1) ||
      params.keys.some(key => !QUERY_KEYS.some(allowed => allowed === key))) return null;
  const context = params.get('context') as Context | null;
  const demoRunId = params.get('demoRunId');
  const snapshotId = params.get('snapshotId');
  const version = params.get('snapshotVersion');
  const analysisId = params.get('analysisId');
  if (analysisId !== null && !ID.test(analysisId)) return null;
  if (context === null && demoRunId === null && snapshotId === null && version === null) {
    return { analysisId: analysisId ?? undefined };
  }
  const snapshotVersion = Number(version);
  if (!context || !Object.values(Context).includes(context) || !snapshotId || !ID.test(snapshotId) ||
      !version || !/^[1-9]\d*$/.test(version) || !Number.isSafeInteger(snapshotVersion) ||
      (context === Context.Demo ? !demoRunId || !ID.test(demoRunId) : demoRunId !== null)) return null;
  const contextReference = {
    context, namespace: NAMESPACES[context], ...(demoRunId === null ? {} : { demoRunId }),
  };
  return { analysisId: analysisId ?? undefined, snapshot: { contextReference, snapshotId, snapshotVersion } };
}

function checkBinding(value: Snapshot, expected?: Snapshot): void {
  const { context, namespace, demoRunId } = value.contextReference;
  if (namespace !== NAMESPACES[context] || (context === Context.Demo) !== (demoRunId !== undefined)) {
    throw new InvalidPublicDto();
  }
  if (expected && (value.snapshotId !== expected.snapshotId || value.snapshotVersion !== expected.snapshotVersion ||
      context !== expected.contextReference.context || demoRunId !== expected.contextReference.demoRunId)) {
    throw new InvalidPublicDto();
  }
}

@Component({
  selector: 'atl-portfolio-insights',
  imports: [MatButtonModule, MatCheckboxModule, NgTemplateOutlet, RouterLink, PortfolioExplanationComponent],
  templateUrl: './portfolio-insights.component.html',
  styleUrl: './portfolio-insights.component.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class PortfolioInsightsComponent implements OnInit {
  private readonly api = inject(ExperienceService);
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  private readonly destroy = inject(DestroyRef);
  private active?: Subscription;
  private selection: Selection | null = null;
  private saveKey: string | null = null;

  readonly view = signal<InsightsView | PortfolioAnalysis | null>(null);
  readonly analysis = signal<PortfolioAnalysis | null>(null);
  readonly selectedSource = signal<Source | null>(null);
  readonly pending = signal<'read' | 'save' | null>(null);
  readonly failure = signal<Failure | null>(null);
  readonly saveFailure = signal<Failure | null>(null);
  readonly confirmed = signal(false);
  readonly availability = { AVAILABLE: 'Verfügbar', STALE: 'Veraltet', UNAVAILABLE: 'Nicht verfügbar' };
  readonly sources: Record<Context, string> = {
    FAKE: 'Fake-Ledger', DEMO: 'Gespeicherte Demo', ALPACA_PAPER: 'Alpaca Paper',
  };
  readonly failureMessages: Record<Failure, string> = {
    'invalid-link': 'Der Link enthält keine gültige Quellen- und Versionsbindung.',
    unavailable: 'Die Analyse oder ihre Quelle konnte nicht bestätigt werden.',
    unauthorized: 'Ihre lokale Sitzung fehlt oder ist abgelaufen.',
    offline: 'Die Verbindung zur lokalen Analyse ist unterbrochen. Sie können es erneut versuchen.',
    conflict: 'Dieser Stand hat sich geändert. Öffnen Sie das Portfolio und wählen Sie dort den aktuellen Stand.',
  };

  ngOnInit(): void {
    this.route.queryParamMap.pipe(takeUntilDestroyed(this.destroy)).subscribe(params => {
      this.selection = readSelection(params);
      this.saveKey = null;
      this.selectedSource.set(this.selection?.snapshot?.contextReference ?? null);
      this.reload();
    });
  }

  reload(): void {
    this.active?.unsubscribe();
    this.view.set(null);
    this.analysis.set(null);
    this.confirmed.set(false);
    this.pending.set(null);
    this.saveFailure.set(null);
    this.failure.set(this.selection === null ? 'invalid-link' : null);
    const selection = this.selection;
    if (!selection?.analysisId && !selection?.snapshot) return;
    const snapshot = selection.snapshot;
    this.pending.set('read');
    const request: Observable<InsightsView | PortfolioAnalysis> = selection.analysisId
      ? this.api.getInvestmentPortfolioAnalysis(selection.analysisId, 'body', false, DIRECT).pipe(map(response => {
          const analysis = projectPortfolioAnalysis(response);
          if (analysis.analysisId !== selection.analysisId) throw new InvalidPublicDto();
          return analysis;
        }))
      : this.api.getInvestmentInsights(
          snapshot!.contextReference.context, snapshot!.snapshotId,
          snapshot!.contextReference.demoRunId, 'body', false, DIRECT,
        ).pipe(map(projectInvestmentInsights));
    this.active = request.pipe(takeUntilDestroyed(this.destroy)).subscribe({
      next: value => {
        this.pending.set(null);
        try {
          checkBinding(value, selection.snapshot);
          this.view.set(value);
          this.selectedSource.set(value.contextReference);
          this.analysis.set('analysisId' in value ? value : null);
        } catch (error) {
          this.failure.set(failureFor(error));
        }
      },
      error: error => {
        this.pending.set(null);
        this.failure.set(failureFor(error));
      },
    });
  }

  analyze(): void {
    const snapshot = this.selection?.snapshot;
    if (!snapshot || !this.view() || this.analysis() || this.pending() || !this.confirmed()) return;
    const key = this.saveKey ?? crypto.randomUUID();
    this.saveKey = key;
    this.pending.set('save');
    this.saveFailure.set(null);
    this.active = this.api.createInvestmentPortfolioAnalysis(key, {
      contextReference: snapshot.contextReference,
      snapshotId: snapshot.snapshotId,
      expectedSnapshotVersion: snapshot.snapshotVersion,
    }, 'body', false, DIRECT).pipe(map(projectPortfolioAnalysis), takeUntilDestroyed(this.destroy)).subscribe({
      next: result => {
        this.pending.set(null);
        try {
          checkBinding(result, snapshot);
          this.analysis.set(result);
          this.view.set(result);
          const queryParams = {
            context: snapshot.contextReference.context, demoRunId: snapshot.contextReference.demoRunId,
            snapshotId: snapshot.snapshotId, snapshotVersion: snapshot.snapshotVersion, analysisId: result.analysisId,
          };
          void this.router.navigate([], { relativeTo: this.route, queryParams, replaceUrl: true });
        } catch (error) {
          this.saveFailure.set(failureFor(error));
        }
      },
      error: error => {
        this.pending.set(null);
        this.saveFailure.set(failureFor(error));
      },
    });
  }

  metricValue(metric: PortfolioMetric): string {
    if (metric.value === null) return 'Nicht verfügbar';
    const unit = { USD: ' USD', QUANTITY: ' Stück', RATIO: ' (Verhältnis)' }[metric.unit];
    return metric.value + unit;
  }

  reasonLabel(reason: Reason): string {
    const labels: Partial<Record<Reason, string>> = {
      VALUATION_NOT_AVAILABLE: 'Für eine verlässliche Berechnung fehlt eine passende Bewertung.',
      METHOD_INPUTS_UNAVAILABLE: 'Für die Methode fehlen bestätigte Eingabedaten.',
      PERFORMANCE_HISTORY_NOT_AVAILABLE: 'Bestätigte, vergleichbare Verlaufsdaten fehlen.',
      FEE_EVIDENCE_MISSING: 'Gebühren sind nicht vollständig belegt.',
      LEDGER_NOT_PREPARED: 'Die Finanzbasis ist nicht bestätigt.',
      STALE_EVIDENCE: 'Der letzte Beleg ist veraltet.',
      RECONCILIATION_REQUIRED: 'Ein bestätigter Kontoabgleich fehlt.',
      SNAPSHOT_INCONSISTENT: 'Die Quellrevisionen passen nicht zusammen.',
      CAPABILITY_UNAVAILABLE: 'Für die zusätzliche Erklärung ist keine passende Funktion verfügbar.',
      PROCESSING_GRANT_REQUIRED: 'Für die zusätzliche Erklärung sind eine Daten- und eine Kostenentscheidung erforderlich.',
      PROVIDER_UNAVAILABLE: 'Für die zusätzliche Erklärung ist kein Provider verfügbar.',
    };
    return labels[reason] ?? 'Eine erforderliche Grundlage ist nicht bestätigt.';
  }
}

function failureFor(error: unknown): Failure {
  const status = httpStatus(error);
  if (status === 401) return 'unauthorized';
  if (status === 409) return 'conflict';
  if (status === 0 || (status !== null && status >= 500)) return 'offline';
  return 'unavailable';
}
