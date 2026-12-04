import { useTranslation } from 'react-i18next'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, type CartoConstraintTargets } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { LabelSlugFields, useLabelSlug } from '../components/LabelSlugFields'

// La section du bas de la fenêtre d'exhaustivité : faire des valeurs cochées un nouveau
// référentiel (ticket f16cdab5), ou compléter un référentiel existant avec celles qui
// lui manquent (ticket 63337cf5, Gael : « choisir un référentiel existant et ajouter les
// valeurs manquantes. Ou en créer un » — souvent le référentiel existe déjà, et en créer
// un second ferait un doublon).

export type Scalar = string | number | boolean
export type KeyType = 'string' | 'integer' | 'number'

/** La clé du référentiel : du type de la propriété (un tableau : celui de ses éléments). */
export function keyType(propertyType: string): KeyType {
  return propertyType === 'integer' || propertyType === 'number' ? propertyType : 'string'
}

/** La valeur telle qu'elle s'écrit dans le référentiel ; null : impossible (un texte
 *  dans une propriété numérique ne peut pas devenir une clé numérique). */
export function asKey(value: Scalar, type: KeyType): Scalar | null {
  if (type === 'string') return String(value)
  if (typeof value !== 'number') return null
  return type === 'integer' && !Number.isInteger(value) ? null : value
}

/** La forme comparée : sans la casse quand « Sensible à la casse » est décochée
 *  (ticket 3a0d04cc), un « java » du référentiel rend alors présente la valeur « Java ». */
export function compared(value: unknown, caseSensitive: boolean): string {
  return typeof value === 'string' && !caseSensitive ? `s:${value.toLocaleLowerCase()}` : JSON.stringify(value)
}

export interface Candidate {
  name: string
  title: string
  /** La propriété unique de la clé, celle qui reçoit les valeurs ajoutées. */
  key: string
  /** Proposé mais non sélectionnable : d'autres propriétés obligatoires resteraient vides. */
  blocked: boolean
}

/** Les référentiels proposés : clé d'une seule propriété, du type de la propriété ; ni
 *  interne, ni illisible. Une clé entière accepte une propriété entière, pas l'inverse
 *  pour un nombre décimal (même règle que le champ « Contrainte »). */
export function candidates(targets: CartoConstraintTargets | undefined, type: KeyType): Candidate[] {
  return (targets?.referentiels ?? []).flatMap((r) => {
    const [only, ...more] = r.key
    if (r.error || r.internal || !only || more.length > 0 || only.type !== type) return []
    return [{ name: r.name, title: r.title, key: only.name, blocked: (r.required_others ?? []).length > 0 }]
  })
}

/** Les codes déjà dans le référentiel choisi (null : aucun choisi ou pas encore lus). */
export function useReferentielCodes(spaceId: string, branchId: string, target: Candidate | null) {
  const values = useQuery({
    queryKey: ['referentiel-values', spaceId, branchId, target?.name],
    queryFn: () => api.getReferentielValues(spaceId, branchId, target?.name ?? ''),
    enabled: target !== null,
  })
  return target && values.data ? values.data.values.map((v) => v[target.key]) : null
}

export function CreateSection({
  spaceId, branchId, type, keys, propertyTitle, onCreated,
}: {
  spaceId: string
  branchId: string
  type: KeyType
  keys: Scalar[]
  propertyTitle: string
  onCreated: (referentiel: string) => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const pair = useLabelSlug({ label: propertyTitle })
  // Le référentiel créé a pour clé `code`, du type de la propriété, pour que la
  // contrainte qui suit soit acceptée (le champ « Contrainte » refuse une clé d'un autre
  // type que la propriété).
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
      await invalidate(queryClient)
      onCreated(slug)
    },
  })
  return (
    <section className="stack" aria-label={t('cartoExhaustiveCreateTitle')}>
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
  )
}

async function invalidate(queryClient: ReturnType<typeof useQueryClient>) {
  await Promise.all(
    ['carto-constraint-targets', 'referentiels', 'referentiel-values', 'draft', 'draftChanges'].map((k) =>
      queryClient.invalidateQueries({ queryKey: [k] }),
    ),
  )
}

export function CompleteSection({
  spaceId, branchId, list, target, onTarget, keys, missing, caseSensitive, onCompleted,
}: {
  spaceId: string
  branchId: string
  list: Candidate[]
  target: Candidate | null
  onTarget: (target: Candidate | null) => void
  keys: Scalar[]
  /** Les valeurs cochées absentes du référentiel tel qu'il a été lu (null : pas encore lu). */
  missing: Scalar[] | null
  caseSensitive: boolean
  onCompleted: (referentiel: string) => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  // Le référentiel est relu juste avant l'écriture : une valeur ajoutée par quelqu'un
  // d'autre depuis l'ouverture de la fenêtre n'est pas dupliquée, et rejouer l'ajout
  // n'ajoute rien. La liste complète est réécrite (l'API remplace les valeurs).
  const add = useMutation({
    mutationFn: async (chosen: Candidate) => {
      const fresh = await api.getReferentielValues(spaceId, branchId, chosen.name)
      const present = new Set(fresh.values.map((v) => compared(v[chosen.key], caseSensitive)))
      const added = keys.filter((k) => !present.has(compared(k, caseSensitive)))
      if (added.length > 0) {
        const rows = [...fresh.values, ...added.map((k) => ({ [chosen.key]: k }))]
        await api.saveReferentielValues(spaceId, branchId, chosen.name, rows)
      }
      return { name: chosen.name, added }
    },
    onSuccess: async ({ name }) => {
      await invalidate(queryClient)
      onCompleted(name)
    },
  })
  const present = missing === null ? 0 : keys.length - missing.length
  return (
    <section className="stack" aria-label={t('cartoExhaustiveCompleteTitle')}>
      <label className="stack">
        <span>{t('cartoExhaustiveCompletePick')}</span>
        <select
          className="select"
          value={target?.name ?? ''}
          onChange={(e) => {
            add.reset()
            onTarget(list.find((c) => c.name === e.target.value) ?? null)
          }}
        >
          <option value="">{t('cartoExhaustiveCompleteNone')}</option>
          {list.map((c) => (
            <option key={c.name} value={c.name} disabled={c.blocked}>
              {c.blocked ? `${c.title} — ${t('cartoExhaustiveCompleteBlocked')}` : c.title}
            </option>
          ))}
        </select>
      </label>
      {target && missing !== null ? (
        <p className="muted small" role="status">
          {t('cartoExhaustiveCompleteCounts', { present, missing: missing.length })}
        </p>
      ) : null}
      {add.data ? (
        <p className="small" role="status">
          {add.data.added.length > 0
            ? t('cartoExhaustiveCompleteAdded', { values: add.data.added.map(String).join(', ') })
            : t('cartoExhaustiveCompleteNothing')}
        </p>
      ) : target && missing !== null && keys.length > 0 && missing.length === 0 ? (
        <p className="small">{t('cartoExhaustiveCompleteNothing')}</p>
      ) : null}
      <ErrorList messages={add.error ? errorMessages(t, add.error) : []} />
      <div className="row">
        <BusyButton
          type="button"
          className="btn btn-primary"
          busy={add.isPending}
          busyText={t('cartoExhaustiveCompleteBusy')}
          disabled={!target || missing === null || missing.length === 0}
          onClick={() => target && add.mutate(target)}
        >
          {t('cartoExhaustiveCompleteAdd', { count: missing?.length ?? 0 })}
        </BusyButton>
      </div>
    </section>
  )
}
