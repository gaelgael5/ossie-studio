import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import { globalCapabilities } from '../spaceCapabilities'
import type { CompanionRole, CompanionRolesAdmin } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { CreateButton } from '../components/CreatePanel'
import { ErrorList } from '../components/ErrorList'
import { useSession } from '../hooks'
import { CompanionImportPanel } from './CompanionImportPanel'
import { useSwitchGuard, useUnsaved } from '../referentiels/unsaved'

// Catalogue des rôles d'agent (epic « Compagnons — lot 2 », ticket 35bdf5ea ; Gael : « On
// fait un catalogue de rôles qui sont dans l'application. Un utilisateur choisit un
// rôle. »). Section du back-office des compagnons : créer, modifier, supprimer un rôle.
// Un rôle ne porte que des consignes : ni skills, ni MCP, ni droits.
//
// Les consignes sont un prompt en Markdown, saisi dans une zone de texte et non dans
// l'éditeur visuel : ce que l'administrateur écrit est exactement ce que le compagnon
// reçoit (l'éditeur visuel réécrit le Markdown à l'enregistrement). Elles ne sont
// jamais rendues en HTML ici. Lecture : companions:read ; le reste : companions:write.

const QUERY_KEY = ['companion-roles']
// Le formulaire ouvert déclare sa saisie à la garde de sortie (ticket 2 de l'epic « Ne jamais
// perdre une saisie ») ; le fermer ou ouvrir autre chose à sa place pose la question.
const FORM_ID = 'companion-role-form'

export function CompanionRoles() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const readOnly = !globalCapabilities(useSession().data).includes('companions:write')
  const catalog = useQuery({ queryKey: QUERY_KEY, queryFn: api.getCompanionRoles })
  const [creating, setCreating] = useState(false)
  const [openId, setOpenId] = useState<string | null>(null)
  const [deletingId, setDeletingId] = useState<string | null>(null)
  // Import depuis les TOC de la section « Import par URL ».
  const [importing, setImporting] = useState(false)
  const [notice, setNotice] = useState('')
  const roles = catalog.data?.roles ?? []
  const opened = roles.find((r) => r.id === openId)
  const deleting = roles.find((r) => r.id === deletingId)
  const close = () => {
    setCreating(false)
    setOpenId(null)
    setDeletingId(null)
    setImporting(false)
  }
  const done = async (text: string) => {
    close()
    setNotice(text)
    // La section des règles de choix (ticket ecde63ad) liste les rôles, et un rôle supprimé
    // emporte sa règle : elle se relit.
    void queryClient.invalidateQueries({ queryKey: ['companion-choice-rules'] })
    await queryClient.invalidateQueries({ queryKey: QUERY_KEY })
  }
  const { guard, dialog: guardDialog } = useSwitchGuard()
  const leaving = (go: () => void) => guard([FORM_ID], go)
  const title = t('companionRolesTitle')
  return (
    <section className="panel stack" aria-label={title}>
      {guardDialog}
      <div className="panel-head">
        <h2 className="carto-detail-title">{title}</h2>
        {!readOnly && catalog.data ? (
          <div className="actions">
            {importing ? null : (
              <button
                type="button"
                className="btn"
                onClick={() =>
                  leaving(() => {
                    close()
                    setNotice('')
                    setImporting(true)
                  })
                }
              >
                {t('companionImportButton')}
              </button>
            )}
            <CreateButton
              open={creating || opened !== undefined}
              onOpen={() =>
                leaving(() => {
                  close()
                  setNotice('')
                  setCreating(true)
                })
              }
            >
              {t('companionRoleNew')}
            </CreateButton>
          </div>
        ) : null}
      </div>
      <p className="muted small">{t('companionRolesIntro')}</p>
      <ErrorList messages={catalog.error ? errorMessages(t, catalog.error) : []} />
      {notice ? (
        <p role="status" className="info-note">
          {notice}
        </p>
      ) : null}
      {catalog.data && (creating || opened) ? (
        <RoleForm
          key={opened?.id ?? 'new'}
          role={opened}
          limits={catalog.data.limits}
          readOnly={readOnly}
          onSaved={done}
          onCancel={() => leaving(close)}
        />
      ) : null}
      {importing ? (
        <CompanionImportPanel
          kind="roles"
          create={(c) =>
            api.createCompanionRole({ label: c.name, description: c.description, instructions: c.instructions })
          }
          onDone={async (created, failed) => {
            if (failed === 0) setImporting(false)
            setNotice(created > 0 ? t('companionImportRolesDone', { count: created }) : '')
            void queryClient.invalidateQueries({ queryKey: ['companion-choice-rules'] })
            await queryClient.invalidateQueries({ queryKey: QUERY_KEY })
          }}
          onCancel={close}
        />
      ) : null}
      {deleting ? <DeleteRoleDialog key={deleting.id} role={deleting} onDeleted={done} onCancel={close} /> : null}
      {roles.length > 0 ? (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>{t('companionRoleLabel')}</th>
                <th>{t('companionRoleColUsers')}</th>
                <th>{t('colActions')}</th>
              </tr>
            </thead>
            <tbody>
              {roles.map((role) => (
                <tr key={role.id}>
                  <td>
                    <strong>{role.label}</strong>{' '}
                    {role.instructions ? null : (
                      <span className="badge badge-warn">{t('companionRoleNoInstructions')}</span>
                    )}
                    {role.description ? <div className="muted small">{role.description}</div> : null}
                  </td>
                  <td>{role.users === 0 ? t('companionRoleNoUser') : t('companionRoleUsers', { count: role.users })}</td>
                  <td>
                    <div className="actions">
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={() =>
                          leaving(() => {
                            close()
                            setNotice('')
                            setOpenId(role.id)
                          })
                        }
                      >
                        {readOnly ? t('companionRoleView') : t('companionRoleEdit')}
                      </button>
                      {!readOnly ? (
                        <button
                          type="button"
                          className="btn btn-sm btn-danger"
                          onClick={() =>
                            leaving(() => {
                              close()
                              setNotice('')
                              setDeletingId(role.id)
                            })
                          }
                        >
                          {t('companionRoleDelete')}
                        </button>
                      ) : null}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : catalog.data ? (
        <div className="empty-note">{t('companionRolesEmpty')}</div>
      ) : null}
    </section>
  )
}

/** Création, modification ou (en lecture seule) consultation d'un rôle. */
function RoleForm({
  role,
  limits,
  readOnly,
  onSaved,
  onCancel,
}: {
  role?: CompanionRole
  limits: CompanionRolesAdmin['limits']
  readOnly: boolean
  onSaved: (notice: string) => void
  onCancel: () => void
}) {
  const { t } = useTranslation()
  const [label, setLabel] = useState(role?.label ?? '')
  const [description, setDescription] = useState(role?.description ?? '')
  const [instructions, setInstructions] = useState(role?.instructions ?? '')
  const save = useMutation({
    mutationFn: () => {
      const body = { label, description, instructions }
      return role ? api.updateCompanionRole(role.id, body) : api.createCompanionRole(body)
    },
    onSuccess: (saved) => onSaved(t(role ? 'companionRoleSaved' : 'companionRoleCreated', { label: saved.label })),
  })
  const title = readOnly
    ? t('companionRoleViewTitle', { label })
    : role
      ? t('companionRoleEditTitle')
      : t('companionRoleCreateTitle')
  // Modifié : une valeur diffère de celle de l'ouverture (le rôle, ou un formulaire vide).
  const dirty =
    label !== (role?.label ?? '') || description !== (role?.description ?? '') || instructions !== (role?.instructions ?? '')
  useUnsaved(FORM_ID, { label: title, dirty: !readOnly && dirty, saveable: true, saving: save.isPending }, () =>
    save.mutateAsync(),
  )
  return (
    // Panneau de saisie de la page, élargi : les consignes sont un texte long.
    <section className="panel panel-form panel-form-wide stack" role="region" aria-label={title}>
      <div className="panel-head">
        <h3 className="panel-title">{title}</h3>
        <button type="button" className="btn btn-sm" onClick={onCancel}>
          {readOnly ? t('close') : t('cancel')}
        </button>
      </div>
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault()
          if (!readOnly) save.mutate()
        }}
      >
        <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
        <div className="field">
          <label className="field-label" htmlFor="companion-role-label">
            {t('companionRoleLabel')}
          </label>
          <input
            id="companion-role-label"
            className="input"
            autoComplete="off"
            maxLength={limits.label}
            value={label}
            disabled={readOnly}
            onChange={(e) => setLabel(e.target.value)}
          />
        </div>
        <div className="field">
          <label className="field-label" htmlFor="companion-role-description">
            {t('companionRoleDescription')}
          </label>
          <input
            id="companion-role-description"
            className="input"
            autoComplete="off"
            maxLength={limits.description}
            value={description}
            disabled={readOnly}
            onChange={(e) => setDescription(e.target.value)}
          />
          <span className="field-hint">{t('companionRoleDescriptionHint')}</span>
        </div>
        <div className="field">
          <label className="field-label" htmlFor="companion-role-instructions">
            {t('companionRoleInstructions')}
          </label>
          <textarea
            id="companion-role-instructions"
            className="textarea mono"
            rows={14}
            spellCheck
            maxLength={limits.instructions}
            value={instructions}
            // En lecture seule le texte reste sélectionnable et défilable.
            readOnly={readOnly}
            onChange={(e) => setInstructions(e.target.value)}
          />
          <span className="field-hint">
            {t('companionRoleInstructionsHint')}{' '}
            {t('companionRoleCount', { count: instructions.length, max: limits.instructions })}
          </span>
        </div>
        {!readOnly ? (
          <div className="actions">
            <BusyButton
              type="submit"
              className="btn btn-primary"
              busy={save.isPending}
              busyText={t('companionRoleSaveBusy')}
            >
              {role ? t('companionRoleSave') : t('companionRoleCreate')}
            </BusyButton>
          </div>
        ) : null}
      </form>
    </section>
  )
}

/** Confirmation d'une suppression : dit combien d'utilisateurs ont choisi le rôle. */
function DeleteRoleDialog({
  role,
  onDeleted,
  onCancel,
}: {
  role: CompanionRole
  onDeleted: (notice: string) => void
  onCancel: () => void
}) {
  const { t } = useTranslation()
  // Relu à l'ouverture, sans cache : le nombre d'utilisateurs qui ont choisi ce rôle
  // maintenant, pas celui de la liste affichée depuis un moment.
  const fresh = useQuery({
    queryKey: ['companion-role-usage', role.id],
    queryFn: () => api.getCompanionRole(role.id),
    staleTime: 0,
    gcTime: 0,
  })
  const remove = useMutation({
    mutationFn: () => api.deleteCompanionRole(role.id),
    onSuccess: ({ users }) =>
      onDeleted(
        users > 0
          ? t('companionRoleDeletedUsers', { label: role.label, count: users })
          : t('companionRoleDeleted', { label: role.label }),
      ),
  })
  const users = fresh.data?.users
  const failure = remove.error ?? fresh.error
  return (
    <div className="panel stack" role="alertdialog" aria-label={t('companionRoleDeleteTitle')}>
      <ErrorList messages={failure ? errorMessages(t, failure) : []} />
      <p>{t('companionRoleDeleteConfirmText', { label: role.label })}</p>
      {fresh.error ? null : (
        <p>
          {users === undefined
            ? t('loading')
            : users === 0
              ? t('companionRoleDeleteNoUser')
              : t('companionRoleDeleteUsers', { count: users })}
        </p>
      )}
      <div className="row">
        <BusyButton
          type="button"
          className="btn btn-danger"
          busy={remove.isPending}
          busyText={t('companionRoleDeleteBusy')}
          // Pas de suppression avant d'avoir lu (et montré) le nombre d'utilisateurs.
          disabled={users === undefined}
          onClick={() => remove.mutate()}
        >
          {t('companionRoleDeleteConfirm')}
        </BusyButton>
        <button type="button" className="btn" onClick={onCancel}>
          {t('cancel')}
        </button>
      </div>
    </div>
  )
}
