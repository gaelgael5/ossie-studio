import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { CartoConstraint, CartoConstraintTargets } from '../apiClient'

// Le champ « Contrainte » de l'Inspecteur d'une propriété (ticket 1a0b1abb, Gael :
// « d'abord une première propriété qui spécifie le type d'objet avec lequel on a une
// contrainte, puis quand l'utilisateur choisit le type, alors on remplit la deuxième
// liste »). Première liste : Aucune, Référentiel, chaque type de la cartographie,
// chaque domaine. Seul « Référentiel » ouvre une deuxième liste (lequel) : la valeur
// d'une contrainte vers un type est la clé d'un objet, vers un domaine le nom d'un
// dataset, sans autre choix à faire (décisions du 29/11).

const REFERENTIEL = 'referentiel'

/** La valeur de la première liste pour une contrainte. */
function firstOf(c: CartoConstraint | undefined): string {
  if (!c) return ''
  return c.kind === REFERENTIEL ? REFERENTIEL : `${c.kind}:${c.target}`
}

/** Les contraintes après une modification de la liste de gauche : une propriété
 *  renommée (même position, nom retiré et nom ajouté) garde la sienne, une propriété
 *  retirée la perd — même règle que les catégories (`followProperties`). */
export function followConstraints(constraints: CartoConstraint[], before: string[], after: string[]): CartoConstraint[] {
  const renames = new Map<string, string>()
  if (before.length === after.length) {
    before.forEach((name, i) => {
      if (name !== after[i] && !after.includes(name) && !before.includes(after[i])) renames.set(name, after[i])
    })
  }
  const kept = new Set(after)
  return constraints
    .map((c) => ({ ...c, property: renames.get(c.property) ?? c.property }))
    .filter((c) => kept.has(c.property))
}

/** Même contenu, quel que soit l'ordre. */
export function sameConstraints(a: CartoConstraint[], b: CartoConstraint[]): boolean {
  const norm = (list: CartoConstraint[]) =>
    JSON.stringify(list.map((c) => [c.property, c.kind, c.target]).sort((x, y) => x.join().localeCompare(y.join())))
  return norm(a) === norm(b)
}

export function ConstraintField({
  property,
  propertyType,
  value,
  saved,
  targets,
  readOnly,
  onChange,
}: {
  property: string
  /** Le type JSON de la propriété (une clé de référentiel de même type seulement). */
  propertyType: string
  value: CartoConstraint | undefined
  saved: CartoConstraint | undefined
  targets: CartoConstraintTargets | undefined
  readOnly: boolean
  onChange: (next: CartoConstraint | null) => void
}) {
  const { t } = useTranslation()
  // « Référentiel » choisi, lequel pas encore : rien n'est appliqué avant le second choix.
  const [pendingRef, setPendingRef] = useState(false)
  const modified = firstOf(value) !== firstOf(saved) || (value?.target ?? '') !== (saved?.target ?? '')
  const composite = value?.kind === REFERENTIEL && value.editable === false
  const first = pendingRef ? REFERENTIEL : firstOf(value)
  // Deuxième liste : les référentiels à clé simple ; une clé d'un autre type que la
  // propriété est montrée mais désactivée (le serveur la refuserait).
  const refs = (targets?.referentiels ?? []).filter((r) => !r.error && r.key?.length === 1)
  const types = targets?.types ?? []
  const domains = targets?.domains ?? []
  const kindFits = (keyType: string) => keyType === propertyType || (propertyType === 'number' && keyType === 'integer')
  return (
    <div className={`pg-row${modified ? ' modified' : ''}`} data-testid="pg-row-constraint">
      <label className="pg-name" htmlFor="pg-insp-constraint">
        {t('pgInspLabel_constraint')}
      </label>
      <span className="pg-help">{t('pgInspHint_constraint')}</span>
      <div className="pg-cell stack">
        {composite ? (
          <span className="muted">{t('pgConstraintComposite', { referentiel: value.target })}</span>
        ) : (
          <>
            <select
              id="pg-insp-constraint"
              className="select"
              value={first}
              disabled={readOnly || !targets}
              onChange={(e) => {
                const picked = e.target.value
                if (picked === REFERENTIEL) {
                  setPendingRef(true)
                  return
                }
                setPendingRef(false)
                if (!picked) onChange(null)
                else {
                  const [kind, ...rest] = picked.split(':')
                  onChange({ property, kind: kind as CartoConstraint['kind'], target: rest.join(':') })
                }
              }}
            >
              <option value="">{t('pgConstraintNone')}</option>
              <option value={REFERENTIEL}>{t('pgConstraintReferentiel')}</option>
              {types.length > 0 ? (
                <optgroup label={t('pgConstraintTypes')}>
                  {types.map((ty) => (
                    <option key={ty.slug} value={`type:${ty.slug}`}>
                      {ty.title}
                    </option>
                  ))}
                </optgroup>
              ) : null}
              {domains.length > 0 ? (
                <optgroup label={t('pgConstraintDomains')}>
                  {domains.map((d) => (
                    <option key={d.name} value={`domaine:${d.name}`}>
                      {d.label}
                    </option>
                  ))}
                </optgroup>
              ) : null}
            </select>
            {first === REFERENTIEL ? (
              <select
                id="pg-insp-constraint-referentiel"
                aria-label={t('pgConstraintWhichReferentiel')}
                className="select"
                value={value?.kind === REFERENTIEL ? value.target : ''}
                disabled={readOnly}
                onChange={(e) => {
                  if (!e.target.value) return
                  setPendingRef(false)
                  onChange({ property, kind: REFERENTIEL, target: e.target.value })
                }}
              >
                <option value="">{t('pgConstraintChooseReferentiel')}</option>
                {refs.map((r) => (
                  <option key={r.name} value={r.name} disabled={!kindFits(r.key[0].type)}>
                    {r.title}
                    {kindFits(r.key[0].type) ? '' : ` — ${t('pgConstraintKeyType', { type: r.key[0].type })}`}
                  </option>
                ))}
              </select>
            ) : null}
            {value?.kind === 'type' ? <span className="pg-help">{t('pgConstraintTypeHelp')}</span> : null}
            {value?.kind === 'domaine' ? <span className="pg-help">{t('pgConstraintDomainHelp')}</span> : null}
          </>
        )}
      </div>
    </div>
  )
}
