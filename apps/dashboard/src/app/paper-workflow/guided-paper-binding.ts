import type {
  InvestmentStrategyViewV1, PaperGuidedLimitOrderRequestV1, PaperLimitPreviewProofBasisV1, PaperLimitPreviewRequestV1, PaperLimitPreviewV1,
  PaperPreviewProvenanceV1, PaperSymbol,
} from '../api/generated/control-api';
import { strategyIdPattern, type PaperStrategyBinding } from '../research/strategy-discovery/strategy-link';

export const DIRECT_PAPER = { transferCache: false };
export const PAPER_QUANTITY = /^(?=.*[1-9])(?:0|[1-9][0-9]{0,19})(?:\.[0-9]{1,9})?$/;
export const PAPER_PRICE = /^(?=.*[1-9])(?:0|[1-9][0-9]{0,19})(?:\.[0-9]{1,6})?$/;
export const PAPER_OPERATION_ID = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;
const UTC = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$/;
const BUDGET = /^(?=.*[1-9])(?:(?:0|[1-9][0-9]{0,5})(?:\.[0-9]{1,18})?|1000000(?:\.0{1,18})?)$/;
const SHA = /^[a-f0-9]{64}$/;
export function isUtc(value: unknown): value is string {
  return typeof value === 'string' && UTC.test(value) && Number.isFinite(Date.parse(value));
}
export function symbolSupported(symbol: unknown): symbol is PaperSymbol {
  return symbol === 'SPY' || symbol === 'QQQ';
}
const positive = (n: unknown) => Number.isSafeInteger(n) && Number(n) > 0;
const identifier = (value: unknown) => typeof value === 'string' && strategyIdPattern.test(value);
export function isReasonArray(value: unknown): value is string[] {
  return Array.isArray(value) && value.length <= 100 && value.every(reason => typeof reason === 'string' && /^[A-Z0-9_]{1,128}$/.test(reason));
}
export const revisions = ['credentialGeneration', 'accountGeneration', 'policyVersion',
  'profileVersion', 'budgetVersion', 'limitPolicyVersion'] as const;
export const sources = ['portfolioLedgerVersion', 'marketStateId', 'quoteId', 'evidenceHash'] as const;

export function validBasis(basis: PaperLimitPreviewProofBasisV1, observedAt: string): boolean {
  return revisions.every(key => positive(basis[key])) && positive(basis.portfolioLedgerVersion) &&
    identifier(basis.quoteId) && identifier(basis.marketStateId) && typeof basis.evidenceHash === 'string' &&
    SHA.test(basis.evidenceHash) && typeof basis.riskBudget === 'string' && BUDGET.test(basis.riskBudget) &&
    isUtc(basis.validUntil) && Date.parse(basis.validUntil) > Math.max(Date.now(), Date.parse(observedAt));
}

export function checkedProvenance(strategy: InvestmentStrategyViewV1, link: PaperStrategyBinding): PaperPreviewProvenanceV1 | null {
  const proof = strategy?.paperEligibility;
  const check = strategy?.paperCheck;
  if (strategy?.schemaVersion !== '1' || strategy.strategyId !== link.strategyId || strategy.version !== link.version ||
      check?.status !== 'ELIGIBLE' || check.instrument !== link.instrument ||
      proof?.status !== 'ELIGIBLE' || proof.instrument !== link.instrument || !symbolSupported(proof.instrument) ||
      proof.eligibilityId !== link.eligibilityId || proof.revision !== link.eligibilityRevision ||
      !positive(proof.accountGeneration) || !positive(proof.policyVersion) || !isUtc(proof.checkedAt) ||
      proof.checkedAt !== check.checkedAt || !isUtc(proof.validUntil) || Date.parse(proof.validUntil) <= Date.now() ||
      !Array.isArray(proof.dataReferences) || !Array.isArray(proof.approvalReferences) ||
      !Array.isArray(proof.reasonCodes) || !Array.isArray(strategy.historicalEvidence)) return null;
  const matches = strategy.historicalEvidence.filter(item => item?.resultId === link.evidenceId);
  const item = matches[0];
  const evidence = { kind: 'REPORT' as const, id: link.reportId, version: link.evidenceVersion };
  if (matches.length !== 1 || item.status !== 'COMPLETE' || item.instrument !== link.instrument ||
      item.reportId !== evidence.id || item.resultVersion !== evidence.version ||
      !proof.dataReferences.some(ref => ref?.kind === evidence.kind && ref.id === evidence.id && ref.version === evidence.version)) return null;
  return { origin: 'STRATEGY', strategyId: strategy.strategyId, strategyVersion: strategy.version,
    instrument: proof.instrument, historicalEvidence: evidence, eligibility: proof };
}

function sameJson(left: unknown, right: unknown): boolean {
  if (left === right) return true;
  if (!left || !right || typeof left !== 'object' || typeof right !== 'object' ||
      Array.isArray(left) !== Array.isArray(right)) return false;
  const a = left as Record<string, unknown>, b = right as Record<string, unknown>;
  return Object.keys(a).length === Object.keys(b).length &&
    Object.keys(a).every(key => Object.hasOwn(b, key) && sameJson(a[key], b[key]));
}

export function isBoundPreview(preview: PaperLimitPreviewV1, expected: PaperLimitPreviewRequestV1): boolean {
  return preview?.schemaVersion === '1' && preview.context === 'ALPACA_PAPER' &&
    identifier(preview.previewId) && positive(preview.version) &&
    typeof preview.requestHash === 'string' && SHA.test(preview.requestHash) &&
    isUtc(preview.observedAt) && isUtc(preview.validUntil) &&
    Date.parse(preview.validUntil) <= Date.parse(expected.terms.expiresAt) &&
    sources.every(key => preview[key] === expected[key]) &&
    revisions.every(key => preview[key] === expected.terms[key]) &&
    sameJson(preview.provenance, expected.provenance) && sameJson(preview.terms, expected.terms) &&
    ['AVAILABLE', 'BLOCKED', 'UNAVAILABLE'].includes(preview.availability) && isReasonArray(preview.blockers) &&
    ['PASSED_NON_BINDING', 'BLOCKED', 'UNAVAILABLE'].includes(preview.riskPrecheck?.status) &&
    isUtc(preview.riskPrecheck.checkedAt) && isReasonArray(preview.riskPrecheck.reasonCodes) &&
    preview.grossNotionalMeaning === (expected.terms.side === 'BUY' ? 'BUY_MAXIMUM_GROSS_COST' : 'SELL_MINIMUM_GROSS_PROCEEDS') &&
    (preview.riskPrecheck.status !== 'PASSED_NON_BINDING' ||
      (Date.parse(preview.riskPrecheck.checkedAt) <= Date.parse(preview.validUntil) &&
       preview.grossNotional?.availability === 'AVAILABLE' && preview.grossNotional.currency === 'USD' &&
       preview.grossNotional.unit === 'USD' && typeof preview.grossNotional.value === 'string' &&
       /^(?:0|[1-9][0-9]*)(?:\.[0-9]+)?$/.test(preview.grossNotional.value)));
}

export type GuidedSubmission = Readonly<{
  key: string;
  body: Readonly<PaperGuidedLimitOrderRequestV1>;
}>;
const RECOVERY = 'atl.guided-paper.pending.v1';

export async function paperRecoveryScope(link: PaperStrategyBinding | null): Promise<string> {
  const identity = link ? JSON.stringify(['STRATEGY', link.strategyId, link.version, link.instrument,
    link.evidenceId, link.evidenceVersion, link.reportId, link.eligibilityId, link.eligibilityRevision]) : 'PORTFOLIO';
  const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(identity));
  return Array.from(new Uint8Array(bytes), value => value.toString(16).padStart(2, '0')).join('');
}

type RecoveryRead = { state: 'absent' } | { state: 'different' } | { state: 'found'; submission: GuidedSubmission };
export function readPaperRecovery(scope: string): RecoveryRead {
  try {
    const raw = sessionStorage.getItem(RECOVERY);
    if (!raw) return { state: 'absent' };
    const value = JSON.parse(raw);
    if (!value || Object.keys(value).length !== 6 || !identifier(value.previewId) ||
        !positive(value.expectedPreviewVersion) || !positive(value.accountGeneration) ||
        typeof value.scope !== 'string' || !SHA.test(value.scope) ||
        typeof value.requestHash !== 'string' || !SHA.test(value.requestHash) ||
        typeof value.key !== 'string' || !PAPER_OPERATION_ID.test(value.key)) return { state: 'different' };
    if (value.scope !== scope) return { state: 'different' };
    return { state: 'found', submission: Object.freeze({ key: value.key, body: Object.freeze({
      previewId: value.previewId, expectedPreviewVersion: value.expectedPreviewVersion, requestHash: value.requestHash,
      accountGeneration: value.accountGeneration, confirmation: 'PLACE_PAPER_LIMIT' as const,
    }) }) };
  } catch {
    return { state: 'different' };
  }
}

export function storePaperRecovery(scope: string, submission: GuidedSubmission): boolean {
  try {
    const { previewId, expectedPreviewVersion, requestHash, accountGeneration } = submission.body;
    sessionStorage.setItem(RECOVERY, JSON.stringify({
      scope, key: submission.key, previewId, expectedPreviewVersion, requestHash, accountGeneration,
    }));
    return true;
  } catch {
    return false;
  }
}

export function clearPaperRecovery(): void {
  try { sessionStorage.removeItem(RECOVERY); } catch { /* No pending record can be written without storage access. */ }
}
