import { InvestmentActivityV1, type InvestmentActivityPageV1, type InvestmentSourceReferenceV1 } from '../api/generated/control-api';
import { PAPER_OPERATION_ID } from '../paper-workflow/guided-paper-binding';
import { InvalidPublicDto } from '../state/public-dto-schema';
import { sameScope, validId, validRevision, validUtc, type Scope } from './cockpit-source';

export const EVENT_KINDS: Record<InvestmentActivityV1.KindEnum, string> = {
  ANALYSIS: 'Lokale Analyse', RUN: 'Research-Auftrag', REPORT: 'Research-Bericht',
  PAPER_OPERATION: 'Paper-Anforderung', ORDER: 'Order', FILL: 'Ausführung',
  RECONCILIATION: 'Kontoabgleich', CONTROL: 'Betriebskontrolle', PREFERENCES: 'Präferenzen',
};
const STATUS: Readonly<Record<string, string>> = {
  UNKNOWN: 'Brokerstatus ungeklärt',
  STALE: 'Datenstand veraltet',
  ACCEPTED: 'Anforderung gespeichert',
  RUNNING: 'In Bearbeitung',
  SUCCEEDED: 'Vorgang abgeschlossen',
  BLOCKED: 'Blockiert',
  FAILED: 'Fehlgeschlagen',
  COMPLETED: 'Abgeschlossen',
  FILLED: 'Ausgeführt',
  PARTIALLY_FILLED: 'Teilweise ausgeführt',
  ACKNOWLEDGED: 'Vom Broker bestätigt',
  CANCELED: 'Storniert',
  CANCELLED: 'Abgebrochen',
  WAITING_FOR_INPUT: 'Rückfrage offen',
  WAITING_FOR_PROCESSING_DECISION: 'Daten- oder Kostenentscheidung offen',
  WAITING_FOR_APPROVAL: 'Experimentfreigabe offen',
  APPROVAL_REQUESTED: 'Experimentfreigabe angefordert',
  APPROVAL_APPROVED: 'Experimentfreigabe erteilt',
  APPROVAL_REJECTED: 'Experimentfreigabe abgelehnt',
  PROCESSING_AUTHORIZED: 'Verarbeitung freigegeben',
  PROCESSING_DISPATCHED: 'Übermittlung begonnen',
  PROCESSING_ACCEPTED: 'Verarbeitung bestätigt',
  PROCESSING_REVOKED: 'Freigabe widerrufen',
  PROCESSING_UNAVAILABLE: 'Verarbeitung nicht verfügbar',
  SAVED: 'Gespeichert',
};
const CODE = /^[A-Z0-9_]{1,128}$/;
const PAGE_CURSOR = /^[A-Za-z0-9._:-]{1,2048}$/;
const sameReference = (left: InvestmentSourceReferenceV1, right: InvestmentSourceReferenceV1) =>
  left.kind === right.kind && left.id === right.id && left.version === right.version;
const reference = (item: InvestmentSourceReferenceV1 | null) =>
  !!item && typeof item.kind === 'string' && CODE.test(item.kind) && validId(item.id) &&
  (item.version === null || validRevision(item.version));
const codes = (value: unknown) =>
  Array.isArray(value) && value.length <= 100 && value.every(item => typeof item === 'string' && CODE.test(item));

export function sourceStatus(value: string): string {
  return Object.hasOwn(STATUS, value) ? STATUS[value] : value;
}

export function activityPage(value: InvestmentActivityPageV1, scope: Scope, kind?: InvestmentActivityV1.KindEnum): InvestmentActivityPageV1 {
  if (value?.schemaVersion !== '1' || !validUtc(value.observedAt) || !validId(value.snapshotId) ||
      !sameScope(value.contextReference, scope) ||
      (value.nextCursor !== null && (typeof value.nextCursor !== 'string' || !PAGE_CURSOR.test(value.nextCursor))) ||
      !Array.isArray(value.items) || value.items.length > 100 ||
      value.items.some(item => !item || !validId(item.activityId) || !validUtc(item.occurredAt) ||
        !sameScope(item.contextReference, scope) || !Object.hasOwn(EVENT_KINDS, item.kind) ||
        (kind !== undefined && item.kind !== kind) ||
        typeof item.title !== 'string' || item.title.length > 200 || !reference(item.sourceReference) ||
        (item.actorId !== undefined && item.actorId !== null && !validId(item.actorId)) ||
        (item.sourceStatus !== undefined && (typeof item.sourceStatus !== 'string' || !CODE.test(item.sourceStatus))) ||
        (item.relatedReferences !== undefined && (!Array.isArray(item.relatedReferences) || item.relatedReferences.some(ref => !reference(ref)))) ||
        !codes(item.reasonCodes) || !Array.isArray(item.allowedActions) ||
        item.allowedActions.some(action => !action || !reference(action.resource) || !codes(action.reasonCodes))) ||
      new Set(value.items.map(item => item.activityId)).size !== value.items.length ||
      (value.coverage !== undefined && (!Array.isArray(value.coverage) ||
        value.coverage.some(coverage => !coverage || !Object.hasOwn(EVENT_KINDS, coverage.sourceKind) ||
          !['AVAILABLE', 'NOT_APPLICABLE', 'UNAVAILABLE'].includes(coverage.availability) || !codes(coverage.reasonCodes)) ||
        new Set(value.coverage.map(coverage => coverage.sourceKind)).size !== value.coverage.length))) {
    throw new InvalidPublicDto();
  }
  return value;
}

export type ActivityLink = { label: string; path: string[]; query?: Record<string, string | number | undefined>; fragment?: string };

export function eventLink(item: InvestmentActivityV1, scope: Scope): ActivityLink | null {
  for (const action of item.allowedActions) {
    const target = action.resource;
    if (action.reasonCodes.length || ![item.sourceReference, ...(item.relatedReferences ?? [])]
      .some(ref => sameReference(ref, target))) continue;
    switch (action.kind) {
      case 'OPEN_TASK':
        if (validRevision(target.version) && ((scope.context === 'RESEARCH' && target.kind === 'RUN') ||
            (scope.context !== 'RESEARCH' && target.kind === 'PORTFOLIO_ANALYSIS'))) {
          return { label: 'Gebundenen Auftrag öffnen', path: ['/tasks', target.id], query: scope };
        }
        break;
      case 'OPEN_REPORT':
        if (scope.context === 'RESEARCH' && target.kind === 'REPORT' && validRevision(target.version) && target.version <= 999999999) {
          return { label: 'Versionierten Bericht öffnen', path: ['/operations'],
            query: { researchReport: target.id, researchReportVersion: target.version } };
        }
        break;
      case 'OPEN_APPROVAL': {
        const runs = (item.relatedReferences ?? []).filter(ref => ref.kind === 'RUN' &&
          validRevision(ref.version) && ref.version <= 999999999);
        const run = runs[0];
        if (scope.context === 'RESEARCH' && target.kind === 'EVIDENCE' && validRevision(target.version) &&
            target.version <= 999999999 && item.sourceStatus === 'APPROVAL_REQUESTED' && runs.length === 1) {
          return { label: 'Gebundene Freigabe prüfen', path: ['/operations'], query: {
            researchApproval: target.id, researchApprovalVersion: target.version,
            taskRun: run.id, taskRunVersion: run.version!,
          } };
        }
        break;
      }
      case 'OPEN_ORDER_STATUS':
        if (scope.context === 'ALPACA_PAPER' && target.kind === 'OPERATION' && PAPER_OPERATION_ID.test(target.id)) {
          return { label: 'Bestehenden Vorgang öffnen', path: ['/paper/operations', target.id] };
        }
        break;
      case 'OPEN_OPERATIONS':
        if (scope.context === 'ALPACA_PAPER') {
          return { label: 'Paperbetrieb öffnen', path: ['/operations'], fragment: 'alpaca-paper' };
        }
        return { label: 'Daten und Betrieb öffnen', path: ['/operations'] };
    }
  }
  return null;
}
