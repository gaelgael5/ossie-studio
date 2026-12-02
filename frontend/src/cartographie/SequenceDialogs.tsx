import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { api } from '../apiClient'
import type { CartoSequenceCheck, CartoSequenceSummary } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { slugify } from '../slug'
import type { DetailedChoice } from './DecisionDialogs'
import { Check, Dialog } from './DialogParts'
import { SEQUENCE_INVALIDATED, cartoSequencePath } from './SequencesTab'

// Fenêtres de l'écran Séquences (epic « Cartographie — diagrammes de séquence »), reprises
// de celles des décisions : créer une séquence, importer un fichier Mermaid produit par un
// autre outil (vérifié avant d'écrire ; le fichier est gardé tel quel), rattacher une
// séquence à l'objet qu'elle détaille (un objet dont le type porte `x-details: sequence`).
// L'import PlantUML n'est pas proposé : la conversion arrive avec le composant
// urban-sequence.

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
  choices: DetailedChoice[]
  hint: string
}) {
  const { t } = useTranslation()
  return (
    <div className="field">
      <label className="field-label" htmlFor="carto-sequence-detail">
        {t('cartoDecisionDetailField')}
      </label>
      <select id="carto-sequence-detail" className="select" value={value} onChange={(e) => onChange(e.target.value)}>
        {/* Aucun objet détaillable : le dire, pour qu'on comprenne qu'il faut d'abord un
            tel objet (comme pour les décisions). */}
        <option value="">{choices.length === 0 ? t('cartoSequenceNoDetail') : t('cartoDecisionChooseDetail')}</option>
        {choices.map((c) => (
          <option key={c.ref} value={c.ref}>
            {`${c.name} (${c.key})`}
          </option>
        ))}
      </select>
      <span className="field-hint">{hint}</span>
    </div>
  )
}

export function NewSequenceDialog({
  spaceId,
  branchId,
  choices,
  taken,
  initialDetail = '',
  onClose,
}: {
  spaceId: string
  branchId: string
  choices: DetailedChoice[]
  taken: Set<string>
  initialDetail?: string
  onClose: () => void
}) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const invalidate = useInvalidate()
  const initial = choices.find((c) => c.ref === initialDetail)
  const [name, setName] = useState(initial?.name ?? '')
  const [key, setKey] = useState(initial ? suggestedKey(initial.name) : '')
  // La clé suit le nom tant que la personne ne l'a pas saisie.
  const [keyTyped, setKeyTyped] = useState(false)
  const [detail, setDetail] = useState(initialDetail)
  const ready = KEY_FORMAT.test(key) && !taken.has(key) && name.trim() !== ''
  const create = useMutation({
    mutationFn: () => api.createCartoSequence(spaceId, branchId, { key, name: name.trim(), detail_of: detail || null }),
    onSuccess: async (created) => {
      await invalidate()
      onClose()
      navigate(cartoSequencePath(created.key))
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
          {t('cartoModelCreate')}
        </BusyButton>
      </div>
    </Dialog>
  )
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
  onClose,
}: {
  spaceId: string
  branchId: string
  choices: DetailedChoice[]
  taken: Set<string>
  onClose: () => void
}) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const invalidate = useInvalidate()
  const [file, setFile] = useState<{ name: string; size: number; content: string } | null>(null)
  const [checked, setChecked] = useState<CartoSequenceCheck | null>(null)
  const [key, setKey] = useState('')
  const [name, setName] = useState('')
  const [detail, setDetail] = useState('')
  const check = useMutation({
    mutationFn: (chosen: { name: string; content: string }) =>
      api.checkCartoSequenceImport(spaceId, branchId, { content: chosen.content, filename: chosen.name }),
    onSuccess: (result) => {
      setChecked(result)
      setKey(result.suggested_key ?? '')
      setName(result.name ?? '')
    },
  })
  const importing = useMutation({
    mutationFn: () =>
      api.importCartoSequence(spaceId, branchId, { key, name: name.trim(), detail_of: detail || null, content: file?.content ?? '' }),
    onSuccess: async (imported) => {
      await invalidate()
      onClose()
      navigate(cartoSequencePath(imported.key))
    },
  })
  const choose = async (chosen: File | undefined) => {
    if (!chosen) return
    const content = await chosen.text()
    setFile({ name: chosen.name, size: chosen.size, content })
    setChecked(null)
    check.mutate({ name: chosen.name, content })
  }
  const importable = Boolean(checked?.valid && KEY_FORMAT.test(key) && !taken.has(key) && name.trim() !== '')
  return (
    <Dialog title={t('cartoImportSequenceTitle')} onClose={onClose}>
      <ErrorList messages={[check.error, importing.error].flatMap((e) => (e ? errorMessages(t, e) : []))} />
      <label className="carto-dropzone">
        <input
          type="file"
          accept=".mmd,text/plain"
          className="sr-only"
          aria-label={t('cartoImportChooseMmdFile')}
          onChange={(e) => void choose(e.target.files?.[0])}
        />
        <span className="carto-file-badge mono">{'.mmd'}</span>
        {file ? (
          <span className="stack-tight">
            <strong>{file.name}</strong>
            <span className="muted small">
              {t('cartoImportFileSize', { size: Math.max(1, Math.round(file.size / 1024)) })} ·{' '}
              <span className="carto-link">{t('cartoImportChange')}</span>
            </span>
          </span>
        ) : (
          <span>{t('cartoImportChooseMmdFile')}</span>
        )}
      </label>
      {checked ? (
        <section aria-label={t('cartoImportChecks')}>
          <h3 className="carto-detail-title">{t('cartoImportChecks')}</h3>
          <ul className="carto-checks">
            {checked.valid ? (
              <Check state="ok">{t('cartoImportMermaidValid')}</Check>
            ) : (
              <Check state="ko">{t('cartoImportInvalid', { detail: checkError(t, checked.error) })}</Check>
            )}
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
            <span className="field-hint">{t('cartoImportNameHint')}</span>
          </div>
          <DetailField value={detail} onChange={setDetail} choices={choices} hint={t('cartoDecisionDetailHintImport')} />
        </>
      ) : null}
      <p className="info-note">{t('cartoImportMermaidKeptAsIs')}</p>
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
      <DetailField value={detail} onChange={setDetail} choices={choices} hint={t('cartoAttachSequenceHint')} />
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
