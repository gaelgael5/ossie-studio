import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../apiClient'
import type { CartoPresentation } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'

// Présentation des objets reliés dans la fiche des objets d'un type (ticket 2db5c355,
// Gael : « ajouter une personnalisation d'affichage, choisir Chevron, choisir la
// relation et choisir la propriété qui les ordonne »). Enregistrée par son propre
// bouton (fichier d'extension du type), comme les étiquettes d'un type de relation.

const MAX = 5

type Row = CartoPresentation

function OrderSelect({
  spaceId,
  branchId,
  relation,
  value,
  rank,
  disabled,
  onChange,
}: {
  spaceId: string
  branchId: string
  relation: string
  value: string
  rank: number
  disabled: boolean
  onChange: (value: string) => void
}) {
  const { t } = useTranslation()
  // Les propriétés ajoutées du type de relation choisi : celles qui peuvent ordonner.
  const type = useQuery({
    queryKey: ['carto-type', spaceId, branchId, relation],
    queryFn: () => api.getCartoType(spaceId, branchId, relation),
    enabled: Boolean(relation),
  })
  const properties = Object.entries(((type.data?.document as { properties?: Record<string, { title?: string }> }) ?? {}).properties ?? {})
  const known = !value || properties.some(([name]) => name === value)
  return (
    <select
      className="select"
      aria-label={t('cartoPresentationOrderOf', { rank })}
      value={value}
      disabled={disabled || !relation}
      onChange={(e) => onChange(e.target.value)}
    >
      <option value="">{t('cartoPresentationByName')}</option>
      {properties.map(([name, schema]) => (
        <option key={name} value={name}>
          {schema?.title ?? name}
        </option>
      ))}
      {!known ? <option value={value}>{value}</option> : null}
    </select>
  )
}

export function TypePresentations({
  spaceId,
  branchId,
  slug,
  saved,
  relationTypes,
  readOnly,
}: {
  spaceId: string
  branchId: string
  slug: string
  saved: CartoPresentation[]
  /** Les types de relation de l'espace (slug, titre). */
  relationTypes: { slug: string; title: string }[]
  readOnly: boolean
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [rows, setRows] = useState<Row[]>(saved)
  const [shown, setShown] = useState(saved)
  if (JSON.stringify(shown) !== JSON.stringify(saved)) {
    setShown(saved)
    setRows(saved)
  }
  const clean = (list: Row[]) =>
    list.map((r) => ({ format: r.format, relation: r.relation, sens: r.sens, ...(r.ordre ? { ordre: r.ordre } : {}) }))
  const dirty = JSON.stringify(clean(rows)) !== JSON.stringify(clean(saved))
  const save = useMutation({
    mutationFn: () => api.saveCartoPresentations(spaceId, branchId, slug, clean(rows)),
    onSuccess: async () => {
      await Promise.all(
        [['carto-type'], ['carto-object'], ['draft'], ['draftChanges']].map((queryKey) => queryClient.invalidateQueries({ queryKey })),
      )
    },
  })
  const update = (index: number, patch: Partial<Row>) =>
    setRows((list) => list.map((row, i) => (i === index ? { ...row, ...patch } : row)))
  return (
    <section className="panel stack carto-labels" aria-label={t('cartoPresentationsTitle')}>
      <div className="carto-detail-title">{t('cartoPresentationsTitle')}</div>
      <p className="muted small">{t('cartoPresentationsHint')}</p>
      {rows.length === 0 ? <p className="empty-note">{t('cartoPresentationsNone')}</p> : null}
      <ol className="stack carto-labels-list">
        {rows.map((row, index) => {
          const rank = index + 1
          return (
            <li key={index} className="row carto-labels-row">
              <span className="pill">{rank}</span>
              <select
                className="select carto-presentation-format"
                aria-label={t('cartoPresentationFormatOf', { rank })}
                value={row.format}
                disabled={readOnly}
                onChange={(e) => update(index, { format: e.target.value as Row['format'] })}
              >
                <option value="chevrons">{t('cartoPresentationChevrons')}</option>
              </select>
              <select
                className="select"
                aria-label={t('cartoPresentationRelationOf', { rank })}
                value={row.relation}
                disabled={readOnly}
                onChange={(e) => update(index, { relation: e.target.value, ordre: '' })}
              >
                <option value="">{t('cartoPresentationChooseRelation')}</option>
                {relationTypes.map((rt) => (
                  <option key={rt.slug} value={rt.slug}>
                    {rt.title}
                  </option>
                ))}
              </select>
              <select
                className="select carto-presentation-direction"
                aria-label={t('cartoPresentationDirectionOf', { rank })}
                value={row.sens}
                disabled={readOnly}
                onChange={(e) => update(index, { sens: e.target.value as Row['sens'] })}
              >
                <option value="sortantes">{t('cartoPresentationOutgoing')}</option>
                <option value="entrantes">{t('cartoPresentationIncoming')}</option>
              </select>
              <OrderSelect
                spaceId={spaceId}
                branchId={branchId}
                relation={row.relation}
                value={row.ordre ?? ''}
                rank={rank}
                disabled={readOnly}
                onChange={(ordre) => update(index, { ordre })}
              />
              {!readOnly ? (
                <button
                  type="button"
                  className="btn btn-sm"
                  aria-label={t('cartoPresentationRemove', { rank })}
                  onClick={() => setRows((list) => list.filter((_r, i) => i !== index))}
                >
                  ✕
                </button>
              ) : null}
            </li>
          )
        })}
      </ol>
      <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
      {!readOnly ? (
        <div className="row">
          <button
            type="button"
            className="btn btn-sm"
            disabled={rows.length >= MAX}
            onClick={() => setRows((list) => [...list, { format: 'chevrons', relation: '', sens: 'sortantes' }])}
          >
            {t('cartoPresentationAdd')}
          </button>
          <BusyButton
            type="button"
            className="btn btn-primary btn-sm"
            busy={save.isPending}
            busyText={t('cartoLabelsSaveBusy')}
            disabled={!dirty || rows.some((r) => !r.relation)}
            onClick={() => save.mutate()}
          >
            {t('cartoPresentationsSave')}
          </BusyButton>
          {dirty ? (
            <button type="button" className="btn btn-sm" onClick={() => setRows(saved)}>
              {t('cancel')}
            </button>
          ) : null}
        </div>
      ) : null}
    </section>
  )
}
