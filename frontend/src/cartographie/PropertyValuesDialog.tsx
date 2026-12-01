import { useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { LabelSlugFields, useLabelSlug } from '../components/LabelSlugFields'
import { Dialog } from './DialogParts'

// « Voir l'exhaustivité de la propriété » (ticket f16cdab5, Gael : « une synthèse de
// toutes les valeurs de la propriété. je peux cocher les cases et avec un bouton
// transformer ça en nouveau référentiel d'architecture pour après spécifier la
// contrainte »). Les valeurs viennent du serveur (objets du type, brouillon compris) ;
// le référentiel créé a pour clé `code`, du type de la propriété, pour que la
// contrainte qui suit soit acceptée (le champ « Contrainte » refuse une clé d'un autre
// type que la propriété).

type Scalar = string | number | boolean

/** La clé du référentiel : du type de la propriété (un tableau : celui de ses éléments). */
function keyType(propertyType: string): 'string' | 'integer' | 'number' {
  return propertyType === 'integer' || propertyType === 'number' ? propertyType : 'string'
}

/** La valeur telle qu'elle s'écrit dans le référentiel ; null : impossible (un texte
 *  dans une propriété numérique ne peut pas devenir une clé numérique). */
function asKey(value: Scalar, type: 'string' | 'integer' | 'number'): Scalar | null {
  if (type === 'string') return String(value)
  if (typeof value !== 'number') return null
  return type === 'integer' && !Number.isInteger(value) ? null : value
}

export function PropertyValuesDialog({
  spaceId,
  branchId,
  typeSlug,
  property,
  propertyTitle,
  propertyType,
  canCreate,
  onCreated,
  onClose,
}: {
  spaceId: string
  branchId: string
  typeSlug: string
  property: string
  propertyTitle: string
  /** Le type JSON de la propriété ; pour un tableau, celui de ses éléments. */
  propertyType: string
  /** Droit d'écrire les référentiels : sans lui, la synthèse se lit seulement. */
  canCreate: boolean
  onCreated: (referentiel: string) => void
  onClose: () => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const values = useQuery({
    queryKey: ['carto-property-values', spaceId, branchId, typeSlug, property],
    queryFn: () => api.getCartoPropertyValues(spaceId, branchId, typeSlug, property),
  })
  const rows = useMemo(() => values.data?.values ?? [], [values.data])
  // Les valeurs décochées (toutes cochées au départ) : un index stable même si la
  // liste est relue.
  const [unchecked, setUnchecked] = useState<Set<string>>(new Set())
  const id = (v: Scalar) => JSON.stringify(v)
  const type = keyType(propertyType)
  const picked = rows.filter((r) => !unchecked.has(id(r.value)))
  const keys = [...new Map(picked.map((r) => asKey(r.value, type)).filter((k): k is Scalar => k !== null).map((k) => [id(k), k])).values()]
  const pair = useLabelSlug({ label: propertyTitle })
  const create = useMutation({
    mutationFn: async () => {
      const slug = pair.finalSlug
      const ref = await api.createReferentiel(spaceId, branchId, { label: pair.label.trim(), slug })
      if (type !== 'string') {
        const model = ref.model as Record<string, unknown>
        const props = (model.properties ?? {}) as Record<string, Record<string, unknown>>
        await api.saveReferentielModel(spaceId, branchId, slug, {
          ...model,
          properties: { ...props, code: { ...props.code, type } },
        })
      }
      await api.saveReferentielValues(spaceId, branchId, slug, keys.map((code) => ({ code })))
      return slug
    },
    onSuccess: async (slug) => {
      await Promise.all(
        ['carto-constraint-targets', 'referentiels', 'draft', 'draftChanges'].map((k) =>
          queryClient.invalidateQueries({ queryKey: [k] }),
        ),
      )
      onCreated(slug)
    },
  })
  const allChecked = unchecked.size === 0
  const title = t('cartoExhaustiveTitle', { name: propertyTitle })
  return (
    <Dialog title={title} onClose={onClose}>
      <ErrorList messages={values.error ? errorMessages(t, values.error) : []} />
      {values.isPending ? <p className="muted">{t('loading')}</p> : null}
      {values.data ? (
        <>
          <p className="muted">
            {[
              t('cartoExhaustiveSummary', { count: values.data.objects, values: rows.length }),
              values.data.empty > 0 ? t('cartoExhaustiveEmpty', { count: values.data.empty }) : '',
              values.data.other > 0 ? t('cartoExhaustiveOther', { count: values.data.other }) : '',
            ]
              .filter(Boolean)
              .join(' · ')}
          </p>
          {rows.length === 0 ? (
            <p className="empty-note">{t('cartoExhaustiveNone')}</p>
          ) : (
            <div className="carto-exhaustive-table">
              <table className="table">
                <thead>
                  <tr>
                    <th className="carto-exhaustive-check">
                      <input
                        type="checkbox"
                        aria-label={allChecked ? t('cartoExhaustiveUncheckAll') : t('cartoExhaustiveCheckAll')}
                        checked={allChecked}
                        onChange={() => setUnchecked(allChecked ? new Set(rows.map((r) => id(r.value))) : new Set())}
                      />
                    </th>
                    <th>{t('cartoExhaustiveValue')}</th>
                    <th className="num">{t('cartoExhaustiveCount')}</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => {
                    const key = id(r.value)
                    const label = String(r.value)
                    return (
                      <tr key={key}>
                        <td className="carto-exhaustive-check">
                          <input
                            type="checkbox"
                            aria-label={t('cartoExhaustivePick', { value: label })}
                            checked={!unchecked.has(key)}
                            onChange={() =>
                              setUnchecked((s) => {
                                const next = new Set(s)
                                if (next.has(key)) next.delete(key)
                                else next.add(key)
                                return next
                              })
                            }
                          />
                        </td>
                        <td>{label}</td>
                        <td className="num">{r.count}</td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}
          {canCreate && rows.length > 0 ? (
            <section className="stack carto-exhaustive-create" aria-label={t('cartoExhaustiveCreateTitle')}>
              <h3 className="carto-detail-title">{t('cartoExhaustiveCreateTitle')}</h3>
              <p className="field-hint">{t('cartoExhaustiveCreateHint')}</p>
              <LabelSlugFields
                idPrefix="carto-exhaustive-ref"
                state={pair}
                labelText={t('cartoExhaustiveRefLabel')}
                slugText={t('cartoExhaustiveRefSlug')}
              />
              <ErrorList messages={create.error ? errorMessages(t, create.error) : []} />
              <div className="row">
                <BusyButton
                  type="button"
                  className="btn btn-primary"
                  busy={create.isPending}
                  busyText={t('cartoExhaustiveCreateBusy')}
                  disabled={keys.length === 0 || !pair.label.trim() || !pair.finalSlug}
                  onClick={() => create.mutate()}
                >
                  {t('cartoExhaustiveCreate', { count: keys.length })}
                </BusyButton>
              </div>
            </section>
          ) : null}
        </>
      ) : null}
    </Dialog>
  )
}
