import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { api } from '../apiClient'
import type { CartoDecisionCheck, CartoDecisionSummary } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { IconButton } from '../components/IconButton'
import { slugify } from '../slug'
import { DecisionPreview } from './DecisionPreview'
import { cartoDecisionPath } from './DecisionsTab'
import { Check, Dialog, DetailPicker, RenameDialog } from './DialogParts'
import type { DetailChoice } from './DialogParts'
import { CreatedInDomainNote, useDomainsCountRefresh } from './CartoDomains'
import type { DomainTarget } from './CartoDomains'

// Fenêtres de l'écran Décisions (ticket c5a78542), sur le modèle de celles des processus :
// créer une décision, importer un fichier DMN produit par un autre outil (vérifications
// et aperçu avant d'écrire ; le fichier est gardé tel quel), rattacher une décision à
// l'objet qu'elle détaille (un objet dont le type porte `x-details: dmn`).

const KEY_FORMAT = /^[A-Z0-9]+(?:-[A-Z0-9]+)*$/
const DECISIONS_DIR = 'cartographie/decisions'

/** Un objet proposable comme objet détaillé : son type porte `x-details: dmn`. */
export interface DetailedChoice {
  key: string
  /** `type/CLÉ` : ce qui est envoyé comme objet détaillé. */
  ref: string
  name: string
}

const INVALIDATED = ['carto-decisions', 'carto-decision', 'carto-object', 'draft', 'draftChanges']

function useInvalidate() {
  const queryClient = useQueryClient()
  return () => Promise.all(INVALIDATED.map((k) => queryClient.invalidateQueries({ queryKey: [k] })))
}

/** La clé proposée pour une décision : `DMN-<NOM>` (comme le serveur). */
function suggestedKey(name: string): string {
  const slug = slugify(name)
  return slug ? `DMN-${slug.toUpperCase()}` : ''
}

function KeyField({ value, onChange, taken }: { value: string; onChange: (v: string) => void; taken: Set<string> }) {
  const { t } = useTranslation()
  const error = !value ? null : !KEY_FORMAT.test(value) ? t('cartoKeyFormat') : taken.has(value) ? t('cartoDecisionKeyTaken') : null
  return (
    <div className="field">
      <label className="field-label" htmlFor="carto-decision-key">
        {t('cartoKey')}
      </label>
      <input
        id="carto-decision-key"
        className="input mono"
        value={value}
        placeholder="DMN-REMISE-CLIENT"
        onChange={(e) => onChange(e.target.value.toUpperCase())}
      />
      {error ? <span className="field-error">{error}</span> : null}
      {value && !error ? (
        <span className="field-hint">{t('cartoDecisionStoredIn', { path: `${DECISIONS_DIR}/${value.toLowerCase()}.dmn` })}</span>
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
      id="carto-decision-detail"
      label={t('cartoDecisionDetailField')}
      value={value}
      onChange={onChange}
      choices={choices}
      chooseText={t('cartoDecisionChooseDetail')}
      noChoiceText={t('cartoDecisionNoDetail')}
      hint={hint}
    />
  )
}

export function NewDecisionDialog({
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
  /** Ouverte depuis un domaine (ticket c3980ec3) : la décision créée y est rangée. */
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
      const created = await api.createCartoDecision(spaceId, branchId, { key, name: name.trim(), detail_of: detail || null, ...(domain ? { domain: domain.slug } : {}) })
      if (domain) await refreshDomains()
      return created
    },
    onSuccess: async (created) => {
      await invalidate()
      onClose()
      if (onCreated) onCreated(created)
      else navigate(cartoDecisionPath(created.key))
    },
  })
  return (
    <Dialog title={t('cartoNewDecisionTitle')} onClose={onClose}>
      <ErrorList messages={create.error ? errorMessages(t, create.error) : []} />
      <div className="field">
        <label className="field-label" htmlFor="carto-decision-name">
          {t('cartoName')}
        </label>
        <input
          id="carto-decision-name"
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
      <DetailField value={detail} onChange={setDetail} choices={choices} hint={t('cartoDecisionDetailHintNew')} />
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

export function ImportDecisionDialog({
  spaceId,
  branchId,
  choices,
  taken,
  onClose,
  domain = null,
}: {
  spaceId: string
  branchId: string
  choices: DetailedChoice[]
  taken: Set<string>
  onClose: () => void
  /** Ouverte depuis un domaine (ticket c3980ec3) : la décision importée y est rangée. */
  domain?: DomainTarget | null
}) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const invalidate = useInvalidate()
  const refreshDomains = useDomainsCountRefresh()
  const [file, setFile] = useState<{ name: string; size: number; content: string } | null>(null)
  const [checked, setChecked] = useState<CartoDecisionCheck | null>(null)
  const [key, setKey] = useState('')
  const [name, setName] = useState('')
  const [detail, setDetail] = useState('')
  const check = useMutation({
    mutationFn: (chosen: { name: string; content: string }) =>
      api.checkCartoDecisionImport(spaceId, branchId, { content: chosen.content, filename: chosen.name }),
    onSuccess: (result) => {
      setChecked(result)
      setKey(result.suggested_key ?? '')
      setName(result.name ?? '')
    },
  })
  const importing = useMutation({
    mutationFn: async () => {
      const imported = await api.importCartoDecision(spaceId, branchId, {
        key,
        name: name.trim(),
        detail_of: detail || null,
        ...(domain ? { domain: domain.slug } : {}),
        content: file?.content ?? '',
      })
      if (domain) await refreshDomains()
      return imported
    },
    onSuccess: async (imported) => {
      await invalidate()
      onClose()
      navigate(cartoDecisionPath(imported.key))
    },
  })
  const choose = async (chosen: File | undefined) => {
    if (!chosen) return
    const content = await chosen.text()
    setFile({ name: chosen.name, size: chosen.size, content })
    setChecked(null)
    check.mutate({ name: chosen.name, content })
  }
  const importable = Boolean(checked?.valid && checked.has_diagram && KEY_FORMAT.test(key) && !taken.has(key))
  return (
    <div role="dialog" aria-label={t('cartoImportDecisionTitle')} className="dialog-backdrop">
      <div className="panel dialog-panel dialog-wide stack">
        <div className="row dialog-head">
          <h2>{t('cartoImportDecisionTitle')}</h2>
          <IconButton icon="close" label={t('close')} onClick={onClose} />
        </div>
        <ErrorList messages={[check.error, importing.error].flatMap((e) => (e ? errorMessages(t, e) : []))} />
        <div className="carto-import">
          <div className="stack">
            <label className="carto-dropzone">
              <input
                type="file"
                accept=".dmn,.xml,application/xml,text/xml"
                className="sr-only"
                aria-label={t('cartoImportChooseDmnFile')}
                onChange={(e) => void choose(e.target.files?.[0])}
              />
              <span className="carto-file-badge mono">{'.dmn'}</span>
              {file ? (
                <span className="stack-tight">
                  <strong>{file.name}</strong>
                  <span className="muted small">
                    {t('cartoImportFileSize', { size: Math.max(1, Math.round(file.size / 1024)) })} ·{' '}
                    <span className="carto-link">{t('cartoImportChange')}</span>
                  </span>
                </span>
              ) : (
                <span>{t('cartoImportChooseDmnFile')}</span>
              )}
            </label>
            {checked ? (
              <section aria-label={t('cartoImportChecks')}>
                <h3 className="carto-detail-title">{t('cartoImportChecks')}</h3>
                <ul className="carto-checks">
                  {checked.valid ? (
                    <Check state="ok">{t('cartoImportDmnValid', { version: checked.version ?? '' })}</Check>
                  ) : (
                    <Check state="ko">
                      {t('cartoImportInvalid', { detail: checked.error?.detail ?? checked.error?.code ?? '' })}
                    </Check>
                  )}
                  {checked.valid ? (
                    checked.has_diagram ? (
                      <Check state="ok">{t('cartoImportDmnDiagram')}</Check>
                    ) : (
                      <Check state="ko">{t('cartoImportDmnNoDiagram')}</Check>
                    )
                  ) : null}
                  {checked.valid ? (
                    <Check state="ok">
                      {t('cartoImportDmnCounts', {
                        decisions: t('cartoDmnDecisionsCount', { count: checked.decisions ?? 0 }),
                        inputs: t('cartoDmnInputsCount', { count: checked.inputs ?? 0 }),
                        sources: t('cartoDmnSourcesCount', { count: checked.sources ?? 0 }),
                      })}
                    </Check>
                  ) : null}
                  {checked.valid && (checked.unattached_inputs ?? 0) > 0 ? (
                    <Check state="warn">{t('cartoDmnUnattachedInputs', { count: checked.unattached_inputs ?? 0 })}</Check>
                  ) : null}
                </ul>
              </section>
            ) : null}
            {checked?.valid ? (
              <>
                <KeyField value={key} onChange={setKey} taken={taken} />
                <div className="field">
                  <label className="field-label" htmlFor="carto-decision-name">
                    {t('cartoName')}
                  </label>
                  <input id="carto-decision-name" className="input" value={name} onChange={(e) => setName(e.target.value)} />
                  <span className="field-hint">{t('cartoImportNameHint')}</span>
                </div>
                <DetailField value={detail} onChange={setDetail} choices={choices} hint={t('cartoDecisionDetailHintImport')} />
              </>
            ) : null}
          </div>
          <div className="stack">
            <h3 className="carto-detail-title">{t('cartoImportPreview')}</h3>
            <div className="carto-import-preview">
              {checked?.preview ? <DecisionPreview preview={checked.preview} width={600} height={280} labels /> : null}
            </div>
            <p className="info-note">{t('cartoImportDmnKeptAsIs')}</p>
          </div>
        </div>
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
      </div>
    </div>
  )
}

export function AttachDecisionDialog({
  spaceId,
  branchId,
  decision,
  choices,
  onClose,
}: {
  spaceId: string
  branchId: string
  decision: CartoDecisionSummary
  choices: DetailedChoice[]
  onClose: () => void
}) {
  const { t } = useTranslation()
  const invalidate = useInvalidate()
  const [detail, setDetail] = useState(decision.detail_of?.ref ?? '')
  const attach = useMutation({
    mutationFn: () => api.attachCartoDecision(spaceId, branchId, decision.key, detail || null),
    onSuccess: async () => {
      await invalidate()
      onClose()
    },
  })
  return (
    <Dialog title={t('cartoAttachDecisionTitle', { name: decision.name })} onClose={onClose}>
      <ErrorList messages={attach.error ? errorMessages(t, attach.error) : []} />
      <DetailField value={detail} onChange={setDetail} choices={choices} hint={t('cartoAttachDecisionHint')} />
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

/** Une décision non rattachée qu'on ouvre pour la modifier (ticket 370d1409) : proposer
 * d'abord l'objet qu'elle détaille (un objet dont le type porte `x-details: dmn`) ;
 * « Continuer sans » ouvre l'éditeur avec tout l'espace dans la boîte à outils. */
export function AttachDecisionPrompt({
  spaceId,
  branchId,
  decision,
  choices,
  onContinue,
}: {
  spaceId: string
  branchId: string
  decision: CartoDecisionSummary
  choices: DetailedChoice[]
  onContinue: () => void
}) {
  const { t } = useTranslation()
  const invalidate = useInvalidate()
  const [detail, setDetail] = useState('')
  const attach = useMutation({
    mutationFn: () => api.attachCartoDecision(spaceId, branchId, decision.key, detail),
    onSuccess: () => invalidate(),
  })
  return (
    <section className="panel carto-attach-prompt stack" aria-label={t('cartoAttachDecisionPromptTitle')}>
      <h2 className="carto-detail-title">{t('cartoAttachDecisionPromptTitle')}</h2>
      <p className="muted">{t('cartoAttachDecisionPromptText')}</p>
      <ErrorList messages={attach.error ? errorMessages(t, attach.error) : []} />
      <DetailField value={detail} onChange={setDetail} choices={choices} hint={t('cartoAttachDecisionHint')} />
      <div className="row">
        <BusyButton
          type="button"
          className="btn btn-primary"
          busy={attach.isPending}
          busyText={t('cartoAttachBusy')}
          disabled={!detail}
          onClick={() => attach.mutate()}
        >
          {t('cartoAttachPromptAttach')}
        </BusyButton>
        <button type="button" className="btn" onClick={onContinue}>
          {t('cartoAttachPromptContinue')}
        </button>
      </div>
    </section>
  )
}

/** « Renommer… » au menu de la vignette (Gael, 20/12/2026) : le nom du diagramme seul,
 * celui que montre la vignette ; la clé reste. */
export function RenameDecisionDialog({
  spaceId,
  branchId,
  decision,
  onClose,
}: {
  spaceId: string
  branchId: string
  decision: CartoDecisionSummary
  onClose: () => void
}) {
  const { t } = useTranslation()
  const invalidate = useInvalidate()
  return (
    <RenameDialog
      title={t('cartoRenameDecisionTitle', { name: decision.name })}
      name={decision.name}
      rename={(name) => api.renameCartoDecision(spaceId, branchId, decision.key, name)}
      onDone={invalidate}
      onClose={onClose}
    />
  )
}
