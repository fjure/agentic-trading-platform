import { DatePipe } from '@angular/common';
import { afterNextRender, ChangeDetectionStrategy, Component, DestroyRef, ElementRef, Injector, computed, inject, signal, viewChild } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormControl, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { ActivatedRoute, ParamMap, Router, RouterLink } from '@angular/router';
import { firstValueFrom } from 'rxjs';
import {
  ExperienceService, PaperService, type InvestmentMetricValueV1,
  type PaperLimitPreviewRequestV1, type PaperLimitPreviewV1, type PaperPreviewProvenanceV1,
  type PaperSnapshot, type PaperSymbol,
} from '../api/generated/control-api';
import { readPaperStrategyBinding, type PaperStrategyBinding } from '../research/strategy-discovery/strategy-link';
import { httpStatus } from '../state/supervisor-api';
import {
  DIRECT_PAPER, PAPER_PRICE, PAPER_QUANTITY, checkedProvenance, clearPaperRecovery, isBoundPreview, isReasonArray,
  isUtc, paperRecoveryScope, readPaperRecovery, storePaperRecovery, symbolSupported, validBasis, type GuidedSubmission,
} from './guided-paper-binding';
import { paperOperation, paperSnapshot } from './paper-view';

type Entry = { origin: 'PORTFOLIO' } | { origin: 'STRATEGY'; link: PaperStrategyBinding };

function readEntry(query: ParamMap): Entry | null {
  if (query.keys.length === 2 && query.getAll('origin').length === 1 && query.get('origin') === 'PORTFOLIO' &&
      query.getAll('context').length === 1 && query.get('context') === 'ALPACA_PAPER') return { origin: 'PORTFOLIO' };
  const link = readPaperStrategyBinding(query);
  return link && symbolSupported(link.instrument) ? { origin: 'STRATEGY', link } : null;
}

@Component({
  selector: 'atl-guided-paper', imports: [DatePipe, MatButtonModule, ReactiveFormsModule, RouterLink],
  templateUrl: './guided-paper.component.html', styleUrl: './guided-paper.component.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class GuidedPaperComponent {
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  private readonly paper = inject(PaperService);
  private readonly experience = inject(ExperienceService);
  private readonly destroy = inject(DestroyRef);
  private readonly injector = inject(Injector);
  private readonly previewHeading = viewChild<ElementRef<HTMLElement>>('previewHeading');
  private readonly confirmHeading = viewChild<ElementRef<HTMLElement>>('confirmHeading');
  private sourceGeneration = 0;
  private expiry?: ReturnType<typeof setTimeout>;
  private submission: GuidedSubmission | null = null;
  private sourceScope: string | null = null;

  readonly entry = signal<Entry | null>(null);
  readonly provenance = signal<PaperPreviewProvenanceV1 | null>(null);
  readonly snapshot = signal<PaperSnapshot | null>(null);
  readonly preview = signal<PaperLimitPreviewV1 | null>(null);
  readonly pending = signal<'read' | 'preview' | 'send' | null>(null);
  readonly failure = signal('');
  readonly basisReasons = signal<string[]>([]);
  readonly confirmStep = signal(false);
  readonly confirmed = signal(false);
  readonly expired = signal(false);
  readonly uncertain = signal(false);
  readonly recoveryReady = signal(false);
  readonly statusLink = signal<string | null>(null);
  readonly strategyLink = computed(() => {
    const entry = this.entry();
    return entry?.origin === 'STRATEGY' ? entry.link : null;
  });
  readonly form = new FormGroup({
    symbol: new FormControl<PaperSymbol | ''>('', { nonNullable: true, validators: [Validators.required] }),
    side: new FormControl<'BUY' | 'SELL' | ''>('', { nonNullable: true, validators: [Validators.required] }),
    quantity: new FormControl('', { nonNullable: true, validators: [Validators.required, Validators.pattern(PAPER_QUANTITY)] }),
    price: new FormControl('', { nonNullable: true, validators: [Validators.required, Validators.pattern(PAPER_PRICE)] }),
  });
  readonly canConfirm = computed(() => {
    const data = this.preview();
    return !!data && data.availability === 'AVAILABLE' && data.blockers.length === 0 &&
      data.riskPrecheck.status === 'PASSED_NON_BINDING' && data.riskPrecheck.reasonCodes.length === 0 &&
      !this.expired() && !this.pending() && !this.uncertain();
  });

  constructor() {
    this.form.valueChanges.pipe(takeUntilDestroyed(this.destroy)).subscribe(() => {
      if (!this.uncertain()) {
        this.resetPreview();
        this.failure.set('');
        this.basisReasons.set([]);
      }
    });
    this.route.queryParamMap.pipe(takeUntilDestroyed(this.destroy)).subscribe(query => {
      if (this.pending() === 'send' || this.uncertain()) return;
      this.entry.set(readEntry(query));
      this.statusLink.set(null);
      const link = this.strategyLink();
      this.form.reset({ symbol: link && symbolSupported(link.instrument) ? link.instrument : '' }, { emitEvent: false });
      this.reload();
    });
    this.destroy.onDestroy(() => {
      this.sourceGeneration++;
      clearTimeout(this.expiry);
    });
  }

  async reload(): Promise<void> {
    if (this.uncertain() || this.pending() === 'send') return;
    const generation = ++this.sourceGeneration;
    this.sourceScope = null;
    this.recoveryReady.set(false);
    this.resetPreview();
    this.provenance.set(null);
    this.snapshot.set(null);
    this.basisReasons.set([]);
    this.failure.set('');
    const entry = this.entry();
    if (!entry) {
      this.pending.set(null);
      this.failure.set('Der Paper-Weg bleibt gesperrt. Der Link enthält keine gültige Strategie-, Versions- oder Quellenbindung.');
      return;
    }
    this.pending.set('read');
    try {
      const scope = await paperRecoveryScope(entry.origin === 'STRATEGY' ? entry.link : null);
      if (generation !== this.sourceGeneration) return;
      this.sourceScope = scope;
      const recovery = readPaperRecovery(scope);
      if (recovery.state === 'different') {
        this.failure.set('In diesem Tab gehört eine offene Bestätigung zu einem anderen Paper-Weg. Öffnen Sie den ursprünglichen Link oder prüfen Sie die gespeicherten Vorgänge.');
        return;
      }
      if (recovery.state === 'found') {
        this.submission = recovery.submission;
        this.uncertain.set(true);
        await this.readRecoveryAuthority();
        return;
      }
      let provenance: PaperPreviewProvenanceV1 = { origin: 'PORTFOLIO' };
      if (entry.origin === 'STRATEGY') {
        const link = entry.link;
        const strategy = await firstValueFrom(this.experience.getInvestmentStrategy(
          link.strategyId, link.version, link.instrument, link.evidenceId, 'body', false, DIRECT_PAPER,
        ).pipe(takeUntilDestroyed(this.destroy)));
        if (generation !== this.sourceGeneration) return;
        const bound = checkedProvenance(strategy, link);
        if (!bound) {
          this.failure.set('Der Paper-Weg bleibt gesperrt. Die gebundene Strategie, Evidenz oder Eignung hat sich geändert.');
          return;
        }
        provenance = bound;
        this.provenance.set(bound);
      }
      const result = await firstValueFrom(this.paper.getPaperSnapshot('body', false, DIRECT_PAPER)
        .pipe(takeUntilDestroyed(this.destroy)));
      if (generation === this.sourceGeneration) {
        const source = paperSnapshot(result);
        const eligibility = provenance.eligibility;
        if (eligibility && (eligibility.accountGeneration !== source.status.accountGeneration ||
            eligibility.policyVersion !== source.profile.policyVersion ||
            Date.parse(eligibility.validUntil) <= Date.now())) {
          this.provenance.set(null);
          this.failure.set('Der Paper-Weg bleibt gesperrt. Paper-Konto, Policy oder Eignung hat sich geändert.');
          return;
        }
        this.snapshot.set(source);
        this.provenance.set(provenance);
      }
    } catch (error) {
      if (generation === this.sourceGeneration) {
        this.hideUnauthorized(error);
        this.failure.set(this.errorMessage(error));
      }
    } finally {
      if (generation === this.sourceGeneration) this.pending.set(null);
    }
  }

  async readRecoveryAuthority(): Promise<void> {
    const original = this.submission;
    if (!original || !this.uncertain() || this.pending() === 'send') return;
    this.pending.set('read');
    this.failure.set('');
    const generation = this.sourceGeneration;
    try {
      const current = paperSnapshot(await firstValueFrom(this.paper.getPaperSnapshot('body', false, DIRECT_PAPER)
        .pipe(takeUntilDestroyed(this.destroy))));
      if (generation !== this.sourceGeneration) return;
      if (current.status.accountGeneration !== original.body.accountGeneration) {
        this.resolveSubmission();
        this.failure.set('Die aktuelle Paper-Kontogeneration stimmt nicht mit der gespeicherten Anfrage überein. Prüfen Sie die vorhandenen Vorgänge.');
        return;
      }
      this.recoveryReady.set(true);
    } catch (error) {
      if (generation !== this.sourceGeneration) return;
      this.hideUnauthorized(error);
      this.failure.set(this.errorMessage(error));
    } finally {
      if (generation === this.sourceGeneration) this.pending.set(null);
    }
  }

  async preparePreview(): Promise<void> {
    const provenance = this.provenance();
    const snapshot = this.snapshot();
    if (!provenance || !snapshot || this.form.invalid || this.pending() || this.uncertain() || this.statusLink()) return;
    const generation = this.sourceGeneration;
    const { symbol, side, quantity, price } = this.form.getRawValue();
    if (!symbolSupported(symbol) || !side || (provenance.origin === 'STRATEGY' && symbol !== provenance.instrument)) return;
    this.resetPreview();
    this.basisReasons.set([]);
    this.failure.set('');
    this.pending.set('preview');
    try {
      const result = await firstValueFrom(this.paper.getPaperLimitPreviewBasis(symbol, 'body', false, DIRECT_PAPER)
        .pipe(takeUntilDestroyed(this.destroy)));
      if (generation !== this.sourceGeneration) return;
      const basis = result?.basis;
      if (result?.schemaVersion !== '1' || result.context !== 'ALPACA_PAPER' || result.symbol !== symbol ||
          !isUtc(result.observedAt) || !isReasonArray(result.reasonCodes)) {
        this.failure.set('Die Paper-Belege konnten nicht eindeutig gebunden werden.');
        return;
      }
      if (result.availability !== 'AVAILABLE' || !basis || result.reasonCodes.length || !validBasis(basis, result.observedAt)) {
        this.basisReasons.set(result.reasonCodes);
        this.failure.set('Die aktuellen Paper-Belege reichen für eine Vorschau nicht aus.');
        return;
      }
      const profile = snapshot.profile;
      const eligibility = provenance.eligibility;
      if (snapshot.status.accountGeneration !== basis.accountGeneration || snapshot.status.credentialGeneration !== basis.credentialGeneration ||
          profile.accountGeneration !== basis.accountGeneration || profile.credentialGeneration !== basis.credentialGeneration ||
          profile.profileVersion !== basis.profileVersion || profile.policyVersion !== basis.policyVersion ||
          profile.budgetVersion !== basis.budgetVersion || profile.limitPolicyVersion !== basis.limitPolicyVersion ||
          profile.riskBudget !== basis.riskBudget || snapshot.portfolio?.ledgerVersion !== basis.portfolioLedgerVersion ||
          (eligibility && (eligibility.accountGeneration !== basis.accountGeneration || eligibility.policyVersion !== basis.policyVersion ||
            Date.parse(eligibility.validUntil) <= Date.now()))) {
        this.failure.set('Die gebundene Konto-, Policy- oder Portfolioversion hat sich geändert. Laden Sie die Paper-Quelle erneut.');
        return;
      }
      const expiresAt = eligibility && Date.parse(eligibility.validUntil) < Date.parse(basis.validUntil)
        ? eligibility.validUntil : basis.validUntil;
      const body: PaperLimitPreviewRequestV1 = {
        terms: {
          symbol, side, quantity, limitPrice: price, currency: 'USD', orderType: 'LIMIT', timeInForce: 'DAY', session: 'REGULAR',
          credentialGeneration: basis.credentialGeneration, accountGeneration: basis.accountGeneration, profileVersion: basis.profileVersion,
          policyVersion: basis.policyVersion, limitPolicyVersion: basis.limitPolicyVersion, budgetVersion: basis.budgetVersion,
          riskBudget: basis.riskBudget, expiresAt,
        },
        provenance, portfolioLedgerVersion: basis.portfolioLedgerVersion, marketStateId: basis.marketStateId,
        quoteId: basis.quoteId, evidenceHash: basis.evidenceHash,
      };
      const preview = await firstValueFrom(this.paper.createPaperLimitPreview(crypto.randomUUID(), body)
        .pipe(takeUntilDestroyed(this.destroy)));
      if (generation !== this.sourceGeneration) return;
      if (!isBoundPreview(preview, body)) {
        this.failure.set('Die gelesene Vorschau stimmt nicht mit Ihren Eingaben und Belegen überein.');
        return;
      }
      this.preview.set(preview);
      afterNextRender(() => this.previewHeading()?.nativeElement.focus(), { injector: this.injector });
      const remaining = Date.parse(preview.validUntil) - Date.now();
      this.expired.set(remaining <= 0);
      if (remaining > 0) this.expiry = setTimeout(() => this.expired.set(true), Math.min(remaining, 2_147_483_647));
    } catch (error) {
      if (generation === this.sourceGeneration) {
        this.hideUnauthorized(error);
        this.failure.set(this.errorMessage(error));
      }
    } finally {
      if (generation === this.sourceGeneration) this.pending.set(null);
    }
  }

  openConfirmation(): void {
    if (!this.canConfirm()) return;
    this.confirmStep.set(true);
    afterNextRender(() => this.confirmHeading()?.nativeElement.focus(), { injector: this.injector });
  }

  abandonPreview(): void {
    if (!this.pending() && !this.uncertain()) this.resetPreview();
  }

  async send(): Promise<void> {
    const replay = this.uncertain();
    const scope = this.sourceScope;
    const entryNow = readEntry(this.route.snapshot.queryParamMap);
    if (!scope || !entryNow || this.pending() || this.statusLink() ||
        (replay && !this.recoveryReady()) || (!replay && (!this.canConfirm() || !this.confirmStep() || !this.confirmed()))) return;
    const generation = this.sourceGeneration;
    this.pending.set('send');
    this.failure.set('');
    try {
      const activeScope = await paperRecoveryScope(entryNow.origin === 'STRATEGY' ? entryNow.link : null);
      if (generation !== this.sourceGeneration || activeScope !== scope) return;
      if (!replay) {
        const preview = this.preview();
        if (!preview || Date.parse(preview.validUntil) <= Date.now()) return;
        this.submission = Object.freeze({ key: crypto.randomUUID(), body: Object.freeze({
          previewId: preview.previewId, expectedPreviewVersion: preview.version, requestHash: preview.requestHash,
          accountGeneration: preview.accountGeneration, confirmation: 'PLACE_PAPER_LIMIT' as const,
        }) });
      }
      const original = this.submission;
      if (!original || !storePaperRecovery(scope, original)) {
        this.failure.set('Die Wiederaufnahme konnte in diesem Tab nicht gespeichert werden. Die Anfrage wurde nicht übermittelt.');
        return;
      }
      const result = paperOperation(await firstValueFrom(this.paper.createPaperGuidedLimitOrderRequest(original.key, original.body)
        .pipe(takeUntilDestroyed(this.destroy))));
      if (generation !== this.sourceGeneration) return;
      if (result.operationType !== 'PLACE_LIMIT_ORDER' || result.idempotencyKey !== original.key) {
        this.uncertain.set(true);
        this.recoveryReady.set(true);
        return;
      }
      this.resolveSubmission();
      this.resetPreview();
      this.statusLink.set(result.operationId);
      void this.router.navigate(['/paper/operations', result.operationId]);
    } catch (error) {
      if (generation !== this.sourceGeneration) return;
      const status = httpStatus(error);
      if (status === null || status === 0 || status >= 500 || status === 429) {
        if (this.submission) {
          this.uncertain.set(true);
          this.recoveryReady.set(true);
        } else {
          this.failure.set('Die lokale Bindung für die Wiederaufnahme konnte nicht geprüft werden.');
        }
      } else {
        this.resolveSubmission();
        this.hideUnauthorized(error);
        this.resetPreview();
        this.failure.set(this.errorMessage(error));
      }
    } finally {
      if (generation === this.sourceGeneration) this.pending.set(null);
    }
  }

  reason(code: string): string {
    return ({
      CAPABILITY_UNAVAILABLE: 'Die benötigte Paper-Fähigkeit ist nicht bestätigt.',
      FEE_EVIDENCE_MISSING: 'Der verbindliche Gebührenbeleg fehlt.',
      LEDGER_NOT_PREPARED: 'Die Paper-Finanzbasis ist nicht vorbereitet.',
      RECONCILIATION_REQUIRED: 'Der aktuelle Kontoabgleich fehlt.',
      RISK_PRECHECK_BLOCKED: 'Die konkrete Anfrage überschreitet eine aktuelle Risikogrenze.',
      RISK_PRECHECK_UNAVAILABLE: 'Die aktuelle Risikogrundlage konnte nicht geprüft werden.',
      STALE_EVIDENCE: 'Die gebundenen Marktdaten oder Nachweise sind veraltet.',
      STRATEGY_INELIGIBLE: 'Für das gebundene Instrument fehlt eine gültige Paper-Eignung.',
      VERSION_CONFLICT: 'Eine gebundene Revision hat sich geändert.',
    } as Record<string, string>)[code] ?? code;
  }

  metric(metric: InvestmentMetricValueV1 | null | undefined): string {
    if (!metric || metric.availability !== 'AVAILABLE' || typeof metric.value !== 'string' ||
        !/^-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?$/.test(metric.value)) return 'Nicht verfügbar';
    return metric.unit === 'USD' ? metric.value + ' USD' : metric.value;
  }

  private resetPreview(): void {
    clearTimeout(this.expiry);
    this.preview.set(null);
    this.expired.set(false);
    this.confirmStep.set(false);
    this.confirmed.set(false);
  }

  private resolveSubmission(): void {
    clearPaperRecovery();
    this.submission = null;
    this.uncertain.set(false);
    this.recoveryReady.set(false);
  }

  private hideUnauthorized(error: unknown): void {
    const status = httpStatus(error);
    if (status === 401 || status === 403) {
      if (this.submission) this.resolveSubmission();
      this.snapshot.set(null);
      this.provenance.set(null);
      this.resetPreview();
    }
  }

  private errorMessage(error: unknown): string {
    switch (httpStatus(error)) {
      case 401: return 'Die lokale Sitzung fehlt oder ist abgelaufen. Aktivieren Sie Ihre Sitzung unter „Daten und Betrieb“.';
      case 403: case 404: return 'Die gebundene Paper-Quelle ist für diese Sitzung nicht verfügbar.';
      case 409: case 410: return 'Die gebundene Vorschau oder ihre Voraussetzungen haben sich geändert. Lesen Sie die Quelle erneut und prüfen Sie eine neue Vorschau.';
      case 0: return 'Die lokale Verbindung ist unterbrochen.';
      default: return 'Die gebundene Paper-Quelle konnte nicht bestätigt werden.';
    }
  }
}
