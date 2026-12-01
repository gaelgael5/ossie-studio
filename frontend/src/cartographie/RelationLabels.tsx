import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from '../apiClient'
import type { CartoTypeLabel } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'

// Étiquettes des liens d'un type de relation dans les diagrammes ArchiMate (ticket
// 159bdc09, Gael : « dans la construction d'un type de relation je puisse définir les
// labels qui doivent s'afficher dans les diagrammes archimate »). urban-archimate 0.2.1
// les dessine sur le trait, dans l'ordre, à la place du nom de la relation. Enregistrées
// par leur propre bouton (fichier d'extension du type), comme l'affichage par valeur :
// elles ne dépendent pas du reste du type en cours d'édition.

const MAX_LABELS = 10
const DEFAULT_COLOR = '#0b6e6a'
const NAME = '$.nom'
const KEY = '$.cle'
const TEXT = 'texte'

type Row = { source: string; text: string; color: string }

function rowOf(label: CartoTypeLabel): Row {
  const isPath = label.valeur.startsWith('$')
  return { source: isPath ? label.valeur : TEXT, text: isPath ? '' : label.valeur, color: label.couleur ?? '' }
}

function labelOf(row: Row): CartoTypeLabel {
  const valeur = row.source === TEXT ? row.text.trim() : row.source
  return row.color ? { valeur, couleur: row.color } : { valeur }
}

export function RelationLabels({
  spaceId,
  branchId,
  slug,
  saved,
  properties,
  readOnly,
}: {
  spaceId: string
  branchId: string
  slug: string
  saved: CartoTypeLabel[]
  /** Les propriétés ajoutées enregistrées du type (nom, titre). */
  properties: { name: string; title: string }[]
  readOnly: boolean
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [rows, setRows] = useState<Row[]>(() => saved.map(rowOf))
  const [shown, setShown] = useState(saved)
  // Relues après un enregistrement (ou une propriété renommée), elles remplacent la saisie.
  if (JSON.stringify(shown) !== JSON.stringify(saved)) {
    setShown(saved)
    setRows(saved.map(rowOf))
  }
  const dirty = JSON.stringify(rows.map(labelOf)) !== JSON.stringify(saved)
  const save = useMutation({
    mutationFn: () => api.saveCartoTypeLabels(spaceId, branchId, slug, rows.map(labelOf)),
    onSuccess: async () => {
      await Promise.all(
        [['carto-type'], ['carto-model-hydrated'], ['draft'], ['draftChanges']].map((queryKey) =>
          queryClient.invalidateQueries({ queryKey }),
        ),
      )
    },
  })
  const update = (index: number, patch: Partial<Row>) =>
    setRows((list) => list.map((row, i) => (i === index ? { ...row, ...patch } : row)))
  const move = (index: number, by: number) =>
    setRows((list) => {
      const next = [...list]
      const [row] = next.splice(index, 1)
      next.splice(index + by, 0, row)
      return next
    })
  const titleOf = (row: Row): string => {
    if (row.source === NAME) return t('cartoLabelsName')
    if (row.source === KEY) return t('cartoLabelsKey')
    if (row.source === TEXT) return row.text
    const prop = row.source.replace('$.proprietes.', '')
    return `‹${properties.find((p) => p.name === prop)?.title ?? prop}›`
  }
  return (
    <section className="panel stack carto-labels" aria-label={t('cartoLabelsTitle')}>
      <div className="carto-detail-title">{t('cartoLabelsTitle')}</div>
      <p className="muted small">{t('cartoLabelsHint')}</p>
      {rows.length === 0 ? <p className="empty-note">{t('cartoLabelsNone')}</p> : null}
      <ol className="stack carto-labels-list">
        {rows.map((row, index) => {
          const rank = index + 1
          const known = row.source === NAME || row.source === KEY || row.source === TEXT
          const gone = !known && !properties.some((p) => `$.proprietes.${p.name}` === row.source)
          return (
            <li key={index} className="row carto-labels-row">
              <span className="pill">{rank}</span>
              <select
                className="select"
                aria-label={t('cartoLabelsValue', { rank })}
                value={row.source}
                disabled={readOnly}
                onChange={(e) => update(index, { source: e.target.value })}
              >
                <option value={NAME}>{t('cartoLabelsName')}</option>
                <option value={KEY}>{t('cartoLabelsKey')}</option>
                {properties.map((p) => (
                  <option key={p.name} value={`$.proprietes.${p.name}`}>
                    {p.title}
                  </option>
                ))}
                {gone ? <option value={row.source}>{row.source}</option> : null}
                <option value={TEXT}>{t('cartoLabelsText')}</option>
              </select>
              {row.source === TEXT ? (
                <input
                  className="input"
                  aria-label={t('cartoLabelsTextOf', { rank })}
                  value={row.text}
                  maxLength={200}
                  disabled={readOnly}
                  onChange={(e) => update(index, { text: e.target.value })}
                />
              ) : null}
              <label className="row carto-labels-color">
                <input
                  type="checkbox"
                  checked={Boolean(row.color)}
                  disabled={readOnly}
                  onChange={(e) => update(index, { color: e.target.checked ? DEFAULT_COLOR : '' })}
                />
                {t('cartoLabelsColor')}
              </label>
              {row.color ? (
                <input
                  type="color"
                  className="carto-display-color"
                  aria-label={t('cartoLabelsColorOf', { rank })}
                  value={row.color}
                  disabled={readOnly}
                  onChange={(e) => update(index, { color: e.target.value })}
                />
              ) : null}
              {!readOnly ? (
                <span className="row">
                  <button
                    type="button"
                    className="btn btn-sm"
                    aria-label={t('cartoLabelsUp', { rank })}
                    disabled={index === 0}
                    onClick={() => move(index, -1)}
                  >
                    ↑
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm"
                    aria-label={t('cartoLabelsDown', { rank })}
                    disabled={index === rows.length - 1}
                    onClick={() => move(index, 1)}
                  >
                    ↓
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm"
                    aria-label={t('cartoLabelsRemove', { rank })}
                    onClick={() => setRows((list) => list.filter((_r, i) => i !== index))}
                  >
                    ✕
                  </button>
                </span>
              ) : null}
            </li>
          )
        })}
      </ol>
      {rows.length > 0 ? (
        // L'aperçu reprend la pile du composant : la première au-dessus du trait,
        // les suivantes en dessous.
        <div className="carto-labels-preview" aria-label={t('cartoLabelsPreview')}>
          <span className="carto-labels-preview-text" style={{ color: rows[0].color || undefined }}>
            {titleOf(rows[0])}
          </span>
          <span className="carto-labels-preview-line" aria-hidden="true" />
          {rows.slice(1).map((row, i) => (
            <span key={i} className="carto-labels-preview-text" style={{ color: row.color || undefined }}>
              {titleOf(row)}
            </span>
          ))}
        </div>
      ) : null}
      <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
      {!readOnly ? (
        <div className="row">
          <button
            type="button"
            className="btn btn-sm"
            disabled={rows.length >= MAX_LABELS}
            onClick={() => setRows((list) => [...list, { source: list.length === 0 ? NAME : TEXT, text: '', color: '' }])}
          >
            {t('cartoLabelsAdd')}
          </button>
          <BusyButton
            type="button"
            className="btn btn-primary btn-sm"
            busy={save.isPending}
            busyText={t('cartoLabelsSaveBusy')}
            disabled={!dirty}
            onClick={() => save.mutate()}
          >
            {t('cartoLabelsSave')}
          </BusyButton>
          {dirty ? (
            <button type="button" className="btn btn-sm" onClick={() => setRows(saved.map(rowOf))}>
              {t('cancel')}
            </button>
          ) : null}
        </div>
      ) : null}
    </section>
  )
}
