import { NgTemplateOutlet } from '@angular/common';
import {
  ChangeDetectionStrategy, Component, DestroyRef, computed, inject, OnInit, signal,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { ActivatedRoute, ParamMap, RouterLink } from '@angular/router';
import { combineLatest, Observable, Subscription } from 'rxjs';
import { ExperienceService } from '../../api/generated/control-api/api/experience.service';
import { InvestmentContextV1 as Context } from '../../api/generated/control-api/model/investmentContextV1';
import type { InvestmentStrategyViewV1 as Strategy } from '../../api/generated/control-api/model/investmentStrategyViewV1';
import type { InvestmentStrategyEvidenceV1 as Evidence } from '../../api/generated/control-api/model/investmentStrategyEvidenceV1';
import type { InvestmentStrategyPageV1 as StrategyPage } from '../../api/generated/control-api/model/investmentStrategyPageV1';
import { QuantLabStrategyId } from '../../api/generated/control-api/model/quantLabStrategyId';
import { httpStatus } from '../../state/supervisor-api';
import { readPaperStrategyBinding, revision, strategyIdPattern, type PaperStrategyBinding } from './strategy-link';

type Failure = 'invalid' | 'conflict' | 'unavailable' | 'unauthorized' | 'offline';
type ResultPick = { instrument: string; evidenceId: string };
type Catalogue = { context: Context; demoRunId?: string };
type StrategySelection = { id: string; version: number };
const NAMESPACES = { FAKE: 'fake', ALPACA_PAPER: 'alpaca-paper', DEMO: 'demo' };
const DIRECT = { transferCache: false };
const PAGE = 20;
const UTC_TIME = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$/;
const DECIMAL = /^-?(?:0|[1-9]\d*)(?:\.\d+)?$/;
const SHA256 = /^[a-f0-9]{64}$/;
const REASON_CODE = /^[A-Z0-9_]{1,128}$/;
const PAPER_SYMBOLS = new Set(['QQQ', 'SPY']);
const ROLES = {
  IN_SAMPLE_ANALYSIS: 'Training (In-Sample)',
  PARAMETER_SELECTION: 'Parameterauswahl',
  WALK_FORWARD_OOS: 'Test außerhalb des Trainings',
  FINAL_HOLDOUT: 'Abschließender Holdout',
};
const STATUS = {
  COMPLETE: 'Vollständig',
  BLOCKED: 'Blockiert',
  FAILED: 'Fehlgeschlagen',
  NOT_EVALUATED_BY_PROTOCOL: 'Laut Protokoll nicht ausgewertet',
  NOT_EVALUATED_NO_SELECTION: 'Ohne Auswahl nicht ausgewertet',
};
const MODES = { STRICT_PIT: 'Strict PIT', RETROSPECTIVE_EXPLORATORY: 'Retrospektive Exploration' };
const CANDIDATES = { SEARCH: 'Suchkandidat', FLAT_REFERENCE: 'Flat-Referenz', BUY_HOLD_REFERENCE: 'Buy-and-Hold-Referenz' };

function isUtc(value: unknown): value is string {
  return typeof value === 'string' && UTC_TIME.test(value) && Number.isFinite(Date.parse(value));
}

function opaque(value: unknown): value is string {
  return typeof value === 'string' && strategyIdPattern.test(value);
}

function decimal(value: unknown): value is string {
  return typeof value === 'string' && DECIMAL.test(value);
}

function positive(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value > 0;
}

function readCatalog(params: ParamMap): Catalogue | null {
  if (params.keys.some(key => key !== 'context' && key !== 'demoRunId') ||
      params.getAll('context').length > 1 || params.getAll('demoRunId').length > 1) return null;
  const context = (params.get('context') ?? Context.Fake) as Context;
  const demoRunId = params.get('demoRunId');
  if (!Object.values(Context).includes(context) ||
      (context === Context.Demo ? !opaque(demoRunId) : demoRunId !== null)) return null;
  return { context, ...(demoRunId ? { demoRunId } : {}) };
}

function readSelection(id: string | null, query: ParamMap): StrategySelection | null {
  if (!opaque(id) || query.keys.some(key => key !== 'version') || query.getAll('version').length > 1) return null;
  const version = revision(query.get('version') ?? '1');
  return version ? { id, version } : null;
}

function validStrategy(strategy: Strategy, selection?: StrategySelection): boolean {
  return strategy?.schemaVersion === '1' && opaque(strategy.strategyId) && positive(strategy.version) &&
    (!selection || strategy.strategyId === selection.id && strategy.version === selection.version) &&
    typeof strategy.title === 'string' && typeof strategy.explanation === 'string' &&
    Array.isArray(strategy.assumptions) && Array.isArray(strategy.limitations) &&
    Array.isArray(strategy.instrumentReferences) && Array.isArray(strategy.dataRequirements) &&
    Array.isArray(strategy.resultReferences) && Array.isArray(strategy.allowedActions) &&
    Array.isArray(strategy.reasonCodes) &&
    (!strategy.historicalEvidence || Array.isArray(strategy.historicalEvidence) &&
      strategy.historicalEvidence.every(validEvidence) &&
      new Set(strategy.historicalEvidence.map(item => item.resultId)).size === strategy.historicalEvidence.length);
}

function validEvidence(item: Evidence): boolean {
  return opaque(item.resultId) && positive(item.resultVersion) && opaque(item.batchId) &&
    (item.reportId === null || opaque(item.reportId)) && SHA256.test(item.candidateId) &&
    SHA256.test(item.datasetRevision) && SHA256.test(item.phaseRevision) &&
    typeof item.instrument === 'string' && Object.hasOwn(STATUS, item.status) &&
    Object.hasOwn(ROLES, item.researchRole) && Object.hasOwn(MODES, item.researchMode) &&
    Object.hasOwn(CANDIDATES, item.candidateRole) && isUtc(item.startAt) && isUtc(item.endAt) &&
    Date.parse(item.startAt) < Date.parse(item.endAt) &&
    (item.completedAt === null || isUtc(item.completedAt)) &&
    decimal(item.feeUsd) && decimal(item.slippageBps) &&
    (item.netReturn === null || decimal(item.netReturn)) && (item.maxDrawdown === null || decimal(item.maxDrawdown)) &&
    (item.comparisonKey === null || SHA256.test(item.comparisonKey)) &&
    Array.isArray(item.reasonCodes) && item.reasonCodes.every(code => REASON_CODE.test(code)) &&
    Array.isArray(item.limitations) && item.limitations.every(code => REASON_CODE.test(code));
}

function usablePaperEvidence(item: Evidence): boolean {
  return item.status === 'COMPLETE' && opaque(item.reportId) && PAPER_SYMBOLS.has(item.instrument);
}

function readPage(page: StrategyPage, expected: Catalogue): boolean {
  const ref = page?.contextReference;
  return page?.schemaVersion === '1' && isUtc(page.observedAt) && opaque(page.snapshotId) &&
    ref?.context === expected.context && ref.namespace === NAMESPACES[expected.context] &&
    ref.demoRunId === expected.demoRunId && Array.isArray(page.items) &&
    (page.nextCursor === null || typeof page.nextCursor === 'string' &&
      page.nextCursor.length >= 1 && page.nextCursor.length <= 1024) &&
    page.items.every(item => validStrategy(item));
}

function classify(error: unknown): Failure {
  const status = httpStatus(error);
  if (status === 401) return 'unauthorized';
  if (status === 409 || status === 410) return 'conflict';
  if (status === 0 || (status !== null && status >= 500)) return 'offline';
  return 'unavailable';
}

@Component({
  selector: 'atl-strategy-discovery',
  imports: [MatButtonModule, MatCardModule, NgTemplateOutlet, RouterLink],
  templateUrl: './strategy-discovery.component.html',
  styleUrl: './strategy-discovery.component.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class StrategyDiscoveryComponent implements OnInit {
  private readonly route = inject(ActivatedRoute);
  private readonly api = inject(ExperienceService);
  private readonly destroy = inject(DestroyRef);
  private active?: Subscription;
  private paperRequest?: Subscription;
  private expiry?: ReturnType<typeof setTimeout>;
  private catalogue: Catalogue | null = null;
  private selection: StrategySelection | null = null;
  private handoff: PaperStrategyBinding | null = null;

  readonly screen = signal<'catalog' | 'detail' | 'handoff'>('catalog');
  readonly page = signal<StrategyPage | null>(null);
  readonly detail = signal<Strategy | null>(null);
  readonly checked = signal<Strategy | null>(null);
  readonly loading = signal(false);
  readonly checking = signal(false);
  readonly failure = signal<Failure | null>(null);
  readonly checkFailure = signal<Failure | null>(null);
  readonly expired = signal(false);
  readonly term = signal('');
  readonly filterInstrument = signal('');
  readonly researchInstrument = signal('');
  readonly instrument = signal('');
  readonly evidenceId = signal('');
  readonly compareLeft = signal('');
  readonly compareRight = signal('');

  readonly failureText: Record<Failure, string> = {
    invalid: 'Der Link enthält keine gültige Strategie-, Versions- oder Quellenbindung.',
    conflict: 'Quelle, Version oder Eignungsbeleg hat sich geändert. Lesen Sie den aktuellen Stand erneut.',
    unavailable: 'Die angeforderte Strategieversion oder Quelle ist nicht verfügbar.',
    unauthorized: 'Ihre lokale Sitzung fehlt oder ist abgelaufen. Aktivieren Sie die Sitzung unter „Daten und Betrieb“.',
    offline: 'Die lokale Verbindung ist unterbrochen. Versuchen Sie es erneut.',
  };
  readonly roles: Record<string, string> = ROLES;
  readonly evidenceStatus: Record<string, string> = STATUS;
  readonly modes: Record<string, string> = MODES;
  readonly candidates: Record<string, string> = CANDIDATES;
  readonly instruments = computed(() => [...new Set(this.page()?.items.flatMap(item => item.instrumentReferences) ?? [])].sort());
  readonly visible = computed(() => {
    const term = this.term().trim().toLocaleLowerCase('de');
    return (this.page()?.items ?? []).filter(item =>
      (!this.filterInstrument() || item.instrumentReferences.includes(this.filterInstrument())) &&
      (!term || [item.title, item.strategyId, item.explanation].some(text => text.toLocaleLowerCase('de').includes(term))),
    );
  });
  readonly evidence = computed(() => this.detail()?.historicalEvidence ?? []);
  readonly eligibleEvidence = computed(() => this.evidence().filter(usablePaperEvidence));
  readonly paperInstruments = computed(() => [...new Set(this.eligibleEvidence().map(item => item.instrument))]);
  readonly matchingEvidence = computed(() => this.eligibleEvidence().filter(item => item.instrument === this.instrument()));
  readonly evidenceForPaper = computed(() => this.matchingEvidence().find(item => item.resultId === this.evidenceId()));
  readonly researchLink = computed(() => {
    const strategy = this.detail();
    const instrument = this.researchInstrument();
    if (!strategy || strategy.researchStatus !== 'AVAILABLE' ||
        !Object.values(QuantLabStrategyId).some(id => id === strategy.strategyId) || strategy.version !== 1 ||
        !strategy.instrumentReferences.includes(instrument)) return null;
    return { quantStrategy: strategy.strategyId, quantStrategyVersion: strategy.version, quantInstrument: instrument };
  });
  readonly pair = computed(() => {
    const left = this.evidence().find(item => item.resultId === this.compareLeft());
    const right = this.evidence().find(item => item.resultId === this.compareRight());
    if (!left || !right || left === right) return null;
    const differences: string[] = [];
    if (left.instrument !== right.instrument) differences.push('Instrument');
    if (left.researchMode !== right.researchMode) differences.push('Forschungsmodus');
    if (left.researchRole !== right.researchRole) differences.push('Zeitrolle');
    if (left.startAt !== right.startAt || left.endAt !== right.endAt) differences.push('Zeitraum');
    if (left.datasetRevision !== right.datasetRevision) differences.push('Datasetrevision');
    if (left.phaseRevision !== right.phaseRevision) differences.push('Phasenrevision');
    if (left.feeUsd !== right.feeUsd || left.slippageBps !== right.slippageBps) differences.push('Kostenannahmen');
    const comparable = !differences.length && left.status === 'COMPLETE' && right.status === 'COMPLETE' &&
      left.comparisonKey !== null && left.comparisonKey === right.comparisonKey;
    return { left, right, comparable, differences };
  });
  readonly paperProof = computed(() => {
    if (this.expired()) return null;
    const strategy = this.checked();
    const item = this.evidenceForPaper();
    return strategy && item ? this.proof(strategy, item) : null;
  });
  readonly handoffBack = computed(() => this.handoff ?? (this.detail()
    ? { strategyId: this.detail()!.strategyId, version: this.detail()!.version } : null));

  ngOnInit(): void {
    this.destroy.onDestroy(() => {
      clearTimeout(this.expiry);
      this.active?.unsubscribe();
      this.paperRequest?.unsubscribe();
    });
    combineLatest([this.route.data, this.route.paramMap, this.route.queryParamMap])
      .pipe(takeUntilDestroyed(this.destroy)).subscribe(([data, params, query]) => {
        this.screen.set(data['screen']);
        this.catalogue = this.screen() === 'catalog' ? readCatalog(query) : null;
        this.handoff = this.screen() === 'handoff' ? readPaperStrategyBinding(query) : null;
        this.selection = this.screen() === 'detail' ? readSelection(params.get('strategyId'), query) : null;
        this.term.set('');
        this.filterInstrument.set('');
        this.reload();
      });
  }

  reload(): void {
    this.active?.unsubscribe();
    this.clearCheck();
    this.page.set(null);
    this.detail.set(null);
    this.compareLeft.set('');
    this.compareRight.set('');
    this.researchInstrument.set('');
    this.instrument.set('');
    this.evidenceId.set('');
    this.failure.set(null);
    this.loading.set(false);
    if (this.catalogue) this.loadPage();
    else if (this.selection) this.readDetail(this.selection);
    else if (this.handoff) this.readHandoff(this.handoff);
    else this.failure.set('invalid');
  }

  loadPage(append = false): void {
    const catalogue = this.catalogue;
    const previous = append ? this.page() : null;
    const cursor = previous?.nextCursor;
    if (!catalogue || this.loading() || (append && !cursor)) return;
    this.subscribe(this.api.listInvestmentStrategies(
      catalogue.context, catalogue.demoRunId, PAGE, cursor ?? undefined, 'body', false, DIRECT,
    ), page => {
      if (!readPage(page, catalogue)) { this.page.set(null); this.failure.set('unavailable'); return; }
      if (previous && (page.snapshotId !== previous.snapshotId || page.nextCursor === previous.nextCursor ||
          page.items.some(item => previous.items.some(old => old.strategyId === item.strategyId && old.version === item.version)))) {
        this.page.set(null);
        this.failure.set('conflict');
        return;
      }
      this.page.set(previous ? { ...page, items: [...previous.items, ...page.items] } : page);
    });
  }

  private readDetail(selection: StrategySelection): void {
    this.subscribe(this.api.getInvestmentStrategy(
      selection.id, selection.version, undefined, undefined, 'body', false, DIRECT,
    ), strategy => {
      if (!validStrategy(strategy, selection)) { this.failure.set('unavailable'); return; }
      this.detail.set(strategy);
      this.researchInstrument.set(strategy.instrumentReferences.length === 1 ? strategy.instrumentReferences[0] : '');
    });
  }

  private subscribe<T>(request: Observable<T>, receive: (result: T) => void): void {
    this.loading.set(true);
    this.active = request.pipe(takeUntilDestroyed(this.destroy)).subscribe({
      next: result => { this.loading.set(false); receive(result); },
      error: error => { this.loading.set(false); this.page.set(null); this.failure.set(classify(error)); },
    });
  }

  updateInstrument(instrument: string): void {
    this.clearCheck();
    this.instrument.set(instrument);
    this.evidenceId.set('');
  }

  updateEvidence(id: string): void {
    this.clearCheck();
    this.evidenceId.set(id);
  }

  checkPaper(): void {
    const selected = this.evidenceForPaper();
    const selection = this.selection;
    if (!selection || !selected || this.checking()) return;
    this.clearCheck();
    this.checking.set(true);
    this.paperRequest = this.api.getInvestmentStrategy(
      selection.id, selection.version, selected.instrument, selected.resultId, 'body', false, DIRECT,
    ).pipe(takeUntilDestroyed(this.destroy)).subscribe({
      next: strategy => {
        this.checking.set(false);
        if (!validStrategy(strategy, selection) || strategy.paperCheck?.instrument !== selected.instrument ||
            !isUtc(strategy.paperCheck.checkedAt) || !Array.isArray(strategy.paperCheck.reasonCodes)) { this.checkFailure.set('unavailable'); return; }
        if (!this.sameEvidence(strategy, selected)) { this.checkFailure.set('conflict'); return; }
        this.checked.set(strategy);
        const proof = this.proof(strategy, selected);
        if (proof) this.expireAt(strategy.paperEligibility!.validUntil);
      },
      error: error => { this.checking.set(false); this.checkFailure.set(classify(error)); },
    });
  }

  private sameEvidence(strategy: Strategy, item: Evidence): boolean {
    return strategy.historicalEvidence?.some(value => value.resultId === item.resultId &&
      value.reportId === item.reportId && value.resultVersion === item.resultVersion &&
      value.instrument === item.instrument && usablePaperEvidence(value)) ?? false;
  }

  private proof(strategy: Strategy, item: Evidence): PaperStrategyBinding | null {
    const eligibility = strategy.paperEligibility;
    if (strategy.paperCheck?.status !== 'ELIGIBLE' || strategy.paperCheck.instrument !== item.instrument ||
        !eligibility || eligibility.status !== 'ELIGIBLE' || eligibility.instrument !== item.instrument ||
        !opaque(eligibility.eligibilityId) || !positive(eligibility.revision) ||
        !positive(eligibility.accountGeneration) || !positive(eligibility.policyVersion) ||
        !isUtc(eligibility.checkedAt) || !isUtc(eligibility.validUntil) ||
        eligibility.checkedAt !== strategy.paperCheck.checkedAt || Date.parse(eligibility.validUntil) <= Date.now() ||
        !Array.isArray(eligibility.dataReferences) ||
        !eligibility.dataReferences.some(ref => ref.kind === 'REPORT' && ref.id === item.reportId &&
          ref.version === item.resultVersion) ||
        !opaque(item.reportId) || !usablePaperEvidence(item) || !this.sameEvidence(strategy, item)) return null;
    return {
      context: 'ALPACA_PAPER', strategyId: strategy.strategyId, version: strategy.version,
      instrument: item.instrument, evidenceId: item.resultId, evidenceVersion: item.resultVersion, reportId: item.reportId,
      eligibilityId: eligibility.eligibilityId, eligibilityRevision: eligibility.revision,
    };
  }

  private readHandoff(binding: PaperStrategyBinding): void {
    const selection = { id: binding.strategyId, version: binding.version };
    this.subscribe(this.api.getInvestmentStrategy(
      selection.id, selection.version, binding.instrument, binding.evidenceId, 'body', false, DIRECT,
    ), strategy => {
      if (!validStrategy(strategy, selection)) { this.failure.set('unavailable'); return; }
      this.detail.set(strategy);
      const item = strategy.historicalEvidence?.find(value => value.resultId === binding.evidenceId);
      const proof = item && this.proof(strategy, item);
      if (!proof || proof.instrument !== binding.instrument || proof.eligibilityId !== binding.eligibilityId || proof.eligibilityRevision !== binding.eligibilityRevision ||
          proof.evidenceVersion !== binding.evidenceVersion || proof.reportId !== binding.reportId) {
        this.failure.set('conflict');
        return;
      }
      this.checked.set(strategy);
      this.expireAt(strategy.paperEligibility!.validUntil);
    });
  }

  private clearCheck(): void {
    this.paperRequest?.unsubscribe();
    this.checking.set(false);
    clearTimeout(this.expiry);
    this.checked.set(null);
    this.checkFailure.set(null);
    this.expired.set(false);
  }

  private expireAt(timestamp: string): void {
    clearTimeout(this.expiry);
    this.expiry = setTimeout(() => this.expired.set(true), Math.max(0, Date.parse(timestamp) - Date.now()));
  }

  reason(code: string): string {
    return ({
      STRATEGY_INELIGIBLE: 'Die Paper-Konfiguration belegt für diese Strategie und dieses Instrument keine aktuelle Eignung.',
      RECONCILIATION_REQUIRED: 'Der aktuelle Kontoabgleich fehlt.',
      STALE_EVIDENCE: 'Der Eignungsbeleg ist veraltet.',
      CAPABILITY_UNAVAILABLE: 'Die notwendige Fähigkeit ist derzeit nicht verfügbar.',
      VERSION_CONFLICT: 'Die bestätigte Version hat sich geändert.',
      SOURCE_REVISION_UNAVAILABLE: 'Die bestätigte Quellrevision fehlt.',
      RESOURCE_NOT_FOUND: 'Der ausgewählte Beleg konnte nicht bestätigt werden.',
      DIVIDENDS_EXCLUDED: 'Dividenden sind nicht enthalten.',
      PRICE_ONLY: 'Nur die Kursentwicklung wurde berücksichtigt.',
      IEX_PARTIAL_MARKET: 'IEX bildet nur einen Ausschnitt des Marktes ab.',
      NO_STATISTICAL_GUARANTEE: 'Das Ergebnis bietet keine statistische Garantie.',
      NO_TRADING_AUTHORIZATION: 'Der Bericht erteilt keine Handelsfreigabe.',
      EXTERNAL_KNOWLEDGE_UNKNOWN: 'Der damalige externe Wissensstand ist unbekannt.',
      PHASE_RESETS: 'Jede Testphase beginnt mit einem eigenen Ausgangszustand.',
      NOT_TRAINABLE: 'Das Ergebnis darf nicht für Training verwendet werden.',
      NOT_STRICT_PIT: 'Der Lauf nutzt keinen strikten historischen Datenstand.',
      EX_POST_REVISIONS: 'Die Daten enthalten nachträgliche Revisionen.',
      SURVIVORSHIP_BIAS: 'Die Auswahl kann durch überlebende Titel verzerrt sein.',
      NO_FILLS: 'Im Test wurden keine Ausführungen verbucht.',
      NO_EXPOSURE: 'Im Test bestand kein Marktengagement.',
      LOW_BAR_EXPOSURE: 'Die Strategie war nur in wenigen Kursintervallen investiert.',
      FEW_POSITION_ENTRIES: 'Die Strategie eröffnete nur wenige Positionen.',
      FLAT_LIKE_NET_RETURN: 'Die Nettorendite lag nahe null.',
      NO_RESULTS: 'Für diese Auswahl sind keine Ergebnisse veröffentlicht.',
    } as Record<string, string>)[code] ?? code;
  }
}
