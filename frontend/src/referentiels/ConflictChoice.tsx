import { useTranslation } from 'react-i18next'
import type { Row } from './pendingValues'
import type { Value } from './valueRules'

// Le choix proposé pour une valeur de l'onglet Valeurs en conflit (décision de Gael du
// 9 décembre 2026, ticket 24b501cf) : garder sa version, ou prendre celle du serveur.
// « Enregistrer » attend que chaque conflit soit tranché.

interface Props {
  onKeepMine: () => void
  onTakeServer: () => void
}

export function ConflictChoice({ onKeepMine, onTakeServer }: Props) {
  const { t } = useTranslation()
  return (
    // La ligne s'ouvre au clic : le choix ne doit pas ouvrir le panneau en plus.
    <span className="row ref-conflict-choice" role="group" aria-label={t('refConflictChoice')} onClick={(e) => e.stopPropagation()}>
      <button type="button" className="btn btn-sm" onClick={onKeepMine}>
        {t('refConflictKeepMine')}
      </button>
      <button type="button" className="btn btn-sm" onClick={onTakeServer}>
        {t('refConflictTakeServer')}
      </button>
    </span>
  )
}

/** Le nom court d'une valeur dans l'avis : sa clé, sinon ses premières colonnes. */
export function valueLabel(value: Value, key: string[], columns: string[]): string {
  const parts = (key.length > 0 ? key : columns.slice(0, 2))
    .map((name) => value[name])
    .filter((part) => part !== undefined && part !== null && part !== '')
    .map(String)
  return parts.length > 0 ? parts.join(' · ') : '—'
}

/**
 * Les valeurs en conflit, chacune avec son choix, dans l'avis au-dessus de la table. Le
 * choix est aussi sur la ligne, mais la ligne peut être sur une autre page ou masquée par la
 * recherche : sans cette liste, « Enregistrer » resterait bloqué sans moyen de choisir.
 */
export function ConflictList({
  rows,
  labelOf,
  onKeepMine,
  onTakeServer,
}: {
  rows: Row[]
  labelOf: (value: Value) => string
  onKeepMine: (uid: string) => void
  onTakeServer: (uid: string) => void
}) {
  const { t } = useTranslation()
  if (rows.length === 0) return null
  return (
    <ul className="ref-conflicts">
      {rows.map((row) => (
        <li key={row.uid}>
          <strong>« {labelOf(row.value)} »</strong>{' '}
          {row.elsewhere === 'removed' ? t('refRowRemovedElsewhere') : t('refRowChangedElsewhere')}{' '}
          <ConflictChoice onKeepMine={() => onKeepMine(row.uid)} onTakeServer={() => onTakeServer(row.uid)} />
        </li>
      ))}
    </ul>
  )
}
