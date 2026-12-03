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

interface Row {
  value: Scalar
  count: number
  /** Les autres graphies regroupées sous cette ligne (sans la casse). */
  others: string[]
}

/** Les valeurs qui ne diffèrent que par la casse en une ligne (ticket 3a0d04cc, Gael :
 * « avoir une coche pour être case sensitive » ; « Imad ELHAMDI » et « Imad Elhamdi »
 * sont la même personne). La ligne prend la graphie la plus fréquente, à égalité la
 * première dans l'ordre des caractères (« Java » avant « java ») ; son nombre est la
 * somme. Les accents comptent toujours (« Gaël » ≠ « Gael ») : seule la casse est
 * ignorée, ce que fait `toLocaleLowerCase` (« É » = « é »). */
export function groupByCase(rows: { value: Scalar; count: number }[]): Row[] {
  const groups = new Map<string, { value: Scalar; count: number }[]>()
  for (const r of rows) {
    const key = typeof r.value === 'string' ? `s:${r.value.toLocaleLowerCase()}` : JSON.stringify(r.value)
    groups.set(key, [...(groups.get(key) ?? []), r])
  }
  return [...groups.values()].map((variants) => {
    const [first, ...rest] = [...variants].sort((a, b) =>
      b.count !== a.count ? b.count - a.count : String(a.value) < String(b.value) ? -1 : 1,
    )
    return {
      value: (first as { value: Scalar }).value,
      count: variants.reduce((sum, v) => sum + v.count, 0),
      others: rest.map((v) => String(v.value)),
    }
  })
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
  const type = keyType(propertyType)
  // « Sensible à la casse » (ticket 3a0d04cc) : cochée par défaut, la liste est celle du
  // serveur ; décochée, les graphies d'une même valeur sont regroupées. Seulement pour
  // une propriété texte : un nombre ou un booléen n'a pas de casse.
  const caseApplies = type === 'string' && propertyType !== 'boolean'
  const [caseSensitive, setCaseSensitive] = useState(true)
  const rows = useMemo<Row[]>(() => {
    const raw = values.data?.values ?? []
    return caseSensitive || !caseApplies ? raw.map((r) => ({ ...r, others: [] })) : groupByCase(raw)
  }, [values.data, caseSensitive, caseApplies])
  // Les valeurs décochées (toutes cochées au départ) : un index stable même si la
  // liste est relue.
  const [unchecked, setUnchecked] = useState<Set<string>>(new Set())
  const id = (v: Scalar) => JSON.stringify(v)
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
          {caseApplies && rows.length > 0 ? (
            <label className="row small">
              <input
                type="checkbox"
                checked={caseSensitive}
                onChange={() => {
                  setCaseSensitive((v) => !v)
                  // La liste change de lignes : toutes les cases repartent cochées.
                  setUnchecked(new Set())
                }}
              />
              {t('cartoExhaustiveCaseSensitive')}
            </label>
          ) : null}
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
                        <td>
                          {label}
                          {r.others.length > 0 ? (
                            <div className="muted small">{t('cartoExhaustiveAlso', { values: r.others.join(', ') })}</div>
                          ) : null}
                        </td>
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
