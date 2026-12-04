import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { api } from '../apiClient'
import { errorMessages } from '../errors'
import { ErrorList } from '../components/ErrorList'
import { LabelSlugFields, useLabelSlug } from '../components/LabelSlugFields'
import { CreateButton, CreatePanel } from '../components/CreatePanel'
import { PageHeader, SettingsCrumb } from '../components/PageHeader'

type SecretItem = {
  slug: string
  label: string
  category: string
  updated_at: string
  used_by: number
}

// Secret Listmonk (ticket 5d38be0c) : un utilisateur d'API et un jeton, saisis à part,
// que le serveur range ensemble.
const USER_TOKEN = 'user_token'

/** Les libellés des deux champs d'une catégorie « user_token » : ceux d'une catégorie qui a
 * les siens (client OAuth2, ticket 9f2bbf44 : identifiant et secret du client), sinon
 * « Utilisateur d'API » et « Jeton ». */
function pairLabels(t: TFunction, category: string) {
  return {
    user: t(`secretApiUser_${category}`, { defaultValue: t('secretApiUser') }),
    value: t(`secretApiToken_${category}`, { defaultValue: t('secretApiToken') }),
    hint: t(`secretApiUserHint_${category}`, { defaultValue: t('secretApiUserHint') }),
  }
}

function SecretRow({
  secret,
  categoryName,
  pair,
  invalidate,
  onError,
}: {
  secret: SecretItem
  categoryName: string
  /** La catégorie se saisit en deux champs (utilisateur d'API et jeton). */
  pair: boolean
  invalidate: () => void
  onError: (err: unknown) => void
}) {
  const { t } = useTranslation()
  const labels = pairLabels(t, secret.category)
  const [label, setLabel] = useState(secret.label)
  const [newValue, setNewValue] = useState('')
  const [newUser, setNewUser] = useState('')
  // Suppression irréversible (la valeur chiffrée est perdue) : confirmée en ligne.
  const [confirming, setConfirming] = useState(false)

  const rename = useMutation({
    mutationFn: () => api.updateSecretLabel(secret.slug, label.trim()),
    onSuccess: invalidate,
    onError,
  })
  const replaceValue = useMutation({
    mutationFn: () => api.replaceSecretValue(secret.slug, newValue, pair ? newUser : undefined),
    onSuccess: () => {
      setNewValue('')
      setNewUser('')
      invalidate()
    },
    onError,
  })
  const remove = useMutation({
    mutationFn: () => api.deleteSecret(secret.slug),
    onSuccess: invalidate,
    onError: (err: unknown) => {
      setConfirming(false)
      onError(err)
    },
  })

  return (
    <tr>
      <td>
        {/* Le slug est l'identité du secret : il ne se modifie jamais. */}
        <code>{secret.slug}</code>
      </td>
      <td>
        <div className="field-inline">
          <input
            className="input"
            aria-label={t('colLabel')}
            value={label}
            onChange={(e) => setLabel(e.target.value)}
          />
          <button
            type="button"
            className="btn btn-sm"
            disabled={rename.isPending || !label.trim()}
            onClick={() => rename.mutate()}
          >
            {t('renameSecret')}
          </button>
        </div>
      </td>
      <td>{categoryName}</td>
      <td>{t('usedByValue', { count: secret.used_by })}</td>
      <td>
        {/* Un champ et ses boutons : alignés sur le champ, comme la colonne du libellé. */}
        <div className="field-inline">
          {pair ? (
            <input
              className="input"
              aria-label={labels.user}
              placeholder={labels.user}
              value={newUser}
              onChange={(e) => setNewUser(e.target.value)}
            />
          ) : null}
          <input
            type="password"
            className="input"
            aria-label={pair ? labels.value : t('newValuePlaceholder')}
            placeholder={t('newValuePlaceholder')}
            value={newValue}
            onChange={(e) => setNewValue(e.target.value)}
          />
          <button
            type="button"
            className="btn btn-sm"
            disabled={replaceValue.isPending || !newValue || (pair && !newUser.trim())}
            onClick={() => replaceValue.mutate()}
          >
            {t('replace')}
          </button>
          {confirming ? null : (
            <button type="button" className="btn btn-sm btn-danger" onClick={() => setConfirming(true)}>
              {t('delete')}
            </button>
          )}
        </div>
        {confirming ? (
          <div className="stack stack-tight" role="alert">
            <span>{t('deleteSecretConfirm', { label: secret.label, slug: secret.slug })}</span>
            <span className="actions">
              <button
                type="button"
                className="btn btn-sm btn-danger"
                disabled={remove.isPending}
                onClick={() => remove.mutate()}
              >
                {t('confirmDelete')}
              </button>
              <button type="button" className="btn btn-sm" onClick={() => setConfirming(false)}>
                {t('cancel')}
              </button>
            </span>
          </div>
        ) : null}
      </td>
    </tr>
  )
}

export function SecretsPage() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [messages, setMessages] = useState<string[]>([])
  const [creating, setCreating] = useState(false)
  const openCreate = () => {
    setMessages([])
    setCreating(true)
  }
  const closeCreate = () => {
    setCreating(false)
    pair.reset()
    setValue('')
    setApiUser('')
  }
  const pair = useLabelSlug()
  const [apiUser, setApiUser] = useState('')
  const [category, setCategory] = useState('')
  const [value, setValue] = useState('')

  const list = useQuery({ queryKey: ['secrets'], queryFn: () => api.listSecrets() })
  const invalidate = () => queryClient.invalidateQueries({ queryKey: ['secrets'] })
  const onError = (err: unknown) => setMessages(errorMessages(t, err))

  const categories = list.data?.categories ?? {}
  const defaultCategory = category || Object.keys(categories)[0] || ''
  const inputs = list.data?.category_inputs ?? {}
  const isPair = inputs[defaultCategory] === USER_TOKEN
  const pairLabel = pairLabels(t, defaultCategory)

  const create = useMutation({
    // La catégorie AFFICHÉE (la première par défaut) : sans toucher la liste,
    // `category` est vide et le serveur refuserait.
    mutationFn: () =>
      api.createSecret({
        slug: pair.finalSlug,
        label: pair.label,
        category: defaultCategory,
        value,
        ...(isPair ? { username: apiUser } : {}),
      }),
    onSuccess: async () => {
      closeCreate()
      await invalidate()
    },
    onError,
  })


  return (
    <main>
      <PageHeader
        breadcrumb={<SettingsCrumb />}
        title={t('secretsTitle')}
        subtitle={t('secretsIntro')}
        actions={
          <CreateButton open={creating} onOpen={openCreate}>
            {t('newSecretButton')}
          </CreateButton>
        }
      />
      <ErrorList messages={messages} />
      {creating ? (
        <div className="page-section">
          <CreatePanel title={t('addSecret')} onCancel={closeCreate}>
            <form
              className="stack"
              onSubmit={(e) => {
                e.preventDefault()
                setMessages([])
                create.mutate()
              }}
            >
              <LabelSlugFields idPrefix="secret" state={pair} labelText={t('colLabel')} slugText={t('slugLabel')} />
              <div className="field">
                <label className="field-label" htmlFor="category">
                  {t('categoryLabel')}
                </label>
                <select
                  id="category"
                  className="select"
                  value={defaultCategory}
                  onChange={(e) => setCategory(e.target.value)}
                >
                  {Object.entries(categories).map(([slugCat, name]) => (
                    <option key={slugCat} value={slugCat}>
                      {name}
                    </option>
                  ))}
                </select>
              </div>
              {isPair ? (
                <div className="field">
                  <label className="field-label" htmlFor="api-user">
                    {pairLabel.user}
                  </label>
                  <input id="api-user" className="input" autoComplete="off" value={apiUser} onChange={(e) => setApiUser(e.target.value)} />
                  <span className="field-hint">{pairLabel.hint}</span>
                </div>
              ) : null}
              <div className="field">
                <label className="field-label" htmlFor="value">
                  {isPair ? pairLabel.value : t('valueLabel')}
                </label>
                <input
                  id="value"
                  className="input"
                  type="password"
                  value={value}
                  onChange={(e) => setValue(e.target.value)}
                />
              </div>
              <div>
                <button type="submit" className="btn btn-primary" disabled={create.isPending}>
                  {t('save')}
                </button>
              </div>
            </form>
          </CreatePanel>
        </div>
      ) : null}

      <div className="page-body">
        {list.data && list.data.secrets.length > 0 ? (
          <div className="panel table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>{t('colSlug')}</th>
                  <th>{t('colLabel')}</th>
                  <th>{t('colCategory')}</th>
                  <th>{t('colUsedBy')}</th>
                  <th>{t('colActions')}</th>
                </tr>
              </thead>
              <tbody>
                {list.data.secrets.map((s) => (
                  <SecretRow
                    key={s.slug}
                    secret={s}
                    categoryName={categories[s.category] ?? s.category}
                    pair={inputs[s.category] === USER_TOKEN}
                    invalidate={invalidate}
                    onError={(err) => {
                      setMessages([])
                      onError(err)
                    }}
                  />
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="empty-note">{t('noSecrets')}</div>
        )}
      </div>

    </main>
  )
}
