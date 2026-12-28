import { type ReactNode, useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useSwitchGuard, useUnsaved } from '../referentiels/unsaved'
import { useTranslation } from 'react-i18next'
import { IMPORT_DELETIONS, isApiImportFormat } from '../apiClient'
import type {
  ImportDedupIdentifier,
  ImportDeletion,
  ImportFormat,
  ImportRest,
  ImportRestTest,
  ImportsApi,
  ImportPreview,
  ImportPreviewFilter,
  ImportReading,
  ImportTrial,
  ReferentielImportDetail,
} from '../apiClient'
import { ApiRequestError, errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { LabelSlugFields, useLabelSlug } from '../components/LabelSlugFields'
import { ImportReport, shownCell, shownDate } from './ImportReport'
import { ImportReadingNotes } from './ImportReadingNotes'
import { ImportRunPanel } from './ImportRunPanel'
import { isMac } from './jsltKeys'
import { TemplateEditor } from './TemplateEditor'
import { IconButton } from '../components/IconButton'
import { RestSource, type RestDraft } from './RestSource'
import { emptyRestRequest, legacyRestRequest, parseRestRequest } from './restRequest'
import { GraphqlSource } from './GraphqlSource'
import { graphqlDraftOf, graphqlTextChanged, parseGraphqlDraft, type GraphqlDraft } from './graphqlRequest'
import { NO_PAGINATION, checkPagination, paginationDocument, paginationDraftOf, samePagination } from './apiPagination'
import { DedupTab, dedupProblems, sameDedup } from './DedupTab'
import { useFormEdits } from '../formEdits'

// Onglet Imports (ticket cda9c43a). Gael : « mets la liste des fichiers d'import sous
// forme de liste avec un bouton ajouter qui affiche une popup et une sélection dans la
// liste déroulante. […] le premier pour pouvoir ajouter un fichier d'exemple, le
// deuxième pour éditer le template. » L'essai n'écrit rien ; « Importer », au pied du
// sous-onglet Template, écrit les valeurs dans les modifications (ticket a909dc66).

// « dedup » : le 4e onglet, pour une cible qui a des identifiants de dédoublonnage
// (la cartographie, ticket 468a71e0).
type Sub = 'example' | 'preview' | 'template' | 'dedup'
const SEPARATORS = [';', ',', '\t', '|']
// utf-16 : ce qu'Excel écrit en « Texte Unicode » ; détecté au dépôt par son BOM (ticket 123631e5).
const ENCODINGS = ['utf-8', 'cp1252', 'latin-1', 'utf-16']
// Longueur d'une valeur de l'aperçu au-delà de laquelle elle est repliée (ticket 49f41fa2).
const PREVIEW_CUT = 50
// Documentation du langage JSLT, liée depuis l'onglet du template (ticket 35342e93).
const JSLT_DOC_URL = 'https://github.com/gaelgael5/Jslt'

/** Le format tel que la liste et l'en-tête le montrent. */
function formatLabel(t: (key: string) => string, format: ImportFormat): string {
  if (format === 'rest') return t('refImportFormatRest')
  if (format === 'graphql') return t('refImportFormatGraphql')
  return format.toUpperCase()
}

/** La requête enregistrée, telle que la zone « API REST » l'affiche. */
function savedRestText(detail: ReferentielImportDetail): string {
  return detail.request ? JSON.stringify(detail.request, null, 2) : emptyRestRequest()
}

/** La requête telle que la zone « API REST » la montre. Ancien format (adresse complète,
 * ticket 06e4a2f2) : le chemin de l'adresse est proposé, à enregistrer avec une connexion
 * d'API de l'espace ; rien n'est converti sans ce geste. */
function restDraftOf(detail: ReferentielImportDetail): RestDraft {
  const legacy = detail.request ? legacyRestRequest(detail.request) : null
  return {
    contract: detail.contract ?? '',
    operation: detail.operation ?? '',
    text: legacy ? JSON.stringify(legacy, null, 2) : savedRestText(detail),
    connection: detail.connection ?? '',
    pagination: paginationDraftOf(detail.pagination),
  }
}

function AddImportDialog({
  imports,
  onClose,
  onCreated,
}: {
  imports: ImportsApi
  onClose: () => void
  onCreated: (slug: string) => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const pair = useLabelSlug()
  const [format, setFormat] = useState<ImportFormat>('csv')
  const create = useMutation({
    mutationFn: () =>
      imports.create({ label: pair.label.trim(), slug: pair.finalSlug, format }),
    onSuccess: async (created) => {
      await queryClient.invalidateQueries({ queryKey: ['referentielImports'] })
      onCreated(created.slug)
    },
  })
  return (
    <div role="dialog" aria-label={t('refImportAdd')} className="dialog-backdrop">
      <form
        className="panel dialog-panel stack"
        onSubmit={(e) => {
          e.preventDefault()
          create.mutate()
        }}
      >
        <div className="row dialog-head">
          <h2>{t('refImportAdd')}</h2>
          <IconButton icon="close" label={t('close')} onClick={onClose} />
        </div>
        <ErrorList messages={create.error ? errorMessages(t, create.error) : []} />
        <div className="form-grid">
          <LabelSlugFields idPrefix="new-import" state={pair} labelText={t('fieldLabel')} slugText={t('fieldSlug')} />
        </div>
        <div className="field">
          <label className="field-label" htmlFor="new-import-format">
            {t('refImportFormat')}
          </label>
          <select id="new-import-format" className="input" value={format} onChange={(e) => setFormat(e.target.value as ImportFormat)}>
            <option value="csv">CSV</option>
            <option value="json">JSON</option>
            <option value="xlsx">{t('refImportFormatXlsx')}</option>
            {/* « API REST » (ticket cca4fc61) : la réponse d'une API remplace le fichier. */}
            <option value="rest">{t('refImportFormatRest')}</option>
            {/* « GraphQL » (ticket 28032759) : le contenu de `data` remplace le fichier. */}
            <option value="graphql">{t('refImportFormatGraphql')}</option>
          </select>
        </div>
        <div className="row modal-foot">
          <button type="button" className="btn" onClick={onClose}>
            {t('cancelEdit')}
          </button>
          <BusyButton
            type="submit"
            className="btn btn-primary"
            busy={create.isPending}
            busyText={t('refCreateBusy')}
            disabled={!pair.label.trim() || !pair.finalSlug}
          >
            {t('refCreate')}
          </BusyButton>
        </div>
      </form>
    </div>
  )
}

interface MappingState {
  /** La propriété montrée pour chaque colonne : le choix en attente, sinon la dernière lecture. */
  values: Record<string, string>
  choose: (column: string, property: string) => void
  dirty: boolean
  save: { isPending: boolean; error: unknown }
}

// Les choix de propriété des colonnes (ticket 47716786) restent en attente jusqu'au
// bouton « Enregistrer » de l'en-tête (ticket 2c181a9d : plus de bouton propre sous
// le tableau ; Gael : le choix doit se voir comme une modification à enregistrer) ; tenus par l'import, ils survivent au passage sur
// l'onglet JSLT, et quitter l'écran avec des choix en attente le demande.
// Seuls les choix modifiés sont gardés, par-dessus la dernière lecture (`useFormEdits`,
// ticket 83b95514) ; au retour d'un enregistrement, seuls les choix envoyés sont retirés :
// un choix fait pendant l'envoi reste en attente (cause D, ticket 3ec1604d).
function useMapping(imports: ImportsApi, slug: string, label: string, preview: ImportPreview | undefined, readOnly: boolean): MappingState {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const comparison = preview?.comparison ?? []
  const read: Record<string, string> = Object.fromEntries(comparison.map((c) => [c.column, c.property ?? '']))
  const form = useFormEdits(read)
  // Un choix en attente compte s'il porte sur une colonne lue et diffère de sa propriété.
  const changedOf = (edits: Partial<Record<string, string>>) =>
    Object.fromEntries(
      Object.entries(edits).filter(([column, property]) => column in read && property !== read[column]),
    ) as Record<string, string>
  const dirty = !readOnly && Object.keys(changedOf(form.edits)).length > 0
  const save = useMutation({
    mutationFn: ({ mapping }: { sent: Partial<Record<string, string>>; mapping: Record<string, string> }) =>
      imports.setMapping(slug, mapping),
    onSuccess: async (_, { sent }) => {
      await Promise.all(['referentielImport', 'referentielImportPreview', 'draft', 'draftChanges'].map((k) =>
        queryClient.invalidateQueries({ queryKey: [k] }),
      ))
      form.settle(sent)
    },
  })
  const submit = () => {
    const sent = form.sending()
    return save.mutateAsync({ sent, mapping: changedOf(sent) })
  }
  useUnsaved(
    `import-mapping:${slug}`,
    { label: `${t('refImportColumns')} · ${label}`, dirty, saveable: true },
    submit,
    form.discard,
  )
  return { values: form.values, choose: form.set, dirty, save }
}

/** Le contenu d'un fichier en base64, pour l'envoyer en JSON (aperçu, essai). */
function readingOf(detail: ReferentielImportDetail): ImportReading {
  return { separator: detail.separator, encoding: detail.encoding, header: detail.header, sheet: detail.sheet ?? '' }
}

function sameReading(a: ImportReading, b: ImportReading): boolean {
  return a.separator === b.separator && a.encoding === b.encoding && a.header === b.header && (a.sheet ?? '') === (b.sheet ?? '')
}

function toBase64(file: File): Promise<string> {
  // FileReader plutôt que file.arrayBuffer() : le même partout (navigateurs, jsdom).
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result).replace(/^data:[^,]*,/, ''))
    reader.onerror = () => reject(reader.error ?? new Error('read'))
    reader.readAsDataURL(file)
  })
}

function ExampleTab({
  imports,
  detail,
  readOnly,
  preview,
  previewError,
  reading,
  onReading,
  mapping,
  pendingFile,
  onPickFile,
  picking,
  pickError,
  deletion,
  onDeletion,
  source,
}: {
  imports: ImportsApi
  detail: ReferentielImportDetail
  readOnly: boolean
  preview: ImportPreview | undefined
  /** Le fichier ne se lit pas avec ces réglages : dit ici, où l'on peut les changer. */
  previewError: unknown
  reading: ImportReading
  onReading: (next: ImportReading) => void
  /** Les choix de propriété en attente, tenus par l'import (survivent au changement d'onglet). */
  mapping: MappingState
  /** Ticket c7610715 : fichier choisi et stratégie choisie restent en attente jusqu'à
   * « Enregistrer » (en haut de l'écran), comme le template et la lecture. */
  pendingFile: File | null
  onPickFile: (file: File) => void
  picking: boolean
  pickError: unknown
  deletion: ImportDeletion
  onDeletion: (deletion: ImportDeletion) => void
  /** « API REST » (ticket cca4fc61) : le contrat, la connexion, la requête et « Tester »
   * prennent la place du dépôt du fichier d'exemple. */
  source?: ReactNode
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const refresh = () =>
    Promise.all(
      ['referentielImport', 'referentielImports', 'referentielImportPreview', 'draft', 'draftChanges'].map((k) =>
        queryClient.invalidateQueries({ queryKey: [k] }),
      ),
    )
  const saveReading = useMutation({
    mutationFn: () => imports.setReading(detail.slug, reading),
    onSuccess: refresh,
  })
  // Avec un fichier en attente, la lecture s'enregistre avec lui (« Enregistrer » du haut).
  const readingChanged =
    reading.separator !== detail.separator ||
    reading.encoding !== detail.encoding ||
    reading.header !== detail.header ||
    (reading.sheet ?? '') !== (detail.sheet ?? '')
  // « Ajouter au modèle » une colonne sans propriété (ticket 221d832b) : le modèle
  // change, la comparaison et ce que la cible affiche se relisent.
  // Ticket 1ad8c077 (Gael : « que je puisse les appuyer les uns après les autres sans
  // attendre ») : les clics vont dans une file, envoyés un par un. En parallèle,
  // chaque requête relirait et réécrirait le même fichier du type : des
  // propriétés se perdraient. Une colonne reste « en attente » jusqu'à ce que
  // l'aperçu relu la montre rattachée.
  const [adding, setAdding] = useState<ReadonlySet<string>>(new Set())
  const [addErrors, setAddErrors] = useState<unknown[]>([])
  const chain = useRef<Promise<void>>(Promise.resolve())
  const addProperty = (column: string) => {
    if (adding.has(column)) return
    // Une nouvelle série efface les erreurs de la précédente, pas celles de la série en cours.
    if (adding.size === 0) setAddErrors([])
    setAdding((prev) => new Set(prev).add(column))
    chain.current = chain.current.then(async () => {
      try {
        await imports.addProperty(detail.slug, column)
        await Promise.all(
          [...imports.invalidates, 'referentielImportPreview', 'draft', 'draftChanges'].map((k) =>
            queryClient.invalidateQueries({ queryKey: [k] }),
          ),
        )
      } catch (error) {
        // Un échec n'arrête pas la file ; la colonne redevient cliquable.
        setAddErrors((prev) => [...prev, error])
        setAdding((prev) => {
          const next = new Set(prev)
          next.delete(column)
          return next
        })
      }
    })
  }
  // La propriété de chaque colonne, choisie à la main (ticket 47716786) : enregistrée
  // dans la déclaration, reprise par « Résoudre le template ».
  const comparison = preview?.comparison ?? []
  const properties = preview?.properties ?? []
  const { values: chosen, choose, save: setMapping } = mapping
  return (
    <div className="stack">
      <ErrorList
        messages={[pickError, saveReading.error, previewError].flatMap((e) =>
          e ? errorMessages(t, e) : [],
        )}
      />
      <div className="row ref-import-deletion">
        <label className="field">
          <span className="field-label">{t('refImportDeletion')}</span>
          <select
            className="input"
            value={deletion}
            disabled={readOnly}
            onChange={(e) => onDeletion(e.target.value as ImportDeletion)}
          >
            {IMPORT_DELETIONS.map((d) => (
              <option key={d} value={d}>
                {t(`refImportDeletion_${d}`)}
              </option>
            ))}
          </select>
        </label>
        <p className="field-hint ref-import-deletion-help" aria-live="polite">
          {t(`refImportDeletionHelp_${deletion}`)}
        </p>
      </div>
      {source ?? (
        <p className="muted">
          {pendingFile
            ? t('refImportExamplePending', { name: pendingFile.name, size: pendingFile.size })
            : detail.example_size > 0
              ? t('refImportExampleCurrent', { name: detail.example_name, size: detail.example_size })
              : t('refImportExampleNone')}
        </p>
      )}
      {source ? (
        <p className="muted small">
          {pendingFile
            ? t('refImportRestPending', { size: pendingFile.size })
            : detail.example_size > 0
              ? t('refImportRestSaved', { size: detail.example_size })
              : t('refImportRestNone')}
        </p>
      ) : !readOnly ? (
        <div className="field">
          <label className="field-label" htmlFor="import-example-file">
            {detail.example_size > 0 ? t('refImportExampleReplace') : t('refImportExampleDrop')}
          </label>
          <input
            id="import-example-file"
            className="input"
            type="file"
            accept={
              detail.format === 'csv'
                ? '.csv,text/csv'
                : detail.format === 'xlsx'
                  ? '.xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
                  : '.json,application/json'
            }
            disabled={picking}
            onChange={(e) => {
              const file = e.target.files?.[0]
              e.target.value = ''
              if (file) onPickFile(file)
            }}
          />
        </div>
      ) : null}
      {detail.format === 'csv' ? (
        <fieldset className="ref-fieldset row">
          <legend>{t('refImportReading')}</legend>
          <label className="field">
            <span className="field-label">{t('refImportSeparator')}</span>
            <select
              className="input"
              value={reading.separator}
              disabled={readOnly}
              onChange={(e) => onReading({ ...reading, separator: e.target.value })}
            >
              {SEPARATORS.map((s) => (
                <option key={s} value={s}>
                  {s === '\t' ? t('refImportTab') : s}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span className="field-label">{t('refImportEncoding')}</span>
            <select
              className="input"
              value={reading.encoding}
              disabled={readOnly}
              onChange={(e) => onReading({ ...reading, encoding: e.target.value })}
            >
              {[...new Set([...ENCODINGS, reading.encoding])].map((enc) => (
                <option key={enc} value={enc}>
                  {enc}
                </option>
              ))}
            </select>
          </label>
          <label className="row">
            <input
              type="checkbox"
              checked={reading.header}
              disabled={readOnly}
              onChange={(e) => onReading({ ...reading, header: e.target.checked })}
            />
            {t('refImportHeader')}
          </label>
          {!readOnly && readingChanged && !pendingFile ? (
            <BusyButton
              type="button"
              className="btn btn-sm"
              busy={saveReading.isPending}
              busyText={t('refSaveBusy')}
              onClick={() => saveReading.mutate()}
            >
              {t('refImportReadingSave')}
            </BusyButton>
          ) : null}
        </fieldset>
      ) : null}
      {detail.format === 'xlsx' ? (
        // Classeur Excel (ticket 6f6066e9) : la feuille à lire, et l'en-tête.
        <fieldset className="ref-fieldset row">
          <legend>{t('refImportReadingXlsx')}</legend>
          {(preview?.sheets ?? []).length > 1 ? (
            <label className="field">
              <span className="field-label">{t('refImportSheet')}</span>
              <select
                className="input"
                value={reading.sheet ?? ''}
                disabled={readOnly}
                onChange={(e) => onReading({ ...reading, sheet: e.target.value })}
              >
                <option value="">{t('refImportSheetChoose')}</option>
                {(preview?.sheets ?? []).map((name) => (
                  <option key={name} value={name}>
                    {name}
                  </option>
                ))}
              </select>
            </label>
          ) : preview?.sheets?.length === 1 ? (
            <span className="muted small">{t('refImportSheetOnly', { name: preview.sheets[0] })}</span>
          ) : null}
          <label className="row">
            <input
              type="checkbox"
              checked={reading.header}
              disabled={readOnly}
              onChange={(e) => onReading({ ...reading, header: e.target.checked })}
            />
            {t('refImportHeader')}
          </label>
          {!readOnly && readingChanged && !pendingFile ? (
            <BusyButton
              type="button"
              className="btn btn-sm"
              busy={saveReading.isPending}
              busyText={t('refSaveBusy')}
              onClick={() => saveReading.mutate()}
            >
              {t('refImportReadingSave')}
            </BusyButton>
          ) : null}
        </fieldset>
      ) : null}
      {preview?.sheet_required ? <p className="empty-note">{t('refImportSheetRequired')}</p> : null}
      <ImportReadingNotes notes={preview?.notes} />
      {comparison.length > 0 ? (
        <div className="stack">
          <h4>{t('refImportColumns')}</h4>
          <p className="muted small">{t('refImportMappingHint')}</p>
          <ErrorList messages={[...addErrors, setMapping.error].flatMap((e) => (e ? errorMessages(t, e) : []))} />
          <table className="table" aria-label={t('refImportColumns')}>
            <thead>
              <tr>
                <th>{t('refImportColumn')}</th>
                <th>{t('refImportModelProperty')}</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {comparison.map((c) => (
                <tr key={c.column}>
                  <td className="mono">{c.column}</td>
                  <td>
                    <span className="row import-mapping">
                      <select
                        className="input"
                        aria-label={t('refImportMappingFor', { column: c.column })}
                        value={chosen[c.column] ?? c.property ?? ''}
                        disabled={readOnly}
                        onChange={(e) => choose(c.column, e.target.value)}
                      >
                        <option value="">{t('refImportMappingNone')}</option>
                        {properties.map((p) => (
                          <option key={p} value={p}>
                            {p}
                          </option>
                        ))}
                      </select>
                      {c.chosen ? <span className="muted small">{t('refImportMappingChosen')}</span> : null}
                    </span>
                  </td>
                  <td>
                    {!(chosen[c.column] ?? c.property) && !readOnly && !properties.includes(c.proposed) ? (
                      <button
                        type="button"
                        className="btn btn-sm"
                        disabled={adding.has(c.column)}
                        aria-label={t('refImportAddPropertyFor', { column: c.column })}
                        onClick={() => addProperty(c.column)}
                      >
                        {adding.has(c.column)
                          ? t('refImportAddPropertyBusy', { name: c.proposed })
                          : t('refImportAddProperty', { name: c.proposed })}
                      </button>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </div>
  )
}

// L'aperçu des premières lignes et les chemins détectés, dans leur propre onglet
// (ticket c2e5078c) : l'onglet « Fichier d'exemple » garde le dépôt, la lecture et
// les colonnes du modèle.
const NO_FILTER: ImportPreviewFilter = { q: '', colonne: '', lignes: '' }

export function filtering(filter: ImportPreviewFilter): boolean {
  return Boolean(filter.q.trim() || filter.colonne || filter.lignes.trim())
}

/** Valeur stabilisée après une courte pause de saisie : un appel au serveur par
 * intention, pas un par touche. */
function useSettled<T>(value: T, delay = 300): T {
  const [settled, setSettled] = useState(value)
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), delay)
    return () => clearTimeout(timer)
  }, [value, delay])
  return settled
}

function PreviewTab({
  preview,
  unreadable,
  onClear,
  filter,
  onFilter,
  filtered,
  filterError,
  emptyText,
}: {
  preview: ImportPreview | undefined
  unreadable: boolean
  /** Absent : rien à nettoyer (pas de fichier d'exemple) ou lecture seule. */
  onClear?: () => void
  /** Filtres (ticket 32e41ab7) : appliqués par le serveur sur tout le fichier. */
  filter: ImportPreviewFilter
  onFilter: (next: ImportPreviewFilter) => void
  filtered: ImportPreview | undefined
  filterError: unknown
  /** Ce que dit l'aperçu vide (« API REST » : « Tester » le remplit). */
  emptyText?: string
}) {
  const { t } = useTranslation()
  // Cases dépliées, « ligne:colonne » (ticket 49f41fa2).
  const [open, setOpen] = useState<Set<string>>(() => new Set())
  const [confirmClear, setConfirmClear] = useState(false)
  // « Nettoyer » (ticket 34fa9248) : retire le fichier d'exemple, après confirmation
  // dans la page ; la déclaration, le template et les correspondances restent.
  const clear = onClear ? (
    confirmClear ? (
      <div role="alertdialog" aria-label={t('refImportClearConfirm')} className="panel stack">
        <p>{t('refImportClearConfirm')}</p>
        <div className="row">
          <button type="button" className="btn" onClick={() => setConfirmClear(false)}>
            {t('cancelEdit')}
          </button>
          <button
            type="button"
            className="btn btn-danger"
            onClick={() => {
              setConfirmClear(false)
              onClear()
            }}
          >
            {t('refImportClear')}
          </button>
        </div>
      </div>
    ) : (
      <div className="row">
        <button type="button" className="btn btn-sm" onClick={() => setConfirmClear(true)}>
          {t('refImportClear')}
        </button>
      </div>
    )
  ) : null
  if (unreadable)
    return (
      <div className="stack">
        {clear}
        <p className="muted" role="note">{t('refImportPathsUnreadable')}</p>
      </div>
    )
  if (!preview || preview.count === 0)
    return (
      <div className="stack">
        {clear}
        <p className="empty-note">{emptyText ?? t('refImportPreviewEmpty')}</p>
      </div>
    )
  const active = filtering(filter)
  // Pendant le filtrage, les dernières lignes reçues restent affichées.
  const shown = active ? (filtered ?? preview) : preview
  const numbers = shown.numbers ?? shown.rows.map((_, i) => i + 1)
  const toggle = (key: string) =>
    setOpen((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  return (
    <div className="stack">
      {clear}
      <div className="panel import-preview-filters">
        <input
          type="search"
          className="input"
          aria-label={t('refImportFilterText')}
          placeholder={t('refImportFilterText')}
          value={filter.q}
          onChange={(e) => onFilter({ ...filter, q: e.target.value })}
        />
        <select
          className="select"
          aria-label={t('refImportFilterColumn')}
          value={filter.colonne}
          onChange={(e) => onFilter({ ...filter, colonne: e.target.value })}
        >
          <option value="">{t('refImportFilterAllColumns')}</option>
          {preview.columns.map((c) => (
            <option key={c} value={c}>
              {c}
            </option>
          ))}
        </select>
        <input
          className="input mono import-preview-lines"
          aria-label={t('refImportFilterLines')}
          placeholder={t('refImportFilterLinesHint')}
          value={filter.lignes}
          onChange={(e) => onFilter({ ...filter, lignes: e.target.value })}
        />
        {active ? (
          <button type="button" className="btn btn-sm" onClick={() => onFilter(NO_FILTER)}>
            {t('refImportFilterClear')}
          </button>
        ) : null}
      </div>
      <ErrorList messages={filterError ? errorMessages(t, filterError) : []} />
      <h4>
        {active && shown.matched !== undefined
          ? t('refImportPreviewMatched', { count: shown.matched, total: shown.count, shown: shown.rows.length })
          : t('refImportPreview', { count: preview.count })}
      </h4>
      {active && shown.rows.length === 0 ? <p className="empty-note">{t('refImportFilterNone')}</p> : null}
      <div className="panel table-wrap">
        {/* Traits discrets entre colonnes et numéro de ligne (ticket 49f41fa2). */}
        <table className="table import-preview" aria-label={t('refImportPreviewTable')}>
          <thead>
            <tr>
              <th className="import-preview-num">{t('refImportPreviewRow')}</th>
              {preview.columns.map((c) => (
                <th key={c}>{c}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {shown.rows.map((row, i) => (
              <tr key={numbers[i] ?? i}>
                {/* Le vrai numéro de la ligne dans le fichier, filtre ou non. */}
                <td className="import-preview-num">{numbers[i] ?? i + 1}</td>
                {preview.columns.map((c) => {
                  const text = shownCell(row[c])
                  const key = `${numbers[i] ?? i}:${c}`
                  if (text.length <= PREVIEW_CUT) return <td key={c}>{text}</td>
                  // Au-delà de 50 caractères : le début et « … » ; un clic sur la
                  // case montre tout, un autre replie.
                  const expanded = open.has(key)
                  return (
                    <td key={c}>
                      <button
                        type="button"
                        className="import-preview-long"
                        aria-expanded={expanded}
                        title={expanded ? undefined : text}
                        onClick={() => toggle(key)}
                      >
                        {expanded ? text : `${text.slice(0, PREVIEW_CUT)}…`}
                      </button>
                    </td>
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <h4>{t('refImportPaths')}</h4>
      <ul className="plain-list mono small" aria-label={t('refImportPaths')}>
        {preview.paths.map((p) => (
          <li key={p.path}>
            {p.path} <span className="muted">{p.kind}</span>
          </li>
        ))}
      </ul>
    </div>
  )
}

function ImportView({
  spaceId,
  branchId,
  name,
  imports,
  slug,
  readOnly,
  onDeleted,
  bodyHost = null,
  typeTitle,
}: {
  spaceId: string
  branchId: string
  name: string
  imports: ImportsApi
  slug: string
  readOnly: boolean
  onDeleted: () => void
  /** Où poser le contenu du sous-onglet (ticket f40f87f7, voir ImportsTab). */
  bodyHost?: HTMLElement | null
  typeTitle?: string
}) {
  const { t, i18n } = useTranslation()
  const queryClient = useQueryClient()
  const [sub, setSub] = useState<Sub>('example')
  const [toolbarHost, setToolbarHost] = useState<HTMLDivElement | null>(null)
  const [renaming, setRenaming] = useState<string | null>(null)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const detail = useQuery({
    queryKey: ['referentielImport', spaceId, branchId, name, slug],
    queryFn: () => imports.get(slug),
  })
  const data = detail.data
  // Lecture en attente seulement (ticket a226b6c0) : `null` = la lecture affichée suit la
  // fiche. Recopier la fiche dans l'état à chaque relecture (renommage, import, correspondances)
  // effaçait sans un mot la lecture choisie, et « Enregistrer » l'écrivait sur le nouveau fichier.
  const [readingDraft, setReadingDraft] = useState<ImportReading | null>(null)
  const reading = readingDraft ?? (data ? readingOf(data) : null)
  const [template, setTemplate] = useState<string | null>(null)
  const [trial, setTrial] = useState<ImportTrial | null>(null)
  // Ticket c7610715 (Gael : « la page ne détecte pas le changement et n'active pas le
  // bouton Enregistrer ») : le fichier d'exemple choisi et la stratégie choisie restent
  // en attente, comme le template et la lecture, jusqu'à « Enregistrer » du haut. En
  // attente, le fichier sert déjà à l'aperçu, à « Résoudre » et à « Tester ».
  const [pendingFile, setPendingFile] = useState<{ file: File; base64: string } | null>(null)
  const [pendingDeletion, setPendingDeletion] = useState<ImportDeletion | null>(null)
  // Formats d'API (« API REST », ticket cca4fc61 ; « GraphQL », ticket 28032759) :
  // contrat, opération, connexion d'API et requête en attente jusqu'à « Enregistrer »,
  // comme le template.
  const [restDraft, setRestDraft] = useState<RestDraft | null>(null)
  const [graphqlDraft, setGraphqlDraft] = useState<GraphqlDraft | null>(null)
  const [tested, setTested] = useState<ImportRestTest | null>(null)
  const [restSaveError, setRestSaveError] = useState<unknown>(null)
  const [dedupSaveError, setDedupSaveError] = useState<unknown>(null)
  // Identifiants de dédoublonnage (ticket 468a71e0) : `null` = ceux enregistrés ; une
  // liste = celle affichée, en attente jusqu'à « Enregistrer » et déjà appliquée par
  // l'essai et l'import (ticket c8cdafe4), comme la stratégie de suppression.
  const dedupApi = imports.dedup
  const dedup = useQuery({
    queryKey: ['importDedup', imports.base, slug],
    queryFn: () => dedupApi!.get(slug),
    enabled: dedupApi !== undefined,
  })
  const [dedupDraft, setDedupDraft] = useState<ImportDedupIdentifier[] | null>(null)
  const savedDedup = dedup.data?.identifiers ?? []
  const shownDedup = dedupDraft ?? savedDedup
  const dedupDirty = dedupDraft !== null && !sameDedup(dedupDraft, savedDedup)
  // Seule une liste modifiée bloque « Enregistrer » : un identifiant enregistré dont un
  // champ a disparu du type est signalé dans l'onglet, sans empêcher d'enregistrer le
  // template ou la lecture.
  const dedupInvalid = dedupDirty && dedupProblems(shownDedup, dedup.data?.fields).size > 0
  const dedupShown = dedupDirty ? shownDedup : undefined
  useEffect(() => {
    if (data) {
      // Une lecture en attente rejointe par la fiche (enregistrée) cesse d'être en attente ;
      // différente, elle reste, comme le template ci-dessous.
      setReadingDraft((prev) => (prev && sameReading(prev, readingOf(data)) ? null : prev))
      setTemplate((prev) => prev ?? data.template)
      if (data.format === 'rest') setRestDraft((prev) => prev ?? restDraftOf(data))
      if (data.format === 'graphql') setGraphqlDraft((prev) => prev ?? graphqlDraftOf(data))
    }
  }, [data])
  const isRest = data?.format === 'rest'
  const isGraphql = data?.format === 'graphql'
  const isApi = isApiImportFormat(data?.format)
  const rest = isRest && data ? (restDraft ?? restDraftOf(data)) : null
  const restParsed = parseRestRequest(rest?.text ?? '')
  const graphql = isGraphql && data ? (graphqlDraft ?? graphqlDraftOf(data)) : null
  const graphqlParsed = graphql ? parseGraphqlDraft(graphql) : null
  // Ce que les deux formats ont en commun : contrat, opération, connexion, requête.
  const call = rest ?? graphql
  const callTextChanged =
    !!data &&
    (rest ? rest.text !== savedRestText(data) : !!graphql && graphqlTextChanged(graphql, graphqlDraftOf(data, true)))
  const callParsedOk = rest ? restParsed.ok : !!graphqlParsed?.ok
  const shownRequest = rest
    ? restParsed.ok
      ? restParsed.data
      : null
    : graphqlParsed?.ok
      ? graphqlParsed.request
      : null
  // Le réglage de pagination (ticket 1d19915c) : vérifié comme par le serveur ; mal
  // formé, rien ne part (Tester, essai, import, Enregistrer).
  const callPagination = call?.pagination ?? NO_PAGINATION
  const paginationProblems = call ? checkPagination(callPagination, isGraphql ? 'graphql' : 'rest') : []
  const shownPagination = call && paginationProblems.length === 0 ? paginationDocument(callPagination) : null
  const paginationChanged =
    !!data && !!call && (paginationProblems.length > 0 || !samePagination(shownPagination, data.pagination))
  // La connexion d'API de l'espace (ticket 06e4a2f2) : sans elle, ou absente de l'espace,
  // rien ne part ; sans elle, rien ne s'enregistre (le serveur la demande).
  const noConnection = !!call && call.connection === ''
  const missingConnection =
    !!call && !!data && call.connection === (data.connection ?? '') && data.connection_missing === true
  const restDirty =
    !!data &&
    !!call &&
    (callTextChanged ||
      paginationChanged ||
      call.contract !== (data.contract ?? '') ||
      call.operation !== (data.operation ?? '') ||
      call.connection !== (data.connection ?? '') ||
      // Ancien format : seul l'enregistrement avec une connexion le convertit.
      (data.legacy?.length ?? 0) > 0)
  const restShown: ImportRest | undefined =
    call && data
      ? {
          contract: call.contract,
          operation: call.operation,
          connection: call.connection,
          request: callTextChanged ? shownRequest : (data.request ?? null),
          // « Aucune » sans chemin des éléments : la clé n'est pas envoyée.
          ...(shownPagination ? { pagination: shownPagination } : {}),
        }
      : undefined
  // « GraphQL » : la requête affichée est vérifiée par rapport au contrat par le serveur,
  // sans appel, un instant après la frappe ; ses erreurs s'affichent sous la requête. La
  // pagination n'y change rien : elle n'est pas envoyée.
  const checkKey = useSettled(
    isGraphql && restShown && callParsedOk ? JSON.stringify({ ...restShown, pagination: undefined }) : '',
    400,
  )
  const check = useQuery({
    queryKey: ['importGraphqlCheck', spaceId, branchId, name, slug, checkKey],
    queryFn: () => imports.checkGraphql(slug, JSON.parse(checkKey) as ImportRest),
    enabled: checkKey !== '',
    retry: false,
  })
  const checkError = checkKey !== '' && check.error instanceof ApiRequestError ? check.error : null
  // La requête affichée est mal formée (JSON, adresse, variables, syntaxe GraphQL) : le
  // serveur la refuserait, rien ne part (Tester, essai, import, Enregistrer).
  const restBlocked = (callTextChanged && (!callParsedOk || checkError?.status === 400)) || paginationProblems.length > 0
  // Invalide par rapport au contrat, ou sans connexion : elle s'enregistre, mais aucun
  // appel ne part.
  const callBlocked =
    restBlocked ||
    noConnection ||
    missingConnection ||
    (isGraphql && (checkError !== null || (check.data?.errors.length ?? 0) > 0))
  const effective =
    reading ?? (data ? { separator: data.separator, encoding: data.encoding, header: data.header, sheet: data.sheet ?? '' } : null)
  // L'aperçu suit les réglages affichés, avant même de les enregistrer.
  const pendingBase64 = pendingFile?.base64
  const tabular = data?.format === 'csv' || data?.format === 'xlsx'
  const hasExample = data !== undefined && (data.example_size > 0 || pendingFile !== null)
  const preview = useQuery({
    queryKey: ['referentielImportPreview', spaceId, branchId, name, slug, effective, data?.example_size, pendingBase64],
    queryFn: () => imports.preview(slug, tabular ? effective ?? undefined : undefined, undefined, pendingBase64),
    enabled: hasExample,
  })
  const mapping = useMapping(imports, slug, data?.label ?? slug, preview.data, readOnly)
  // Filtres de l'aperçu (ticket 32e41ab7) : une requête à part, pour que la
  // comparaison colonnes / propriétés reste celle du fichier entier.
  const [filter, setFilter] = useState<ImportPreviewFilter>(NO_FILTER)
  const settled = useSettled(filter)
  const filtered = useQuery({
    queryKey: ['referentielImportPreview', spaceId, branchId, name, slug, effective, data?.example_size, pendingBase64, settled],
    queryFn: () => imports.preview(slug, tabular ? effective ?? undefined : undefined, settled, pendingBase64),
    enabled: hasExample && filtering(settled),
    placeholderData: (previous) => previous,
    // Un refus (numéros mal écrits) ne change pas en réessayant : le dire aussitôt.
    retry: false,
  })
  const refresh = () =>
    Promise.all(
      ['referentielImport', 'referentielImports', 'draft', 'draftChanges'].map((k) =>
        queryClient.invalidateQueries({ queryKey: [k] }),
      ),
    )
  const clearExample = useMutation({
    mutationFn: () => imports.clearExample(slug),
    onSuccess: () =>
      Promise.all(
        ['referentielImport', 'referentielImports', 'referentielImportPreview', 'draft', 'draftChanges'].map((k) =>
          queryClient.invalidateQueries({ queryKey: [k] }),
        ),
      ),
  })
  // Le texte essayé est gardé avec le compte rendu : l'extrait d'une ligne fautive
  // doit montrer ce que le moteur a lu, même si l'éditeur a changé depuis.
  const [trialSource, setTrialSource] = useState('')
  // Les relations forcées (ticket 976a3dc3) : cochées dans le résultat de l'essai, envoyées
  // à l'essai suivant et à l'import. La référence suit l'état sans attendre le rendu : une
  // case relance l'essai aussitôt, avec la liste à jour.
  const [forced, setForcedState] = useState<Set<string>>(() => new Set())
  const forcedRef = useRef(forced)
  const setForced = (next: Set<string>) => {
    forcedRef.current = next
    setForcedState(next)
  }
  const readingDirty =
    !!data &&
    !!reading &&
    (reading.separator !== data.separator ||
      reading.encoding !== data.encoding ||
      reading.header !== data.header ||
      (reading.sheet ?? '') !== (data.sheet ?? ''))
  const run = useMutation({
    // L'essai suit la stratégie de suppression affichée (ticket 6d36073b), et le
    // fichier d'exemple en attente avec ses réglages (ticket c7610715). Les réglages de
    // lecture affichés partent aussi sans fichier en attente (ticket E7) : l'essai lit
    // l'exemple enregistré comme l'aperçu au-dessus.
    // « API REST » : le serveur refait l'appel (la requête et la connexion affichées).
    mutationFn: (source: string) =>
      imports.trial(
        slug,
        source,
        pendingDeletion ?? undefined,
        (pendingFile || readingDirty) && effective && !isApi
          ? { ...(pendingFile ? { example: pendingFile.base64 } : {}), reading: effective }
          : undefined,
        restDirty ? restShown : undefined,
        dedupShown,
        [...forcedRef.current],
      ),
    onSuccess: (result, source) => {
      setTrial(result)
      setTrialSource(source)
      // Rien n'est forcé sans geste (Gael, 14/12/2026) : une case cochée pour une relation
      // que ce résultat ne propose plus (fichier ou template changé) est oubliée, elle ne
      // partira pas avec un import qui ne l'a pas montrée.
      const offered = new Set((result.forceable_lines ?? []).map((line) => line.key))
      const kept = new Set([...forcedRef.current].filter((key) => offered.has(key)))
      if (kept.size !== forcedRef.current.size) setForced(kept)
    },
  })
  const retryWith = (next: Set<string>) => {
    setForced(next)
    run.mutate(trialSource)
  }
  const force = {
    forced,
    busy: run.isPending,
    onToggle: (key: string) => {
      const next = new Set(forcedRef.current)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      retryWith(next)
    },
    onAll: (keys: string[]) => retryWith(new Set([...forcedRef.current, ...keys])),
  }
  // « Tester » (ticket cca4fc61) : l'appel part du serveur ; sa réponse JSON devient le
  // fichier d'exemple en attente (aperçu, « Résoudre »), enregistré avec « Enregistrer ».
  // En échec, l'aperçu garde son contenu.
  const test = useMutation({
    mutationFn: async () => {
      const answer = isGraphql ? await imports.testGraphql(slug, restShown) : await imports.testRest(slug, restShown)
      const file = new File([answer.content], 'reponse.json', { type: 'application/json' })
      return { answer, file, base64: await toBase64(file) }
    },
    onMutate: () => setTested(null),
    onSuccess: ({ answer, file, base64 }) => {
      setTested(answer)
      setPendingFile({ file, base64 })
    },
  })
  // « Résoudre le template » (ticket 0598c41b) : écrit d'après le modèle et les
  // colonnes du fichier d'exemple ; le texte va dans l'éditeur, non enregistré.
  const resolve = useMutation({
    mutationFn: () => imports.resolve(slug, tabular ? effective ?? undefined : undefined, pendingBase64),
    onSuccess: (result) => setTemplate(result.template),
  })
  const saveTemplate = useMutation({
    mutationFn: () => imports.saveTemplate(slug, template ?? ''),
    onSuccess: refresh,
  })
  const rename = useMutation({
    mutationFn: (label: string) => imports.rename(slug, label),
    onSuccess: async () => {
      setRenaming(null)
      await refresh()
    },
  })
  const remove = useMutation({
    mutationFn: () => imports.remove(slug),
    onSuccess: async () => {
      await refresh()
      onDeleted()
    },
  })
  const templateDirty = !!data && template !== null && template !== data.template
  const deletionDirty = !!data && pendingDeletion !== null && pendingDeletion !== data.deletion
  const dirty = !readOnly && (readingDirty || templateDirty || deletionDirty || pendingFile !== null || restDirty || dedupDirty)
  // « Supprimer » dans une erreur de dédoublonnage (ticket 468a71e0) : la suppression de
  // la fiche (mêmes droits, mêmes refus), puis l'essai se relance, pour voir la ligne
  // passer. Le refus remonte au bouton, qui le dit sous l'objet.
  const deleteItem = imports.deleteItem
  const deleteObject =
    deleteItem && !readOnly
      ? async (ref: string) => {
          await deleteItem(ref)
          await Promise.all(
            [...imports.invalidates, 'draft', 'draftChanges'].map((k) => queryClient.invalidateQueries({ queryKey: [k] })),
          )
          run.mutate(trial ? trialSource : (template ?? ''))
        }
      : undefined
  // Choisir un fichier : ses réglages de lecture devinés tout de suite (comme le
  // dépôt les aurait devinés), le contenu gardé pour l'aperçu ; rien n'est écrit.
  const pick = useMutation({
    mutationFn: async (file: File) => ({ file, base64: await toBase64(file), detected: await imports.detectExample(slug, file) }),
    onSuccess: ({ file, base64, detected }) => {
      setPendingFile({ file, base64 })
      setReadingDraft({ ...detected, sheet: detected.sheet ?? '' })
    },
  })
  useUnsaved(
    `import:${slug}`,
    {
      label: `${t('refTab_imports')} · ${data?.label ?? slug}`,
      dirty,
      saveable: !restBlocked && !dedupInvalid && !(restDirty && noConnection),
    },
    async () => {
      if (restDirty && restShown) {
        // L'erreur est dite sur l'écran : l'enregistrement du haut ne la montre pas.
        setRestSaveError(null)
        try {
          await (isGraphql ? imports.setGraphql(slug, restShown) : imports.setRest(slug, restShown))
        } catch (error) {
          setRestSaveError(error)
          throw error
        }
      }
      // Le fichier d'abord : son dépôt redevine la lecture, que la personne a pu
      // corriger ensuite ; on réécrit donc la lecture affichée après lui.
      if (pendingFile) {
        await imports.uploadExample(slug, pendingFile.file)
        if (reading) await imports.setReading(slug, reading)
      } else if (readingDirty && reading) {
        // Réglages de lecture : enregistrés par l'onglet « Exemple » d'ordinaire ;
        // ici, l'appel direct (l'onglet peut ne pas être affiché).
        await imports.setReading(slug, reading)
      }
      if (deletionDirty && pendingDeletion) await imports.setDeletion(slug, pendingDeletion)
      if (dedupDirty && dedupDraft && dedupApi) {
        // Comme pour l'appel d'API : l'enregistrement du haut ne montre pas l'erreur,
        // elle est dite sur l'écran (un refus du serveur, ou un droit retiré).
        setDedupSaveError(null)
        try {
          await dedupApi.save(slug, dedupDraft)
        } catch (error) {
          setDedupSaveError(error)
          throw error
        }
        await queryClient.invalidateQueries({ queryKey: ['importDedup'] })
      }
      if (templateDirty) await imports.saveTemplate(slug, template ?? '')
      setPendingFile(null)
      setPendingDeletion(null)
      setDedupDraft(null)
      await Promise.all(
        ['referentielImport', 'referentielImports', 'referentielImportPreview', 'draft', 'draftChanges'].map((k) =>
          queryClient.invalidateQueries({ queryKey: [k] }),
        ),
      )
      // La requête enregistrée, relue (rangée par le serveur), redevient celle affichée.
      if (restDirty) {
        setRestDraft(null)
        setGraphqlDraft(null)
      }
    },
    () => {
      if (!data) return
      setReadingDraft(null)
      setTemplate(data.template)
      setPendingFile(null)
      setPendingDeletion(null)
      setDedupDraft(null)
      if (data.format === 'rest') setRestDraft(restDraftOf(data))
      if (data.format === 'graphql') setGraphqlDraft(graphqlDraftOf(data))
      setRestSaveError(null)
      setDedupSaveError(null)
    },
  )
  if (!data || !effective) {
    return detail.isLoading ? <p className="muted">{t('loading')}</p> : <ErrorList messages={detail.error ? errorMessages(t, detail.error) : []} />
  }
  const errorLine = trial?.template_problems.find((p) => p.line)?.line ?? null
  // Le contenu du sous-onglet ; posé sous la liste des imports quand il y en a une
  // à gauche (type de cartographie), pour être collé au bord gauche.
  const body = (
    <>
      {sub === 'example' ? (
        <ExampleTab
          imports={imports}
          detail={data}
          readOnly={readOnly}
          preview={preview.data}
          previewError={preview.error}
          reading={effective}
          onReading={setReadingDraft}
          mapping={mapping}
          pendingFile={pendingFile?.file ?? null}
          onPickFile={(file) => pick.mutate(file)}
          picking={pick.isPending}
          pickError={pick.error}
          deletion={pendingDeletion ?? data.deletion}
          onDeletion={setPendingDeletion}
          source={
            rest ? (
              <RestSource
                spaceId={spaceId}
                branchId={branchId}
                detail={data}
                readOnly={readOnly}
                draft={rest}
                onDraft={setRestDraft}
                parsed={restParsed}
                onTest={() => test.mutate()}
                testing={test.isPending}
                tested={tested}
                testError={test.error}
              />
            ) : graphql && graphqlParsed ? (
              <GraphqlSource
                spaceId={spaceId}
                branchId={branchId}
                detail={data}
                readOnly={readOnly}
                draft={graphql}
                onDraft={setGraphqlDraft}
                parsed={graphqlParsed}
                check={checkKey !== '' ? check.data : undefined}
                checkError={checkError}
                onTest={() => test.mutate()}
                testing={test.isPending}
                tested={tested}
                testError={test.error}
                blocked={callBlocked}
              />
            ) : undefined
          }
        />
      ) : sub === 'dedup' ? (
        dedup.data ? (
          <DedupTab identifiers={shownDedup} fields={dedup.data.fields} onChange={setDedupDraft} readOnly={readOnly} />
        ) : dedup.isLoading ? (
          <p className="muted">{t('loading')}</p>
        ) : (
          <ErrorList messages={dedup.error ? errorMessages(t, dedup.error) : []} />
        )
      ) : sub === 'preview' ? (
        <>
          <ErrorList messages={clearExample.error ? errorMessages(t, clearExample.error) : []} />
          <PreviewTab
            preview={preview.data}
            unreadable={preview.isError}
            onClear={
              readOnly ? undefined : pendingFile ? () => setPendingFile(null) : data.example_size > 0 ? () => clearExample.mutate() : undefined
            }
            filter={filter}
            onFilter={setFilter}
            filtered={filtering(settled) ? filtered.data : undefined}
            filterError={filtering(settled) ? filtered.error : null}
            emptyText={
              isRest ? t('refImportRestPreviewEmpty') : isGraphql ? t('refImportGraphqlPreviewEmpty') : undefined
            }
          />
        </>
      ) : (
        // Disposition (ticket e2b9d7de) : l'éditeur à gauche, jusqu'au bas de la
        // fenêtre ; à droite, les boutons empilés, le panneau « Importer » puis le
        // résultat de l'essai.
        // Même répartition pour les référentiels et les types (ticket 21e44635) :
        // plus de place à droite pour les messages d'erreur.
        <div className="ref-template-layout ref-template-layout-wide">
          <div className="stack">
            {preview.isError ? (
              // Sans lecture du fichier, l'éditeur n'a aucune colonne à proposer après « $. » :
              // le dire, sinon la complétion paraît simplement en panne (ticket 123631e5).
              <p className="muted" role="note">
                {t('refImportPathsUnreadable')}
              </p>
            ) : null}
            <TemplateEditor
              value={template ?? ''}
              onChange={setTemplate}
              onRun={() => {
                if (!callBlocked) run.mutate(template ?? '')
              }}
              onOpenSource={() => setSub('example')}
              readOnly={readOnly}
              ariaLabel={t('refImportTemplate')}
              paths={preview.data?.paths}
              errorLine={errorLine}
              loading={t('loading')}
              catalogUrl={imports.catalogUrl}
            />
          </div>
          <div className="stack ref-template-side">
            {/* Une ligne d'icônes (ticket 91ce0a65) : Tester, Résoudre, puis les deux
                imports. Plus de bouton « Enregistrer le template » : le template
                s'enregistre avec le bouton « Enregistrer » du haut de l'écran (et
                Cmd/Ctrl+S), par le registre des modifications (`import:<slug>`). */}
            <ImportRunPanel
              imports={imports}
              detail={data}
              // L'import applique le contenu affiché, sans l'enregistrer (ticket
              // c8cdafe4, Gael : « il faut le faire par rapport au contenu de la page
              // pas encore enregistré ») ; plus de blocage « enregistrez d'abord ».
              shown={
                readOnly
                  ? undefined
                  : {
                      template: templateDirty ? template ?? '' : undefined,
                      deletion: deletionDirty ? pendingDeletion ?? undefined : undefined,
                      reading: (readingDirty || pendingFile) && reading && !isApi ? reading : undefined,
                      // Formats d'API : pas de fichier envoyé, le serveur refait l'appel.
                      example: isApi ? undefined : pendingFile?.file,
                      rest: restDirty ? restShown : undefined,
                      dedup: dedupShown,
                      // Les relations cochées dans le résultat de l'essai (ticket 976a3dc3).
                      force: forced.size > 0 ? [...forced] : undefined,
                    }
              }
              onDeleteObject={deleteObject}
              trial={trial}
              typeTitle={typeTitle}
              disabled={callBlocked}
              readOnly={readOnly}
              toolbarHost={toolbarHost}
              leading={
                <>
                  <IconButton
                    icon="play"
                    label={t('refImportRun', { keys: t(isMac() ? 'refImportRunKeysMac' : 'refImportRunKeys') })}
                    disabled={run.isPending || callBlocked}
                    aria-busy={run.isPending}
                    onClick={() => run.mutate(template ?? '')}
                  />
                  {!readOnly ? (
                    <IconButton
                      icon="wand"
                      label={t('refImportResolve')}
                      disabled={resolve.isPending}
                      aria-busy={resolve.isPending}
                      onClick={() => resolve.mutate()}
                    />
                  ) : null}
                </>
              }
            />
            {/* La documentation du langage, là où l'on écrit le template (ticket
                35342e93) ; adresse en clair pour pouvoir la recopier. */}
            <p className="small ref-template-doc">
              {t('refImportJsltDoc')}{' '}
              <a href={JSLT_DOC_URL} target="_blank" rel="noopener noreferrer" className="link-strong mono">
                {JSLT_DOC_URL}
              </a>
            </p>
            <div className="stack">
              <h4>{t('refImportResult')}</h4>
              {!hasExample && !isApi ? <p className="empty-note">{t('refImportExampleNone')}</p> : null}
              {callBlocked ? (
                <p className="text-warn small">
                  {t(
                    paginationProblems.length > 0
                      ? 'refImportApiPaginationBlocked'
                      : noConnection
                        ? 'refImportApiConnectionBlocked'
                        : missingConnection
                          ? 'refImportApiConnectionMissingBlocked'
                          : isGraphql
                        ? 'refImportGraphqlBlocked'
                        : 'refImportRestBlocked',
                  )}
                </p>
              ) : null}
              {trial ? (
                <ImportReport
                  report={trial}
                  source={trialSource}
                  itemPath={imports.itemPath}
                  onDeleteObject={deleteObject}
                  force={readOnly ? undefined : force}
                  // Le CSV refait l'essai avec le template essayé (ticket 941de5c4).
                  download={{
                    fetch: () =>
                      imports.errorsCsv(slug, {
                        template: trialSource,
                        file: isApi ? undefined : pendingFile?.file,
                        rest: restDirty ? restShown : undefined,
                        dedup: dedupShown,
                        force: [...forced],
                      }),
                    name: `erreurs-${slug}.csv`,
                  }}
                />
              ) : (
                <p className="muted">{t('refImportResultHint')}</p>
              )}
            </div>
          </div>
        </div>
      )}
    </>
  )
  return (
    <div className="stack">
      <div className="row">
        <h3>{data.label}</h3>
        <span className="badge badge-muted">{formatLabel(t, data.format)}</span>
        <span className="muted mono small">{data.slug}</span>
        <span className="muted small">
          {data.last_import
            ? t('refImportLastBy', { date: shownDate(data.last_import, i18n.language), by: data.last_import_by ?? '' })
            : t('refImportNever')}
        </span>
        {!readOnly ? (
          <>
            <button type="button" className="btn btn-sm" onClick={() => setRenaming(data.label)}>
              {t('refImportRename')}
            </button>
            <button type="button" className="btn btn-sm btn-danger" onClick={() => setConfirmDelete(true)}>
              {t('refPanelDelete')}
            </button>
          </>
        ) : null}
      </div>
      <ErrorList
        messages={[rename.error, remove.error, saveTemplate.error, run.error, resolve.error, restSaveError, dedupSaveError].flatMap((e) =>
          e ? errorMessages(t, e) : [],
        )}
      />
      {renaming !== null ? (
        <div className="row">
          <input className="input" aria-label={t('fieldLabel')} value={renaming} onChange={(e) => setRenaming(e.target.value)} />
          <button type="button" className="btn btn-sm" onClick={() => setRenaming(null)}>
            {t('cancelEdit')}
          </button>
          <button type="button" className="btn btn-sm btn-primary" disabled={!renaming.trim()} onClick={() => rename.mutate(renaming.trim())}>
            {t('save')}
          </button>
        </div>
      ) : null}
      {confirmDelete ? (
        <div role="alertdialog" aria-label={t('refImportDeleteConfirm', { label: data.label })} className="panel stack">
          <p>{t('refImportDeleteConfirm', { label: data.label })}</p>
          <div className="row">
            <button type="button" className="btn" onClick={() => setConfirmDelete(false)}>
              {t('cancelEdit')}
            </button>
            <button type="button" className="btn btn-danger" onClick={() => remove.mutate()}>
              {t('refPanelDelete')}
            </button>
          </div>
        </div>
      ) : null}
      {/* Les icônes du template se posent à droite de cette ligne (ticket 21e44635). */}
      <div className="row ref-import-subtabs">
      <div className="tabs" role="tablist">
        {(['example', 'preview', 'template', ...(dedupApi ? ['dedup'] : [])] as Sub[]).map((key, index) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={sub === key}
            className={`tab${sub === key ? ' active' : ''}`}
            onClick={() => setSub(key)}
          >
            {`${index + 1}. ${t(key === 'example' && isApi ? `refImportSub_${data.format}` : `refImportSub_${key}`)}`}
          </button>
        ))}
      </div>
      <div ref={setToolbarHost} className="ref-import-toolbar-slot" />
      </div>
      {bodyHost ? createPortal(body, bodyHost) : body}
    </div>
  )
}

export function ImportsTab({
  spaceId,
  branchId,
  name,
  imports,
  readOnly,
  listHost = null,
  typeTitle,
}: {
  spaceId: string
  branchId: string
  name: string
  imports: ImportsApi
  readOnly: boolean
  /** Le titre du type de cartographie importé, pour dire un refus de droit en clair. */
  typeTitle?: string
  /** Ticket 645e7995 : la liste des imports se pose dans cet élément (colonne de
   * gauche de l'écran des référentiels) ; l'import ouvert prend alors toute la
   * largeur. Absent (type de cartographie) : la liste reste à gauche de l'import. */
  listHost?: HTMLElement | null
}) {
  const { t, i18n } = useTranslation()
  const [adding, setAdding] = useState(false)
  // Type de cartographie (ticket f40f87f7) : le contenu de l'import ouvert se pose
  // sous la liste et l'en-tête, sur toute la largeur, collé au bord gauche.
  const [bodyHost, setBodyHost] = useState<HTMLDivElement | null>(null)
  const [selected, setSelected] = useState<string | null>(null)
  const list = useQuery({
    queryKey: ['referentielImports', spaceId, branchId, name],
    queryFn: () => imports.list(),
  })
  const items = list.data?.imports ?? []
  const unreadable = list.data?.unreadable ?? []
  const current = selected ?? items[0]?.slug ?? null
  // Ouvrir un autre import (ou en créer un) remonte la vue : un template, des
  // réglages ou des correspondances en attente sur l'import ouvert le demandent
  // (bug 9cf80cdb ; avant, ils étaient perdus sans un mot).
  const { guard, dialog } = useSwitchGuard()
  const leaving = current ? [`import:${current}`, `import-mapping:${current}`] : []
  const listPanel = (
      <aside className="panel stack" aria-label={t('refImports')}>
        <ErrorList messages={list.error ? errorMessages(t, list.error) : []} />
        {!readOnly ? (
          <button type="button" className="btn btn-primary" onClick={() => guard(leaving, () => setAdding(true))}>
            {t('refValuesAdd')}
          </button>
        ) : null}
        {list.data && items.length === 0 && unreadable.length === 0 ? (
          <p className="empty-note">{t('refImportsEmpty')}</p>
        ) : null}
        {/* Ticket D20a : une déclaration illisible est nommée, pour savoir quel fichier réparer. */}
        <ErrorList
          messages={
            unreadable.length > 0
              ? [t('refImportsUnreadable', { count: unreadable.length, slugs: unreadable.join(', ') })]
              : []
          }
        />
        <ul className="plain-list">
          {items.map((imp) => (
            <li key={imp.slug} className={imp.slug === current ? 'ref-item active' : 'ref-item'}>
              <button
                type="button"
                className="link-button link-strong"
                onClick={() => imp.slug !== current && guard(leaving, () => setSelected(imp.slug))}
              >
                {imp.label}
              </button>
              <div className="muted small">
                {formatLabel(t, imp.format)} ·{' '}
                {imp.last_import ? t('refImportLast', { date: shownDate(imp.last_import, i18n.language) }) : t('refImportNever')}
              </div>
            </li>
          ))}
        </ul>
      </aside>
  )
  return (
    <div className="stack">
      <div className={listHost ? 'ref-imports-layout ref-imports-layout-full' : 'ref-imports-layout'}>
        {listHost ? createPortal(listPanel, listHost) : listPanel}
        <section className="stack">
          {dialog}
          {adding ? (
            <AddImportDialog
              imports={imports}
              onClose={() => setAdding(false)}
              onCreated={(slug) => {
                setAdding(false)
                setSelected(slug)
              }}
            />
          ) : null}
          {current ? (
            <ImportView
              key={current}
              spaceId={spaceId}
              branchId={branchId}
              name={name}
              imports={imports}
              slug={current}
              readOnly={readOnly}
              onDeleted={() => setSelected(null)}
              bodyHost={listHost ? null : bodyHost}
              typeTitle={typeTitle}
            />
          ) : null}
        </section>
      </div>
      {listHost ? null : <div ref={setBodyHost} className="ref-imports-body" />}
    </div>
  )
}
