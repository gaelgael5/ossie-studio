import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { ContratDetail, ContratSchema } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { IconButton } from '../components/IconButton'
import { finalizeSlug, sanitizeSlugInput, slugify } from '../slug'
import { ContractDropZone, type PickedFile } from './ContractDropZone'
import { useInvalidateContrats as useInvalidate } from './ContratDocumentView'
import { OPENABLE, OpenUrlLink, errorCode } from './UrlVersionDialog'

// Fenêtres des schémas complémentaires (ticket 91d29a37) : ajouter un schéma à une
// opération du contrat ; ajouter (ou remplacer) une version, déposée ou par URL — les
// mêmes gestes que pour une version de contrat (tickets ac698745 et 88b24cc4).

export const DEFAULT_SCHEMA_FORMAT = 'json-schema'

export function AddSchemaDialog({
  spaceId,
  branchId,
  contract,
  initialOperation,
  onClose,
  onDone,
}: {
  spaceId: string
  branchId: string
  contract: ContratDetail
  initialOperation?: string
  onClose: () => void
  onDone: (key: string) => void
}) {
  const { t } = useTranslation()
  const invalidate = useInvalidate()
  // Seules les opérations du contrat sont proposées (critère 2) : le serveur refuse les autres.
  const [operation, setOperation] = useState(initialOperation ?? contract.operations[0] ?? '')
  // La clé suit le nom tant qu'on ne l'a pas tapée soi-même (même règle que les autres
  // formulaires d'Ossie, `slugify`) ; dès qu'on la touche, elle n'est plus recalculée.
  const [typedKey, setTypedKey] = useState<string | null>(null)
  const [name, setName] = useState('')
  const key = finalizeSlug(typedKey ?? slugify(name))
  const [format, setFormat] = useState(DEFAULT_SCHEMA_FORMAT)
  const [recognition, setRecognition] = useState('')
  const add = useMutation({
    mutationFn: () =>
      api.addContratSchema(spaceId, branchId, contract.key, { key: key.trim(), name: name.trim(), operation: operation.trim(), format, recognition }),
    onSuccess: async () => {
      await invalidate()
      onDone(key.trim())
    },
  })
  const formats = contract.schema_formats ?? [DEFAULT_SCHEMA_FORMAT]
  return (
    <div className="modal-backdrop">
      <form
        role="dialog"
        aria-modal="true"
        aria-label={t('contratSchemaAddTitle')}
        className="panel modal-panel stack"
        onSubmit={(e) => {
          e.preventDefault()
          add.mutate()
        }}
      >
        <h2>{t('contratSchemaAddTitle')}</h2>
        <p className="muted small">{t('contratSchemaAddIntro')}</p>
        <label className="field">
          <span>{t('contratSchemaOperation')}</span>
          {contract.operations.length > 0 ? (
            <select className="input mono" value={operation} onChange={(e) => setOperation(e.target.value)}>
              {contract.operations.map((op) => (
                <option key={op} value={op}>
                  {op}
                </option>
              ))}
            </select>
          ) : (
            // Contrat sans version lisible (Gael, 08/12/2026 : « le contrat n'est pas
            // téléchargeable ») : l'opération se saisit, rien ne permet de la proposer.
            <>
              <input
                className="input mono"
                value={operation}
                placeholder="POST /parcels"
                onChange={(e) => setOperation(e.target.value)}
              />
              <span className="muted small">{t('contratSchemaOperationFree')}</span>
            </>
          )}
        </label>
        <label className="field">
          <span>{t('contratSchemaName')}</span>
          <input className="input" value={name} onChange={(e) => setName(e.target.value)} autoFocus />
        </label>
        <label className="field">
          <span>{t('contratSchemaKey')}</span>
          <input
            className="input mono"
            value={typedKey ?? slugify(name)}
            onChange={(e) => setTypedKey(sanitizeSlugInput(e.target.value))}
          />
          <span className="muted small">{t('contratSchemaKeyHelp')}</span>
        </label>
        <label className="field">
          <span>{t('contratSchemaFormat')}</span>
          <select className="input" value={format} onChange={(e) => setFormat(e.target.value)}>
            {formats.map((f) => (
              <option key={f} value={f}>
                {t(`contratSchemaFormatLabel.${f}`, { defaultValue: f })}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>{t('contratSchemaRecognition')}</span>
          <textarea className="input" rows={2} value={recognition} onChange={(e) => setRecognition(e.target.value)} />
          <span className="muted small">{t('contratSchemaRecognitionHelp')}</span>
        </label>
        <ErrorList messages={add.error ? errorMessages(t, add.error) : []} />
        <div className="row modal-foot">
          <button type="button" className="btn" onClick={onClose}>
            {t('cancelEdit')}
          </button>
          <BusyButton
            type="submit"
            className="btn btn-primary"
            busy={add.isPending}
            busyText={t('contratSaving')}
            disabled={!operation.trim() || !key.trim() || !name.trim()}
          >
            {t('contratSchemaAdd')}
          </BusyButton>
        </div>
      </form>
    </div>
  )
}

export function SchemaVersionDialog({
  spaceId,
  branchId,
  contractKey,
  schema,
  replacing,
  byUrl,
  onClose,
  onDone,
}: {
  spaceId: string
  branchId: string
  contractKey: string
  schema: ContratSchema
  replacing: string | null
  /** Par URL (sinon : dépôt d'un fichier). */
  byUrl: boolean
  onClose: () => void
  onDone: (version: string) => void
}) {
  const { t } = useTranslation()
  const invalidate = useInvalidate()
  const [mode, setMode] = useState<'file' | 'url'>(byUrl ? 'url' : 'file')
  const [file, setFile] = useState<PickedFile | null>(null)
  const [url, setUrl] = useState('')
  // URL d'un schéma protégé dont le fichier a été récupéré après « Ouvrir ».
  const [keptUrl, setKeptUrl] = useState('')
  const [name, setName] = useState(replacing ?? schema.next_version)
  const [confirmReplace, setConfirmReplace] = useState(false)
  const exists = schema.versions.some((v) => v.name === name.trim())
  const save = useMutation({
    mutationFn: () =>
      mode === 'url'
        ? api.addContratSchemaUrlVersion(spaceId, branchId, contractKey, schema.key, name.trim(), url.trim(), exists)
        : api.depositContratSchemaVersion(spaceId, branchId, contractKey, schema.key, name.trim(), {
            filename: file!.name,
            content: file!.content,
            replace: exists,
            ...(keptUrl ? { url: keptUrl } : {}),
          }),
    onSuccess: async () => {
      await invalidate()
      onDone(name.trim())
    },
  })
  const code = errorCode(save.error)
  const openable = mode === 'url' && code !== null && OPENABLE.includes(code)
  const ready = mode === 'url' ? !!url.trim() : !!file
  const canSave = ready && !!name.trim() && (!exists || confirmReplace)
  const title = replacing ? t('contratSchemaReplaceTitle', { name: replacing }) : t('contratSchemaVersionTitle', { name: schema.name })
  return (
    <div className="modal-backdrop">
      <div role="dialog" aria-modal="true" aria-label={title} className="panel modal-panel stack">
        <div className="row modal-head">
          <h2>{title}</h2>
          <IconButton icon="close" label={t('close')} onClick={onClose} />
        </div>
        <p className="muted small">
          {t('contratSchemaVersionIntro', { format: t(`contratSchemaFormatLabel.${schema.format}`, { defaultValue: schema.format }) })}
        </p>
        {mode === 'url' ? (
          <input
            className="input mono"
            type="url"
            aria-label={t('contratSchemaUrlField')}
            placeholder="https://…/schema.json"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
          />
        ) : (
          <>
            <ContractDropZone onFile={setFile} />
            {file ? <p className="muted small mono">{file.name}</p> : null}
          </>
        )}
        <label className="field">
          <span>{t('contratVersionName')}</span>
          <input
            className="input mono"
            aria-label={t('contratVersionName')}
            value={name}
            disabled={!!replacing}
            onChange={(e) => {
              setName(e.target.value.toLowerCase())
              setConfirmReplace(false)
            }}
          />
          <span className="muted small">{t('contratVersionNameHelp')}</span>
        </label>
        {exists ? (
          <label className="row">
            <input type="checkbox" checked={confirmReplace} onChange={(e) => setConfirmReplace(e.target.checked)} />
            <span>{t('contratReplaceConfirm', { name: name.trim() })}</span>
          </label>
        ) : null}
        {openable ? (
          <div className="stack stack-tight" role="alert">
            <p className="text-danger">{errorMessages(t, save.error).join(' ')}</p>
            <p className="muted small">{t('contratUrlProtectedHelp')}</p>
            <span className="row">
              <OpenUrlLink url={url.trim()} />
            </span>
            {/* Le fichier récupéré est déposé ; la version garde l'URL, comme une version de contrat. */}
            <ContractDropZone
              onFile={(picked) => {
                setFile(picked)
                setKeptUrl(url.trim())
                setMode('file')
                save.reset()
              }}
            />
          </div>
        ) : (
          <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
        )}
        <div className="row modal-foot">
          <button type="button" className="btn" onClick={onClose}>
            {t('cancelEdit')}
          </button>
          <BusyButton type="button" className="btn btn-primary" busy={save.isPending} busyText={t('contratDepositing')} disabled={!canSave} onClick={() => save.mutate()}>
            {exists ? t('contratReplace') : t('contratDeposit')}
          </BusyButton>
        </div>
      </div>
    </div>
  )
}
