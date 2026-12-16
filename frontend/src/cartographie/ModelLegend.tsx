import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { IconButton } from '../components/IconButton'
import type { ArchimateLegendItem, ArchimateLegendTarget } from './urbanArchimate'

// La légende d'un modèle ArchiMate (epic 4ce37664, ticket 87a8eec1). Gael, 16/12/2026 : « un
// item de légende, ex. : Application groupe et une couleur. Ensuite sur les objets je peux
// avoir dans la property grid la possibilité de cocher une ou plusieurs légendes. À ce
// moment-là dans l'objet je vois une pastille de couleur apparaître. »
//
// Comme les cultures (ticket cde9907e, `ModelCultures`), le composant `urban-archimate`
// (0.17.0) porte tout : les items, les marquages (par clé, ou sur l'élément générique) et le
// cartouche de chaque vue vivent dans son modèle ; il les dessine et les rend à `save()`.
// Ossie ne fait ici que la saisie, par son API ; rien ne part avant « Enregistrer ». Écarté :
// tenir la légende côté Ossie, qui devrait alors la redessiner et la réécrire elle-même.

/** Ce que l'inspecteur reçoit pour marquer l'objet sélectionné. */
export interface LegendControls {
  /** Les items du modèle, dans leur ordre (tels que le composant les annonce). */
  items: ArchimateLegendItem[]
  /** Les marquages modifiables (droit de modifier le modèle). */
  canEdit: boolean
  /** Les items qui marquent l'élément, relus dans le composant à chaque rendu. */
  marksOf: (target: ArchimateLegendTarget) => string[]
  setMarks: (target: ArchimateLegendTarget, ids: string[]) => void
}

// Les couleurs proposées à l'ajout d'un item, à tour de rôle : deux items ajoutés à la suite
// ne se confondent pas. La personne la change ensuite au sélecteur de couleur ; ce n'est pas
// la palette des notes (Gael : « la palette courte ne concerne que les notes »).
const NEW_ITEM_COLORS = ['#2e7d32', '#1565c0', '#c62828', '#ef6c00', '#6a1b9a', '#00838f']

/** Un id pour un nouvel item, jamais celui d'un item du modèle ni d'un item retiré dans la même
 *  saisie : réutilisé, l'id d'un item retiré lui rendrait ses marquages chez le composant
 *  (il ne connaît les items que par leur id). */
export function newItemId(taken: Iterable<string>): string {
  const used = new Set(taken)
  let n = 1
  while (used.has(`item-${n}`)) n += 1
  return `item-${n}`
}

/** Les items retirés qui marquent des éléments, et le nombre d'éléments qu'ils marquent
 *  (`countLegendMarks`) : la confirmation avant de les retirer (piège 2). */
export function removedMarks(
  before: ArchimateLegendItem[],
  after: ArchimateLegendItem[],
  count: (id: string) => number,
): { items: string[]; count: number } {
  const kept = new Set(after.map((item) => item.id))
  const counted = before
    .filter((item) => !kept.has(item.id))
    .map((item) => [item.libelle, count(item.id)] as const)
    .filter(([, n]) => n > 0)
  return { items: counted.map(([name]) => name), count: counted.reduce((n, [, c]) => n + c, 0) }
}

/** Les items tels qu'ils partent au composant : libellés rognés. */
export function cleanItems(items: ArchimateLegendItem[]): ArchimateLegendItem[] {
  return items.map((item) => ({ ...item, libelle: item.libelle.trim() }))
}

export function sameItems(a: ArchimateLegendItem[], b: ArchimateLegendItem[]): boolean {
  return JSON.stringify(cleanItems(a)) === JSON.stringify(cleanItems(b))
}

/** La légende du modèle dans « Propriétés » : ajouter, renommer, recolorer, réordonner et
 *  retirer des items. La saisie reste dans la fenêtre (le libellé n'est rogné qu'à
 *  « Appliquer » : piège 7, l'espace tapé en fin de texte n'est pas effacé). */
export function ModelLegendField({
  value,
  initial,
  readOnly,
  onChange,
}: {
  value: ArchimateLegendItem[]
  /** Les items à l'ouverture : leurs ids ne sont jamais repris par un nouvel item. */
  initial: ArchimateLegendItem[]
  readOnly: boolean
  onChange: (next: ArchimateLegendItem[]) => void
}) {
  const { t } = useTranslation()
  const update = (index: number, patch: Partial<ArchimateLegendItem>) =>
    onChange(value.map((item, i) => (i === index ? { ...item, ...patch } : item)))
  const move = (index: number, by: number) => {
    const next = [...value]
    const [item] = next.splice(index, 1)
    next.splice(index + by, 0, item)
    onChange(next)
  }
  const add = () =>
    onChange([
      ...value,
      {
        id: newItemId([...initial, ...value].map((item) => item.id)),
        libelle: '',
        couleur: NEW_ITEM_COLORS[value.length % NEW_ITEM_COLORS.length],
      },
    ])
  return (
    <div className="field" role="group" aria-label={t('cartoModelLegend')}>
      <span className="field-label">{t('cartoModelLegend')}</span>
      {value.length === 0 ? <span className="muted small">{t('cartoModelLegendNone')}</span> : null}
      <ul className="carto-legend-rows">
        {value.map((item, index) => {
          const rank = index + 1
          const name = item.libelle.trim() || t('cartoModelLegendItemRank', { rank })
          return (
            <li key={item.id} className="row carto-legend-row">
              {readOnly ? (
                <>
                  <span className="carto-legend-dot" style={{ background: item.couleur }} aria-hidden="true" />
                  <span>{item.libelle}</span>
                </>
              ) : (
                <>
                  <input
                    type="color"
                    className="carto-display-color"
                    aria-label={t('cartoModelLegendColorOf', { name })}
                    value={item.couleur}
                    onChange={(e) => update(index, { couleur: e.target.value })}
                  />
                  <span className="stack carto-legend-label">
                    <input
                      className="input"
                      aria-label={t('cartoModelLegendLabelOf', { rank })}
                      placeholder={t('cartoModelLegendLabelPlaceholder')}
                      value={item.libelle}
                      onChange={(e) => update(index, { libelle: e.target.value })}
                    />
                    {item.libelle.trim() ? null : <span className="field-error">{t('cartoModelLegendLabelRequired')}</span>}
                  </span>
                  <IconButton
                    icon="up"
                    plain
                    label={t('cartoModelLegendUp', { name })}
                    disabled={index === 0}
                    onClick={() => move(index, -1)}
                  />
                  <IconButton
                    icon="down"
                    plain
                    label={t('cartoModelLegendDown', { name })}
                    disabled={index === value.length - 1}
                    onClick={() => move(index, 1)}
                  />
                  <IconButton
                    icon="remove"
                    plain
                    label={t('cartoModelLegendRemove', { name })}
                    onClick={() => onChange(value.filter((_, i) => i !== index))}
                  />
                </>
              )}
            </li>
          )
        })}
      </ul>
      {readOnly ? null : (
        <div className="row">
          <button type="button" className="btn btn-sm" onClick={add}>
            {t('cartoModelLegendAdd')}
          </button>
        </div>
      )}
    </div>
  )
}

/** Les cases « Légende » d'un élément (ou d'un élément générique) dans l'inspecteur : une par
 *  item du modèle ; cocher pose la marque par le composant, qui dessine la pastille. En
 *  lecture, les cases montrent les marques sans se changer. */
export function ElementLegendMarks({ target, controls }: { target: ArchimateLegendTarget; controls: LegendControls }) {
  const { t } = useTranslation()
  const [error, setError] = useState<string | null>(null)
  if (controls.items.length === 0) return null
  // Relu à chaque rendu : après « Enregistrer », un Ctrl + Z ou un clic droit, l'inspecteur
  // montre ce que le composant porte, jamais une copie périmée (piège 4).
  const marks = new Set(controls.marksOf(target))
  const toggle = (id: string, on: boolean) => {
    const next = controls.items.map((item) => item.id).filter((itemId) => (itemId === id ? on : marks.has(itemId)))
    try {
      controls.setMarks(target, next)
      setError(null)
    } catch (e: unknown) {
      // Refus du composant (élément qui n'est plus dans la vue, lecture seule) : dit, pas tu.
      setError(e instanceof Error ? e.message : String(e))
    }
  }
  return (
    <section className="stack pg-inspector-panel carto-legend-marks" aria-label={t('cartoLegendMarks')}>
      <h4 className="pg-section-title">{t('cartoLegendMarks')}</h4>
      {controls.items.map((item) => (
        <label key={item.id} className="row carto-legend-mark">
          <input
            type="checkbox"
            checked={marks.has(item.id)}
            disabled={!controls.canEdit}
            onChange={(e) => toggle(item.id, e.target.checked)}
          />
          <span className="carto-legend-dot" style={{ background: item.couleur }} aria-hidden="true" />
          {item.libelle}
        </label>
      ))}
      {error ? (
        <p className="field-error" role="alert">
          {error}
        </p>
      ) : null}
    </section>
  )
}
