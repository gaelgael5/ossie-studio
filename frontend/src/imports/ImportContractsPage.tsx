import { useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api } from '../apiClient'
import { BranchDownloadLink } from '../components/BranchDownloadLink'
import type { ImportContractItem, ImportContractUse } from '../apiClient'
import { ApiRequestError, errorMessages, translateError } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { NoBranchNote } from '../components/NoBranchNote'
import { NoSpaceNote } from '../components/NoSpaceNote'
import { useWorkspace } from '../workspace'
import { ImportContractDialog, importContractsQuery, useInvalidateImportContracts } from './ImportContractDialog'
import { IMPORT_CONTRACTS_WRITE } from './importContractPaths'
import { useSpaceCapabilities } from '../spaceCapabilities'

// Page « Connecteurs Imports » du menu Réglages (ticket 7b164d3f, epic « Imports par
// API »). Gael : « Pour aller voir la liste complète des contrats d'import on peut aussi
// passer par le menu Réglages et aller dans le sous-menu Connecteurs Imports. » La liste
// des contrats d'import de la branche (nom, clé, format, versions, imports qui
// l'utilisent), l'ajout par dépôt d'un fichier, le remplacement, le téléchargement et la
// suppression — refusée pour un contrat utilisé, avec les imports en cause. Les écritures
// vont dans le brouillon. Droits : ceux des imports (référentiels ou cartographie) ; sans
// le droit de les modifier, lecture seule.

export function ImportContractsPage() {
  const { t } = useTranslation()
  const ws = useWorkspace()
  if (!ws.spaceId || !ws.branchId) {
    return (
      <main>
        <h1 className="page-title">{t('importContractsTitle')}</h1>
        {ws.spaceId ? <NoBranchNote spaceId={ws.spaceId} /> : <NoSpaceNote />}
      </main>
    )
  }
  return <ImportContractsScreen spaceId={ws.spaceId} branchId={ws.branchId} />
}

function ownerPath(use: ImportContractUse): string {
  return use.target === 'referentiel'
    ? `/referentiels/${encodeURIComponent(use.owner)}`
    : `/cartographie/types/${encodeURIComponent(use.owner)}`
}

function UseLink({ use }: { use: ImportContractUse }) {
  const { t } = useTranslation()
  return (
    <Link to={ownerPath(use)}>
      {t(`importContractUseTarget.${use.target}`, { owner: use.owner })} › {use.label}
    </Link>
  )
}

function ImportContractsScreen({ spaceId, branchId }: { spaceId: string; branchId: string }) {
  const { t } = useTranslation()
  const caps = useSpaceCapabilities(spaceId).caps
  const editable = IMPORT_CONTRACTS_WRITE.some((c) => caps.includes(c))
  // null : fenêtre fermée ; 'new' : un nouveau contrat ; sinon le contrat à remplacer.
  const [depositing, setDepositing] = useState<ImportContractItem | 'new' | null>(null)
  const list = useQuery(importContractsQuery(spaceId, branchId))
  const contracts = list.data?.contracts ?? []
  return (
    <main>
      <div className="row page-head">
        <h1 className="page-title">{t('importContractsTitle')}</h1>
        {editable ? (
          <button type="button" className="btn btn-primary" onClick={() => setDepositing('new')}>
            {t('importContractAdd')}
          </button>
        ) : null}
      </div>
      <p className="muted">{t('importContractsIntro')}</p>
      {!editable ? <p className="muted small">{t('importContractsReadOnly')}</p> : null}
      <ErrorList messages={list.error ? errorMessages(t, list.error) : []} />
      {(list.data?.problems ?? []).length > 0 ? (
        <ul className="carto-model-warn">
          {list.data!.problems.map((p) => (
            <li key={`${p.path}-${p.code}`}>
              <span className="mono">{p.path}</span> — {translateError(t, { error: p.code, error_args: { detail: p.detail } })}
            </li>
          ))}
        </ul>
      ) : null}
      {list.isSuccess && contracts.length === 0 ? <p className="empty-note">{t('importContractsEmpty')}</p> : null}
      {contracts.length > 0 ? (
        <div className="table-wrap">
          <table className="table" aria-label={t('importContractsTitle')}>
            <thead>
              <tr>
                <th>{t('contratName')}</th>
                <th>{t('contratKey')}</th>
                <th>{t('contratFormat')}</th>
                <th>{t('contratVersion')}</th>
                <th>{t('importContractImports')}</th>
                <th>{t('contratVersionActions')}</th>
              </tr>
            </thead>
            <tbody>
              {contracts.map((c) => (
                <ContractRow
                  key={c.key}
                  spaceId={spaceId}
                  branchId={branchId}
                  contract={c}
                  editable={editable}
                  onReplace={() => setDepositing(c)}
                />
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      {depositing ? (
        <ImportContractDialog
          spaceId={spaceId}
          branchId={branchId}
          contract={depositing === 'new' ? null : depositing}
          onClose={() => setDepositing(null)}
          onDone={() => setDepositing(null)}
        />
      ) : null}
    </main>
  )
}

function ContractRow({
  spaceId,
  branchId,
  contract,
  editable,
  onReplace,
}: {
  spaceId: string
  branchId: string
  contract: ImportContractItem
  editable: boolean
  onReplace: () => void
}) {
  const { t } = useTranslation()
  const invalidate = useInvalidateImportContracts()
  const [confirming, setConfirming] = useState(false)
  const remove = useMutation({
    mutationFn: () => api.deleteImportContract(spaceId, branchId, contract.key),
    onSuccess: invalidate,
    onError: () => setConfirming(false),
  })
  const latest = [...contract.versions].reverse().find((v) => v.available)
  const download = (name: string) => api.importContractDownloadUrl(spaceId, branchId, contract.key, name)
  // Refus d'une suppression : les imports qui utilisent le contrat, nommés.
  const refusedUses =
    remove.error instanceof ApiRequestError && remove.error.body.error === 'import_contract_in_use'
      ? ((remove.error.body.error_args?.uses as ImportContractUse[] | undefined) ?? [])
      : []
  return (
    <tr>
      <td>
        {contract.name}
        {contract.state === 'created' ? <span className="badge carto-badge-new">{t('cartoNew')}</span> : null}
        {contract.state === 'modified' ? <span className="badge badge-warn">{t('cartoUnpublished')}</span> : null}
        {contract.problems.map((p) => (
          <div key={`${p.code}-${p.detail}`} className="carto-model-warn small">
            {translateError(t, { error: p.code, error_args: { detail: p.detail } })}
          </div>
        ))}
      </td>
      <td className="mono">{contract.key}</td>
      <td>{t(`contratFormatLabel.${contract.format}`)}</td>
      <td>
        {contract.versions.length === 0 ? <span className="muted">{t('importContractNoVersion')}</span> : null}
        {contract.versions.map((v, i) => (
          <span key={v.name}>
            {i > 0 ? ', ' : null}
            {v.available ? (
              <BranchDownloadLink className="mono" path={download(v.name)} title={t('importContractDownloadVersion', { name: v.name })}>
                {v.name}
              </BranchDownloadLink>
            ) : (
              <span className="mono">{v.name}</span>
            )}
          </span>
        ))}
      </td>
      <td>
        {contract.use_count === 0 ? (
          <span className="muted">{t('importContractUnused')}</span>
        ) : (
          <>
            {t('importContractUseCount', { count: contract.use_count })}
            <ul className="plain-list small">
              {contract.uses.map((u) => (
                <li key={`${u.target}/${u.owner}/${u.slug}`}>
                  <UseLink use={u} />
                </li>
              ))}
            </ul>
          </>
        )}
      </td>
      <td>
        <span className="row">
          {latest ? (
            <BranchDownloadLink className="btn btn-sm" path={download(latest.name)}>
              {t('contratDownload')}
            </BranchDownloadLink>
          ) : null}
          {editable ? (
            <button type="button" className="btn btn-sm" onClick={onReplace}>
              {t('contratReplace')}
            </button>
          ) : null}
          {editable ? (
            confirming ? (
              <>
                <BusyButton
                  type="button"
                  className="btn btn-sm btn-danger"
                  busy={remove.isPending}
                  busyText={t('contratDeleting')}
                  onClick={() => remove.mutate()}
                >
                  {t('importContractDeleteConfirm')}
                </BusyButton>
                <button type="button" className="btn btn-sm" onClick={() => setConfirming(false)}>
                  {t('cancelEdit')}
                </button>
              </>
            ) : (
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => {
                  remove.reset()
                  setConfirming(true)
                }}
              >
                {t('importContractDelete')}
              </button>
            )
          ) : null}
        </span>
        <ErrorList messages={remove.error ? errorMessages(t, remove.error) : []} />
        {refusedUses.length > 0 ? (
          <div className="small">
            {t('importContractUsedBy')}
            <ul className="plain-list">
              {refusedUses.map((u) => (
                <li key={`${u.target}/${u.owner}/${u.slug}`}>
                  <UseLink use={u} />
                </li>
              ))}
            </ul>
          </div>
        ) : null}
      </td>
    </tr>
  )
}
