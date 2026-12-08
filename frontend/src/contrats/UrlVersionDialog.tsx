import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { ContratDetail, ContratUrlAnalysis } from '../apiClient'
import { ApiRequestError, errorMessages, translateError } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { IconButton } from '../components/IconButton'
import { ContractDropZone, type PickedFile } from './ContractDropZone'
import { useInvalidateContrats as useInvalidate } from './ContratDocumentView'

// « Ajouter par URL » (ticket 88b24cc4, Gael : « je veux pouvoir référencer l'url du
// swagger et faire un appel pour intégrer le contrat »). L'URL est lue par le serveur ;
// une page Swagger UI à plusieurs contrats fait choisir. Un contrat protégé (portail SSO
// d'un client, que le serveur ne peut pas traverser) : « Ouvrir » l'URL dans un nouvel
// onglet, puis déposer ici le fichier récupéré — la version garde l'URL.

/** Les refus où la personne peut lire l'URL elle-même : on propose « Ouvrir » puis le dépôt. */
export const OPENABLE = ['contract_url_protected', 'contract_url_forbidden', 'contract_url_swagger_empty']

export function errorCode(error: unknown): string | null {
  return error instanceof ApiRequestError ? error.body.error : null
}

/** « Ouvrir » l'URL dans un nouvel onglet, sans transmettre la page Ossie (`noopener`). */
export function OpenUrlLink({ url }: { url: string }) {
  const { t } = useTranslation()
  return (
    <a className="btn btn-sm" href={url} target="_blank" rel="noopener noreferrer">
      {t('contratUrlOpen')}
    </a>
  )
}

export function UrlVersionDialog({
  spaceId,
  branchId,
  contract,
  onClose,
  onDone,
  onProtectedFile,
}: {
  spaceId: string
  branchId: string
  contract: ContratDetail
  onClose: () => void
  onDone: (name: string) => void
  /** Fichier récupéré après « Ouvrir » : la fenêtre de dépôt prend le relais, avec l'URL. */
  onProtectedFile: (url: string, file: PickedFile) => void
}) {
  const { t } = useTranslation()
  const invalidate = useInvalidate()
  const [url, setUrl] = useState('')
  const [analysis, setAnalysis] = useState<ContratUrlAnalysis | null>(null)
  const [name, setName] = useState('')
  const [confirmReplace, setConfirmReplace] = useState(false)
  const analyze = useMutation({
    mutationFn: (target: string) => api.analyzeContratUrl(spaceId, branchId, contract.key, target),
    onSuccess: (result) => {
      setAnalysis(result)
      if (!result.choices) setName(result.suggested_name)
      setConfirmReplace(false)
    },
  })
  const read = (target: string) => {
    setAnalysis(null)
    analyze.mutate(target.trim())
  }
  const found = analysis && !analysis.choices ? analysis : null
  const exists = contract.versions.find((v) => v.name === name.trim())
  const blockedByRaw = exists?.origin === 'raw'
  const add = useMutation({
    mutationFn: () => api.addContratUrlVersion(spaceId, branchId, contract.key, name.trim(), found!.url, exists !== undefined),
    onSuccess: async () => {
      await invalidate()
      onDone(name.trim())
    },
  })
  const code = errorCode(analyze.error)
  const openable = code !== null && OPENABLE.includes(code)
  const canAdd = !!found?.valid && !!name.trim() && !blockedByRaw && (!exists || confirmReplace)
  return (
    <div className="modal-backdrop">
      <div role="dialog" aria-modal="true" aria-label={t('contratUrlTitle')} className="panel modal-panel stack">
        <div className="row modal-head">
          <h2>{t('contratUrlTitle')}</h2>
          <IconButton icon="close" label={t('close')} onClick={onClose} />
        </div>
        <p className="muted small">{t('contratUrlIntro', { format: t(`contratFormatLabel.${contract.format}`) })}</p>
        <form
          className="row"
          onSubmit={(e) => {
            e.preventDefault()
            read(url)
          }}
        >
          <input
            className="input mono"
            type="url"
            aria-label={t('contratUrlField')}
            placeholder="https://…/openapi.json"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            autoFocus
          />
          <BusyButton type="submit" className="btn btn-sm" busy={analyze.isPending} busyText={t('contratUrlReading')} disabled={!url.trim()}>
            {t('contratUrlRead')}
          </BusyButton>
        </form>
        {openable ? (
          <div className="stack stack-tight" role="alert">
            <p className="text-danger">{errorMessages(t, analyze.error).join(' ')}</p>
            <p className="muted small">{t('contratUrlProtectedHelp')}</p>
            <span className="row">
              <OpenUrlLink url={url.trim()} />
            </span>
            <ContractDropZone onFile={(file) => onProtectedFile(url.trim(), file)} />
          </div>
        ) : (
          <ErrorList messages={analyze.error ? errorMessages(t, analyze.error) : []} />
        )}
        {analysis?.choices ? (
          <div className="stack stack-tight">
            <p>{t('contratUrlChoose')}</p>
            <ul className="stack stack-tight">
              {analysis.choices.map((c) => (
                <li key={c.url}>
                  <button type="button" className="btn btn-sm" onClick={() => read(c.url)}>
                    {c.name || c.url}
                  </button>{' '}
                  <span className="mono small muted">{c.url}</span>
                </li>
              ))}
            </ul>
          </div>
        ) : null}
        {found ? (
          found.valid ? (
            <div className="stack stack-tight">
              <p>
                {t('contratDepositRecognized', { format: t(`contratFormatLabel.${found.format}`) })}
                {found.title ? ` — ${found.title}` : ''}
                {found.declared_version ? ` (${found.declared_version})` : ''}
              </p>
              <p className="muted small mono">{found.url}</p>
              {found.converted_from ? <p className="muted small">{t('contratSwaggerConverted')}</p> : null}
              {found.converted_to_yaml ? <p className="muted small">{t('contratJsonToYaml')}</p> : null}
              <label className="field">
                <span>{t('contratVersionName')}</span>
                <input
                  className="input mono"
                  aria-label={t('contratVersionName')}
                  value={name}
                  onChange={(e) => {
                    setName(e.target.value.toLowerCase())
                    setConfirmReplace(false)
                  }}
                />
                <span className="muted small">{t('contratVersionNameHelp')}</span>
              </label>
              {blockedByRaw ? <p className="text-danger">{t('contratVersionTakenByRaw', { name: name.trim() })}</p> : null}
              {exists && !blockedByRaw ? (
                <label className="row">
                  <input type="checkbox" checked={confirmReplace} onChange={(e) => setConfirmReplace(e.target.checked)} />
                  <span>{t('contratReplaceConfirm', { name: name.trim() })}</span>
                </label>
              ) : null}
            </div>
          ) : (
            <p className="text-danger" role="alert">
              {found.error ? translateError(t, { error: found.error.code, error_args: { detail: found.error.detail } }) : null}
            </p>
          )
        ) : null}
        <ErrorList messages={add.error ? errorMessages(t, add.error) : []} />
        <div className="row modal-foot">
          <button type="button" className="btn" onClick={onClose}>
            {t('cancelEdit')}
          </button>
          <BusyButton type="button" className="btn btn-primary" busy={add.isPending} busyText={t('contratDepositing')} disabled={!canAdd} onClick={() => add.mutate()}>
            {exists ? t('contratReplace') : t('contratUrlAdd')}
          </BusyButton>
        </div>
      </div>
    </div>
  )
}
