import { ParamMap } from '@angular/router';

export const strategyIdPattern = /^(?!\.{1,2}$)[A-Za-z0-9._:-]{1,128}$/;
export const strategyInstrumentPattern = /^[A-Z][A-Z0-9.:-]{0,31}$/;
export const paperBindingKeys = [
  'strategyId', 'instrument', 'evidenceId', 'evidenceVersion', 'reportId', 'eligibilityId',
  'eligibilityRevision',
] as const;
const paperKeys = [...paperBindingKeys, 'version', 'context'] as const;

export type PaperStrategyBinding = {
  context: 'ALPACA_PAPER';
  strategyId: string;
  version: number;
  instrument: string;
  evidenceId: string;
  evidenceVersion: number;
  reportId: string;
  eligibilityId: string;
  eligibilityRevision: number;
};

export function revision(value: unknown): number | null {
  if (typeof value !== 'string' || !/^[1-9]\d*$/.test(value)) return null;
  const parsed = Number(value);
  return Number.isSafeInteger(parsed) ? parsed : null;
}

export function readPaperStrategyBinding(params: ParamMap): PaperStrategyBinding | null {
  if (paperKeys.some(key => params.getAll(key).length !== 1) ||
      params.keys.some(key => !(paperKeys as readonly string[]).includes(key))) return null;
  const strategyId = params.get('strategyId');
  const instrument = params.get('instrument');
  const evidenceId = params.get('evidenceId');
  const reportId = params.get('reportId');
  const eligibilityId = params.get('eligibilityId');
  const version = revision(params.get('version'));
  const evidenceVersion = revision(params.get('evidenceVersion'));
  const eligibilityRevision = revision(params.get('eligibilityRevision'));
  if (!strategyId || !strategyIdPattern.test(strategyId) || !instrument ||
      !strategyInstrumentPattern.test(instrument) || !evidenceId || !strategyIdPattern.test(evidenceId) ||
      !reportId || !strategyIdPattern.test(reportId) || !eligibilityId ||
      !strategyIdPattern.test(eligibilityId) || !version || !evidenceVersion || !eligibilityRevision ||
      params.get('context') !== 'ALPACA_PAPER') return null;
  return { context: 'ALPACA_PAPER', strategyId, version, instrument, evidenceId,
    evidenceVersion, reportId, eligibilityId, eligibilityRevision };
}
