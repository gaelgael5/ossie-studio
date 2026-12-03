import { useId, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api, sessionCapabilities } from '../apiClient'
import type { ImportRestTest, ReferentielImportDetail } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { CopyButton } from '../components/CopyButton'
import { ErrorList } from '../components/ErrorList'
import { LabelSlugFields, useLabelSlug } from '../components/LabelSlugFields'
import { useSession } from '../hooks'
import type { RestAuth } from './restRequest'

// Ce que les formats d'API de l'onglet Imports partagent : « API REST » (ticket cca4fc61)
// et « GraphQL » (ticket 28032759). Le secret se choisit (ou se crée sur place, comme sur
// les autres écrans) ; l'écran n'en connaît que la référence, le curl l'écrit `***`.
// « Tester » demande l'appel au SERVEUR (jamais depuis le navigateur).

const SECRETS_QUERY = ['secrets', 'import-rest']

/** Les secrets utilisables (catégories que l'appel sait porter : Bearer, Basic), celui
 * choisi, l'authentification qu'il porte (pour le curl), et s'il a disparu. */
export function useApiSecret(detail: ReferentielImportDetail, secret: string) {
  const usable = detail.secret_categories ?? {}
  const secrets = useQuery({ queryKey: SECRETS_QUERY, queryFn: () => api.listSecrets(), retry: false })
  const choices = (secrets.data?.secrets ?? []).filter((s) => s.category in usable)
  const chosen = choices.find((s) => s.slug === secret)
  const category = chosen?.category ?? (secret === detail.secret ? detail.secret_category : null)
  const auth: RestAuth = !secret ? null : category && usable[category] ? usable[category] : 'other'
  const missing = secret !== '' && secret === detail.secret && detail.secret_missing === true
  const [creating, setCreating] = useState(false)
  return { usable, categories: secrets.data?.categories ?? {}, choices, chosen, auth, missing, secret, creating, setCreating }
}

export type ApiSecret = ReturnType<typeof useApiSecret>

/** La liste des secrets, et « + » qui ouvre la création sur place. */
export function ApiSecretSelect({
  state,
  readOnly,
  onChange,
}: {
  state: ApiSecret
  readOnly: boolean
  onChange: (secret: string) => void
}) {
  const { t } = useTranslation()
  const id = useId()
  const session = useSession()
  const canCreateSecret = sessionCapabilities(session.data).includes('secrets:write')
  return (
    <div className="field">
      <label className="field-label" htmlFor={`${id}-secret`}>
        {t('refImportRestSecret')}
      </label>
      <div className="field-inline">
        <select
          id={`${id}-secret`}
          className="select"
          value={state.secret}
          disabled={readOnly}
          onChange={(e) => onChange(e.target.value)}
        >
          <option value="">{t('refImportRestSecretNone')}</option>
          {state.choices.map((s) => (
            <option key={s.slug} value={s.slug}>{`${s.label} (${s.slug})`}</option>
          ))}
          {state.secret && !state.chosen ? (
            // Le secret désigné, hors de la liste : supprimé, ou secrets illisibles.
            <option value={state.secret}>
              {state.missing ? t('refImportRestSecretGone', { secret: state.secret }) : state.secret}
            </option>
          ) : null}
        </select>
        {!readOnly && canCreateSecret ? (
          <button
            type="button"
            className="btn"
            aria-label={t('newSecretTitle')}
            title={t('newSecretTitle')}
            onClick={() => state.setCreating((v) => !v)}
          >
            +
          </button>
        ) : null}
      </div>
      <span className="field-hint">{t('refImportRestSecretHint')}</span>
    </div>
  )
}

/** Sous la ligne contrat / secret : l'alerte du secret disparu, et la création d'un
 * secret sur place, puis sa sélection. */
export function ApiSecretPanel({ state, onChange }: { state: ApiSecret; onChange: (secret: string) => void }) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const id = useId()
  const pair = useLabelSlug()
  const [kind, setKind] = useState('api_token')
  const [username, setUsername] = useState('')
  const [value, setValue] = useState('')
  const basic = state.usable[kind] === 'basic'
  const create = useMutation({
    mutationFn: () =>
      api.createSecret({
        slug: pair.finalSlug,
        label: pair.label.trim(),
        category: kind,
        value,
        ...(basic ? { username: username.trim() } : {}),
      }),
    onSuccess: async (created) => {
      onChange(created.slug)
      state.setCreating(false)
      pair.reset()
      setUsername('')
      setValue('')
      await queryClient.invalidateQueries({ queryKey: ['secrets'] })
    },
  })
  return (
    <>
      {state.missing ? (
        <p className="text-warn" role="alert">
          {t('refImportRestSecretMissing', { secret: state.secret })}
        </p>
      ) : null}
      {state.creating ? (
        <fieldset className="fieldset">
          <legend>{t('newSecretTitle')}</legend>
          <ErrorList messages={create.error ? errorMessages(t, create.error) : []} />
          <LabelSlugFields idPrefix={`${id}-ns`} state={pair} labelText={t('colLabel')} slugText={t('slugLabel')} />
          <div className="field">
            <label className="field-label" htmlFor={`${id}-ns-kind`}>
              {t('refImportRestSecretKind')}
            </label>
            <select id={`${id}-ns-kind`} className="select" value={kind} onChange={(e) => setKind(e.target.value)}>
              {Object.keys(state.usable).map((cat) => (
                <option key={cat} value={cat}>
                  {t(`refImportRestSecretKind_${cat}`, { defaultValue: state.categories[cat] ?? cat })}
                </option>
              ))}
            </select>
          </div>
          {basic ? (
            <div className="field">
              <label className="field-label" htmlFor={`${id}-ns-user`}>
                {t('refImportRestSecretUser')}
              </label>
              <input
                id={`${id}-ns-user`}
                className="input"
                autoComplete="off"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
              />
            </div>
          ) : null}
          <div className="field">
            <label className="field-label" htmlFor={`${id}-ns-value`}>
              {basic ? t('refImportRestSecretPassword') : t('refImportRestSecretToken')}
            </label>
            <input
              id={`${id}-ns-value`}
              className="input"
              type="password"
              autoComplete="new-password"
              value={value}
              onChange={(e) => setValue(e.target.value)}
            />
          </div>
          <div>
            <BusyButton
              type="button"
              className="btn"
              busy={create.isPending}
              busyText={t('refSaveBusy')}
              disabled={!pair.label.trim() || !pair.finalSlug || !value || (basic && !username.trim())}
              onClick={() => create.mutate()}
            >
              {t('createAndSelect')}
            </BusyButton>
          </div>
        </fieldset>
      ) : null}
    </>
  )
}

/** L'équivalent curl, en lecture seule, avec « Copier » ; `curl` vide : la requête est à
 * corriger. */
export function CurlBlock({ curl }: { curl: string }) {
  const { t } = useTranslation()
  const id = useId()
  return (
    <div className="field">
      <div className="row">
        <span className="field-label" id={`${id}-curl`}>
          {t('refImportRestCurl')}
        </span>
        {curl ? <CopyButton text={curl} /> : null}
      </div>
      {curl ? (
        <pre className="code-block" aria-labelledby={`${id}-curl`}>
          {curl}
        </pre>
      ) : (
        <p className="muted small">{t('refImportRestCurlNone')}</p>
      )}
    </div>
  )
}

/** « Tester », le statut de la dernière réponse, ou le refus du serveur. */
export function ApiTestRow({
  onTest,
  testing,
  disabled,
  tested,
  testError,
}: {
  onTest: () => void
  testing: boolean
  disabled: boolean
  tested: ImportRestTest | null
  testError: unknown
}) {
  const { t } = useTranslation()
  return (
    <>
      <div className="row">
        <BusyButton
          type="button"
          className="btn btn-primary"
          busy={testing}
          busyText={t('refImportRestTestBusy')}
          disabled={disabled}
          onClick={onTest}
        >
          {t('refImportRestTest')}
        </BusyButton>
        {tested && !testError ? (
          <span className="text-ok small" role="status">
            {t('refImportRestTested', {
              status: tested.status,
              reason: tested.reason,
              duration: tested.duration_ms,
              count: tested.count,
            })}
          </span>
        ) : null}
        {tested && !testError && tested.pagination && tested.pagination !== 'none' ? (
          // Pagination (ticket 1d19915c) : « Tester » n'a lu que la première page.
          <span className="small raw-break" role="status">
            {tested.next ? t('refImportApiNextFound', { next: tested.next }) : t('refImportApiSinglePage')}
          </span>
        ) : null}
      </div>
      <ErrorList messages={testError ? errorMessages(t, testError) : []} />
    </>
  )
}
