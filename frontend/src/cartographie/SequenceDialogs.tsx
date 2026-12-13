import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { api } from '../apiClient'
import type { CartoSequenceCheck, CartoSequenceOrigin, CartoSequenceSummary, IndexedRawDiagram } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { slugify } from '../slug'
import type { DetailedChoice } from './DecisionDialogs'
import { Check, Dialog, DetailPicker } from './DialogParts'
import type { DetailChoice } from './DialogParts'
import { RawSequencePicker, rawDiagramLabel, rawDiagramPath } from './RawSequencePicker'
import { SequenceAttachHelp } from './SequenceAttachHelp'
import { SEQUENCE_INVALIDATED, cartoSequencePath } from './SequencesTab'
import { loadUrbanSequence, sequenceErrorOf } from './urbanSequence'
import type { PlantUmlWarning } from './urbanSequence'
import { CreatedInDomainNote, usePlaceCreated } from './CartoDomains'
import type { DomainTarget } from './CartoDomains'

// Fenêtres de l'écran Séquences (epic « Cartographie — diagrammes de séquence »), reprises
// de celles des décisions : créer une séquence, importer un fichier Mermaid produit par un
// autre outil (vérifié avant d'écrire ; le fichier est gardé tel quel) ou un diagramme de
// séquence PlantUML (`.puml`, `.plantuml`, ou `.txt` qui commence par `@startuml`),
// rattacher une séquence à l'objet qu'elle détaille (un objet dont le type porte
// `x-details: sequence`). Le PlantUML est converti en Mermaid dans le navigateur, par la
// fonction `fromPlantUml` du composant urban-sequence (chargé à la demande) : ce qu'elle
// n'a pas converti (ligne, motif) est montré avant d'importer, puis le Mermaid obtenu est
// vérifié et importé comme un fichier Mermaid. À côté de « depuis un fichier », l'import
// « depuis raw » (ticket 4ddec033) choisit un diagramme de séquence collecté dans raw
// (`RawSequencePicker`) qui suit le même chemin ; l'import en fait une copie et note son
// origine (source, chemin de la copie) dans l'annexe. Ce choix demande aussi de pouvoir
// lire raw (`sources:read`).

const KEY_FORMAT = /^[A-Z0-9]+(?:-[A-Z0-9]+)*$/
const SEQUENCES_DIR = 'cartographie/sequences'

function useInvalidate() {
  const queryClient = useQueryClient()
  return () => Promise.all(SEQUENCE_INVALIDATED.map((k) => queryClient.invalidateQueries({ queryKey: [k] })))
}

/** La clé proposée pour une séquence : `SEQ-<NOM>` (comme le serveur). */
function suggestedKey(name: string): string {
  const slug = slugify(name)
  return slug ? `SEQ-${slug.toUpperCase()}` : ''
}

function KeyField({ value, onChange, taken }: { value: string; onChange: (v: string) => void; taken: Set<string> }) {
  const { t } = useTranslation()
  const error = !value ? null : !KEY_FORMAT.test(value) ? t('cartoKeyFormat') : taken.has(value) ? t('cartoSequenceKeyTaken') : null
  return (
    <div className="field">
      <label className="field-label" htmlFor="carto-sequence-key">
        {t('cartoKey')}
      </label>
      <input
        id="carto-sequence-key"
        className="input mono"
        value={value}
        placeholder="SEQ-PASSAGE-COMMANDE"
        onChange={(e) => onChange(e.target.value.toUpperCase())}
      />
      {error ? <span className="field-error">{error}</span> : null}
      {value && !error ? (
        <span className="field-hint">{t('cartoDecisionStoredIn', { path: `${SEQUENCES_DIR}/${value.toLowerCase()}.mmd` })}</span>
      ) : null}
    </div>
  )
}

function DetailField({
  value,
  onChange,
  choices,
  hint,
}: {
  value: string
  onChange: (v: string) => void
  choices: DetailChoice[]
  hint: string
}) {
  const { t } = useTranslation()
  return (
    <DetailPicker
      id="carto-sequence-detail"
      label={t('cartoDecisionDetailField')}
      value={value}
      onChange={onChange}
      choices={choices}
      chooseText={t('cartoDecisionChooseDetail')}
      noChoiceText={t('cartoSequenceNoDetail')}
      hint={hint}
    />
  )
}

export function NewSequenceDialog({
  spaceId,
  branchId,
  choices,
  taken,
  initialDetail = '',
  onClose,
  onCreated,
  domain = null,
}: {
  spaceId: string
  branchId: string
  choices: DetailedChoice[]
  taken: Set<string>
  initialDetail?: string
  onClose: () => void
  /** Donné : l'élément créé lui est remis et l'écran reste où il est (création depuis un
   *  thème, ticket 628de858). Absent : l'élément créé s'ouvre. */
  onCreated?: (created: { key: string }) => void
  /** Ouverte depuis un domaine (ticket c3980ec3) : la séquence créée y est rangée. */
  domain?: DomainTarget | null
}) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const invalidate = useInvalidate()
  const placeCreated = usePlaceCreated(spaceId, branchId)
  const initial = choices.find((c) => c.ref === initialDetail)
  const [name, setName] = useState(initial?.name ?? '')
  const [key, setKey] = useState(initial ? suggestedKey(initial.name) : '')
  // La clé suit le nom tant que la personne ne l'a pas saisie.
  const [keyTyped, setKeyTyped] = useState(false)
  const [detail, setDetail] = useState(initialDetail)
  const ready = KEY_FORMAT.test(key) && !taken.has(key) && name.trim() !== ''
  const create = useMutation({
    mutationFn: async () => {
      const created = await api.createCartoSequence(spaceId, branchId, { key, name: name.trim(), detail_of: detail || null })
      await placeCreated('sequence', created.key, created.name, domain)
      return created
    },
    onSuccess: async (created) => {
      await invalidate()
      onClose()
      if (onCreated) onCreated(created)
      else navigate(cartoSequencePath(created.key))
    },
  })
  return (
    <Dialog title={t('cartoNewSequenceTitle')} onClose={onClose}>
      <ErrorList messages={create.error ? errorMessages(t, create.error) : []} />
      <div className="field">
        <label className="field-label" htmlFor="carto-sequence-name">
          {t('cartoName')}
        </label>
        <input
          id="carto-sequence-name"
          className="input"
          value={name}
          onChange={(e) => {
            setName(e.target.value)
            if (!keyTyped) setKey(suggestedKey(e.target.value))
          }}
        />
      </div>
      <KeyField
        value={key}
        onChange={(v) => {
          setKeyTyped(true)
          setKey(v)
        }}
        taken={taken}
      />
      <DetailField value={detail} onChange={setDetail} choices={choices} hint={t('cartoSequenceDetailHintNew')} />
      <CreatedInDomainNote domain={domain} />
      <div className="row modal-foot">
        <button type="button" className="btn" onClick={onClose}>
          {t('cancelEdit')}
        </button>
        <BusyButton
          type="button"
          className="btn btn-primary"
          busy={create.isPending}
          busyText={t('cartoModelCreateBusy')}
          disabled={!ready}
          onClick={() => create.mutate()}
        >
          {t(onCreated ? 'cartoModelCreateOnly' : 'cartoModelCreate')}
        </BusyButton>
      </div>
    </Dialog>
  )
}

/** Un fichier PlantUML : par son extension, sinon (`.txt`…) par sa ligne `@startuml`. */
export function isPlantUml(filename: string, content: string): boolean {
  const ext = filename.toLowerCase().split('.').pop() ?? ''
  if (ext === 'puml' || ext === 'plantuml') return true
  if (ext === 'mmd') return false
  return /(^|\n)\s*@startuml\b/i.test(content)
}

/** Le fichier choisi : ce qui part au serveur (`content`, le Mermaid obtenu pour un
 *  PlantUML) et ce que la conversion n'a pas repris ; pour un diagramme de raw, son
 *  origine et l'endroit montré (`source / chemin`). */
interface Chosen {
  name: string
  size: number
  content: string
  plantuml: boolean
  warnings: PlantUmlWarning[]
  origin?: CartoSequenceOrigin
  where?: string
}

/** Ce qui est lu avant conversion et vérification : le nom montré, la taille, le texte,
 *  le format, et ce qu'on envoie à la vérification (`filename`, nom proposé). */
interface Loaded {
  name: string
  size: number
  text: string
  plantuml: boolean
  filename: string
  proposedName?: string
  origin?: CartoSequenceOrigin
  where?: string
}

type ImportMode = 'file' | 'raw'

/** Le refus d'une vérification, dit avec le message de l'erreur du même code. */
function checkError(t: (key: string, options?: Record<string, unknown>) => string, error: CartoSequenceCheck['error']): string {
  if (!error) return ''
  return t(`errors.carto_${error.code}`, { ...error, defaultValue: error.code })
}

export function ImportSequenceDialog({
  spaceId,
  branchId,
  choices,
  taken,
  fromRaw = false,
  onClose,
  domain = null,
}: {
  spaceId: string
  branchId: string
  choices: DetailedChoice[]
  taken: Set<string>
  /** Le choix « depuis raw » est offert (lire raw : `sources:read`). */
  fromRaw?: boolean
  onClose: () => void
  /** Ouverte depuis un domaine (ticket c3980ec3) : la séquence importée y est rangée. */
  domain?: DomainTarget | null
}) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const invalidate = useInvalidate()
  const placeCreated = usePlaceCreated(spaceId, branchId)
  const [mode, setMode] = useState<ImportMode>('file')
  // La fenêtre de sélection d'un diagramme de raw est ouverte (à la place de celle-ci).
  const [picking, setPicking] = useState(false)
  const [file, setFile] = useState<Chosen | null>(null)
  const [conversionError, setConversionError] = useState<string | null>(null)
  const [checked, setChecked] = useState<CartoSequenceCheck | null>(null)
  const [key, setKey] = useState('')
  const [name, setName] = useState('')
  const [detail, setDetail] = useState('')
  const check = useMutation({
    mutationFn: (chosen: { filename: string; content: string; name?: string }) =>
      api.checkCartoSequenceImport(spaceId, branchId, {
        content: chosen.content,
        filename: chosen.filename,
        ...(chosen.name ? { name: chosen.name } : {}),
      }),
    onSuccess: (result) => {
      setChecked(result)
      setKey(result.suggested_key ?? '')
      setName(result.name ?? '')
    },
  })
  const importing = useMutation({
    mutationFn: async () => {
      const imported = await api.importCartoSequence(spaceId, branchId, {
        key,
        name: name.trim(),
        detail_of: detail || null,
        content: file?.content ?? '',
        ...(file?.origin ? { origin: file.origin } : {}),
      })
      await placeCreated('sequence', imported.key, imported.name, domain)
      return imported
    },
    onSuccess: async (imported) => {
      await invalidate()
      onClose()
      navigate(cartoSequencePath(imported.key))
    },
  })
  // Le diagramme de raw choisi : son texte intégral, lu dans la copie collectée.
  const rawText = useMutation({
    mutationFn: (d: IndexedRawDiagram) => api.getRawDiagram(spaceId, branchId, d.source, d.path),
  })
  const clear = () => {
    setFile(null)
    setChecked(null)
    setConversionError(null)
    check.reset()
    rawText.reset()
  }
  /** Le même chemin pour un fichier et un diagramme de raw : le PlantUML converti en
   *  Mermaid (ce qui n'est pas converti est montré), puis le Mermaid vérifié. */
  const load = async (loaded: Loaded) => {
    const base = { name: loaded.name, size: loaded.size, origin: loaded.origin, where: loaded.where }
    const toCheck = (content: string) => ({ filename: loaded.filename, content, name: loaded.proposedName })
    setChecked(null)
    setConversionError(null)
    check.reset()
    if (!loaded.plantuml) {
      setFile({ ...base, content: loaded.text, plantuml: false, warnings: [] })
      check.mutate(toCheck(loaded.text))
      return
    }
    let converted: { mermaid: string; warnings: PlantUmlWarning[] }
    try {
      converted = (await loadUrbanSequence()).fromPlantUml(loaded.text)
    } catch (e) {
      setFile({ ...base, content: '', plantuml: true, warnings: [] })
      setConversionError(plantUmlError(t, e))
      return
    }
    setFile({ ...base, content: converted.mermaid, plantuml: true, warnings: converted.warnings })
    check.mutate(toCheck(converted.mermaid))
  }
  const choose = async (chosen: File | undefined) => {
    if (!chosen) return
    const text = await chosen.text()
    await load({ name: chosen.name, size: chosen.size, text, plantuml: isPlantUml(chosen.name, text), filename: chosen.name })
  }
  const pick = async (d: IndexedRawDiagram) => {
    setPicking(false)
    clear()
    let detail: { text: string; format: string }
    try {
      detail = await rawText.mutateAsync(d)
    } catch {
      return // l'erreur est dite dans la fenêtre
    }
    const label = rawDiagramLabel(d)
    await load({
      name: label,
      size: new Blob([detail.text]).size,
      text: detail.text,
      plantuml: detail.format === 'plantuml',
      filename: d.path,
      proposedName: label,
      origin: { source: d.source, path: d.path },
      where: `${d.source} / ${rawDiagramPath(d)}`,
    })
  }
  const switchMode = (next: ImportMode) => {
    if (next !== mode) {
      clear()
      setMode(next)
    }
    setPicking(next === 'raw')
  }
  const importable = Boolean(
    !conversionError && checked?.valid && KEY_FORMAT.test(key) && !taken.has(key) && name.trim() !== '',
  )
  if (picking) {
    return (
      <RawSequencePicker
        spaceId={spaceId}
        branchId={branchId}
        onPick={(d) => void pick(d)}
        onFile={() => switchMode('file')}
        onClose={() => setPicking(false)}
      />
    )
  }
  const raw = mode === 'raw'
  return (
    <Dialog title={t(fromRaw ? 'cartoImportSequenceTitleRaw' : 'cartoImportSequenceTitle')} onClose={onClose}>
      <ErrorList messages={[rawText.error, check.error, importing.error].flatMap((e) => (e ? errorMessages(t, e) : []))} />
      {fromRaw ? (
        <div className="carto-filter-group" role="group" aria-label={t('cartoImportFrom')}>
          {(['file', 'raw'] as const).map((value) => (
            <button
              key={value}
              type="button"
              className={`curation-chip${mode === value ? ' active' : ''}`}
              aria-pressed={mode === value}
              onClick={() => switchMode(value)}
            >
              {t(value === 'file' ? 'cartoImportFromFile' : 'cartoImportFromRaw')}
            </button>
          ))}
        </div>
      ) : null}
      {raw ? (
        <button type="button" className="carto-dropzone carto-raw-chosen" onClick={() => setPicking(true)}>
          <span className="carto-file-badge mono">{file?.plantuml ? '.puml' : '.mmd'}</span>
          {rawText.isPending ? (
            <span className="muted">{t('loading')}</span>
          ) : file ? (
            <span className="stack-tight">
              <strong>{file.name}</strong>
              <span className="muted small">
                <span className="mono">{file.where}</span> · <span className="carto-link">{t('cartoImportChange')}</span>
              </span>
            </span>
          ) : (
            <span>{t('cartoRawSequenceChoose')}</span>
          )}
        </button>
      ) : (
        <label className="carto-dropzone">
          <input
            type="file"
            accept=".mmd,.puml,.plantuml,.txt,text/plain"
            className="sr-only"
            aria-label={t('cartoImportChooseSequenceFile')}
            onChange={(e) => void choose(e.target.files?.[0])}
          />
          <span className="carto-file-badge mono">{file?.plantuml ? '.puml' : '.mmd'}</span>
          {file ? (
            <span className="stack-tight">
              <strong>{file.name}</strong>
              <span className="muted small">
                {t('cartoImportFileSize', { size: Math.max(1, Math.round(file.size / 1024)) })} ·{' '}
                <span className="carto-link">{t('cartoImportChange')}</span>
              </span>
            </span>
          ) : (
            <span>{t('cartoImportChooseSequenceFile')}</span>
          )}
        </label>
      )}
      {checked || file?.plantuml ? (
        <section aria-label={t('cartoImportChecks')}>
          <h3 className="carto-detail-title">{t('cartoImportChecks')}</h3>
          <ul className="carto-checks">
            {file?.plantuml ? (
              conversionError ? (
                <Check state="ko">{conversionError}</Check>
              ) : (
                <Check state="ok">{t('cartoImportPlantUmlConverted')}</Check>
              )
            ) : null}
            {file && file.warnings.length > 0 ? (
              <Check state="warn">
                <span className="stack-tight">
                  <span>{t('cartoImportPlantUmlWarnings', { count: file.warnings.length })}</span>
                  <ul className="carto-import-warnings" aria-label={t('cartoImportPlantUmlWarningsList')}>
                    {file.warnings.map((w, i) => (
                      <li key={`${w.line}-${i}`}>{t('cartoImportPlantUmlWarning', { line: w.line, message: w.message })}</li>
                    ))}
                  </ul>
                </span>
              </Check>
            ) : null}
            {checked ? (
              checked.valid ? (
                <Check state="ok">{t('cartoImportMermaidValid')}</Check>
              ) : (
                <Check state="ko">{t('cartoImportInvalid', { detail: checkError(t, checked.error) })}</Check>
              )
            ) : null}
          </ul>
        </section>
      ) : null}
      {checked?.valid ? (
        <>
          <KeyField value={key} onChange={setKey} taken={taken} />
          <div className="field">
            <label className="field-label" htmlFor="carto-sequence-name">
              {t('cartoName')}
            </label>
            <input id="carto-sequence-name" className="input" value={name} onChange={(e) => setName(e.target.value)} />
            <span className="field-hint">{t(raw ? 'cartoImportNameHintRaw' : 'cartoImportNameHint')}</span>
          </div>
          <DetailField value={detail} onChange={setDetail} choices={choices} hint={t('cartoDecisionDetailHintImport')} />
        </>
      ) : null}
      {raw ? <p className="info-note">{t('cartoImportRawCopy')}</p> : null}
      <p className="info-note">{t(file?.plantuml ? 'cartoImportPlantUmlKept' : 'cartoImportMermaidKeptAsIs')}</p>
      <CreatedInDomainNote domain={domain} />
      <div className="row modal-foot">
        <button type="button" className="btn" onClick={onClose}>
          {t('cancelEdit')}
        </button>
        <BusyButton
          type="button"
          className="btn btn-primary"
          busy={importing.isPending}
          busyText={t('cartoImportBusy')}
          disabled={!importable}
          onClick={() => importing.mutate()}
        >
          {t('cartoImportAndOpen')}
        </BusyButton>
      </div>
    </Dialog>
  )
}

/** Une conversion PlantUML refusée : la ligne et le motif donnés par le composant, ou le
 *  composant qui ne se charge pas. */
function plantUmlError(t: (key: string, options?: Record<string, unknown>) => string, error: unknown): string {
  const { code, message, line } = sequenceErrorOf(error)
  if (code === 'PLANTUML_PARSE_ERROR') {
    return line !== undefined ? t('cartoImportPlantUmlError', { line, message }) : t('cartoImportPlantUmlErrorNoLine', { message })
  }
  return t('cartoImportConverterMissing', { message })
}

export function AttachSequenceDialog({
  spaceId,
  branchId,
  sequence,
  choices,
  onClose,
}: {
  spaceId: string
  branchId: string
  sequence: CartoSequenceSummary
  choices: DetailedChoice[]
  onClose: () => void
}) {
  const { t } = useTranslation()
  const invalidate = useInvalidate()
  const [detail, setDetail] = useState(sequence.detail_of?.ref ?? '')
  const attach = useMutation({
    mutationFn: () => api.attachCartoSequence(spaceId, branchId, sequence.key, detail || null),
    onSuccess: async () => {
      await invalidate()
      onClose()
    },
  })
  return (
    <Dialog title={t('cartoAttachDecisionTitle', { name: sequence.name })} onClose={onClose}>
      <ErrorList messages={attach.error ? errorMessages(t, attach.error) : []} />
      <SequenceAttachHelp spaceId={spaceId} branchId={branchId} empty={choices.length === 0} />
      {/* Rien à choisir : pas de liste morte, l'aide ci-dessus dit quoi faire. */}
      {choices.length > 0 ? (
        <DetailField value={detail} onChange={setDetail} choices={choices} hint={t('cartoAttachSequenceHint')} />
      ) : null}
      <div className="row modal-foot">
        <button type="button" className="btn" onClick={onClose}>
          {t('cancelEdit')}
        </button>
        <BusyButton
          type="button"
          className="btn btn-primary"
          busy={attach.isPending}
          busyText={t('cartoAttachBusy')}
          disabled={!detail}
          onClick={() => attach.mutate()}
        >
          {t('cartoProcessAttachConfirm')}
        </BusyButton>
      </div>
    </Dialog>
  )
}
