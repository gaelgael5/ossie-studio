import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { CartoCategories } from '../apiClient'
import { IconButton } from '../components/IconButton'
import { LabelSlugFields, useLabelSlug } from '../components/LabelSlugFields'

// Catégories des propriétés ajoutées d'un type (ticket fc3d76ee). Gael : « Dans
// l'éditeur de propriété on puisse associer une catégorie. Ça se stocke dans le
// fichier d'extension. » Les sections de la fiche d'un objet en découleront (epic
// « Property grid »).
//
// Placement : un panneau sous les propriétés ajoutées, dans la colonne de l'éditeur
// visuel. Il GÈRE les catégories (créer, renommer, ordonner, supprimer) ; le choix de
// la catégorie d'une propriété se fait dans l'Inspecteur de droite, sur la propriété
// sélectionnée (ticket 539b65b0, Gael : « la gestion de la sélection doit se faire
// sur le composant de droite ») — l'ancienne liste par propriété est retirée d'ici.
//
// Les catégories vivent dans le texte en mémoire de l'écran, comme les propriétés :
// elles s'enregistrent avec le type (« Enregistrer »), et « Annuler » les rétablit.

export const NO_CATEGORIES: CartoCategories = { categories: [], properties: {} }

/** Même contenu, quel que soit l'ordre des clés de `properties`. */
export function sameCategories(a: CartoCategories, b: CartoCategories): boolean {
  const norm = (c: CartoCategories) =>
    JSON.stringify([c.categories, Object.entries(c.properties).sort(([x], [y]) => x.localeCompare(y))])
  return norm(a) === norm(b)
}

/**
 * Les catégories après une modification des propriétés dans l'éditeur visuel : une
 * propriété renommée (même position, nom retiré et nom ajouté) garde sa catégorie,
 * une propriété retirée perd la sienne. Le serveur applique la même règle à
 * l'enregistrement (ticket 859579bb).
 */
export function followProperties(cats: CartoCategories, before: string[], after: string[]): CartoCategories {
  const renames = new Map<string, string>()
  if (before.length === after.length) {
    before.forEach((name, i) => {
      if (name !== after[i] && !after.includes(name) && !before.includes(after[i])) renames.set(name, after[i])
    })
  }
  const kept = new Set(after)
  const properties: Record<string, string> = {}
  for (const [name, slug] of Object.entries(cats.properties)) {
    const next = renames.get(name) ?? name
    if (kept.has(next)) properties[next] = slug
  }
  return { categories: cats.categories, properties }
}

type Props = {
  value: CartoCategories
  /** Les propriétés ajoutées du type, dans l'ordre du schéma (seules rangeables). */
  properties: string[]
  readOnly: boolean
  onChange: (next: CartoCategories) => void
}

export function PropertyCategories({ value, properties, readOnly, onChange }: Props) {
  const { t } = useTranslation()
  const pair = useLabelSlug()
  const [renaming, setRenaming] = useState<{ slug: string; label: string } | null>(null)
  const [deleting, setDeleting] = useState<string | null>(null)
  const [adding, setAdding] = useState(false)
  const known = new Set(value.categories.map((c) => c.slug))
  const usage = (slug: string) => properties.filter((p) => value.properties[p] === slug).length
  const taken = known.has(pair.finalSlug)
  const canAdd = pair.label.trim() !== '' && pair.finalSlug !== '' && !taken

  const setCategories = (categories: CartoCategories['categories']) => onChange({ ...value, categories })
  const add = () => {
    if (!canAdd) return
    const category = { slug: pair.finalSlug, label: pair.label.trim() }
    onChange({ ...value, categories: [...value.categories, category] })
    pair.reset()
    setAdding(false)
  }
  const move = (index: number, delta: number) => {
    const next = [...value.categories]
    const [item] = next.splice(index, 1)
    next.splice(index + delta, 0, item)
    setCategories(next)
  }
  const rename = () => {
    if (!renaming || !renaming.label.trim()) return
    setCategories(value.categories.map((c) => (c.slug === renaming.slug ? { ...c, label: renaming.label.trim() } : c)))
    setRenaming(null)
  }
  // Supprimer une catégorie utilisée : ses propriétés passent « Sans catégorie »
  // (une catégorie n'est qu'un rangement, rien ne casse).
  const remove = (slug: string) => {
    const next = Object.fromEntries(Object.entries(value.properties).filter(([, s]) => s !== slug))
    onChange({ categories: value.categories.filter((c) => c.slug !== slug), properties: next })
    setDeleting(null)
  }

  return (
    <section className="panel carto-categories" aria-label={t('cartoCategories')}>
      <div className="row carto-categories-head">
        <div className="carto-detail-title">{t('cartoCategories')}</div>
        {!readOnly && !adding ? (
          <button type="button" className="btn btn-sm" onClick={() => setAdding(true)}>
            {t('cartoCategoryAdd')}
          </button>
        ) : null}
      </div>
      <p className="muted small">{t('cartoCategoriesHint')}</p>
      {value.categories.length === 0 && !adding ? <p className="empty-note">{t('cartoCategoriesEmpty')}</p> : null}
      {value.categories.length > 0 ? (
        <ul className="carto-category-list">
          {value.categories.map((c, i) => (
            <li key={c.slug} className="row carto-category-item" data-testid={`carto-category-${c.slug}`}>
              {renaming?.slug === c.slug ? (
                <input
                  className="input"
                  aria-label={t('cartoCategoryRenameLabel', { slug: c.slug })}
                  autoFocus
                  value={renaming.label}
                  onChange={(e) => setRenaming({ slug: c.slug, label: e.target.value })}
                  onBlur={rename}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') rename()
                    if (e.key === 'Escape') setRenaming(null)
                  }}
                />
              ) : (
                <span className="carto-category-label">{c.label}</span>
              )}
              <span className="muted mono small">{c.slug}</span>
              <span className="muted small">{t('cartoCategoryUsage', { count: usage(c.slug) })}</span>
              {!readOnly && deleting !== c.slug ? (
                <span className="row carto-category-actions">
                  <IconButton icon="edit" label={t('cartoCategoryRename', { label: c.label })} onClick={() => setRenaming({ slug: c.slug, label: c.label })} />
                  <IconButton icon="up" label={t('cartoCategoryUp', { label: c.label })} disabled={i === 0} onClick={() => move(i, -1)} />
                  <IconButton
                    icon="down"
                    label={t('cartoCategoryDown', { label: c.label })}
                    disabled={i === value.categories.length - 1}
                    onClick={() => move(i, 1)}
                  />
                  <IconButton
                    icon="delete"
                    label={t('cartoCategoryDelete', { label: c.label })}
                    onClick={() => (usage(c.slug) > 0 ? setDeleting(c.slug) : remove(c.slug))}
                  />
                </span>
              ) : null}
              {deleting === c.slug ? (
                <span className="row carto-category-confirm" role="group" aria-label={t('cartoCategoryDelete', { label: c.label })}>
                  <span>{t('cartoCategoryDeleteConfirm', { label: c.label, count: usage(c.slug) })}</span>
                  <button type="button" className="btn btn-danger btn-sm" onClick={() => remove(c.slug)}>
                    {t('cartoDeleteYes')}
                  </button>
                  <button type="button" className="btn btn-sm" onClick={() => setDeleting(null)}>
                    {t('cancelEdit')}
                  </button>
                </span>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
      {adding ? (
        <div
          className="row carto-category-new"
          onKeyDown={(e) => {
            if (e.key === 'Enter') add()
            if (e.key === 'Escape') {
              pair.reset()
              setAdding(false)
            }
          }}
        >
          <LabelSlugFields idPrefix="carto-category" state={pair} labelText={t('cartoCategoryLabel')} slugText={t('cartoCategorySlug')} />
          <button type="button" className="btn btn-primary btn-sm" disabled={!canAdd} onClick={add}>
            {t('cartoCategoryCreate')}
          </button>
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => {
              pair.reset()
              setAdding(false)
            }}
          >
            {t('cancelEdit')}
          </button>
          {taken ? <span className="text-danger small">{t('cartoCategoryTaken', { slug: pair.finalSlug })}</span> : null}
        </div>
      ) : null}
    </section>
  )
}
