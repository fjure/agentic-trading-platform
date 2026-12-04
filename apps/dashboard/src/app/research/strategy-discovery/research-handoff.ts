import { QuantLabStrategyId } from '../../api/generated/control-api/model/quantLabStrategyId';

export const researchSeedKeys = ['quantStrategy', 'quantStrategyVersion', 'quantInstrument'] as const;
export type ResearchSeed = { strategyId: QuantLabStrategyId; version: '1'; instrument: string };

export function readResearchSeed(query: URLSearchParams): ResearchSeed | null {
  if (researchSeedKeys.some(key => query.getAll(key).length !== 1)) return null;
  const [strategyId, version, instrument] = researchSeedKeys.map(key => query.get(key));
  if (!Object.values(QuantLabStrategyId).includes(strategyId as QuantLabStrategyId) ||
      version !== '1' || !instrument || !/^[A-Z][A-Z0-9.:-]{0,31}$/.test(instrument)) return null;
  return { strategyId: strategyId as QuantLabStrategyId, version, instrument };
}
