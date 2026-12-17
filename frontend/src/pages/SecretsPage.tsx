import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { api } from '../apiClient'
import type { SecretRow as SecretData } from '../apiClient'
import { errorMessages } from '../errors'
import { useGlobalCan, useSession } from '../hooks'
import { ErrorList } from '../components/ErrorList'
import { LabelSlugFields, useLabelSlug } from '../components/LabelSlugFields'
import { CreateButton, CreatePanel } from '../components/CreatePanel'
import { PageHeader, SettingsCrumb } from '../components/PageHeader'

// Deux écrans, les mêmes gestes (ticket 8b109524) : les secrets sans propriétaire, que
// l'administrateur gère et peut partager avec tout le monde (`admin`), et « Mes secrets »,
// ceux de la personne connectée (`mine`). Seule l'adresse de l'API change.
type Scope = 'admin' | 'mine'

/** `used_by` : le nombre d'objets de l'application qui désignent le secret (administrateur). */
type SecretItem = SecretData & { used_by?: number }

const SOURCES = {
  admin: {
    queryKey: ['secrets'],
    list: () => api.listSecrets(),
    create: api.createSecret,
    replaceValue: api.replaceSecretValue,
    rename: api.updateSecretLabel,
    remove: api.deleteSecret,
  },
  mine: {
    // Sous « secrets » : une création faite ailleurs (bouton « + ») rafraîchit aussi la liste.
    queryKey: ['secrets', 'mine'],
    list: api.listMySecrets,
    create: api.createMySecret,
    replaceValue: api.replaceMySecretValue,
    rename: api.updateMySecretLabel,
    remove: api.deleteMySecret,
  },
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

/** Les cibles autorisées d'un secret sans propriétaire (faille H4) : partagé, il ne part
 * que vers elles, pour tout le monde (l'administrateur compris). Une par ligne ; le
 * serveur les normalise, et la liste rendue remplace la saisie (clé du composant). */
function SecretTargets({
  secret,
  canWrite,
  invalidate,
  onError,
}: {
  secret: SecretItem
  canWrite: boolean
  invalidate: () => void
  onError: (err: unknown) => void
}) {
  const { t } = useTranslation()
  const saved = secret.allowed_targets ?? []
  const [text, setText] = useState(saved.join('\n'))
  const save = useMutation({
    mutationFn: () =>
      api.setSecretTargets(
        secret.slug,
        text
          .split('\n')
          .map((line) => line.trim())
          .filter(Boolean),
      ),
    onSuccess: invalidate,
    onError,
  })
  const id = `targets-${secret.slug}`
  return (
    <div className="field">
      <label className="field-label" htmlFor={id}>
        {t('secretTargetsLabel')}
        {secret.shared && saved.length === 0 ? (
          <>
            {' '}
            <span className="badge badge-warn" title={t('secretTargetsNoneHint')}>
              {t('secretTargetsNone')}
            </span>
          </>
        ) : null}
      </label>
      {canWrite ? (
        <>
          <textarea
            id={id}
            className="textarea"
            rows={Math.max(2, saved.length)}
            value={text}
            onChange={(e) => setText(e.target.value)}
          />
          <span className="field-hint">{t('secretTargetsHint')}</span>
          <div>
            <button
              type="button"
              className="btn btn-sm"
              disabled={save.isPending || text === saved.join('\n')}
              onClick={() => save.mutate()}
            >
              {t('secretTargetsSave')}
            </button>
          </div>
        </>
      ) : (
        <>
          <ul id={id}>
            {saved.map((target) => (
              <li key={target}>
                <code>{target}</code>
              </li>
            ))}
          </ul>
          <span className="field-hint">{t('secretTargetsAdminOnly')}</span>
        </>
      )}
    </div>
  )
}

function SecretRow({
  scope,
  secret,
  categoryName,
  pair,
  invalidate,
  onError,
}: {
  scope: Scope
  secret: SecretItem
  categoryName: string
  /** La catégorie se saisit en deux champs (utilisateur d'API et jeton). */
  pair: boolean
  invalidate: () => void
  onError: (err: unknown) => void
}) {
  const { t } = useTranslation()
  // « Mes secrets » est ouvert à tous (routes sans capacité) ; l'écran de l'application,
  // lui, écrit avec `secrets:write`.
  const canWrite = useGlobalCan()('secrets:write') || scope === 'mine'
  const isAdmin = useSession().data?.is_admin === true
  const source = SOURCES[scope]
  const labels = pairLabels(t, secret.category)
  const [label, setLabel] = useState(secret.label)
  const [newValue, setNewValue] = useState('')
  const [newUser, setNewUser] = useState('')
  // Suppression irréversible (la valeur chiffrée est perdue) : confirmée en ligne.
  const [confirming, setConfirming] = useState(false)

  const rename = useMutation({
    mutationFn: () => source.rename(secret.slug, label.trim()),
    onSuccess: invalidate,
    onError,
  })
  // Partagé : toute personne connectée peut choisir le secret, sans jamais voir sa valeur.
  const share = useMutation({
    mutationFn: (shared: boolean) => api.setSecretShared(secret.slug, shared),
    onSuccess: invalidate,
    onError,
  })
  const replaceValue = useMutation({
    mutationFn: () => source.replaceValue(secret.slug, newValue, pair ? newUser : undefined),
    onSuccess: () => {
      setNewValue('')
      setNewUser('')
      invalidate()
    },
    onError,
  })
  const remove = useMutation({
    mutationFn: () => source.remove(secret.slug),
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
        {canWrite ? (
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
        ) : (
          secret.label
        )}
      </td>
      <td>{categoryName}</td>
      {scope === 'admin' ? (
        <>
          <td>{t('usedByValue', { count: secret.used_by ?? 0 })}</td>
          <td>
            <label className="check" title={t('secretSharedHint')}>
              <input
                type="checkbox"
                checked={secret.shared}
                disabled={share.isPending || !canWrite}
                onChange={(e) => share.mutate(e.target.checked)}
              />
              {t('secretSharedWithAll')}
            </label>
            {/* La liste vient du serveur (normalisée, complétée au partage) : un
                changement remonte le composant avec elle. */}
            {/* Seul l'administrateur de l'instance pose les cibles (faille H11). */}
            <SecretTargets
              key={(secret.allowed_targets ?? []).join('\n')}
              secret={secret}
              canWrite={isAdmin}
              invalidate={invalidate}
              onError={onError}
            />
            {/* Décision de Gael (ticket 1491e6ba) : un secret d'import au partage jamais
                réglé ne sert plus les imports des autres personnes ; marqué ici pour que
                l'administrateur le règle (partager, ou partager puis retirer). */}
            {secret.sharing_unsettled ? (
              <span className="badge badge-warn" title={t('secretSharingUnsettledHint')}>
                {t('secretSharingUnsettled')}
              </span>
            ) : null}
            {/* Les imports publiés qui attendent ce réglage, avant tout refus (ticket
                666d7d9a) : nommés dans les espaces visibles, comptés ailleurs. */}
            {secret.cited_by?.length || secret.cited_elsewhere ? (
              <div className="muted">
                {t('secretCitedBy')}
                <ul>
                  {(secret.cited_by ?? []).map((c) => (
                    <li key={`${c.space}/${c.branch}/${c.target}/${c.owner}/${c.import}`}>
                      {t(c.target === 'referentiel' ? 'secretCitedByReferentiel' : 'secretCitedByCarto', {
                        space: c.space,
                        branch: c.branch,
                        owner: c.owner,
                        label: c.label,
                      })}
                    </li>
                  ))}
                  {secret.cited_elsewhere ? (
                    <li>{t('secretCitedElsewhere', { count: secret.cited_elsewhere })}</li>
                  ) : null}
                </ul>
              </div>
            ) : null}
          </td>
        </>
      ) : null}
      <td>
        {canWrite ? (
        <>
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
        </>
        ) : null}
      </td>
    </tr>
  )
}

/** Les secrets de l'application, gérés par l'administrateur des secrets. */
export function SecretsPage() {
  return <SecretsScreen scope="admin" />
}

/** « Mes secrets » : ceux de la personne connectée, ouverts à tous sans capacité. */
export function MySecretsPage() {
  return <SecretsScreen scope="mine" />
}

function SecretsScreen({ scope }: { scope: Scope }) {
  const { t } = useTranslation()
  const source = SOURCES[scope]
  const mine = scope === 'mine'
  const canWrite = useGlobalCan()('secrets:write') || mine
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

  const list = useQuery<{
    secrets: SecretItem[]
    categories: Record<string, string>
    category_inputs: Record<string, string>
  }>({ queryKey: source.queryKey, queryFn: source.list })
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
      source.create({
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
        breadcrumb={mine ? undefined : <SettingsCrumb />}
        title={t(mine ? 'mySecretsTitle' : 'secretsTitle')}
        subtitle={t(mine ? 'mySecretsIntro' : 'secretsIntro')}
        actions={
          canWrite ? (
            <CreateButton open={creating} onOpen={openCreate}>
              {t('newSecretButton')}
            </CreateButton>
          ) : undefined
        }
      />
      <ErrorList messages={messages} />
      {creating && canWrite ? (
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
                  {mine ? null : (
                    <>
                      <th>{t('colUsedBy')}</th>
                      <th>{t('colShared')}</th>
                    </>
                  )}
                  <th>{t('colActions')}</th>
                </tr>
              </thead>
              <tbody>
                {list.data.secrets.map((s) => (
                  <SecretRow
                    key={s.slug}
                    scope={scope}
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
          <div className="empty-note">{t(mine ? 'noMySecrets' : 'noSecrets')}</div>
        )}
      </div>

    </main>
  )
}
