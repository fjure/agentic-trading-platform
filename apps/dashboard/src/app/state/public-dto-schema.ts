import type {
  ModeState, RiskPolicy, SupervisorSnapshot, InvestmentPortfolioMetricsV1, InvestmentPositionViewV1, InvestmentInsightV1, InvestmentInsightsViewV1, InvestmentPortfolioAnalysisV1,
} from '../api/generated/control-api/model/models';
import { AgentProcessingState } from '../api/generated/control-api/model/agentProcessingState';
import { AgentProviderId } from '../api/generated/control-api/model/agentProviderId';
import { PortfolioProcessingFindingV1 } from '../api/generated/control-api/model/portfolioProcessingFindingV1';
import { PortfolioProcessingResultV1ExplanationsInner } from '../api/generated/control-api/model/portfolioProcessingResultV1ExplanationsInner';
import type { PortfolioProcessingPreviewV1, PortfolioProcessingResultV1, PortfolioProcessingStatusV1 } from '../api/generated/control-api/model/models';
import { InvestmentAllowedActionV1 } from '../api/generated/control-api/model/investmentAllowedActionV1';
import { InvestmentContextV1 } from '../api/generated/control-api/model/investmentContextV1';
import { InvestmentMetricValueV1 } from '../api/generated/control-api/model/investmentMetricValueV1';
import { InvestmentPortfolioViewV1 } from '../api/generated/control-api/model/investmentPortfolioViewV1';
import { InvestmentReasonCodeV1 } from '../api/generated/control-api/model/investmentReasonCodeV1';
import { InvestmentSourceReferenceV1 } from '../api/generated/control-api/model/investmentSourceReferenceV1';
import { ReasonCode } from '../api/generated/control-api/model/reasonCode';
import type { HistoryItem, Resource } from './supervisor.models';

/** The generated client types do not validate JSON at runtime. Only projected fields enter shared state. */
type Shape =
  | { kind: 'text'; max: number; pattern?: RegExp }
  | { kind: 'integer'; min: number }
  | { kind: 'boolean' }
  | { kind: 'enum'; values: readonly (string | boolean)[] }
  | { kind: 'object'; fields: Record<string, Shape> }
  | { kind: 'array'; item: Shape; max: number }
  | { kind: 'map'; item: Shape; max: number; key: RegExp }
  | { kind: 'nullable'; item: Shape }
  | { kind: 'optional'; item: Shape };

const text = (max = 1024, pattern?: RegExp): Shape => ({ kind: 'text', max, pattern });
const integer = (min = 0): Shape => ({ kind: 'integer', min });
const boolean: Shape = { kind: 'boolean' };
const enumeration = (...values: (string | boolean)[]): Shape => ({ kind: 'enum', values });
const object = (fields: Record<string, Shape>): Shape => ({ kind: 'object', fields });
const array = (item: Shape, max = 200): Shape => ({ kind: 'array', item, max });
const map = (item: Shape, max = 128, key = /^[A-Za-z0-9_.-]{1,64}$/): Shape => ({ kind: 'map', item, max, key });
const nullable = (item: Shape): Shape => ({ kind: 'nullable', item });
const optional = (item: Shape): Shape => ({ kind: 'optional', item });

const decimal = text(64, /^-?(0|[1-9][0-9]{0,19})(\.[0-9]{1,18})?$/);
const fraction = text(32, /^(0(\.[0-9]{1,18})?|1(\.0{1,18})?)$/);
const timestamp = text(64, /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$/);
const traceId = text(32, /^[0-9a-f]{32}$/);
const cursor = text(256);
const reasonCode = { kind: 'enum', values: Object.values(ReasonCode) } as const satisfies Shape;
const quality = enumeration('VALID', 'STALE', 'GAP', 'CONFLICT', 'INVALID');

const modeState = object({
  mode: enumeration('DISABLED', 'REPLAY', 'SHADOW', 'PAPER'),
  pauseNew: boolean,
  killSwitch: boolean,
  health: enumeration('HEALTHY', 'DEGRADED', 'UNAVAILABLE'),
  reconciliation: enumeration('CURRENT', 'PENDING', 'MISMATCH'),
  changedAt: timestamp,
  traceId,
});

const riskPolicy = object({
  maxPositionsPerInstrument: integer(1),
  maxOpenPositions: integer(1),
  maxPositionEquityFraction: fraction,
  maxDailyLossFraction: fraction,
  version: integer(1),
  simulationOnly: enumeration(true),
  effectiveAt: timestamp,
  changedAt: timestamp,
  changedBy: text(256),
  auditEventId: text(256),
});

const agentRun = object({
  id: text(256), role: enumeration('MARKET_INTELLIGENCE', 'QUANT_RESEARCH', 'PORTFOLIO_PLANNER', 'WORKER'),
  status: enumeration('RUNNING', 'SUCCEEDED', 'FAILED', 'DEAD_LETTER'),
  startedAt: timestamp, heartbeatAt: timestamp, traceId,
});

const order = object({
  id: text(256), proposalId: text(256), riskDecisionId: text(256), instrument: text(256),
  status: enumeration('CREATED', 'RISK_RESERVED', 'SUBMITTING', 'ACKNOWLEDGED', 'PARTIALLY_FILLED', 'FILLED', 'REJECTED', 'CANCEL_PENDING', 'CANCELED', 'UNKNOWN'),
  requestedQuantity: decimal, filledQuantity: decimal, averageFillPrice: optional(decimal),
  reconciliation: enumeration('CURRENT', 'PENDING', 'MISMATCH'), updatedAt: timestamp, traceId,
});

const snapshot = object({
  asOf: timestamp, cursor, mode: modeState, paperAccount: text(256),
  connections: map(enumeration('HEALTHY', 'DEGRADED', 'UNAVAILABLE'), 32),
  portfolioEquity: decimal, workers: array(agentRun), recentOrders: array(order),
  portfolioCash: optional(decimal),
  positions: optional(array(object({ instrument: text(96), quantity: decimal, averagePrice: optional(decimal) }))),
});

const opaqueId = text(128, /^[A-Za-z0-9._:-]+$/);
const investmentSource = object({
  kind: enumeration(...Object.values(InvestmentSourceReferenceV1.KindEnum)),
  id: opaqueId,
  version: nullable(integer(1)),
});
const investmentSources = array(investmentSource, 100);
const investmentContext = object({
  context: enumeration(...Object.values(InvestmentContextV1)),
  namespace: enumeration('demo', 'fake', 'alpaca-paper'),
  demoRunId: optional(opaqueId),
});
const investmentReasons = array(enumeration(...Object.values(InvestmentReasonCodeV1)), 32);
const investmentMetric = object({
  value: nullable(decimal),
  currency: enumeration(...Object.values(InvestmentMetricValueV1.CurrencyEnum)),
  unit: enumeration(...Object.values(InvestmentMetricValueV1.UnitEnum)),
  methodVersion: opaqueId,
  availability: enumeration(...Object.values(InvestmentMetricValueV1.AvailabilityEnum)),
  reasonCodes: investmentReasons,
  asOf: nullable(timestamp),
  sourceReferences: investmentSources,
  nativeAmount: optional(object({
    currency: text(3, /^(?!USD$)[A-Z]{3}$/),
    value: decimal,
    asOf: timestamp,
    availability: enumeration('AVAILABLE', 'STALE'),
  })),
});
const investmentPosition = object({
  instrument: text(32, /^.{1,32}$/),
  ledgerVersion: nullable(integer(1)),
  quantity: investmentMetric, averagePrice: investmentMetric, costBasis: investmentMetric,
  realizedPnl: investmentMetric, marketValue: investmentMetric, unrealizedPnl: investmentMetric,
  weight: investmentMetric, sourceReferences: investmentSources,
});
const investmentPortfolio = object({
  schemaVersion: enumeration('1'),
  contextReference: investmentContext,
  observedAt: timestamp,
  snapshotId: opaqueId,
  snapshotVersion: integer(1),
  accountGeneration: nullable(integer(1)),
  portfolioLedgerVersion: nullable(integer(1)),
  asOf: nullable(timestamp),
  quality: enumeration(...Object.values(InvestmentPortfolioViewV1.QualityEnum)),
  reconciliation: enumeration(...Object.values(InvestmentPortfolioViewV1.ReconciliationEnum)),
  metrics: object({
    cash: investmentMetric, equity: investmentMetric, exposure: investmentMetric,
    realizedPnl: investmentMetric, marketValue: investmentMetric, unrealizedPnl: investmentMetric,
    dailyReturn: investmentMetric, totalReturn: investmentMetric, drawdown: investmentMetric,
  }),
  positions: nullable(array(investmentPosition, 100)),
  marketEvidence: investmentSources,
  blockers: investmentReasons,
  sourceReferences: investmentSources,
  nextCursor: optional(nullable(text(1024, /^.+$/))),
  reconciliationAt: optional(nullable(timestamp)),
});

export type PortfolioMetric = Omit<InvestmentMetricValueV1, 'value' | 'asOf' | 'nativeAmount'> & {
  value: string | null;
  asOf: string | null;
  nativeAmount?: { currency: string; value: string; asOf: string; availability: 'AVAILABLE' | 'STALE' };
};
type MetricFields<T> = {
  [Key in keyof T]: T[Key] extends InvestmentMetricValueV1 ? PortfolioMetric : T[Key];
};
export type PortfolioPosition = MetricFields<InvestmentPositionViewV1>;
export type PortfolioView = Omit<InvestmentPortfolioViewV1, 'metrics' | 'positions'> & {
  metrics: MetricFields<InvestmentPortfolioMetricsV1>;
  positions: PortfolioPosition[] | null;
};

export function projectInvestmentPortfolio(input: unknown): PortfolioView {
  const portfolio = project(investmentPortfolio, input) as PortfolioView;
  const metrics = [
    ...Object.values(portfolio.metrics),
    ...(portfolio.positions ?? []).flatMap(position => [
      position.quantity, position.averagePrice, position.costBasis, position.realizedPnl,
      position.marketValue, position.unrealizedPnl, position.weight,
    ]),
  ];
  validInvestmentMetrics(metrics);
  return portfolio;
}

const insight = object({
  insightId: opaqueId, methodVersion: opaqueId,
  title: text(160, /\S/), explanation: text(2000, /\S/),
  availability: enumeration('AVAILABLE', 'UNAVAILABLE', 'STALE'),
  reasonCodes: investmentReasons, periodStart: nullable(timestamp), periodEnd: nullable(timestamp),
  metrics: array(investmentMetric, 20), inputReferences: investmentSources,
  limitations: array(text(300, /\S/), 20),
  allowedActions: array(object({
    kind: enumeration(...Object.values(InvestmentAllowedActionV1.KindEnum)),
    resource: investmentSource, reasonCodes: investmentReasons,
  }), 10),
});
const insightsBinding = {
  schemaVersion: enumeration('1'), contextReference: investmentContext,
  snapshotId: opaqueId, snapshotVersion: integer(1), methodVersion: opaqueId,
  insights: array(insight, 30),
};
const investmentInsights = object({ ...insightsBinding, observedAt: timestamp });
const investmentAnalysis = object({
  ...insightsBinding, analysisId: opaqueId, version: integer(1), createdAt: timestamp,
  traceId, sourceReferences: investmentSources,
  externalExplanationAvailability: enumeration('UNAVAILABLE', 'REQUIRES_DECISION', 'AVAILABLE'),
  reasonCodes: investmentReasons,
});

type Insight = Omit<InvestmentInsightV1, 'metrics'> & { metrics: PortfolioMetric[] };
export type InsightsView = Omit<InvestmentInsightsViewV1, 'insights'> & { insights: Insight[] };
export type PortfolioAnalysis = Omit<InvestmentPortfolioAnalysisV1, 'insights'> & { insights: Insight[] };

function validInvestmentMetrics(metrics: PortfolioMetric[]): void {
  if (metrics.some(metric =>
    (metric.value === null) !== (metric.availability === 'UNAVAILABLE') ||
    (metric.availability !== 'AVAILABLE' && !metric.reasonCodes.length) ||
    (metric.nativeAmount && (metric.value !== null || metric.unit !== 'USD'))
  )) throw new InvalidPublicDto();
}

function checkInsights(insights: Insight[]): void {
  if (new Set(insights.map(item => item.insightId)).size !== insights.length) throw new InvalidPublicDto();
  validInvestmentMetrics(insights.flatMap(item => item.metrics));
}

export function projectInvestmentInsights(input: unknown): InsightsView {
  const view = project(investmentInsights, input) as InsightsView;
  checkInsights(view.insights);
  return view;
}

export function projectPortfolioAnalysis(input: unknown): PortfolioAnalysis {
  const analysis = project(investmentAnalysis, input) as PortfolioAnalysis;
  checkInsights(analysis.insights);
  return analysis;
}

const explanationPurpose = enumeration('PORTFOLIO_EXPLANATION_V1');
const explanationBinding = {
  purpose: explanationPurpose, analysisId: opaqueId, analysisVersion: integer(1),
};
const explanationContext = object({
  ...explanationBinding, previewId: opaqueId,
  purposeVersion: integer(1), projectorVersion: integer(1), schemaVersion: integer(1),
  agentVersion: integer(1), toolPolicyVersion: integer(1), profileGeneration: integer(1),
  credentialGeneration: integer(1), modelGeneration: integer(1), policyGeneration: integer(1),
  pricePolicyVersion: integer(1), budgetPolicyVersion: integer(1),
  projectionHash: text(64, /^[0-9a-f]{64}$/), projectionBinding: text(256, /^.+$/),
  provider: enumeration(...Object.values(AgentProviderId)),
  profileId: opaqueId, modelId: opaqueId, agentId: opaqueId,
  toolAllowlist: array(enumeration('READ_APPROVED_PORTFOLIO_FINDINGS'), 1),
  dataClasses: array(enumeration('MINIMIZED_PORTFOLIO_FINDINGS'), 1),
  projection: object({
    purpose: explanationPurpose, schemaVersion: enumeration('1'),
    projectorVersion: opaqueId, methodVersion: opaqueId,
    findings: array(object({
      findingReference: object({ kind: enumeration('PORTFOLIO_ANALYSIS'), id: opaqueId, version: integer(1) }),
      code: enumeration(...Object.values(PortfolioProcessingFindingV1.CodeEnum)),
      availability: enumeration('AVAILABLE', 'STALE', 'UNAVAILABLE'),
      unit: enumeration('USD', 'QUANTITY', 'RATIO', 'NONE'), value: nullable(decimal),
    }), 30),
  }),
  observedAt: timestamp, validUntil: timestamp, costCurrency: enumeration('USD'),
  costUpperBound: text(64, /^(0|[1-9][0-9]{0,19})(\.[0-9]{1,18})?$/),
  costDecisionReference: opaqueId,
});
const explanationStatus = object({
  ...explanationBinding, state: enumeration(...Object.values(AgentProcessingState)),
  delivery: enumeration('NOT_SENT', 'MAY_HAVE_BEEN_SENT', 'SENT'),
  costState: enumeration('NOT_INCURRED', 'KNOWN', 'UNKNOWN'),
  receiptId: nullable(opaqueId), previewConsumed: boolean, revokedAt: nullable(timestamp),
  runId: nullable(opaqueId), resultReference: nullable(investmentSource), reasonCodes: investmentReasons,
  previewProfile: optional(object({
    profileId: opaqueId, profileGeneration: integer(1),
    provider: enumeration(...Object.values(AgentProviderId)),
    modelId: opaqueId, modelGeneration: integer(1),
  })),
});

const explanationResult = object({
  schemaVersion: enumeration('1'), resultId: opaqueId, analysisId: opaqueId, analysisVersion: integer(1),
  explanations: array(object({
    findingId: opaqueId, template: enumeration(...Object.values(PortfolioProcessingResultV1ExplanationsInner.TemplateEnum)),
  }), 30),
});

export function projectExplanationResult(input: unknown): PortfolioProcessingResultV1 {
  const result = project(explanationResult, input) as PortfolioProcessingResultV1;
  if (!result.explanations.length ||
      new Set(result.explanations.map(item => item.findingId)).size !== result.explanations.length) {
    throw new InvalidPublicDto();
  }
  return result;
}

export function projectExplanationPreview(input: unknown): PortfolioProcessingPreviewV1 {
  const preview = project(explanationContext, input) as PortfolioProcessingPreviewV1;
  if (!preview.projection.findings.length || !preview.toolAllowlist.length || !preview.dataClasses.length ||
      preview.projection.findings.some(item => item.findingReference.version !== preview.analysisVersion ||
        (item.value !== null && (item.unit === 'NONE' || item.availability === 'UNAVAILABLE')))) {
    throw new InvalidPublicDto();
  }
  return preview;
}

export function projectExplanationStatus(input: unknown): PortfolioProcessingStatusV1 {
  return project(explanationStatus, input) as PortfolioProcessingStatusV1;
}

const marketState = object({
  id: text(256), instrument: text(256), market: enumeration('US_EQUITY', 'CRYPTO'),
  interval: enumeration('PT15M'),
  bar: object({
    startAt: timestamp, endAt: timestamp, open: decimal, high: decimal,
    low: decimal, close: decimal, volume: decimal, closed: enumeration(true),
  }),
  eventTime: timestamp, receivedAt: timestamp, availableAt: timestamp, asOf: timestamp,
  features: map(decimal),
  evidence: object({
    neutral: enumeration(true), sources: array(text(256), 100), availableAt: timestamp,
    conflicts: array(text(256), 100), quality,
  }),
  spread: decimal, quality,
  portfolio: object({ equity: decimal, cash: decimal }),
  position: object({ quantity: decimal, averagePrice: optional(decimal) }),
  traceId,
});

const typedAnswers = object({
  regime: object({
    kind: enumeration('CHOICE'), questionVersion: text(256),
    choice: enumeration('TREND', 'RANGE', 'UNCERTAIN'), confidence: fraction,
    distribution: object({ TREND: fraction, RANGE: fraction, UNCERTAIN: fraction }),
  }),
  evidenceQuality: object({
    kind: enumeration('SCORE'), questionVersion: text(256),
    score: text(32, /^([0-8](\.[0-9]{1,18})?|9(\.0{1,18})?)$/),
    legend: map(text(256), 10, /^[0-9]$/),
    distribution: map(fraction, 10, /^[0-9]$/), confidence: fraction,
  }),
  signalConflict: object({ kind: enumeration('NOUL'), questionVersion: text(256), noul: fraction }),
  shadowDirection: optional(object({
    kind: enumeration('CHOICE'), questionVersion: text(256),
    choice: enumeration('LONG', 'FLAT', 'ABSTAIN'), confidence: fraction,
    distribution: object({ LONG: fraction, FLAT: fraction, ABSTAIN: fraction }),
  })),
});

const decision = object({
  id: text(256), marketStateId: text(256), choice: enumeration('LONG', 'FLAT', 'ABSTAIN'),
  typedAnswers: nullable(typedAnswers), confidence: nullable(fraction),
  distribution: nullable(map(fraction, 16)),
  regime: nullable(enumeration('TREND', 'RANGE', 'UNCERTAIN')),
  evidenceQuality: nullable(text(256)), signalConflict: nullable(text(256)),
  shadowChoice: optional(enumeration('LONG', 'FLAT', 'ABSTAIN')),
  modelId: nullable(text(256)), promptVersion: text(256), questionVersion: text(256),
  configVersion: text(256), inputHash: text(256), latencyMs: integer(),
  apiUnits: nullable(decimal), inputTokens: optional(nullable(integer())),
  outputTokens: optional(nullable(integer())), estimatedCost: nullable(decimal),
  validUntil: timestamp, traceId, reasonCode,
});

const proposal = object({
  id: text(256), decisionId: text(256), marketStateId: text(256), instrument: text(256),
  target: enumeration('LONG', 'FLAT'), quantity: decimal,
  rationaleCodes: optional(array(reasonCode, 50)), createdAt: timestamp, validUntil: timestamp, traceId,
});

const riskDecision = object({
  id: text(256), proposalId: text(256), approved: boolean, reasonCode,
  reasonCodes: array(reasonCode, 50), policyVersion: integer(1),
  exposureSnapshot: object({ equity: decimal, grossNotional: decimal, reservedNotional: decimal }),
  reservationId: optional(text(256)), decidedAt: timestamp, validUntil: timestamp, traceId,
});

const audit = object({
  id: text(256), occurredAt: timestamp, actor: text(256), action: text(256),
  outcome: enumeration('ACCEPTED', 'REFUSED', 'OBSERVED'), reasonCode,
  policyVersion: optional(integer(1)), traceId,
});

const cost = object({
  id: text(256), provider: text(256), observedAt: timestamp,
  currency: text(3, /^[A-Z]{3}$/), amount: nullable(decimal), traceId,
});

const itemShapes: Record<Resource, Shape> = {
  'market-states': marketState, decisions: decision, proposals: proposal,
  'risk-decisions': riskDecision, orders: order, audit, runs: agentRun, costs: cost,
};

export class InvalidPublicDto extends Error {
  constructor() { super('Invalid public DTO'); }
}

function project(shape: Shape, input: unknown): unknown {
  if (shape.kind === 'optional') return project(shape.item, input);
  if (shape.kind === 'nullable') return input === null ? null : project(shape.item, input);
  if (shape.kind === 'text') {
    if (typeof input !== 'string' || input.length > shape.max ||
        (shape.pattern && !shape.pattern.test(input))) throw new InvalidPublicDto();
    return input;
  }
  if (shape.kind === 'integer') {
    if (typeof input !== 'number' || !Number.isSafeInteger(input) || input < shape.min) throw new InvalidPublicDto();
    return input;
  }
  if (shape.kind === 'boolean') {
    if (typeof input !== 'boolean') throw new InvalidPublicDto();
    return input;
  }
  if (shape.kind === 'enum') {
    if (!shape.values.includes(input as string | boolean)) throw new InvalidPublicDto();
    return input;
  }
  if (shape.kind === 'array') {
    if (!Array.isArray(input) || input.length > shape.max) throw new InvalidPublicDto();
    return input.map(value => project(shape.item, value));
  }
  if (typeof input !== 'object' || input === null || Array.isArray(input)) throw new InvalidPublicDto();
  const source = input as Record<string, unknown>;
  const output: Record<string, unknown> = Object.create(null);
  if (shape.kind === 'map') {
    const keys = Object.keys(source);
    if (keys.length > shape.max) throw new InvalidPublicDto();
    for (const key of keys) {
      if (!shape.key.test(key) || key === '__proto__' || key === 'constructor' || key === 'prototype') {
        throw new InvalidPublicDto();
      }
      output[key] = project(shape.item, source[key]);
    }
    return output;
  }
  for (const [key, field] of Object.entries(shape.fields)) {
    if (!Object.prototype.hasOwnProperty.call(source, key)) {
      if (field.kind === 'optional') continue;
      throw new InvalidPublicDto();
    }
    output[key] = project(field, source[key]);
  }
  return output;
}

export function projectSnapshot(input: unknown): SupervisorSnapshot {
  return project(snapshot, input) as SupervisorSnapshot;
}

export function projectPolicy(input: unknown): RiskPolicy {
  return project(riskPolicy, input) as RiskPolicy;
}

export function projectMode(input: unknown): ModeState {
  return project(modeState, input) as ModeState;
}

export function projectPage(resource: Resource, input: unknown): { items: HistoryItem[]; nextCursor: string | null } {
  return project(object({ items: array(itemShapes[resource]), nextCursor: nullable(cursor) }), input) as {
    items: HistoryItem[]; nextCursor: string | null;
  };
}
