import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { ContractViewEntry, ContratFormat } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { NoBranchNote } from '../components/NoBranchNote'
import { useWorkspace } from '../workspace'
import { useFieldEdit } from '../formEdits'
import { CONTRAT_FORMATS } from './ContratsPage'

// Section « Vues des contrats » de la page Réglages (ticket 9cfc2116). Gael, 15/12/2026 :
// « Il faut dans l'application, dans Réglages, la possibilité d'ajouter une vue : ajouter
// nouvelle vue du contrat, spécifier le type OpenApi, puis l'utilisateur ajoute la vue
// de la passerelle d'API. » Réservée aux administrateurs (la tuile comme l'API). Le catalogue s'écrit dans le
// brouillon et se publie avec les contrats, que sa validation lit.

export const CONTRACT_VIEWS_QUERY = 'contract-views'

export function ContractViewsSection() {
  const { t } = useTranslation()
  const ws = useWorkspace()
  if (!ws.spaceId || !ws.branchId) {
    return ws.spaceId ? <NoBranchNote spaceId={ws.spaceId} /> : <div className="empty-note">{t('noSpaceYet')}</div>
  }
  return <ViewsScreen spaceId={ws.spaceId} branchId={ws.branchId} />
}

function ViewsScreen({ spaceId, branchId }: { spaceId: string; branchId: string }) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const list = useQuery({
    queryKey: [CONTRACT_VIEWS_QUERY, spaceId, branchId],
    queryFn: () => api.listContractViews(spaceId, branchId),
  })
  const [format, setFormat] = useState<ContratFormat>('openapi')
  const [label, setLabel] = useState('')
  const [filter, setFilter] = useState('')
  const [formatFilter, setFormatFilter] = useState<'all' | ContratFormat>('all')
  // Les fiches des contrats montrent le libellé des vues : relues après chaque écriture.
  const refresh = () =>
    Promise.all(
      [CONTRACT_VIEWS_QUERY, 'contrat', 'contrats', 'draft', 'draftChanges'].map((k) =>
        queryClient.invalidateQueries({ queryKey: [k] }),
      ),
    )
  const create = useMutation({
    mutationFn: () => api.createContractView(spaceId, branchId, format, label.trim()),
    onSuccess: async () => {
      setLabel('')
      await refresh()
    },
  })
  const views = list.data?.views ?? []
  const needle = filter.trim().toLowerCase()
  const shown = views.filter(
    (v) =>
      (formatFilter === 'all' || v.format === formatFilter) &&
      (!needle || v.label.toLowerCase().includes(needle) || v.key.includes(needle)),
  )
  return (
    <div className="stack">
      <p className="muted">{t('contractViewsIntro')}</p>
      {list.data?.state ? <p className="muted small">{t('contractViewsUnpublished')}</p> : null}
      <form
        className="row"
        aria-label={t('contractViewsAdd')}
        onSubmit={(e) => {
          e.preventDefault()
          create.mutate()
        }}
      >
        <label className="field">
          <span>{t('contratFormat')}</span>
          <select className="input" value={format} onChange={(e) => setFormat(e.target.value as ContratFormat)}>
            {CONTRAT_FORMATS.map((f) => (
              <option key={f} value={f}>
                {t(`contratFormatLabel.${f}`)}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>{t('contractViewsLabel')}</span>
          <input className="input" value={label} maxLength={60} onChange={(e) => setLabel(e.target.value)} />
        </label>
        <BusyButton
          type="submit"
          className="btn btn-primary"
          busy={create.isPending}
          busyText={t('contratSaving')}
          disabled={!label.trim()}
        >
          {t('contractViewsAddButton')}
        </BusyButton>
      </form>
      <ErrorList messages={[list.error, create.error].flatMap((e) => (e ? errorMessages(t, e) : []))} />
      {list.isPending ? <p className="muted">{t('loading')}</p> : null}
      {list.isSuccess && views.length === 0 ? <div className="empty-note">{t('contractViewsEmpty')}</div> : null}
      {views.length > 0 ? (
        <>
          <div className="carto-filters row">
            <input
              className="input"
              type="search"
              aria-label={t('contractViewsFilter')}
              placeholder={t('contractViewsFilter')}
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            />
            <div className="carto-filter-group" role="group" aria-label={t('contratFormat')}>
              {(['all', ...CONTRAT_FORMATS] as const).map((value) => (
                <button
                  key={value}
                  type="button"
                  className={`curation-chip${formatFilter === value ? ' active' : ''}`}
                  aria-pressed={formatFilter === value}
                  onClick={() => setFormatFilter(value)}
                >
                  {value === 'all' ? t('contractViewsAllFormats') : t(`contratFormatLabel.${value}`)}
                </button>
              ))}
            </div>
          </div>
          {shown.length === 0 ? <p className="muted">{t('contractViewsNoMatch')}</p> : null}
          {shown.length > 0 ? (
            <div className="table-wrap">
              <table className="table" aria-label={t('contractViewsList')}>
                <thead>
                  <tr>
                    <th>{t('contractViewsLabel')}</th>
                    <th>{t('contratFormat')}</th>
                    <th>{t('contractViewsUses')}</th>
                    <th>{t('contratVersionActions')}</th>
                  </tr>
                </thead>
                <tbody>
                  {shown.map((v) => (
                    <ViewRow key={`${v.format}/${v.key}`} spaceId={spaceId} branchId={branchId} view={v} onChanged={refresh} />
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
        </>
      ) : null}
    </div>
  )
}

function ViewRow({
  spaceId,
  branchId,
  view,
  onChanged,
}: {
  spaceId: string
  branchId: string
  view: ContractViewEntry
  onChanged: () => Promise<unknown>
}) {
  const { t } = useTranslation()
  const [renaming, setRenaming] = useState(false)
  // « Renommer » part du libellé relu, pas de celui du montage (cause C, ticket 133374a1).
  const label = useFieldEdit(view.label)
  const [removing, setRemoving] = useState(false)
  const rename = useMutation({
    mutationFn: (sent: { value: string }) => api.renameContractView(spaceId, branchId, view.format, view.key, sent.value.trim()),
    onSuccess: async (_saved, sent) => {
      setRenaming(false)
      await onChanged()
      label.settle(sent)
    },
  })
  const remove = useMutation({
    mutationFn: () => api.removeContractView(spaceId, branchId, view.format, view.key),
    onSuccess: onChanged,
  })
  return (
    <tr>
      <td>
        {renaming ? (
          <input
            className="input"
            aria-label={t('contractViewsLabel')}
            value={label.value}
            maxLength={60}
            onChange={(e) => label.set(e.target.value)}
            autoFocus
          />
        ) : (
          <>
            {view.label} <span className="pill carto-key">{view.key}</span>
          </>
        )}
        <ErrorList messages={[rename.error, remove.error].flatMap((e) => (e ? errorMessages(t, e) : []))} />
      </td>
      <td>{t(`contratFormatLabel.${view.format}`)}</td>
      <td>{view.uses.length}</td>
      <td>
        <span className="row">
          {renaming ? (
            <>
              <BusyButton
                type="button"
                className="btn btn-sm btn-primary"
                busy={rename.isPending}
                busyText={t('refSaveBusy')}
                disabled={!label.value.trim() || label.value.trim() === view.label}
                onClick={() => rename.mutate(label.sending())}
              >
                {t('refSave')}
              </BusyButton>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => {
                  setRenaming(false)
                  label.discard()
                }}
              >
                {t('cancelEdit')}
              </button>
            </>
          ) : (
            <>
              <button type="button" className="btn btn-sm" onClick={() => setRenaming(true)}>
                {t('contractViewsRename')}
              </button>
              <button type="button" className="btn btn-sm" onClick={() => setRemoving(true)}>
                {t('contratRemove')}
              </button>
            </>
          )}
        </span>
        {removing ? (
          <div className="modal-backdrop">
            <div
              role="alertdialog"
              aria-modal="true"
              aria-label={t('contractViewsRemoveTitle', { label: view.label })}
              className="panel modal-panel stack"
            >
              <h2>{t('contractViewsRemoveTitle', { label: view.label })}</h2>
              {/* Gael (ticket 9cfc2116) : le retrait est permis, la fenêtre prévient en nommant
                  les versions qui portent la vue ; la publication les bloquera. */}
              {view.uses.length === 0 ? (
                <p>{t('contractViewsRemoveUnused')}</p>
              ) : (
                <>
                  <p>{t('contractViewsRemoveUsed', { count: view.uses.length })}</p>
                  <ul>
                    {view.uses.map((u) => (
                      <li key={`${u.contract_key}/${u.version}`}>
                        {t('contractViewsUse', { contract: u.contract_name, key: u.contract_key, version: u.version })}
                      </li>
                    ))}
                  </ul>
                </>
              )}
              <ErrorList messages={remove.error ? errorMessages(t, remove.error) : []} />
              <div className="row modal-foot">
                <button type="button" className="btn" onClick={() => setRemoving(false)}>
                  {t('cancelEdit')}
                </button>
                <BusyButton
                  type="button"
                  className="btn btn-danger"
                  busy={remove.isPending}
                  busyText={t('contratDeleting')}
                  onClick={() => remove.mutate()}
                >
                  {t('contractViewsRemoveConfirm')}
                </BusyButton>
              </div>
            </div>
          </div>
        ) : null}
      </td>
    </tr>
  )
}
