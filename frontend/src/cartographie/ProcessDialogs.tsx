import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { api } from '../apiClient'
import type { CartoProcessCheck, CartoProcessSummary } from '../apiClient'
import { errorMessages } from '../errors'
import { slugify } from '../slug'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { Check, Dialog, DetailPicker } from './DialogParts'
import type { DetailChoice } from './DialogParts'
import { ProcessPreview } from './ProcessPreview'
import { cartoProcessPath } from './ProcessesTab'
import { IconButton } from '../components/IconButton'
import { CreatedInDomainNote, useDomainsCountRefresh } from './CartoDomains'
import type { DomainTarget } from './CartoDomains'

// Fenêtres de l'écran Processus (ticket 7e061c3e, maquette validée par Gael) : créer un
// processus, importer un fichier BPMN produit par un autre outil (vérifications et
// aperçu avant d'écrire ; le fichier est gardé tel quel), rattacher un processus au
// processus métier dont il est le détail. Pour l'éditeur (ticket 48335b93) : la demande
// de rattachement à l'ouverture d'un processus non rattaché, et le choix de l'objet
// qu'un élément du dessin désigne.

const KEY_FORMAT = /^[A-Z0-9]+(?:-[A-Z0-9]+)*$/
const PROCESSES_DIR = 'cartographie/processus'

/** Un processus métier proposable : objet dont le type repose sur `BusinessProcess`. */
export interface BusinessProcessChoice {
  key: string
  /** `type/CLÉ` (ticket 421832ee) : ce qui est envoyé comme processus métier détaillé. */
  ref: string
  name: string
}

const INVALIDATED = ['carto-processes', 'carto-process', 'carto-object', 'draft', 'draftChanges']

function useInvalidate() {
  const queryClient = useQueryClient()
  return () => Promise.all(INVALIDATED.map((k) => queryClient.invalidateQueries({ queryKey: [k] })))
}

function KeyField({ value, onChange, taken }: { value: string; onChange: (v: string) => void; taken: Set<string> }) {
  const { t } = useTranslation()
  const error = !value ? null : !KEY_FORMAT.test(value) ? t('cartoKeyFormat') : taken.has(value) ? t('cartoProcessKeyTaken') : null
  return (
    <div className="field">
      <label className="field-label" htmlFor="carto-process-key">
        {t('cartoKey')}
      </label>
      <input
        id="carto-process-key"
        className="input mono"
        value={value}
        placeholder="PRC-PRISE-COMMANDE-DETAIL"
        onChange={(e) => onChange(e.target.value.toUpperCase())}
      />
      {error ? <span className="field-error">{error}</span> : null}
      {value && !error ? (
        <span className="field-hint">{t('cartoProcessStoredIn', { path: `${PROCESSES_DIR}/${value.toLowerCase()}.bpmn` })}</span>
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
      id="carto-process-detail"
      label={t('cartoProcessDetailField')}
      value={value}
      onChange={onChange}
      choices={choices}
      chooseText={t('cartoProcessChooseDetail')}
      noChoiceText={t('cartoProcessNoDetail')}
      hint={hint}
    />
  )
}

/** La clé proposée pour un processus : `PRC-<NOM>`. */
function suggestedProcessKey(name: string): string {
  const slug = slugify(name)
  return slug ? `PRC-${slug.toUpperCase()}` : ''
}

export function NewProcessDialog({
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
  choices: BusinessProcessChoice[]
  taken: Set<string>
  initialDetail?: string
  onClose: () => void
  /** Donné : l'élément créé lui est remis et l'écran reste où il est (création depuis un
   *  thème, ticket 628de858). Absent : l'élément créé s'ouvre. */
  onCreated?: (created: { key: string }) => void
  /** Ouverte depuis un domaine (ticket c3980ec3) : le processus créé y est rangé. */
  domain?: DomainTarget | null
}) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const invalidate = useInvalidate()
  const refreshDomains = useDomainsCountRefresh()
  const initial = choices.find((c) => c.ref === initialDetail)
  const initialName = initial?.name
  const [key, setKey] = useState(initial ? `${initial.key}-DETAIL` : '')
  const [name, setName] = useState(initialName ? t('cartoProcessDetailName', { name: initialName }) : '')
  // Règle commune des fenêtres de création (bug 49de2af3, Gael : « on saisit le label
  // en premier et ça préremplit le slug que l'on peut remodifier ») : la clé suit le nom
  // tant que la personne ne l'a pas saisie, comme pour une décision.
  const [keyTyped, setKeyTyped] = useState(false)
  const [detail, setDetail] = useState(initialDetail)
  const ready = KEY_FORMAT.test(key) && !taken.has(key) && name.trim() !== ''
  const create = useMutation({
    mutationFn: async () => {
      const created = await api.createCartoProcess(spaceId, branchId, { key, name: name.trim(), detail_of: detail || null, ...(domain ? { domain: domain.slug } : {}) })
      if (domain) await refreshDomains()
      return created
    },
    onSuccess: async (created) => {
      await invalidate()
      onClose()
      if (onCreated) onCreated(created)
      else navigate(cartoProcessPath(created.key))
    },
  })
  return (
    <Dialog title={t('cartoNewProcessTitle')} onClose={onClose}>
      <ErrorList messages={create.error ? errorMessages(t, create.error) : []} />
      <div className="field">
        <label className="field-label" htmlFor="carto-process-name">
          {t('cartoName')}
        </label>
        <input
          id="carto-process-name"
          className="input"
          value={name}
          onChange={(e) => {
            setName(e.target.value)
            if (!keyTyped) setKey(suggestedProcessKey(e.target.value))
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
      <DetailField value={detail} onChange={setDetail} choices={choices} hint={t('cartoProcessDetailHintNew')} />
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

export function ImportProcessDialog({
  spaceId,
  branchId,
  choices,
  taken,
  onClose,
  domain = null,
}: {
  spaceId: string
  branchId: string
  choices: BusinessProcessChoice[]
  taken: Set<string>
  onClose: () => void
  /** Ouverte depuis un domaine (ticket c3980ec3) : le processus importé y est rangé. */
  domain?: DomainTarget | null
}) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const invalidate = useInvalidate()
  const refreshDomains = useDomainsCountRefresh()
  const [file, setFile] = useState<{ name: string; size: number; content: string } | null>(null)
  const [checked, setChecked] = useState<CartoProcessCheck | null>(null)
  const [key, setKey] = useState('')
  const [name, setName] = useState('')
  const [detail, setDetail] = useState('')
  const check = useMutation({
    mutationFn: (chosen: { name: string; content: string }) =>
      api.checkCartoProcessImport(spaceId, branchId, { content: chosen.content, filename: chosen.name }),
    onSuccess: (result) => {
      setChecked(result)
      setKey(result.suggested_key ?? '')
      setName(result.name ?? '')
    },
  })
  const importing = useMutation({
    mutationFn: async () => {
      const imported = await api.importCartoProcess(spaceId, branchId, {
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
      navigate(cartoProcessPath(imported.key))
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
    <div role="dialog" aria-label={t('cartoImportProcessTitle')} className="dialog-backdrop">
      <div className="panel dialog-panel dialog-wide stack">
        <div className="row dialog-head">
          <h2>{t('cartoImportProcessTitle')}</h2>
          <IconButton icon="close" label={t('close')} onClick={onClose} />
        </div>
        <ErrorList messages={[check.error, importing.error].flatMap((e) => (e ? errorMessages(t, e) : []))} />
        <div className="carto-import">
          <div className="stack">
            <label className="carto-dropzone">
              <input
                type="file"
                accept=".bpmn,.xml,application/xml,text/xml"
                className="sr-only"
                aria-label={t('cartoImportChooseFile')}
                onChange={(e) => void choose(e.target.files?.[0])}
              />
              <span className="carto-file-badge mono">{'.bpmn'}</span>
              {file ? (
                <span className="stack-tight">
                  <strong>{file.name}</strong>
                  <span className="muted small">
                    {t('cartoImportFileSize', { size: Math.max(1, Math.round(file.size / 1024)) })} ·{' '}
                    <span className="carto-link">{t('cartoImportChange')}</span>
                  </span>
                </span>
              ) : (
                <span>{t('cartoImportChooseFile')}</span>
              )}
            </label>
            {checked ? (
              <section aria-label={t('cartoImportChecks')}>
                <h3 className="carto-detail-title">{t('cartoImportChecks')}</h3>
                <ul className="carto-checks">
                  {checked.valid ? (
                    <Check state="ok">{t('cartoImportValid')}</Check>
                  ) : (
                    <Check state="ko">
                      {t('cartoImportInvalid', { detail: checked.error?.detail ?? checked.error?.code ?? '' })}
                    </Check>
                  )}
                  {checked.valid ? (
                    checked.has_diagram ? (
                      <Check state="ok">{t('cartoImportDiagram')}</Check>
                    ) : (
                      <Check state="ko">{t('cartoImportNoDiagram')}</Check>
                    )
                  ) : null}
                  {checked.valid ? (
                    <Check state="ok">
                      {t('cartoImportCounts', {
                        participants: t('cartoParticipantsCount', { count: checked.participants }),
                        lanes: t('cartoLanesCount', { count: checked.lanes }),
                        elements: t('cartoElementsCount', { count: checked.elements }),
                        flows: t('cartoFlowsCount', { count: checked.flows }),
                      })}
                    </Check>
                  ) : null}
                  {checked.valid ? (
                    checked.attached ? (
                      <Check state="ok">{t('cartoImportAttached', { count: checked.attached })}</Check>
                    ) : (
                      <Check state="warn">{t('cartoImportNothingAttached')}</Check>
                    )
                  ) : null}
                </ul>
              </section>
            ) : null}
            {checked?.valid ? (
              <>
                <KeyField value={key} onChange={setKey} taken={taken} />
                <div className="field">
                  <label className="field-label" htmlFor="carto-process-name">
                    {t('cartoName')}
                  </label>
                  <input id="carto-process-name" className="input" value={name} onChange={(e) => setName(e.target.value)} />
                  <span className="field-hint">{t('cartoImportNameHint')}</span>
                </div>
                <DetailField value={detail} onChange={setDetail} choices={choices} hint={t('cartoProcessDetailHintImport')} />
              </>
            ) : null}
          </div>
          <div className="stack">
            <h3 className="carto-detail-title">{t('cartoImportPreview')}</h3>
            <div className="carto-import-preview">
              {checked?.preview ? <ProcessPreview preview={checked.preview} width={600} height={280} labels /> : null}
            </div>
            <p className="info-note">{t('cartoImportKeptAsIs')}</p>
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

export function AttachProcessDialog({
  spaceId,
  branchId,
  process,
  choices,
  onClose,
}: {
  spaceId: string
  branchId: string
  process: CartoProcessSummary
  choices: BusinessProcessChoice[]
  onClose: () => void
}) {
  const { t } = useTranslation()
  const invalidate = useInvalidate()
  const [detail, setDetail] = useState(process.detail_of?.ref ?? '')
  const attach = useMutation({
    mutationFn: () => api.attachCartoProcess(spaceId, branchId, process.key, detail || null),
    onSuccess: async () => {
      await invalidate()
      onClose()
    },
  })
  return (
    <Dialog title={t('cartoAttachProcessTitle', { name: process.name })} onClose={onClose}>
      <ErrorList messages={attach.error ? errorMessages(t, attach.error) : []} />
      <DetailField value={detail} onChange={setDetail} choices={choices} hint={t('cartoAttachProcessHint')} />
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

/** « Renommer… » au menu de la vignette (Gael, 20/12/2026) : le nom seul, la clé reste.
 * Le serveur renomme aussi l'unique piscine qui portait le même nom. */
export function RenameProcessDialog({
  spaceId,
  branchId,
  process,
  onClose,
}: {
  spaceId: string
  branchId: string
  process: CartoProcessSummary
  onClose: () => void
}) {
  const { t } = useTranslation()
  const invalidate = useInvalidate()
  const [name, setName] = useState(process.name)
  const ready = name.trim() !== '' && name.trim() !== process.name
  const rename = useMutation({
    mutationFn: () => api.renameCartoProcess(spaceId, branchId, process.key, name.trim()),
    onSuccess: async () => {
      await invalidate()
      onClose()
    },
  })
  return (
    <Dialog title={t('cartoRenameProcessTitle', { name: process.name })} onClose={onClose}>
      <ErrorList messages={rename.error ? errorMessages(t, rename.error) : []} />
      <form
        onSubmit={(e) => {
          e.preventDefault()
          if (ready) rename.mutate()
        }}
      >
        <div className="field">
          <label className="field-label" htmlFor="carto-process-rename">
            {t('cartoName')}
          </label>
          <input id="carto-process-rename" className="input" value={name} autoFocus onChange={(e) => setName(e.target.value)} />
        </div>
        <div className="row modal-foot">
          <button type="button" className="btn" onClick={onClose}>
            {t('cancelEdit')}
          </button>
          <BusyButton type="submit" className="btn btn-primary" busy={rename.isPending} busyText={t('cartoRenameBusy')} disabled={!ready}>
            {t('cartoRenameConfirm')}
          </BusyButton>
        </div>
      </form>
    </Dialog>
  )
}

/** À l'ouverture d'un processus non rattaché (ticket 48335b93, critère 6) : le rattacher
 * d'abord à un processus métier, ou « Continuer sans » (la boîte à outils montre alors
 * tout l'espace). */
export function AttachPrompt({
  spaceId,
  branchId,
  process,
  choices,
  onContinue,
}: {
  spaceId: string
  branchId: string
  process: CartoProcessSummary
  choices: BusinessProcessChoice[]
  onContinue: () => void
}) {
  const { t } = useTranslation()
  const invalidate = useInvalidate()
  const [detail, setDetail] = useState('')
  const attach = useMutation({
    mutationFn: () => api.attachCartoProcess(spaceId, branchId, process.key, detail),
    onSuccess: () => invalidate(),
  })
  return (
    <section className="panel carto-attach-prompt stack" aria-label={t('cartoAttachPromptTitle')}>
      <h2 className="carto-detail-title">{t('cartoAttachPromptTitle')}</h2>
      <p className="muted">{t('cartoAttachPromptText')}</p>
      <ErrorList messages={attach.error ? errorMessages(t, attach.error) : []} />
      <DetailField value={detail} onChange={setDetail} choices={choices} hint={t('cartoAttachProcessHint')} />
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

/** Le choix de l'objet qu'un élément du dessin désigne (délégué « attach » de
 * l'éditeur) : participant → acteurs, couloir → rôles, objet de données → objets métier,
 * stockage → applications. */
