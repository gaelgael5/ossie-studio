import { useId, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { ImportContractAnalysis, ImportContractFormat, ImportContractItem } from '../apiClient'
import { errorMessages, translateError } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { IconButton } from '../components/IconButton'
import { ContractPaste } from '../contrats/ContractPaste'
import { suggestedContratKey } from '../contrats/ContratsPage'

// Dépôt d'un contrat d'import (ticket 7b164d3f, epic « Imports par API »), sur le modèle
// de « Déposer une version » de l'espace Contrats : le fichier est analysé avant
// l'enregistrement (format reconnu, titre, version déclarée, opérations), un fichier ni
// OpenAPI ni GraphQL est refusé avec le message, le nom de version est proposé. La
// même fenêtre sert à la page « Connecteurs Imports » du menu Réglages et à l'onglet
// Imports (`ImportContractPicker` : « Ajouter » à côté de la liste des contrats, puis le
// contrat déposé est sélectionné).

/** Clé de la liste des contrats d'import : la page et les listes de l'onglet Imports
 * partagent la même requête, relue après chaque dépôt. */
export const IMPORT_CONTRACTS_QUERY = 'importContracts'

export function importContractsQuery(spaceId: string, branchId: string) {
  return {
    queryKey: [IMPORT_CONTRACTS_QUERY, spaceId, branchId],
    queryFn: () => api.listImportContracts(spaceId, branchId),
  }
}

/** Relit la liste des contrats d'import et le brouillon après une écriture. */
export function useInvalidateImportContracts() {
  const queryClient = useQueryClient()
  return () =>
    Promise.all([IMPORT_CONTRACTS_QUERY, 'draft', 'draftChanges'].map((k) => queryClient.invalidateQueries({ queryKey: [k] })))
}

function stem(filename: string): string {
  return filename.replace(/\.[^.]+$/, '')
}

export function ImportContractDialog({
  spaceId,
  branchId,
  contract = null,
  expectedFormat,
  onClose,
  onDone,
}: {
  spaceId: string
  branchId: string
  /** Le contrat à remplacer (ou compléter d'une version) ; absent : un nouveau contrat. */
  contract?: ImportContractItem | null
  /** Le format attendu (un import « API REST » veut un contrat OpenAPI) ; absent : les deux. */
  expectedFormat?: ImportContractFormat
  onClose: () => void
  /** Le dépôt est fait : la clé du contrat, à sélectionner dans une liste. */
  onDone: (key: string) => void
}) {
  const { t } = useTranslation()
  const invalidate = useInvalidateImportContracts()
  const [file, setFile] = useState<{ name: string; content: string } | null>(null)
  const [analysis, setAnalysis] = useState<ImportContractAnalysis | null>(null)
  const [name, setName] = useState('')
  const [key, setKey] = useState('')
  const [keyTouched, setKeyTouched] = useState(false)
  const [version, setVersion] = useState('')
  const [confirmReplace, setConfirmReplace] = useState(false)
  const analyze = useMutation({
    mutationFn: (picked: { name: string; content: string }) =>
      api.analyzeImportContract(spaceId, branchId, {
        filename: picked.name,
        content: picked.content,
        ...(contract ? { key: contract.key } : {}),
      }),
    onSuccess: (result, picked) => {
      setAnalysis(result)
      setVersion(result.suggested_name)
      if (!contract) setName((current) => current || result.title || stem(picked.name))
    },
  })
  const pick = (next: { name: string; content: string }) => {
    setFile(next)
    setAnalysis(null)
    setConfirmReplace(false)
    analyze.mutate(next)
  }
  const shownKey = keyTouched ? key : suggestedContratKey(name)
  const replaces = contract ? contract.versions.some((v) => v.name === version.trim()) : false
  const wrongFormat = !contract && expectedFormat && analysis?.format && analysis.format !== expectedFormat ? analysis.format : null
  const save = useMutation({
    mutationFn: () =>
      contract
        ? api.depositImportContractVersion(spaceId, branchId, contract.key, version.trim(), {
            filename: file!.name,
            content: file!.content,
            replace: replaces,
          })
        : api.createImportContract(spaceId, branchId, {
            key: shownKey.trim(),
            name: name.trim(),
            version: version.trim(),
            filename: file!.name,
            content: file!.content,
          }),
    onSuccess: async (saved) => {
      await invalidate()
      onDone(saved.key)
    },
  })
  const ready =
    !!file &&
    !!analysis?.valid &&
    !wrongFormat &&
    !!version.trim() &&
    (contract ? !replaces || confirmReplace : !!name.trim() && !!shownKey.trim())
  const title = contract ? t('importContractReplaceTitle', { name: contract.name }) : t('importContractDepositTitle')
  const formatLabel = (format: string) => t(`contratFormatLabel.${format}`)
  return (
    <div className="modal-backdrop">
      <div role="dialog" aria-modal="true" aria-label={title} className="panel modal-panel stack">
        <div className="row modal-head">
          <h2>{title}</h2>
          <IconButton icon="close" label={t('close')} onClick={onClose} />
        </div>
        <p className="muted small">
          {contract ? t('importContractReplaceIntro', { format: formatLabel(contract.format) }) : t('importContractDepositIntro')}
        </p>
        <label className="field">
          <span>{t('contratDepositFile')}</span>
          <input
            type="file"
            accept=".yaml,.yml,.json,.graphql,.graphqls"
            aria-label={t('contratDepositFile')}
            onChange={async (e) => {
              const picked = e.target.files?.[0]
              if (!picked) return
              pick({ name: picked.name, content: await picked.text() })
            }}
          />
        </label>
        <ContractPaste onFile={pick} />
        <ErrorList messages={analyze.error ? errorMessages(t, analyze.error) : []} />
        {analysis && !analysis.valid ? (
          <p className="text-danger" role="alert">
            {analysis.error ? translateError(t, { error: analysis.error.code, error_args: { detail: analysis.error.detail } }) : null}
          </p>
        ) : null}
        {analysis?.valid && analysis.format ? (
          <div className="stack stack-tight">
            <p>
              {t('contratDepositRecognized', { format: formatLabel(analysis.format) })}
              {analysis.spec === 'swagger' ? ` ${t('importContractSwagger', { version: analysis.openapi })}` : ''}
              {analysis.title ? ` — ${analysis.title}` : ''}
              {analysis.declared_version ? ` (${analysis.declared_version})` : ''}
            </p>
            {analysis.operations !== undefined && analysis.operations !== null ? (
              <p className="muted small">{t('contratDepositOperations', { count: analysis.operations })}</p>
            ) : null}
            {wrongFormat ? (
              <p className="text-danger" role="alert">
                {t('importContractWrongFormat', { found: formatLabel(wrongFormat), expected: formatLabel(expectedFormat!) })}
              </p>
            ) : null}
            {!contract ? (
              <>
                <label className="field">
                  <span>{t('contratName')}</span>
                  <input className="input" aria-label={t('contratName')} value={name} onChange={(e) => setName(e.target.value)} />
                </label>
                <label className="field">
                  <span>{t('contratKey')}</span>
                  <input
                    className="input mono"
                    aria-label={t('contratKey')}
                    value={shownKey}
                    onChange={(e) => {
                      setKeyTouched(true)
                      setKey(e.target.value.toUpperCase())
                    }}
                  />
                  <span className="muted small">{t('contratKeyHelp')}</span>
                </label>
              </>
            ) : null}
            <label className="field">
              <span>{t('contratVersionName')}</span>
              <input
                className="input mono"
                aria-label={t('contratVersionName')}
                value={version}
                onChange={(e) => {
                  setVersion(e.target.value.toLowerCase())
                  setConfirmReplace(false)
                }}
              />
              <span className="muted small">{t('contratVersionNameHelp')}</span>
            </label>
            {replaces ? (
              <label className="row">
                <input type="checkbox" checked={confirmReplace} onChange={(e) => setConfirmReplace(e.target.checked)} />
                <span>{t('contratReplaceConfirm', { name: version.trim() })}</span>
              </label>
            ) : null}
          </div>
        ) : null}
        <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
        <div className="row modal-foot">
          <button type="button" className="btn" onClick={onClose}>
            {t('cancelEdit')}
          </button>
          <BusyButton
            type="button"
            className="btn btn-primary"
            busy={save.isPending}
            busyText={t('contratDepositing')}
            disabled={!ready}
            onClick={() => save.mutate()}
          >
            {replaces ? t('contratReplace') : t('contratDeposit')}
          </BusyButton>
        </div>
      </div>
    </div>
  )
}

/** La liste des contrats d'import (d'un format) et « Ajouter » à côté : le dépôt se fait
 * dans la fenêtre, puis le contrat déposé est sélectionné. À poser dans l'onglet Imports
 * pour les formats d'API (ticket cca4fc61). */
export function ImportContractPicker({
  spaceId,
  branchId,
  format,
  value,
  onChange,
  readOnly = false,
}: {
  spaceId: string
  branchId: string
  format?: ImportContractFormat
  value: string
  onChange: (key: string) => void
  readOnly?: boolean
}) {
  const { t } = useTranslation()
  const id = useId()
  const [adding, setAdding] = useState(false)
  const list = useQuery(importContractsQuery(spaceId, branchId))
  const contracts = (list.data?.contracts ?? []).filter((c) => !format || c.format === format)
  return (
    <div className="field">
      <label className="field-label" htmlFor={id}>
        {t('importContractPicker')}
      </label>
      <div className="row">
        <select id={id} className="input" value={value} disabled={readOnly} onChange={(e) => onChange(e.target.value)}>
          <option value="">{t('importContractPickerNone')}</option>
          {contracts.map((c) => (
            <option key={c.key} value={c.key}>{`${c.name} (${c.key})`}</option>
          ))}
        </select>
        {!readOnly ? (
          <button type="button" className="btn" onClick={() => setAdding(true)}>
            {t('importContractAddShort')}
          </button>
        ) : null}
      </div>
      <ErrorList messages={list.error ? errorMessages(t, list.error) : []} />
      {adding ? (
        <ImportContractDialog
          spaceId={spaceId}
          branchId={branchId}
          expectedFormat={format}
          onClose={() => setAdding(false)}
          onDone={(key) => {
            setAdding(false)
            onChange(key)
          }}
        />
      ) : null}
    </div>
  )
}
