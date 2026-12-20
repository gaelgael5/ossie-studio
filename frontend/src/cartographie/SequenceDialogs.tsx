import { useEffect, useMemo, useRef, useState } from 'react'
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
import { Check, Dialog, DetailPicker, RenameDialog } from './DialogParts'
import type { DetailChoice } from './DialogParts'
import { RawSequencePicker, proposedSequenceName, rawDiagramLabel, rawDiagramPath } from './RawSequencePicker'
import { SequenceAttachHelp } from './SequenceAttachHelp'
import { SEQUENCE_INVALIDATED, cartoSequencePath } from './SequencesTab'
import { loadUrbanSequence, sequenceErrorOf } from './urbanSequence'
import type { PlantUmlWarning } from './urbanSequence'
import { CreatedInDomainNote, useDomainsCountRefresh } from './CartoDomains'
import { SequencePaste } from './SequencePaste'
import { detectSequenceFormat, mermaidFrontMatter, mermaidTitle } from './sequenceFormat'
import type { SequenceFormat } from './sequenceFormat'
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
// lire raw (`sources:read`). Le troisième choix, « Coller » (ticket 03a34bd2), prend un
// texte collé dont le format est détecté (`sequenceFormat.ts`) et suit le même chemin.

const KEY_FORMAT = /^[A-Z0-9]+(?:-[A-Z0-9]+)*$/
// Un texte collé est converti et vérifié quand la saisie s'arrête, pas à chaque touche :
// chaque vérification est un appel au serveur.
const PASTE_DELAY_MS = 300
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
        aria-invalid={error !== null}
        aria-describedby={error ? 'carto-sequence-key-error' : undefined}
        onChange={(e) => onChange(e.target.value.toUpperCase())}
      />
      {error ? (
        <span id="carto-sequence-key-error" className="field-error">
          {error}
        </span>
      ) : null}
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
  const refreshDomains = useDomainsCountRefresh()
  const initial = choices.find((c) => c.ref === initialDetail)
  const [name, setName] = useState(initial?.name ?? '')
  const [key, setKey] = useState(initial ? suggestedKey(initial.name) : '')
  // La clé suit le nom tant que la personne ne l'a pas saisie.
  const [keyTyped, setKeyTyped] = useState(false)
  const [detail, setDetail] = useState(initialDetail)
  const ready = KEY_FORMAT.test(key) && !taken.has(key) && name.trim() !== ''
  const create = useMutation({
    mutationFn: async () => {
      const created = await api.createCartoSequence(spaceId, branchId, { key, name: name.trim(), detail_of: detail || null, ...(domain ? { domain: domain.slug } : {}) })
      if (domain) await refreshDomains()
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
  /** Un texte collé sans titre : la personne saisit le nom et la clé. */
  untitled?: boolean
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
  /** Un texte collé : le nom proposé est le titre du diagramme, jamais un nom de fichier. */
  pasted?: boolean
}

type ImportMode = 'file' | 'paste' | 'raw'

const MODE_LABELS: Record<ImportMode, string> = {
  file: 'cartoImportFromFile',
  paste: 'cartoImportFromPaste',
  raw: 'cartoImportFromRaw',
}

/** Un diagramme de séquence collecté, désigné pour l'import : sa source, le chemin de sa
 *  copie sous `raw/diagrams/`, le nom proposé et l'endroit montré. */
export interface RawSequenceRef {
  source: string
  path: string
  /** Ce qui désigne le diagramme dans la fenêtre (son titre, sinon son fichier). */
  label: string
  /** Le nom proposé pour la séquence (`proposedSequenceName`). */
  name: string
  where: string
}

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
  exposing = null,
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
  /** « Exposer dans la carto » depuis l'écran d'un diagramme collecté : ce diagramme-là,
   *  chargé d'emblée, sans autre choix de provenance. */
  exposing?: RawSequenceRef | null
}) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const invalidate = useInvalidate()
  const refreshDomains = useDomainsCountRefresh()
  const [mode, setMode] = useState<ImportMode>(exposing ? 'raw' : 'file')
  // La fenêtre de sélection d'un diagramme de raw est ouverte (à la place de celle-ci).
  const [picking, setPicking] = useState(false)
  const [file, setFile] = useState<Chosen | null>(null)
  const [conversionError, setConversionError] = useState<string | null>(null)
  const [checked, setChecked] = useState<CartoSequenceCheck | null>(null)
  const [key, setKey] = useState('')
  const [name, setName] = useState('')
  const [detail, setDetail] = useState('')
  const [pasted, setPasted] = useState('')
  // Le format choisi à la main vaut pour la détection qu'il corrige : un texte détecté
  // autrement (ou vidé) reprend la détection, une simple retouche du texte le garde.
  const [override, setOverride] = useState<{ detected: string; format: SequenceFormat } | null>(null)
  // Le texte collé change pendant une conversion ou une vérification : seule la dernière
  // demande est montrée (le onSuccess du hook vaut pour chaque appel).
  const generation = useRef(0)
  // Le nom et la clé saisis par la personne pour un texte collé : un texte se retouche,
  // ce qu'elle a saisi ne doit pas être remplacé à chaque vérification.
  const typed = useRef({ name: false, key: false })
  const check = useMutation({
    mutationFn: (chosen: {
      filename: string
      content: string
      name?: string
      generation: number
      pasted: boolean
      untitled: boolean
    }) =>
      api.checkCartoSequenceImport(spaceId, branchId, {
        content: chosen.content,
        filename: chosen.filename,
        ...(chosen.name ? { name: chosen.name } : {}),
      }),
    onSuccess: (result, chosen) => {
      if (chosen.generation !== generation.current) return
      setChecked(result)
      if (!chosen.pasted) {
        setKey(result.suggested_key ?? '')
        setName(result.name ?? '')
        return
      }
      // Sans titre, le serveur proposerait « Séquence » : ce qui n'a pas été saisi se vide
      // (pas de nom resté d'un texte précédent), la personne le saisit.
      if (!typed.current.key) setKey(chosen.untitled ? '' : (result.suggested_key ?? ''))
      if (!typed.current.name) setName(chosen.untitled ? '' : (result.name ?? ''))
    },
  })
  const importing = useMutation({
    mutationFn: async () => {
      const imported = await api.importCartoSequence(spaceId, branchId, {
        key,
        name: name.trim(),
        detail_of: detail || null,
        ...(domain ? { domain: domain.slug } : {}),
        content: file?.content ?? '',
        ...(file?.origin ? { origin: file.origin } : {}),
      })
      if (domain) await refreshDomains()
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
    mutationFn: (d: { source: string; path: string }) => api.getRawDiagram(spaceId, branchId, d.source, d.path),
  })
  const clear = () => {
    generation.current += 1
    setFile(null)
    setChecked(null)
    setConversionError(null)
    check.reset()
    rawText.reset()
  }
  const resetNaming = () => {
    typed.current = { name: false, key: false }
    setKey('')
    setName('')
  }
  /** Le même chemin pour un fichier et un diagramme de raw : le PlantUML converti en
   *  Mermaid (ce qui n'est pas converti est montré), puis le Mermaid vérifié. */
  const load = async (loaded: Loaded) => {
    const mine = ++generation.current
    const base = { name: loaded.name, size: loaded.size, origin: loaded.origin, where: loaded.where }
    const toCheck = (content: string) => {
      const name = loaded.pasted ? (loaded.proposedName ?? mermaidTitle(content) ?? undefined) : loaded.proposedName
      const pasted = Boolean(loaded.pasted)
      return { filename: loaded.filename, content, name, generation: mine, pasted, untitled: pasted && !name }
    }
    setChecked(null)
    setConversionError(null)
    check.reset()
    if (!loaded.plantuml) {
      const checking = toCheck(loaded.text)
      setFile({ ...base, content: loaded.text, plantuml: false, warnings: [], untitled: checking.untitled })
      check.mutate(checking)
      return
    }
    let converted: { mermaid: string; warnings: PlantUmlWarning[] }
    try {
      converted = (await loadUrbanSequence()).fromPlantUml(loaded.text)
    } catch (e) {
      if (mine !== generation.current) return
      setFile({ ...base, content: '', plantuml: true, warnings: [] })
      setConversionError(plantUmlError(t, e))
      return
    }
    if (mine !== generation.current) return
    const checking = toCheck(converted.mermaid)
    setFile({ ...base, content: converted.mermaid, plantuml: true, warnings: converted.warnings, untitled: checking.untitled })
    check.mutate(checking)
  }
  const detected = useMemo(() => detectSequenceFormat(pasted), [pasted])
  const detectedAs = detected.kind === 'sequence' ? detected.format : detected.kind
  const pasteFormat = override?.detected === detectedAs ? override.format : detected.kind === 'sequence' ? detected.format : null
  const pasteBody = detected.kind === 'empty' ? '' : detected.text
  /** Le texte collé, au format retenu : un Mermaid perd son front matter (que le serveur
   *  refuse), dont le titre devient le nom proposé. */
  const loadPasted = (text: string, format: SequenceFormat) => {
    const front = format === 'mermaid' ? mermaidFrontMatter(text) : null
    const body = front ? front.mermaid : text
    return load({
      name: '',
      size: new Blob([body]).size,
      text: body,
      plantuml: format === 'plantuml',
      filename: '',
      proposedName: front?.title ?? undefined,
      pasted: true,
    })
  }
  useEffect(() => {
    if (mode !== 'paste') return
    // Pendant le délai de saisie, la vérification montrée est celle de l'ancien texte :
    // l'import attend la nouvelle, et une réponse tardive pour l'ancien texte est ignorée.
    generation.current += 1
    setChecked(null)
    if (!pasteBody || !pasteFormat) {
      clear()
      if (!pasteBody) resetNaming()
      return
    }
    const timer = setTimeout(() => void loadPasted(pasteBody, pasteFormat), PASTE_DELAY_MS)
    return () => clearTimeout(timer)
    // `clear` et `loadPasted` changent à chaque rendu ; seuls le texte et le format retenus
    // relancent la conversion.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode, pasteBody, pasteFormat])
  const choose = async (chosen: File | undefined) => {
    if (!chosen) return
    const text = await chosen.text()
    await load({ name: chosen.name, size: chosen.size, text, plantuml: isPlantUml(chosen.name, text), filename: chosen.name })
  }
  const loadRaw = async (d: RawSequenceRef) => {
    clear()
    let detail: { text: string; format: string }
    try {
      detail = await rawText.mutateAsync(d)
    } catch {
      return // l'erreur est dite dans la fenêtre
    }
    await load({
      name: d.label,
      size: new Blob([detail.text]).size,
      text: detail.text,
      plantuml: detail.format === 'plantuml',
      filename: d.path,
      proposedName: d.name,
      origin: { source: d.source, path: d.path },
      where: d.where,
    })
  }
  const pick = (d: IndexedRawDiagram) => {
    setPicking(false)
    return loadRaw({
      source: d.source,
      path: d.path,
      label: rawDiagramLabel(d),
      name: proposedSequenceName(d),
      where: `${d.source} / ${rawDiagramPath(d)}`,
    })
  }
  // Le diagramme à exposer se charge une fois, à l'ouverture.
  useEffect(() => {
    if (exposing) void loadRaw(exposing)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  const switchMode = (next: ImportMode) => {
    if (next !== mode) {
      clear()
      // Le nom proposé pour un fichier ne vaut pas pour un texte collé, et inversement.
      resetNaming()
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
  const nameHint = file?.untitled
    ? 'cartoImportNameHintUntitled'
    : raw || mode === 'paste'
      ? 'cartoImportNameHintRaw'
      : 'cartoImportNameHint'
  return (
    <Dialog
      title={t(exposing ? 'cartoExposeSequenceTitle' : fromRaw ? 'cartoImportSequenceTitleRaw' : 'cartoImportSequenceTitle')}
      onClose={onClose}
    >
      <ErrorList messages={[rawText.error, check.error, importing.error].flatMap((e) => (e ? errorMessages(t, e) : []))} />
      {/* « Coller » n'a besoin d'aucun autre droit : le choix est toujours offert. Pour
          exposer un diagramme collecté, la provenance est fixée : pas de choix. */}
      {exposing ? null : (
        <div className="carto-filter-group" role="group" aria-label={t('cartoImportFrom')}>
          {(fromRaw ? (['file', 'paste', 'raw'] as const) : (['file', 'paste'] as const)).map((value) => (
            <button
              key={value}
              type="button"
              className={`curation-chip${mode === value ? ' active' : ''}`}
              aria-pressed={mode === value}
              onClick={() => switchMode(value)}
            >
              {t(MODE_LABELS[value])}
            </button>
          ))}
        </div>
      )}
      {mode === 'paste' ? (
        <SequencePaste
          text={pasted}
          onText={setPasted}
          detected={detected}
          format={pasteFormat}
          onFormat={(format) => setOverride({ detected: detectedAs, format })}
        />
      ) : exposing ? (
        <div className="carto-dropzone carto-raw-chosen">
          <span className="carto-file-badge mono">{file?.plantuml ? '.puml' : '.mmd'}</span>
          {rawText.isPending ? (
            <span className="muted">{t('loading')}</span>
          ) : (
            <span className="stack-tight">
              <strong>{exposing.label}</strong>
              <span className="muted small mono">{exposing.where}</span>
            </span>
          )}
        </div>
      ) : raw ? (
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
          <div className="field">
            <label className="field-label" htmlFor="carto-sequence-name">
              {t('cartoName')}
            </label>
            <input
              id="carto-sequence-name"
              className="input"
              value={name}
              onChange={(e) => {
                typed.current.name = true
                setName(e.target.value)
              }}
            />
            <span className="field-hint">{t(nameHint)}</span>
          </div>
          <KeyField
            value={key}
            onChange={(v) => {
              typed.current.key = true
              setKey(v)
            }}
            taken={taken}
          />
          <DetailField value={detail} onChange={setDetail} choices={choices} hint={t('cartoDecisionDetailHintImport')} />
        </>
      ) : null}
      {raw ? <p className="info-note">{t('cartoImportRawCopy')}</p> : null}
      <p className="info-note">
        {t(mode === 'paste' ? 'cartoImportPasteKept' : file?.plantuml ? 'cartoImportPlantUmlKept' : 'cartoImportMermaidKeptAsIs')}
      </p>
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
          {t(exposing ? 'cartoExposeAndOpen' : 'cartoImportAndOpen')}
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

/** « Renommer… » au menu de la vignette (Gael, 20/12/2026) : le nom de l'annexe seul ;
 * la clé et le Mermaid restent. */
export function RenameSequenceDialog({
  spaceId,
  branchId,
  sequence,
  onClose,
}: {
  spaceId: string
  branchId: string
  sequence: CartoSequenceSummary
  onClose: () => void
}) {
  const { t } = useTranslation()
  const invalidate = useInvalidate()
  return (
    <RenameDialog
      title={t('cartoRenameSequenceTitle', { name: sequence.name })}
      name={sequence.name}
      rename={(name) => api.renameCartoSequence(spaceId, branchId, sequence.key, name)}
      onDone={invalidate}
      onClose={onClose}
    />
  )
}
