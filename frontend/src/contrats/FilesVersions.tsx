import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { ContratDetail, ContratVersionItem } from '../apiClient'
import { errorMessages } from '../errors'
import { formatDateTime } from '../format'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { Dialog } from './FilesDialogs'
import { useApplyWrite } from './filesSpec'

// Versions d'un contrat de fichiers (ticket docflow 7a284a06, epic « Contrats de fichiers ») :
// une spécification d'échange vit par versions, chacune avec sa note ; pendant une migration,
// un partenaire lit l'ancienne pendant qu'un autre passe à la nouvelle. Décisions de Gael :
// une nouvelle version part d'une copie de la dernière ; « on ne fige que les anciennes
// versions » (la dernière reste modifiable, même publiée) ; la note est écrite à la main ;
// « mise à jour le … » est affiché, puisque la dernière peut bouger après publication. Pas de
// comparaison entre versions (plus tard).

export function VersionsPanel({
  spaceId,
  branchId,
  contract,
  editable,
  shown,
  onShow,
}: {
  spaceId: string
  branchId: string
  contract: ContratDetail
  editable: boolean
  /** La version affichée par la fiche. */
  shown: string
  onShow: (name: string) => void
}) {
  const { t, i18n } = useTranslation()
  const apply = useApplyWrite(spaceId, branchId, contract.key)
  const versions = contract.versions
  const latest = versions[versions.length - 1]
  const [creating, setCreating] = useState(false)
  const [name, setName] = useState('')
  const [noting, setNoting] = useState(false)
  const create = useMutation({
    mutationFn: () => api.createContratFilesVersion(spaceId, branchId, contract.key, name.trim()),
    onSuccess: async (written) => {
      await apply(written)
      setCreating(false)
      onShow(written.specification.version)
    },
  })
  const updated = (version: ContratVersionItem) => (version.updated_at ? (formatDateTime(version.updated_at, i18n.language) ?? version.updated_at) : '')
  const current = versions.find((v) => v.name === shown) ?? latest
  const frozen = current.name !== latest.name
  return (
    <section className="panel stack stack-tight contrat-files-versions" aria-label={t('contratFilesVersions')}>
      <div className="row contrat-files-versions-head">
        <h2 className="panel-label">{t('contratFilesVersions')}</h2>
        {editable && !creating ? (
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => {
              setName(contract.next_version ?? '')
              create.reset()
              setCreating(true)
            }}
          >
            {t('contratFilesNewVersion')}
          </button>
        ) : null}
      </div>
      {creating ? (
        <form
          className="stack stack-tight contrat-files-new-version"
          onSubmit={(e) => {
            e.preventDefault()
            create.mutate()
          }}
        >
          <div className="row">
            <input
              className="input mono"
              aria-label={t('contratFilesNewVersionName')}
              value={name}
              autoFocus
              onChange={(e) => setName(e.target.value)}
            />
            <BusyButton type="submit" className="btn btn-primary btn-sm" busy={create.isPending} busyText={t('contratSaving')} disabled={!name.trim()}>
              {t('contratFilesCreateVersion')}
            </BusyButton>
            <button type="button" className="btn btn-sm" onClick={() => setCreating(false)}>
              {t('cancelEdit')}
            </button>
          </div>
          <span className="field-hint">{t('contratFilesNewVersionHelp', { latest: latest.name })}</span>
          <ErrorList messages={create.error ? errorMessages(t, create.error) : []} />
        </form>
      ) : null}
      <div className="table-wrap">
        <table className="table contrat-files-table" aria-label={t('contratFilesVersionsTable')}>
          <thead>
            <tr>
              <th>{t('contratFilesVersionCol')}</th>
              <th>{t('contratFilesVersionNote')}</th>
              <th>{t('contratFilesVersionUpdated')}</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {[...versions].reverse().map((version) => {
              const isLatest = version.name === latest.name
              const isShown = version.name === current.name
              return (
                <tr key={version.name} className={isShown ? 'is-selected' : undefined} aria-current={isShown ? 'true' : undefined}>
                  <td>
                    <span className="mono">{version.name}</span>{' '}
                    <span className={`pill ${isLatest ? 'contrat-files-latest' : 'contrat-files-frozen'}`}>
                      {t(isLatest ? 'contratFilesVersionLatest' : 'contratFilesVersionFrozen')}
                    </span>
                  </td>
                  <td className="contrat-files-version-note">{version.note || <span className="muted">—</span>}</td>
                  <td className="muted">{updated(version)}</td>
                  <td className="contrat-files-actions">
                    {isShown ? (
                      <span className="muted small">{t('contratFilesVersionShown')}</span>
                    ) : (
                      <button type="button" className="btn btn-sm" aria-label={t('contratFilesVersionShowLabel', { name: version.name })} onClick={() => onShow(version.name)}>
                        {t('contratFilesVersionShow')}
                      </button>
                    )}
                    {isLatest && editable ? (
                      <button type="button" className="btn btn-sm" onClick={() => setNoting(true)}>
                        {t('contratFilesEditNote')}
                      </button>
                    ) : null}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      {frozen ? (
        <p className="contrat-files-frozen-note" role="note">
          {t('contratFilesFrozenNote', { name: current.name, latest: latest.name })}
        </p>
      ) : null}
      {noting ? <NoteDialog spaceId={spaceId} branchId={branchId} contract={contract} version={latest} onClose={() => setNoting(false)} /> : null}
    </section>
  )
}

/** La note de la dernière version, écrite à la main. */
function NoteDialog({
  spaceId,
  branchId,
  contract,
  version,
  onClose,
}: {
  spaceId: string
  branchId: string
  contract: ContratDetail
  version: ContratVersionItem
  onClose: () => void
}) {
  const { t } = useTranslation()
  const apply = useApplyWrite(spaceId, branchId, contract.key)
  const [note, setNote] = useState(version.note ?? '')
  const save = useMutation({
    mutationFn: () => api.setContratFilesVersionNote(spaceId, branchId, contract.key, version.name, note.trim()),
    onSuccess: async (written) => {
      await apply(written)
      onClose()
    },
  })
  return (
    <Dialog title={t('contratFilesNoteTitle', { name: version.name })} busy={save.isPending} canSave error={save.error} onSave={() => save.mutate()} onClose={onClose}>
      <label className="field">
        <span className="field-label">{t('contratFilesVersionNote')}</span>
        <textarea className="input" rows={5} value={note} autoFocus onChange={(e) => setNote(e.target.value)} />
        <span className="field-hint">{t('contratFilesNoteHelp')}</span>
      </label>
    </Dialog>
  )
}
