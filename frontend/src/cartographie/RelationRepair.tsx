import { useTranslation } from 'react-i18next'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { RELATIONS, readDeviations, writeDeviations } from './TypeRelations'

// Les écarts `x-relations` devenus caducs (ticket 18f04aa8, Gael : « transforme le
// message en bouton, à l'appui dessus ça corrige le document ») : une relation ou une
// cible supprimée de l'espace, ou une cible sans effet. Les retirer ne change pas la
// règle effective ; tant qu'ils restent, tout enregistrement du type est refusé.
export const REPAIRABLE_RELATION_CODES = ['relations_relation_unknown', 'relations_target_unknown', 'relations_no_effect']

type FileProblem = { code: string; detail: string; field: string }

export function isRepairable(p: FileProblem): boolean {
  return REPAIRABLE_RELATION_CODES.includes(p.code)
}

/** Le document en cours d'édition sans les écarts que « Corriger » vient de retirer du
 *  fichier (`fields` : `x-relations/<sorte>/<relation>[/<cible>]`, ceux du serveur). Ticket
 *  c945c778 : seuls ces chemins partent, comme côté serveur (`repair_relations`) ; un
 *  remplacement de `x-relations` en bloc perdrait un écart modifié et non enregistré. */
export function withoutRepaired(model: Record<string, unknown>, fields: readonly string[]): Record<string, unknown> {
  const drop = new Set(fields)
  const deviations = readDeviations(model)
  const kept = (kind: string, couples: Record<string, string[]>) => {
    const out: Record<string, string[]> = {}
    for (const [relation, targets] of Object.entries(couples)) {
      const base = `${RELATIONS}/${kind}/${relation}`
      if (drop.has(base)) continue
      out[relation] = targets.filter((target) => !drop.has(`${base}/${target}`))
    }
    return out
  }
  const next = writeDeviations({ disabled: kept('desactivees', deviations.disabled), added: kept('ajoutees', deviations.added) })
  const rest = { ...model }
  delete rest[RELATIONS]
  return next ? { ...rest, [RELATIONS]: next } : rest
}

export function RelationRepair({
  problems,
  readOnly,
  busy,
  error,
  onRepair,
}: {
  problems: FileProblem[]
  readOnly: boolean
  busy: boolean
  error: unknown
  onRepair: () => void
}) {
  const { t } = useTranslation()
  if (problems.length === 0) return null
  const lines = problems.map((p) => t('cartoRelationRepairLine', { problem: t(`cartoProblem_${p.code}`), detail: p.detail, field: p.field }))
  // Sans droit d'écriture : le message seul, comme avant.
  if (readOnly) return <ErrorList messages={lines} />
  return (
    <div role="alert" className="carto-relation-repair">
      <ul className="error-list">
        {lines.map((line, i) => (
          <li key={i}>{line}</li>
        ))}
      </ul>
      <BusyButton className="btn btn-sm" busy={busy} busyText={t('cartoRelationRepairing')} onClick={onRepair}>
        {t('cartoRelationRepair', { count: problems.length })}
      </BusyButton>
      {error ? <ErrorList messages={errorMessages(t, error)} /> : null}
    </div>
  )
}
