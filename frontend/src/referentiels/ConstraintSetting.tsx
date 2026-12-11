import { useTranslation } from 'react-i18next'
import type { ReferentielSummary } from '../apiClient'
import type { RefModel } from './modelRules'
import { constraintOf, fieldAt, isSimpleField, shownField, withConstraint } from './constraints'

// Le réglage « Contrainte » d'un champ de référentiel (ticket f3363062) : « Aucune » ou un
// référentiel de l'espace, par son libellé. Seuls les référentiels à clé simple sont
// proposés (décision validée par Gael) ; le référentiel lui-même l'est aussi (hiérarchie,
// « parent »). Le réglage s'applique au modèle en mémoire et s'enregistre avec lui (bouton
// existant), comme les autres réglages de l'Inspecteur. Écart volontaire avec le réglage
// de la cartographie (`cartographie/ConstraintField.tsx`) : ni types ni domaines, une
// seule liste (hors de l'epic).

export function ConstraintSetting({
  model,
  saved,
  parts,
  referentiels,
  readOnly,
  onApply,
}: {
  model: RefModel
  saved: RefModel
  /** Le chemin du champ choisi (`[]` : éléments d'un tableau). */
  parts: string[]
  referentiels: ReferentielSummary[]
  readOnly: boolean
  onApply: (next: RefModel) => void
}) {
  const { t } = useTranslation()
  const field = fieldAt(model, parts)
  if (!isSimpleField(field)) return null
  const current = constraintOf(field)
  const before = constraintOf(fieldAt(saved, parts))
  const offered = referentiels
    .filter((r) => !r.error && (r.key ?? []).length === 1)
    .sort((a, b) => (a.title || a.name).localeCompare(b.title || b.name))
  // Écrit à la main (YAML, agent) vers un référentiel absent ou à clé composée : montré tel
  // quel, pour que la personne voie ce qui est refusé à l'enregistrement.
  const stray = current !== null && !offered.some((r) => r.name === current)
  // Décision validée par Gael : pas d'enum ET de contrainte ; il retire lui-même ses enum.
  const hasEnum = Array.isArray(field?.enum)
  const id = `ref-constraint-${parts.join('-')}`
  return (
    <section className="stack ref-constraint" aria-label={t('refConstraintSection', { field: shownField(parts) })}>
      <div className={`pg-row${current !== before ? ' modified' : ''}`} data-testid="ref-constraint-row">
        <label className="pg-name" htmlFor={id}>
          {t('pgInspLabel_constraint')}
        </label>
        <span className="pg-help">{t('refConstraintHint', { field: shownField(parts) })}</span>
        <div className="pg-cell stack">
          <select
            id={id}
            className="select"
            value={current ?? ''}
            disabled={readOnly || (hasEnum && current === null)}
            onChange={(e) => onApply(withConstraint(model, parts, e.target.value || null))}
          >
            <option value="">{t('pgConstraintNone')}</option>
            {offered.map((r) => (
              <option key={r.name} value={r.name}>
                {r.title || r.name}
              </option>
            ))}
            {stray ? <option value={current}>{t('refConstraintStray', { name: current })}</option> : null}
          </select>
          {hasEnum ? <span className="pg-help">{t('refConstraintEnum')}</span> : null}
        </div>
      </div>
    </section>
  )
}
