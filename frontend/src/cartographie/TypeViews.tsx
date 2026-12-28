import { useMemo } from 'react'
import type { SetStateAction } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { CartoObjectDetail, CartoView } from '../apiClient'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { EditsChangedElsewhere } from '../components/EditsChangedElsewhere'
import { IconButton } from '../components/IconButton'
import { errorMessages } from '../errors'
import { sameFormValue, useFormEdits } from '../formEdits'
import { useUnsaved } from '../referentiels/unsaved'
import { TYPE_SECTION_PREFIX } from './TypeDefinition'
import { VIEW_FORMATS } from './viewFormats'

// Le bloc « Vues des relations » de l'écran d'un type d'élément (ticket 9dcdab3d, epic
// « Mise en forme des relations - Matrice ») : à part des présentations (Gael : la
// matrice, le voisinage et le Sankey forment un bloc indépendant). Lignes (format, titre,
// puis les champs du format), ajout, suppression, ordre, enregistrement propre. Une vue
// d'un format que cet écran ne connaît pas est montrée, déplaçable et supprimable, et
// renvoyée telle quelle pour être conservée.
//
// La liste en cours est gardée à part de la lecture (`useFormEdits`, cause B du ticket
// a4bc300a) : une relecture du type ne la remplace plus ; si les vues ont changé ailleurs
// pendant qu'on les modifie, l'avis de la page d'un type le dit.

/** Vues par type (Gael : 5, comme les présentations). */
const MAX = 5
const MAX_TITLE = 80

export function TypeViews({
  spaceId,
  branchId,
  slug,
  saved,
  relationTypes,
  objectTypes,
  readOnly,
}: {
  spaceId: string
  branchId: string
  slug: string
  saved: CartoView[]
  relationTypes: { slug: string; title: string }[]
  objectTypes: { slug: string; title: string }[]
  readOnly: boolean
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const read = useMemo(() => ({ rows: saved }), [saved])
  const form = useFormEdits(read)
  const rows = form.values.rows
  const setRows = (next: SetStateAction<CartoView[]>) => form.set('rows', next)
  const formats = Object.entries(VIEW_FORMATS)
  // Le titre sans les espaces autour ; une vue d'un format inconnu repart telle quelle.
  const clean = (list: CartoView[]) =>
    list.map((v) => {
      if (!VIEW_FORMATS[v.format]) return v
      const { titre, ...rest } = v
      return titre?.trim() ? { ...rest, titre: titre.trim() } : rest
    })
  const dirty = JSON.stringify(clean(rows)) !== JSON.stringify(clean(saved))
  const save = useMutation({
    mutationFn: async () => {
      const sent = form.sending()
      await api.saveCartoViews(spaceId, branchId, slug, clean(sent.rows ?? saved))
      return sent
    },
    onSuccess: async (sent) => {
      await Promise.all(
        [['carto-type'], ['carto-object'], ['draft'], ['draftChanges']].map((queryKey) => queryClient.invalidateQueries({ queryKey })),
      )
      form.settle(sent)
    },
  })
  // Comparées nettoyées, comme à l'enregistrement : la relecture de ce qu'on vient d'envoyer
  // ne passe pas pour une écriture faite ailleurs.
  const changedElsewhere = form.edited('rows') && !sameFormValue(clean(form.base('rows')), clean(saved))
  const update = (index: number, view: CartoView) => setRows((list) => list.map((row, i) => (i === index ? view : row)))
  const move = (index: number, by: number) =>
    setRows((list) => {
      const next = [...list]
      const [row] = next.splice(index, 1)
      next.splice(index + by, 0, row)
      return next
    })
  const incomplete = rows.some((v) => VIEW_FORMATS[v.format]?.incomplete?.(v) ?? false)
  // Garde de sortie (ticket 2 de l'epic « Ne jamais perdre une saisie ») : la page d'un type
  // demande avant de quitter une saisie non enregistrée de cette section.
  useUnsaved(
    `${TYPE_SECTION_PREFIX}views`,
    { label: t('cartoViewsTitle'), dirty: !readOnly && dirty, saveable: !incomplete },
    () => save.mutateAsync(),
    form.discard,
  )
  return (
    <section className="panel stack carto-labels" aria-label={t('cartoViewsTitle')}>
      <div className="carto-detail-title">{t('cartoViewsTitle')}</div>
      <p className="muted small">{t('cartoViewsHint')}</p>
      <EditsChangedElsewhere
        show={changedElsewhere && !readOnly && !save.isPending}
        message={t('cartoTypeChangedElsewhere')}
        onReload={form.discard}
      />
      {rows.length === 0 ? <p className="empty-note">{t('cartoViewsNone')}</p> : null}
      <ol className="stack carto-labels-list">
        {rows.map((view, index) => {
          const rank = index + 1
          const format = VIEW_FORMATS[view.format]
          return (
            <li key={index} className="row carto-labels-row">
              <span className="pill">{rank}</span>
              {format ? (
                <select
                  className="select carto-presentation-format"
                  aria-label={t('cartoViewFormatOf', { rank })}
                  value={view.format}
                  disabled={readOnly}
                  onChange={(e) => update(index, { ...VIEW_FORMATS[e.target.value].create(), ...(view.titre ? { titre: view.titre } : {}) })}
                >
                  {formats.map(([key, f]) => (
                    <option key={key} value={key}>
                      {t(f.label)}
                    </option>
                  ))}
                </select>
              ) : (
                <span className="muted small carto-view-unknown">{t('cartoViewUnknown', { format: view.format })}</span>
              )}
              <input
                className="input carto-presentation-title"
                aria-label={t('cartoViewTitleOf', { rank })}
                placeholder={format ? t(format.label) : view.format}
                maxLength={MAX_TITLE}
                value={view.titre ?? ''}
                disabled={readOnly || !format}
                onChange={(e) => update(index, { ...view, titre: e.target.value })}
              />
              {format ? (
                <format.Editor
                  spaceId={spaceId}
                  branchId={branchId}
                  view={view}
                  rank={rank}
                  relationTypes={relationTypes}
                  objectTypes={objectTypes}
                  disabled={readOnly}
                  onChange={(next) => update(index, next)}
                />
              ) : null}
              {!readOnly ? (
                <>
                  <IconButton icon="up" label={t('cartoViewUp', { rank })} disabled={index === 0} onClick={() => move(index, -1)} />
                  <IconButton icon="down" label={t('cartoViewDown', { rank })} disabled={index === rows.length - 1} onClick={() => move(index, 1)} />
                  <IconButton icon="remove" label={t('cartoViewRemove', { rank })} onClick={() => setRows((list) => list.filter((_v, i) => i !== index))} />
                </>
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
            disabled={rows.length >= MAX || formats.length === 0}
            title={formats.length === 0 ? t('cartoViewsNoFormat') : undefined}
            onClick={() => setRows((list) => [...list, formats[0][1].create()])}
          >
            {t('cartoViewAdd')}
          </button>
          {formats.length === 0 ? <span className="muted small">{t('cartoViewsNoFormat')}</span> : null}
          <BusyButton
            type="button"
            className="btn btn-primary btn-sm"
            busy={save.isPending}
            busyText={t('cartoLabelsSaveBusy')}
            disabled={!dirty || incomplete}
            onClick={() => save.mutate()}
          >
            {t('cartoViewsSave')}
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

/** Les vues réglées dans le type, dans la fiche d'un objet (ticket 9dcdab3d) : une zone
 * par vue d'un format connu, sur toute la largeur, dans l'ordre réglé ; en-tête : le
 * titre réglé, sinon le nom du format. */
export function ObjectViews({ detail }: { detail: CartoObjectDetail }) {
  const { t } = useTranslation()
  const views = (detail.vues ?? []).filter((v) => VIEW_FORMATS[v.format])
  return (
    <>
      {views.map((view, i) => {
        const format = VIEW_FORMATS[view.format]
        const title = view.titre?.trim() || t(format.label)
        return (
          <section key={`${i}-${view.format}`} className="panel carto-section carto-view-band" aria-label={title}>
            <h2 className="carto-detail-title">{title}</h2>
            <format.Render detail={detail} view={view} />
          </section>
        )
      })}
    </>
  )
}
