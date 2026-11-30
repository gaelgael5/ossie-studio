import { useTranslation } from 'react-i18next'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'

// Les écarts `x-relations` devenus caducs (ticket 18f04aa8, Gael : « transforme le
// message en bouton, à l'appui dessus ça corrige le document ») : une relation ou une
// cible supprimée de l'espace, ou une cible sans effet. Les retirer ne change pas la
// règle effective ; tant qu'ils restent, tout enregistrement du type est refusé.
export const REPAIRABLE_RELATION_CODES = ['relations_relation_unknown', 'relations_target_unknown', 'relations_no_effect']

type FileProblem = { code: string; detail: string; field: string }

export function isRepairable(p: FileProblem): boolean {
  return REPAIRABLE_RELATION_CODES.includes(p.code)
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
