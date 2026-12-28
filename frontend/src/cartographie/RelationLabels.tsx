import { useMemo } from 'react'
import type { SetStateAction } from 'react'
import { useTranslation } from 'react-i18next'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from '../apiClient'
import type { CartoTypeLabel } from '../apiClient'
import { errorMessages } from '../errors'
import { sameFormValue, useFormEdits } from '../formEdits'
import { useUnsaved } from '../referentiels/unsaved'
import { TYPE_SECTION_PREFIX } from './TypeDefinition'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { EditsChangedElsewhere } from '../components/EditsChangedElsewhere'
import { IconButton } from '../components/IconButton'

// Étiquettes des liens d'un type de relation dans les diagrammes ArchiMate (ticket
// 159bdc09, Gael : « dans la construction d'un type de relation je puisse définir les
// labels qui doivent s'afficher dans les diagrammes archimate »). urban-archimate 0.2.1
// les dessine sur le trait, dans l'ordre, à la place du nom de la relation. Enregistrées
// par leur propre bouton (fichier d'extension du type), comme l'affichage par valeur :
// elles ne dépendent pas du reste du type en cours d'édition.
// Fond et marges haute / basse en pixels (ticket bc74019b, Gael : « je veux pouvoir
// choisir une couleur de fond. Je veux pouvoir mettre une marge en pixel soit sur le top
// soit sur le bas »), dessinés par urban-archimate 0.2.3. Largeur (ticket 4500481f, Gael :
// « j'aimerais bien pouvoir allonger les étiquettes »), dessinée par urban-archimate 0.2.4.

const MAX_LABELS = 10
const DEFAULT_COLOR = '#0b6e6a'
// Un jaune pâle : le texte, quelle que soit sa couleur, reste lisible dessus.
const DEFAULT_BACKGROUND = '#fff3b0'
// Même borne que le serveur (MAX_MARGIN de cartographie/labels.py).
const MAX_MARGIN = 200
// Mêmes bornes que le serveur (MIN_WIDTH / MAX_WIDTH) et le composant ; 90 px sans réglage.
const MIN_WIDTH = 40
const MAX_WIDTH = 600
const DEFAULT_WIDTH = 90
const NAME = '$.nom'
const KEY = '$.cle'
const TEXT = 'texte'

type Row = { source: string; text: string; color: string; background: string; top: string; bottom: string; width: string }

function rowOf(label: CartoTypeLabel): Row {
  const isPath = label.valeur.startsWith('$')
  return {
    source: isPath ? label.valeur : TEXT,
    text: isPath ? '' : label.valeur,
    color: label.couleur ?? '',
    background: label.fond ?? '',
    top: label.marge_haute ? String(label.marge_haute) : '',
    bottom: label.marge_basse ? String(label.marge_basse) : '',
    width: label.largeur ? String(label.largeur) : '',
  }
}

/** Une marge saisie : entier ; vide, nulle ou illisible = pas de marge (le serveur
 * refuse, avec un message nommé, ce qui dépasse sa borne). */
function marginOf(text: string): number {
  const n = Math.floor(Number(text))
  return Number.isFinite(n) && n > 0 ? n : 0
}

function labelOf(row: Row): CartoTypeLabel {
  const valeur = row.source === TEXT ? row.text.trim() : row.source
  // Les clés absentes quand rien n'est réglé : la forme enregistrée par le serveur,
  // comparée telle quelle pour savoir s'il reste quelque chose à enregistrer.
  const label: CartoTypeLabel = { valeur }
  if (row.color) label.couleur = row.color
  if (row.background) label.fond = row.background
  if (marginOf(row.top)) label.marge_haute = marginOf(row.top)
  if (marginOf(row.bottom)) label.marge_basse = marginOf(row.bottom)
  if (marginOf(row.width)) label.largeur = marginOf(row.width)
  return label
}

/** Le style d'une étiquette dans l'aperçu : couleur, fond, marges. */
function previewStyle(row: Row) {
  return {
    color: row.color || undefined,
    backgroundColor: row.background || undefined,
    marginTop: marginOf(row.top) ? `${marginOf(row.top)}px` : undefined,
    marginBottom: marginOf(row.bottom) ? `${marginOf(row.bottom)}px` : undefined,
    // La largeur réelle de l'étiquette, comme dans le diagramme (90 px sans réglage).
    width: `${marginOf(row.width) || DEFAULT_WIDTH}px`,
  }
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
  // La saisie est gardée à part de la lecture (`useFormEdits`, cause B du ticket a4bc300a) :
  // une relecture du type (enregistrement, propriété renommée, écriture faite ailleurs) ne la
  // remplace plus ; si les étiquettes ont changé ailleurs pendant qu'on les modifie, l'avis
  // de la page d'un type le dit.
  const read = useMemo(() => ({ rows: saved.map(rowOf) }), [saved])
  const form = useFormEdits(read)
  const rows = form.values.rows
  const setRows = (next: SetStateAction<Row[]>) => form.set('rows', next)
  const dirty = JSON.stringify(rows.map(labelOf)) !== JSON.stringify(saved)
  const save = useMutation({
    mutationFn: async () => {
      const sent = form.sending()
      await api.saveCartoTypeLabels(spaceId, branchId, slug, (sent.rows ?? read.rows).map(labelOf))
      return sent
    },
    onSuccess: async (sent) => {
      await Promise.all(
        [['carto-type'], ['carto-model-hydrated'], ['draft'], ['draftChanges']].map((queryKey) =>
          queryClient.invalidateQueries({ queryKey }),
        ),
      )
      form.settle(sent)
    },
  })
  // Comparées sous leur forme enregistrée : la relecture de ce qu'on vient d'envoyer ne passe
  // pas pour une écriture faite ailleurs.
  const changedElsewhere = form.edited('rows') && !sameFormValue(form.base('rows').map(labelOf), saved)
  // Garde de sortie (ticket 2 de l'epic « Ne jamais perdre une saisie ») : la page d'un type
  // demande avant de quitter une saisie non enregistrée de cette section.
  useUnsaved(
    `${TYPE_SECTION_PREFIX}labels`,
    { label: t('cartoLabelsTitle'), dirty: !readOnly && dirty, saveable: true },
    () => save.mutateAsync(),
    form.discard,
  )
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
      <EditsChangedElsewhere
        show={changedElsewhere && !readOnly && !save.isPending}
        message={t('cartoTypeChangedElsewhere')}
        onReload={form.discard}
      />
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
              <label className="row carto-labels-color">
                <input
                  type="checkbox"
                  checked={Boolean(row.background)}
                  disabled={readOnly}
                  onChange={(e) => update(index, { background: e.target.checked ? DEFAULT_BACKGROUND : '' })}
                />
                {t('cartoLabelsBackground')}
              </label>
              {row.background ? (
                <input
                  type="color"
                  className="carto-display-color"
                  aria-label={t('cartoLabelsBackgroundOf', { rank })}
                  value={row.background}
                  disabled={readOnly}
                  onChange={(e) => update(index, { background: e.target.value })}
                />
              ) : null}
              <label className="row carto-labels-margin">
                {t('cartoLabelsMarginTop')}
                <input
                  type="number"
                  className="input"
                  min={0}
                  max={MAX_MARGIN}
                  step={1}
                  placeholder="0"
                  aria-label={t('cartoLabelsMarginTopOf', { rank })}
                  value={row.top}
                  disabled={readOnly}
                  onChange={(e) => update(index, { top: e.target.value })}
                />
              </label>
              <label className="row carto-labels-margin">
                {t('cartoLabelsMarginBottom')}
                <input
                  type="number"
                  className="input"
                  min={0}
                  max={MAX_MARGIN}
                  step={1}
                  placeholder="0"
                  aria-label={t('cartoLabelsMarginBottomOf', { rank })}
                  value={row.bottom}
                  disabled={readOnly}
                  onChange={(e) => update(index, { bottom: e.target.value })}
                />
              </label>
              <label className="row carto-labels-margin">
                {t('cartoLabelsWidth')}
                <input
                  type="number"
                  className="input"
                  min={MIN_WIDTH}
                  max={MAX_WIDTH}
                  step={10}
                  placeholder={String(DEFAULT_WIDTH)}
                  aria-label={t('cartoLabelsWidthOf', { rank })}
                  value={row.width}
                  disabled={readOnly}
                  onChange={(e) => update(index, { width: e.target.value })}
                />
              </label>
              {!readOnly ? (
                <span className="row">
                  <IconButton
                    icon="up"
                    label={t('cartoLabelsUp', { rank })}
                    disabled={index === 0}
                    onClick={() => move(index, -1)}
                  />
                  <IconButton
                    icon="down"
                    label={t('cartoLabelsDown', { rank })}
                    disabled={index === rows.length - 1}
                    onClick={() => move(index, 1)}
                  />
                  <IconButton
                    icon="remove"
                    label={t('cartoLabelsRemove', { rank })}
                    onClick={() => setRows((list) => list.filter((_r, i) => i !== index))}
                  />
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
          <span className="carto-labels-preview-text" style={previewStyle(rows[0])}>
            {titleOf(rows[0])}
          </span>
          <span className="carto-labels-preview-line" aria-hidden="true" />
          {rows.slice(1).map((row, i) => (
            <span key={i} className="carto-labels-preview-text" style={previewStyle(row)}>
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
            onClick={() =>
              setRows((list) => [
                ...list,
                { source: list.length === 0 ? NAME : TEXT, text: '', color: '', background: '', top: '', bottom: '', width: '' },
              ])
            }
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
            <button type="button" className="btn btn-sm" onClick={form.discard}>
              {t('cancel')}
            </button>
          ) : null}
        </div>
      ) : null}
    </section>
  )
}
