import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { IconButton } from '../components/IconButton'
import { ModelCulturesField, removedLabels } from './ModelCultures'
import { cultureName } from '../definitions/DefinitionCultures'
import { ModelLegendField, cleanItems, removedMarks, sameItems } from './ModelLegend'
import type { ArchimateLegendItem } from './urbanArchimate'

// Les propriétés modifiables d'un modèle ArchiMate : son nom et sa description. Gael
// (12/12/2026) : « ajoute un bouton en haut à côté de Aide pour éditer les propriétés que l'on
// peut modifier. ça permettra au passage de gagner de l'espace sur la vue de travail » : la
// description ne prend plus de place au-dessus du dessin. « Appliquer » ne les écrit pas tout
// de suite : elles partent avec « Enregistrer », comme le dessin (un seul enregistrement, un
// seul commit du brouillon ; un envoi séparé relirait le modèle sous un dessin non enregistré).
// La clé du modèle (`id`) et son fichier de règles ne se changent pas ici.

export interface ModelIdentity {
  name: string
  description: string
}

/** Les cultures du modèle (ticket cde9907e), lues dans le composant qui les porte. */
export interface ModelCulturesInput {
  initial: string[]
  /** Le nombre de libellés d'une culture (`countLabels` du composant). */
  count: (culture: string) => number
}

/** La légende du modèle (ticket 87a8eec1), lue dans le composant qui la porte. */
export interface ModelLegendInput {
  initial: ArchimateLegendItem[]
  /** Le nombre d'éléments qu'un item marque (`countLegendMarks` du composant). */
  count: (id: string) => number
}

export function ModelPropertiesDialog({
  initial,
  readOnly,
  onApply,
  onClose,
  cultures,
  legend,
  children,
}: {
  initial: ModelIdentity
  readOnly: boolean
  /** `codes` : les cultures choisies, absentes si le composant n'en gère pas ou si elles
   *  n'ont pas changé ; `items` : la légende, de même. Peut lever : le refus du composant est
   *  montré dans la fenêtre, qui reste ouverte. */
  onApply: (identity: ModelIdentity, codes?: string[], items?: ArchimateLegendItem[]) => void
  onClose: () => void
  cultures?: ModelCulturesInput
  legend?: ModelLegendInput
  /** Ce qui s'enregistre à part, tout de suite (les tags, ticket ee5256c9). */
  children?: ReactNode
}) {
  const { t, i18n } = useTranslation()
  const [name, setName] = useState(initial.name)
  const [description, setDescription] = useState(initial.description)
  const [codes, setCodes] = useState<string[]>(() => cultures?.initial ?? [])
  const [items, setItems] = useState<ArchimateLegendItem[]>(() => legend?.initial ?? [])
  const [refused, setRefused] = useState<string | null>(null)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation()
        onClose()
      }
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [onClose])
  const nameMissing = !name.trim()
  const sameCodes = JSON.stringify(codes) === JSON.stringify(cultures?.initial ?? [])
  const sameLegend = sameItems(items, legend?.initial ?? [])
  const unchanged =
    name.trim() === initial.name && description.trim() === initial.description.trim() && sameCodes && sameLegend
  // Un item sans libellé : le composant refuserait toute la légende.
  const legendIncomplete = items.some((item) => !item.libelle.trim())
  const apply = () => {
    // Ticket cde9907e : retirer une culture qui porte des libellés les supprime ; on le dit,
    // avec leur nombre, avant. Le composant les retire dès `setCultures`.
    const gone = cultures ? removedLabels(cultures.initial, codes, cultures.count) : { cultures: [], count: 0 }
    if (gone.count > 0) {
      const names = gone.cultures.map((code) => cultureName(code, i18n.language)).join(', ')
      if (!window.confirm(t('cartoModelCultureRemoveConfirm', { count: gone.count, cultures: names }))) return
    }
    // Piège 2 du ticket 87a8eec1 : retirer un item retire ses marquages, partout ; on le dit,
    // avec le nombre d'objets marqués, comme pour une culture qui a des libellés.
    const unmarked = legend ? removedMarks(legend.initial, items, legend.count) : { items: [], count: 0 }
    if (unmarked.count > 0) {
      if (!window.confirm(t('cartoModelLegendRemoveConfirm', { count: unmarked.count, items: unmarked.items.join(', ') }))) return
    }
    try {
      onApply(
        { name: name.trim(), description: description.trim() },
        cultures && !sameCodes ? codes : undefined,
        legend && !sameLegend ? cleanItems(items) : undefined,
      )
    } catch (e: unknown) {
      setRefused(e instanceof Error ? e.message : String(e))
    }
  }
  return (
    <div className="modal-backdrop">
      <div role="dialog" aria-modal="true" aria-label={t('cartoModelPropertiesTitle')} className="panel modal-panel stack">
        <div className="row modal-head">
          <h2>{t('cartoModelPropertiesTitle')}</h2>
          <IconButton icon="close" label={t('close')} onClick={onClose} />
        </div>
        <div className="field">
          <label className="field-label" htmlFor="carto-model-props-name">
            {t('cartoModelLabel')}
          </label>
          <input
            id="carto-model-props-name"
            className="input"
            value={name}
            readOnly={readOnly}
            onChange={(e) => setName(e.target.value)}
          />
          {nameMissing && !readOnly ? <span className="field-error">{t('cartoModelNameRequired')}</span> : null}
        </div>
        <div className="field">
          <label className="field-label" htmlFor="carto-model-props-description">
            {t('cartoModelDescription')}
          </label>
          <textarea
            id="carto-model-props-description"
            className="input"
            rows={5}
            value={description}
            readOnly={readOnly}
            onChange={(e) => setDescription(e.target.value)}
          />
        </div>
        {cultures ? <ModelCulturesField value={codes} readOnly={readOnly} onChange={setCodes} /> : null}
        {legend ? <ModelLegendField value={items} initial={legend.initial} readOnly={readOnly} onChange={setItems} /> : null}
        {children}
        {refused ? (
          <p className="field-error" role="alert">
            {t('cartoModelPropertiesRefused', { message: refused })}
          </p>
        ) : null}
        {readOnly ? null : <span className="field-hint">{t('cartoModelPropertiesHint')}</span>}
        <div className="row modal-foot">
          {readOnly ? (
            <button type="button" className="btn" onClick={onClose}>
              {t('close')}
            </button>
          ) : (
            <>
              <button
                type="button"
                className="btn btn-primary"
                disabled={nameMissing || unchanged || legendIncomplete}
                onClick={apply}
              >
                {t('cartoModelPropertiesApply')}
              </button>
              <button type="button" className="btn" onClick={onClose}>
                {t('cancel')}
              </button>
            </>
          )}
        </div>
      </div>
    </div>
  )
}
