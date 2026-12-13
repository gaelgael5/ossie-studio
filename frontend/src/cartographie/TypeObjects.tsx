import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { CartoCategories } from '../apiClient'
import { useSwitchGuard } from '../referentiels/unsaved'
import { ObjectSheetPanel } from './ObjectSheetPanel'
import { errorMessages } from '../errors'
import { ErrorList } from '../components/ErrorList'
import { BusyButton } from '../components/BusyButton'
import { cartoObjectPath } from './ObjectsTab'
import { ficheTargetOf, useFicheGuard } from './ficheAccess'
import { asciiLower } from '../slug'
import { IconButton, IconLink } from '../components/IconButton'
import { SplitPane } from '../components/SplitPane'
import { DELETE, UPDATE, cartoKind, useKindRights } from '../kindRights'

// Onglet « Résumé » d'un type (ticket 7dc220a4) : ses objets, clé et nom ; la ligne
// cliquée montre à droite la fiche de l'objet (epic « Property grid », ticket 83c2cf15),
// en lecture d'abord et éditable sur place ; son fichier YAML reste à un clic.
// Ticket 61a24b85 : chaque ligne porte un crayon (vers la fiche) et une corbeille.
// Ticket b531abe2 : un filtre sur la clé et le nom (casse et accents ignorés).
// Ticket b37d0fbe : cases à cocher (« tout sélectionner » sur les lignes affichées) et
// « Supprimer (n) » au bout du filtre, pour une suppression en masse en un seul
// enregistrement ; ce qui est retenu (relation, modèle) reste et est listé.
export function TypeObjects({
  spaceId,
  branchId,
  slug,
  categories,
}: {
  spaceId: string
  branchId: string
  slug: string
  /** Le droit de modifier le type : sans effet ici depuis le ticket e33f145d, les objets
   * suivent les droits par type (`useKindRights`). Gardé pour l'appelant. */
  readOnly?: boolean
  /** Les catégories du type : les sections de la fiche de l'objet. */
  categories: CartoCategories | null
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [selected, setSelected] = useState<string | null>(null)
  // Confirmation sur la ligne plutôt qu'en fenêtre : le geste reste là où l'on a cliqué.
  const [confirming, setConfirming] = useState<string | null>(null)
  // Même requête (et même cache) que la liste de la cartographie : tous les objets
  // de l'espace, filtrés ici sur le type.
  const objects = useQuery({
    queryKey: ['carto-objects', spaceId, branchId],
    queryFn: () => api.listCartoObjects(spaceId, branchId),
  })
  const mine = useMemo(
    () =>
      (objects.data?.objects ?? [])
        .filter((o) => o.type === slug)
        .sort((a, b) => a.key.localeCompare(b.key)),
    [objects.data, slug],
  )
  // Les objets cochés (refs). Cocher ne choisit pas la fiche de droite.
  const [checked, setChecked] = useState<Set<string>>(new Set())
  const [bulkConfirm, setBulkConfirm] = useState(false)
  const [search, setSearch] = useState('')
  const needle = asciiLower(search.trim())
  const shown = needle ? mine.filter((o) => asciiLower(`${o.key} ${o.name}`).includes(needle)) : mine
  // Changer d'objet avec une fiche modifiée : la question habituelle (enregistrer, abandonner).
  const { guard, dialog } = useSwitchGuard()
  // Le volet de droite est la fiche : sans droit « voir » sur l'objet, toast et rien
  // d'ouvert (ticket 11e4a372).
  const fiche = useFicheGuard()
  const select = (ref: string) => {
    const o = mine.find((x) => x.ref === ref)
    if (o && !fiche.attempt(ficheTargetOf(o))) return
    if (ref !== selected) guard(['object:'], () => setSelected(ref))
  }
  // Même suppression que la fiche : l'API refuse un objet encore relié, le refus
  // s'affiche au-dessus de la liste.
  const remove = useMutation({
    mutationFn: (ref: string) => api.deleteCartoObject(spaceId, branchId, ref),
    onSuccess: async (_r, key) => {
      setConfirming(null)
      if (selected === key) setSelected(null)
      await Promise.all(
        ['carto-objects', 'carto-object', 'carto-types', 'carto-type', 'draft', 'draftChanges'].map((k) =>
          queryClient.invalidateQueries({ queryKey: [k] }),
        ),
      )
    },
  })
  // Suppression en masse (ticket b37d0fbe) : les gardés restent cochés, avec leur raison.
  const bulk = useMutation({
    mutationFn: (refs: string[]) => api.deleteCartoObjects(spaceId, branchId, refs),
    onSuccess: async (result) => {
      setBulkConfirm(false)
      setChecked(new Set(result.kept.filter((k) => k.reason !== 'not_found').map((k) => k.ref)))
      if (selected !== null && result.deleted.includes(selected)) setSelected(null)
      await Promise.all(
        ['carto-objects', 'carto-object', 'carto-types', 'carto-type', 'draft', 'draftChanges'].map((k) =>
          queryClient.invalidateQueries({ queryKey: [k] }),
        ),
      )
    },
  })
  // Version publiée : la liste est en lecture seule même pour qui peut écrire.
  // Droits par type (ticket e33f145d) : supprimer et modifier suivent le type de la liste,
  // pas `readOnly` (le droit de modifier le type lui-même, `cartographie:write`).
  const can = useKindRights(spaceId)
  const kind = cartoKind(slug, mine.some((o) => o.is_relation))
  const draftView = objects.data?.readonly === false
  const writable = draftView && can(kind, DELETE)
  const editable = draftView && can(kind, UPDATE)
  const shownChecked = shown.filter((o) => checked.has(o.ref)).length
  const allShown = shown.length > 0 && shownChecked === shown.length
  const toggle = (ref: string) =>
    setChecked((prev) => {
      const next = new Set(prev)
      if (next.has(ref)) next.delete(ref)
      else next.add(ref)
      return next
    })
  // « Tout sélectionner » porte sur les lignes affichées par le filtre, pas sur les autres.
  const toggleAll = () =>
    setChecked((prev) => {
      const next = new Set(prev)
      for (const o of shown) {
        if (allShown) next.delete(o.ref)
        else next.add(o.ref)
      }
      return next
    })
  const keyOf = (ref: string) => mine.find((o) => o.ref === ref)?.key ?? ref.split('/').pop() ?? ref
  const cols = writable ? 4 : 3
  return (
    <section className="stack carto-type-objects" aria-label={t('cartoTypeObjects')}>
      {dialog}
      <h3>
        {needle
          ? t('cartoTypeObjectsFiltered', { count: shown.length, total: mine.length })
          : t('cartoTypeObjectsCount', { count: mine.length })}
      </h3>
      <ErrorList
        messages={[
          ...(objects.error ? errorMessages(t, objects.error) : []),
          ...(remove.error ? errorMessages(t, remove.error) : []),
          ...(bulk.error ? errorMessages(t, bulk.error) : []),
        ]}
      />
      {bulk.data && bulk.data.deleted.length > 0 ? (
        <p className="text-ok" role="status">
          {t('cartoBulkDeleted', { count: bulk.data.deleted.length })}
        </p>
      ) : null}
      {bulk.data && bulk.data.kept.length > 0 ? (
        <div className="notice" role="status">
          <span>{t('cartoBulkKept', { count: bulk.data.kept.length })}</span>
          <ul className="carto-problems">
            {bulk.data.kept.map((k) => (
              <li key={k.ref} className="small">
                <span className="mono">{keyOf(k.ref)}</span> · {t(`cartoBulkKept_${k.reason}`)}
                {k.by.length > 0 ? ` : ${k.by.join(', ')}` : ''}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {objects.isPending ? (
        <p className="muted">{t('loading')}</p>
      ) : mine.length === 0 ? (
        <p className="empty-note">{t('cartoTypeObjectsEmpty')}</p>
      ) : (
        <>
          <div className="row carto-type-objects-bar">
            <input
              type="search"
              className="input carto-type-objects-search"
              aria-label={t('cartoObjectSearch')}
              placeholder={t('cartoObjectSearch')}
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
            {writable && !bulkConfirm ? (
              <button
                type="button"
                className="btn btn-danger btn-sm"
                disabled={checked.size === 0}
                onClick={() => {
                  bulk.reset()
                  setBulkConfirm(true)
                }}
              >
                {t('cartoBulkDelete', { count: checked.size })}
              </button>
            ) : null}
            {/* Toutes les instances d'un coup (Gael, 13/12/2026 : « je voudrais supprimer la
                relation mais elle a 227 objets, ajoute un bouton pour supprimer toutes les
                instances du type ») : coche tout le type, filtre ou non, puis la même
                confirmation et la même suppression en masse. Ce qui est retenu reste et
                est listé, comme pour une sélection. */}
            {writable && !bulkConfirm ? (
              <button
                type="button"
                className="btn btn-danger btn-sm"
                onClick={() => {
                  bulk.reset()
                  setChecked(new Set(mine.map((o) => o.ref)))
                  setBulkConfirm(true)
                }}
              >
                {t('cartoBulkDeleteAll', { count: mine.length })}
              </button>
            ) : null}
            {writable && bulkConfirm ? (
              <span className="row" role="group" aria-label={t('cartoBulkDelete', { count: checked.size })}>
                <span>{t('cartoBulkConfirm', { count: checked.size })}</span>
                <BusyButton
                  type="button"
                  className="btn btn-danger btn-sm"
                  busy={bulk.isPending}
                  busyText={t('cartoDeleteBusy')}
                  onClick={() => bulk.mutate([...checked])}
                >
                  {t('cartoDeleteObjectYes')}
                </BusyButton>
                <button type="button" className="btn btn-sm" disabled={bulk.isPending} onClick={() => setBulkConfirm(false)}>
                  {t('cancelEdit')}
                </button>
              </span>
            ) : null}
          </div>
          {/* Barre de séparation entre la liste et l'objet (ticket f74c8e74). */}
          <SplitPane
            id="carto-type-summary"
            left={
              <div className="panel table-wrap carto-type-objects-list">
                <table className="table" aria-label={t('cartoTypeObjects')}>
                  <thead>
                    <tr>
                      {writable ? (
                        <th className="carto-check">
                          <input
                            type="checkbox"
                            aria-label={t('cartoSelectAll')}
                            checked={allShown}
                            // État intermédiaire : une partie des lignes affichées est cochée.
                            ref={(el) => {
                              if (el) el.indeterminate = shownChecked > 0 && !allShown
                            }}
                            onChange={toggleAll}
                          />
                        </th>
                      ) : null}
                      <th>{t('cartoTypeObjectKey')}</th>
                      <th>{t('cartoTypeObjectName')}</th>
                      <th>
                        <span className="sr-only">{t('cartoTypeObjectActions')}</span>
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {shown.length === 0 ? (
                      <tr>
                        <td colSpan={cols} className="muted">
                          {t('cartoTypeObjectsNoMatch')}
                        </td>
                      </tr>
                    ) : null}
                    {shown.map((o) => (
                      <tr
                        key={o.ref}
                        className={`row-clickable${selected === o.ref ? ' selected' : ''}`}
                        tabIndex={0}
                        aria-selected={selected === o.ref}
                        onClick={() => select(o.ref)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter' && e.target === e.currentTarget) select(o.ref)
                        }}
                      >
                        {writable ? (
                          <td className="carto-check" onClick={(e) => e.stopPropagation()} onKeyDown={(e) => e.stopPropagation()}>
                            <input
                              type="checkbox"
                              aria-label={t('cartoSelectObject', { key: o.key })}
                              checked={checked.has(o.ref)}
                              onChange={() => toggle(o.ref)}
                            />
                          </td>
                        ) : null}
                        <td className="mono">{o.key}</td>
                        <td>{o.name}</td>
                        {/* Les boutons arrêtent le clic : ouvrir ou supprimer ne sélectionne pas la ligne. */}
                        <td className="carto-type-object-actions" onClick={(e) => e.stopPropagation()} onKeyDown={(e) => e.stopPropagation()}>
                          {confirming === o.ref ? (
                            <>
                              <BusyButton
                                type="button"
                                className="btn btn-sm btn-danger"
                                busy={remove.isPending}
                                busyText={t('cartoDeleteBusy')}
                                onClick={() => remove.mutate(o.ref)}
                              >
                                {t('cartoDeleteObjectYes')}
                              </BusyButton>
                              <button type="button" className="btn btn-sm" onClick={() => setConfirming(null)}>
                                {t('cancelEdit')}
                              </button>
                            </>
                          ) : (
                            <>
                              {fiche.canOpen(ficheTargetOf(o)) ? (
                                <IconLink icon="edit" label={t('cartoTypeObjectEdit', { key: o.key })} to={cartoObjectPath(o.ref)} />
                              ) : (
                                <IconButton
                                  icon="edit"
                                  label={t('cartoTypeObjectEdit', { key: o.key })}
                                  onClick={() => fiche.attempt(ficheTargetOf(o))}
                                />
                              )}
                              {writable ? (
                                <IconButton
                                  icon="delete"
                                  label={t('cartoTypeObjectDelete', { key: o.key })}
                                  onClick={() => {
                                    remove.reset()
                                    setConfirming(o.ref)
                                  }}
                                />
                              ) : null}
                            </>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            }
            right={
              <div className="carto-type-objects-yaml">
                {selected === null ? (
                  <p className="muted">{t('cartoTypeObjectsPick')}</p>
                ) : (
                  <ObjectSheetPanel
                    key={selected}
                    spaceId={spaceId}
                    branchId={branchId}
                    objectRef={selected}
                    typeSlug={slug}
                    categories={categories}
                    writable={editable}
                  />
                )}
              </div>
            }
          />
        </>
      )}
    </section>
  )
}
