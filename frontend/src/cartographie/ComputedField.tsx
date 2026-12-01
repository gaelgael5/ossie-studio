import { Suspense, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { CartoComputed, CartoRelationComputed } from '../apiClient'
import { lazyChunk } from '../lazyChunk'

// Le réglage « Champ calculé » de l'Inspecteur d'une propriété (ticket 3846b80d, Gael :
// « on ajoute un flag champ calculé. quand il est coché j'ai un champ (on reprend
// l'éditeur jslt sur trois lignes). Il faut également un flag pour préciser si c'est
// recalculé à chaque enregistrement ou une seule fois »). Enregistré avec le type,
// comme la catégorie et la contrainte.

const JsltEditor = lazyChunk(() => import('../imports/JsltEditor'))

export const EACH_SAVE = 'chaque_enregistrement'
export const ONCE = 'une_fois'
/** Les propriétés de base d'un objet, réglables elles aussi (clé comprise, décision du 30/11). */
export const BASE_FIELDS = ['cle', 'nom', 'documentation']

/** Les calculs après une modification de la liste de gauche : une propriété renommée
 *  (même position) garde le sien, une propriété retirée le perd ; ceux des propriétés
 *  de base restent. */
export function followComputed(computed: CartoComputed[], before: string[], after: string[]): CartoComputed[] {
  const renames = new Map<string, string>()
  if (before.length === after.length) {
    before.forEach((name, i) => {
      if (name !== after[i] && !after.includes(name) && !before.includes(after[i])) renames.set(name, after[i])
    })
  }
  const kept = new Set([...after, ...BASE_FIELDS])
  return computed
    .map((c) => ({ ...c, property: renames.get(c.property) ?? c.property }))
    .filter((c) => kept.has(c.property))
}

/** Même contenu, quel que soit l'ordre. */
export function sameComputed(a: CartoComputed[], b: CartoComputed[]): boolean {
  const norm = (list: CartoComputed[]) =>
    JSON.stringify(list.map((c) => [c.property, c.template, c.mode]).sort((x, y) => x.join().localeCompare(y.join())))
  return norm(a) === norm(b)
}

/** Même contenu pour les règles par couple (ticket 692dcd89), quel que soit l'ordre. */
export function sameRelationComputed(a: CartoRelationComputed[], b: CartoRelationComputed[]): boolean {
  const norm = (list: CartoRelationComputed[]) =>
    JSON.stringify(
      list.map((c) => [c.relation, c.target, c.property, c.template, c.mode]).sort((x, y) => x.join().localeCompare(y.join())),
    )
  return norm(a) === norm(b)
}

export function ComputedField({
  property,
  title,
  inherited,
  value,
  saved,
  readOnly,
  problem,
  onChange,
}: {
  property: string
  /** Libellé de la ligne ; absent : « Champ calculé » (Inspecteur d'une propriété). */
  title?: string
  /** Une règle qui s'applique déjà sans celle-ci (règle de la propriété du type de relation). */
  inherited?: CartoComputed & { origin?: string }
  value: CartoComputed | undefined
  saved: CartoComputed | undefined
  readOnly: boolean
  /** Le refus du serveur sur ce calcul (template illisible…). */
  problem?: string
  onChange: (next: CartoComputed | null) => void
}) {
  const { t } = useTranslation()
  // Case cochée sans template : rien n'est appliqué tant que le template est vide.
  const [pending, setPending] = useState(false)
  const modified = JSON.stringify(value ?? null) !== JSON.stringify(saved ?? null)
  const on = pending || value !== undefined
  const mode = value?.mode ?? EACH_SAVE
  const apply = (template: string, nextMode: string) => {
    if (template.trim()) {
      setPending(false)
      onChange({ property, template, mode: nextMode as CartoComputed['mode'] })
    } else {
      setPending(true)
      onChange(null)
    }
  }
  return (
    <div className={`pg-row${modified ? ' modified' : ''}`} data-testid={title ? `pg-row-computed-${property}` : 'pg-row-computed'}>
      <span className="pg-name">{title ?? t('pgInspLabel_computed')}</span>
      <span className="pg-help">{title ? null : t('pgInspHint_computed')}</span>
      {inherited && !value ? (
        <span className="pg-help">{t(inherited.origin === 'couple' ? 'pgComputedInherited_couple' : 'pgComputedInherited', { template: inherited.template })}</span>
      ) : null}
      <div className="pg-cell stack">
        <label className="carto-check">
          <input
            id={`pg-insp-computed-${property}`}
            type="checkbox"
            checked={on}
            disabled={readOnly}
            onChange={(e) => {
              if (e.target.checked) setPending(true)
              else {
                setPending(false)
                onChange(null)
              }
            }}
          />
          {title ? t('pgComputedOnFor', { property: title }) : t('pgComputedOn')}
        </label>
        {on ? (
          <>
            <div className="carto-computed-editor">
              <Suspense fallback={<p className="muted">{t('loading')}</p>}>
                <JsltEditor
                  value={value?.template ?? ''}
                  onChange={(template) => apply(template, mode)}
                  readOnly={readOnly}
                  ariaLabel={title ? t('pgComputedTemplateFor', { property: title }) : t('pgComputedTemplate')}
                />
              </Suspense>
            </div>
            <select
              className="select"
              aria-label={title ? t('pgComputedModeFor', { property: title }) : t('pgComputedMode')}
              value={mode}
              disabled={readOnly || !value}
              onChange={(e) => value && apply(value.template, e.target.value)}
            >
              <option value={EACH_SAVE}>{t('pgComputedEachSave')}</option>
              <option value={ONCE}>{t('pgComputedOnce')}</option>
            </select>
            <span className="pg-help">{t('pgComputedHelp')}</span>
            {problem ? <span className="text-danger small">{problem}</span> : null}
          </>
        ) : null}
      </div>
    </div>
  )
}
