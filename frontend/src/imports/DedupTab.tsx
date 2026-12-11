import { useTranslation } from 'react-i18next'
import type { ImportDedupIdentifier } from '../apiClient'

// Onglet « Dédoublonnage » d'un import d'un type de la cartographie (ticket 468a71e0).
// Gael : « ajouter un identifiant de dédoublonnage, puis choisir les champs. on peut en
// ajouter plusieurs. » Réglé par import (décision de Gael : deux imports du même type
// peuvent venir de sources différentes). Comme les autres réglages de l'import, la liste
// affichée reste en attente jusqu'à « Enregistrer » du haut, et l'essai comme l'import
// l'appliquent déjà (ticket c8cdafe4).

/** Ce qui empêche d'enregistrer la liste affichée : le serveur refuserait de même. */
export type DedupProblem = 'name_required' | 'name_duplicate' | 'fields_required'

export function dedupProblems(identifiers: ImportDedupIdentifier[]): Map<number, DedupProblem> {
  const found = new Map<number, DedupProblem>()
  const seen = new Set<string>()
  identifiers.forEach((identifier, index) => {
    const name = identifier.name.trim()
    if (!name) found.set(index, 'name_required')
    else if (seen.has(name)) found.set(index, 'name_duplicate')
    else if (identifier.fields.length === 0) found.set(index, 'fields_required')
    seen.add(name)
  })
  return found
}

/** Deux listes identiques, à l'ordre près des champs choisis (le serveur garde l'ordre
 * des cases, l'écran aussi) et aux espaces autour des noms près. */
export function sameDedup(a: ImportDedupIdentifier[], b: ImportDedupIdentifier[]): boolean {
  return (
    a.length === b.length &&
    a.every((x, i) => x.name.trim() === b[i].name.trim() && x.fields.join('\n') === b[i].fields.join('\n'))
  )
}

/** Un nom libre pour un nouvel identifiant : « identifiant-2 » si « identifiant-1 » existe. */
function nextName(identifiers: ImportDedupIdentifier[], base: string): string {
  const names = new Set(identifiers.map((i) => i.name.trim()))
  let n = identifiers.length + 1
  while (names.has(`${base}-${n}`)) n += 1
  return `${base}-${n}`
}

export function DedupTab({
  identifiers,
  fields,
  onChange,
  readOnly,
}: {
  identifiers: ImportDedupIdentifier[]
  /** Les champs qu'un identifiant peut retenir (nom, source, cible, propriétés du type). */
  fields: string[]
  onChange: (identifiers: ImportDedupIdentifier[]) => void
  readOnly: boolean
}) {
  const { t } = useTranslation()
  const problems = dedupProblems(identifiers)
  const change = (index: number, next: ImportDedupIdentifier) => onChange(identifiers.map((x, i) => (i === index ? next : x)))
  const toggle = (index: number, field: string) => {
    const current = identifiers[index]
    const chosen = current.fields.includes(field) ? current.fields.filter((f) => f !== field) : [...current.fields, field]
    // L'ordre des champs suit celui de la liste proposée, quel que soit l'ordre des clics.
    change(index, { ...current, fields: fields.filter((f) => chosen.includes(f)) })
  }
  return (
    <section className="stack ref-import-dedup" aria-label={t('refImportDedupTitle')}>
      <div className="row ref-import-dedup-head">
        <h4>{t('refImportDedupTitle')}</h4>
        {!readOnly ? (
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => onChange([...identifiers, { name: nextName(identifiers, t('refImportDedupNewName')), fields: [] }])}
          >
            {t('refImportDedupAdd')}
          </button>
        ) : null}
      </div>
      <p className="field-hint">{t('refImportDedupHelp')}</p>
      {identifiers.length === 0 ? <p className="empty-note">{t('refImportDedupNone')}</p> : null}
      {identifiers.map((identifier, index) => {
        const problem = problems.get(index)
        return (
          <fieldset key={index} className="panel stack ref-import-dedup-item">
            <div className="row">
              <label className="field-label" htmlFor={`dedup-name-${index}`}>
                {t('refImportDedupName')}
              </label>
              <input
                id={`dedup-name-${index}`}
                className="input"
                value={identifier.name}
                readOnly={readOnly}
                onChange={(e) => change(index, { ...identifier, name: e.target.value })}
              />
              {!readOnly ? (
                <button
                  type="button"
                  className="btn btn-sm"
                  aria-label={t('refImportDedupRemoveOf', { name: identifier.name })}
                  onClick={() => onChange(identifiers.filter((_x, i) => i !== index))}
                >
                  {t('refImportDedupRemove')}
                </button>
              ) : null}
            </div>
            <div className="row ref-import-dedup-fields" role="group" aria-label={t('refImportDedupFieldsOf', { name: identifier.name })}>
              {fields.map((field) => (
                <label key={field} className="row">
                  <input
                    type="checkbox"
                    checked={identifier.fields.includes(field)}
                    disabled={readOnly}
                    onChange={() => toggle(index, field)}
                  />
                  <span className="mono">{field}</span>
                </label>
              ))}
            </div>
            {problem ? (
              <p className="text-danger small" role="alert">
                {t(`refImportDedupProblem_${problem}`, { name: identifier.name.trim() })}
              </p>
            ) : null}
          </fieldset>
        )
      })}
    </section>
  )
}
