import { ChangeDetectionStrategy, Component, DestroyRef, computed, inject, input, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatCheckboxModule } from '@angular/material/checkbox';
import { AgentResearchService } from '../api/generated/control-api/api/agentResearch.service';
import type {
  PortfolioProcessingDecisionV1, PortfolioProcessingFindingV1,
  PortfolioProcessingPreviewV1, PortfolioProcessingResultV1, PortfolioProcessingStatusV1,
} from '../api/generated/control-api/model/models';
import {
  InvalidPublicDto, PortfolioAnalysis, projectExplanationPreview, projectExplanationResult, projectExplanationStatus,
} from '../state/public-dto-schema';

const PURPOSE = 'PORTFOLIO_EXPLANATION_V1';
const DIRECT = { transferCache: false };
const ID = /^(?!\.{1,2}$)[A-Za-z0-9._:-]{1,128}$/;
type Profile = NonNullable<PortfolioProcessingStatusV1['previewProfile']>;

function matchesProfile(preview: PortfolioProcessingPreviewV1, profile: Profile): boolean {
  return preview.profileId === profile.profileId && preview.profileGeneration === profile.profileGeneration &&
    preview.provider === profile.provider && preview.modelId === profile.modelId &&
    preview.modelGeneration === profile.modelGeneration;
}

@Component({
  selector: 'atl-portfolio-explanation',
  imports: [MatButtonModule, MatCheckboxModule],
  templateUrl: './portfolio-explanation.component.html',
  styleUrl: './portfolio-explanation.component.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class PortfolioExplanationComponent {
  readonly analysis = input.required<PortfolioAnalysis>();
  private readonly api = inject(AgentResearchService);
  private readonly destroy = inject(DestroyRef);
  private readonly keys = new Map<string, string>();
  private timer?: ReturnType<typeof setTimeout>;

  readonly opened = signal(false);
  readonly busy = signal(false);
  readonly error = signal('');
  readonly status = signal<PortfolioProcessingStatusV1 | null>(null);
  readonly preview = signal<PortfolioProcessingPreviewV1 | null>(null);
  readonly result = signal<PortfolioProcessingResultV1 | null>(null);
  readonly dataAccepted = signal(false);
  readonly costAccepted = signal(false);
  readonly canDecide = computed(() => {
    const value = this.status();
    return !!value && value.receiptId === null && value.delivery === 'NOT_SENT' &&
      (value.state === 'LOCAL_CLARIFICATION' || value.state === 'AWAITING_DECISION');
  });
  readonly previewProfile = computed(() => {
    const profile = this.status()?.previewProfile;
    return this.canDecide() && this.analysis().externalExplanationAvailability === 'REQUIRES_DECISION'
      ? profile
      : undefined;
  });
  readonly canRevoke = computed(() => {
    const value = this.status();
    return !!value?.receiptId && !value.revokedAt &&
      ['SEND_AUTHORIZED', 'IN_FLIGHT', 'PROPOSAL_VALIDATED', 'BLOCKED'].includes(value.state);
  });
  readonly stateLabels: Record<PortfolioProcessingStatusV1['state'], string> = {
    LOCAL_CLARIFICATION: 'Bereit für eine Vorschau',
    AWAITING_DECISION: 'Ihre Freigabe steht aus',
    SEND_AUTHORIZED: 'Versand freigegeben',
    IN_FLIGHT: 'Erklärung wird verarbeitet',
    PROPOSAL_VALIDATED: 'Erklärung wurde geprüft',
    DECLINED: 'Erklärung abgelehnt',
    REVOKED: 'Freigabe widerrufen',
    BLOCKED: 'Verarbeitung gesperrt',
  };
  readonly deliveryLabels = {
    NOT_SENT: 'Nicht gesendet', MAY_HAVE_BEEN_SENT: 'Versandstatus unbekannt', SENT: 'Gesendet',
  };
  readonly costLabels = {
    NOT_INCURRED: 'Keine Kosten angefallen', KNOWN: 'Kosten wurden erfasst', UNKNOWN: 'Kostenstatus unbekannt',
  };
  readonly findingLabels: Record<PortfolioProcessingFindingV1['code'], string> = {
    CASH_OBSERVED: 'Belegter Cashbestand',
    EXPOSURE_OBSERVED: 'Belegtes Exposure',
    VALUATION_COMPLETE: 'Vollständige Bewertung',
    CONCENTRATION_OBSERVED: 'Belegte Konzentration',
    VALUATION_NOT_AVAILABLE: 'Bewertung nicht verfügbar',
    PERFORMANCE_HISTORY_NOT_AVAILABLE: 'Historie fehlt',
    STALE_EVIDENCE: 'Veralteter Beleg',
    RECONCILIATION_REQUIRED: 'Abgleich erforderlich',
    QUALITY_CURRENT: 'Bestätigte Datenqualität',
  };

  readonly templateMessages: Record<PortfolioProcessingResultV1['explanations'][number]['template'], string> = {
    CASH_EVIDENCE: 'Der Cashbestand beruht auf dem belegten Ledgerstand.',
    EXPOSURE_EVIDENCE: 'Das Exposure beschreibt die ausgewiesene Gesamtexposition zum Bewertungsstand.',
    CONCENTRATION_EVIDENCE: 'Die Konzentration bezieht sich auf die Positionen und die Bezugsbasis dieses Befunds.',
    VALUATION_EVIDENCE: 'Die ausgewiesene Bewertung ist an die Nachweise dieser Analyse gebunden.',
    MISSING_VALUATION: 'Eine zuverlässige Berechnung braucht passende Bewertungsdaten.',
    MISSING_HISTORY: 'Für zeitliche Vergleiche fehlt eine belegte Historie.',
    OLDER_EVIDENCE: 'Der Befund bezieht sich auf eine frühere Beobachtung.',
    RECONCILIATION_GAP: 'Ein bestätigter Abgleich für diesen Stand fehlt.',
    QUALITY_EVIDENCE: 'Die Datenqualität bezieht sich auf die ausgewiesene Quelle und Revision.',
  };

  constructor() {
    this.destroy.onDestroy(() => clearTimeout(this.timer));
  }

  open(): void {
    this.opened.set(true);
    this.refresh();
  }

  refresh(): void {
    if (this.busy()) return;
    this.busy.set(true);
    this.error.set('');
    this.api.getPortfolioProcessingStatus(this.analysis().analysisId, 'body', false, DIRECT)
      .pipe(takeUntilDestroyed(this.destroy)).subscribe({
        next: value => this.applyStatus(value),
        error: () => this.fail(),
      });
  }

  readResult(): void {
    const status = this.status();
    const reference = status?.resultReference;
    if (!reference || status.state !== 'PROPOSAL_VALIDATED' || this.busy()) return;
    this.busy.set(true);
    this.error.set('');
    const { analysisId } = this.analysis();
    this.api.getPortfolioProcessingResult(analysisId, reference.id, 'body', false, DIRECT)
      .pipe(takeUntilDestroyed(this.destroy)).subscribe({
        next: raw => {
          this.busy.set(false);
          try {
            const result = projectExplanationResult(raw);
            this.checkAnalysis(result);
            if (result.resultId !== reference.id ||
                result.explanations.some(item => !this.findingTitle(item.findingId))) throw new InvalidPublicDto();
            this.result.set(result);
          } catch {
            this.error.set('Die Belege der Erklärung passen nicht zu dieser Analyse.');
          }
        },
        error: () => {
          this.busy.set(false);
          this.status.set(null);
          this.result.set(null);
          this.error.set('Die Erklärung ist nicht verfügbar. Prüfen Sie ihren Status erneut.');
        },
      });
  }

  findingTitle(id: string): string | undefined {
    return this.analysis().insights.find(item => item.insightId === id)?.title;
  }

  prepare(): void {
    const profile = this.previewProfile();
    if (this.busy() || !profile) return;
    this.clearPreview();
    this.busy.set(true);
    this.error.set('');
    const { analysisId, version } = this.analysis();
    const request = { purpose: PURPOSE, expectedAnalysisVersion: version, profileId: profile.profileId } as const;
    const key = this.key('preview', { request, profile });
    this.api.createPortfolioProcessingPreview(analysisId, key, request, 'body', false, DIRECT)
      .pipe(takeUntilDestroyed(this.destroy)).subscribe({
        next: raw => {
          this.busy.set(false);
          try {
            const preview = projectExplanationPreview(raw);
            this.checkAnalysis(preview);
            if (!matchesProfile(preview, profile) || preview.projection.methodVersion !== this.analysis().methodVersion ||
                preview.projection.findings.some(item => !this.findingTitle(item.findingReference.id))) {
              throw new InvalidPublicDto();
            }
            const remaining = Date.parse(preview.validUntil) - Date.now();
            if (!(remaining > 0)) return this.expire();
            this.preview.set(preview);
            this.timer = setTimeout(() => this.expire(), Math.min(remaining, 2_147_483_647));
          } catch {
            this.fail();
          }
        },
        error: () => this.fail(),
      });
  }

  send(): void {
    const preview = this.preview();
    const profile = this.previewProfile();
    if (!preview || !profile || !matchesProfile(preview, profile) || !this.dataAccepted() || !this.costAccepted()) return;
    if (!(Date.parse(preview.validUntil) > Date.now())) return this.expire();
    const { previewId, projectionBinding, costDecisionReference } = preview;
    this.decide({
      purpose: PURPOSE, action: 'SEND', expectedAnalysisVersion: this.analysis().version,
      previewId, projectionBinding, costDecisionReference,
    });
  }

  decline(): void {
    if (!this.canDecide()) return;
    this.decide({ purpose: PURPOSE, action: 'DECLINE', expectedAnalysisVersion: this.analysis().version });
  }

  revoke(): void {
    const receiptId = this.status()?.receiptId;
    if (!receiptId || !this.canRevoke()) return;
    this.decide({ purpose: PURPOSE, action: 'REVOKE', expectedAnalysisVersion: this.analysis().version, receiptId });
  }

  private decide(request: PortfolioProcessingDecisionV1): void {
    if (this.busy()) return;
    this.busy.set(true);
    this.error.set('');
    this.api.decidePortfolioProcessing(
      this.analysis().analysisId, this.key('decision', request), request, 'body', false, DIRECT,
    ).pipe(takeUntilDestroyed(this.destroy)).subscribe({
      next: value => {
        this.clearPreview();
        this.applyStatus(value);
      },
      error: () => this.fail(true),
    });
  }

  private applyStatus(raw: unknown): void {
    this.busy.set(false);
    try {
      const status = projectExplanationStatus(raw);
      this.checkAnalysis(status);
      if (status.resultReference && !ID.test(status.resultReference.id)) throw new InvalidPublicDto();
      this.status.set(status);
      if (status.state !== 'PROPOSAL_VALIDATED' || status.resultReference?.id !== this.result()?.resultId) {
        this.result.set(null);
      }
      const preview = this.preview();
      const profile = this.previewProfile();
      if (preview && (!profile || status.previewConsumed || !matchesProfile(preview, profile))) this.clearPreview();
    } catch {
      this.fail();
    }
  }

  private checkAnalysis(binding: { analysisId: string; analysisVersion: number }): void {
    const analysis = this.analysis();
    if (binding.analysisId !== analysis.analysisId || binding.analysisVersion !== analysis.version) {
      throw new InvalidPublicDto();
    }
  }

  private key(operation: string, input: object): string {
    const binding = JSON.stringify([operation, input]);
    const existing = this.keys.get(binding);
    if (existing) return existing;
    const key = crypto.randomUUID();
    this.keys.set(binding, key);
    return key;
  }

  private clearPreview(): void {
    clearTimeout(this.timer);
    this.preview.set(null);
    this.dataAccepted.set(false);
    this.costAccepted.set(false);
  }

  private expire(): void {
    this.clearPreview();
    this.keys.clear();
    this.error.set('Die Daten- und Kostenvorschau ist abgelaufen. Rufen Sie eine neue Vorschau auf.');
  }

  private fail(decision = false): void {
    this.busy.set(false);
    this.status.set(null);
    this.result.set(null);
    this.error.set(decision
      ? 'Der Ausgang der Entscheidung konnte nicht bestätigt werden. Prüfen Sie zuerst den Status.'
      : 'Die gebundene Freigabe konnte nicht geladen werden. Die lokale Analyse bleibt verfügbar.');
  }
}
