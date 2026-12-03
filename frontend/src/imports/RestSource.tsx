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
import { ImportContractPicker } from './ImportContractDialog'
import { restCurl } from './restRequest'
import type { RestAuth, RestParse } from './restRequest'

// Zone « API REST » de l'onglet Imports (ticket cca4fc61, epic « Imports par API »).
// Gael : « le fichier d'exemple est remplacé par une liste de sélection dans laquelle on
// peut choisir un contrat […] À côté du choix du contrat, on choisit le secret […] En
// dessous apparaît un JSON de requêtage […] l'équivalent d'appel REST, un curl. »
// « Tester » demande l'appel au SERVEUR (jamais depuis le navigateur) ; sa réponse
// remplit l'aperçu. Le secret se choisit (ou se crée sur place, comme sur les autres
// écrans) ; l'écran n'en connaît que la référence, le curl l'écrit `***`.

/** Ce que l'écran tient en attente jusqu'à « Enregistrer ». */
export interface RestDraft {
  contract: string
  operation: string
  /** La requête JSON telle que tapée (peut être mal formée). */
  text: string
  secret: string
}

const SECRETS_QUERY = ['secrets', 'import-rest']

export function RestSource({
  spaceId,
  branchId,
  detail,
  readOnly,
  draft,
  onDraft,
  parsed,
  onTest,
  testing,
  tested,
  testError,
}: {
  spaceId: string
  branchId: string
  detail: ReferentielImportDetail
  readOnly: boolean
  draft: RestDraft
  onDraft: (next: RestDraft) => void
  parsed: RestParse
  onTest: () => void
  testing: boolean
  /** La dernière réponse de « Tester » (statut, durée, nombre d'éléments). */
  tested: ImportRestTest | null
  testError: unknown
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const id = useId()
  const session = useSession()
  const canCreateSecret = sessionCapabilities(session.data).includes('secrets:write')
  // Les secrets utilisables : ceux des catégories que l'appel sait porter (Bearer, Basic).
  const usable = detail.secret_categories ?? {}
  const secrets = useQuery({ queryKey: SECRETS_QUERY, queryFn: () => api.listSecrets(), retry: false })
  const choices = (secrets.data?.secrets ?? []).filter((s) => s.category in usable)
  const chosen = choices.find((s) => s.slug === draft.secret)
  const category = chosen?.category ?? (draft.secret === detail.secret ? detail.secret_category : null)
  const auth: RestAuth = !draft.secret ? null : category && usable[category] ? usable[category] : 'other'
  const missing = draft.secret !== '' && draft.secret === detail.secret && detail.secret_missing === true
  const operations = useQuery({
    queryKey: ['importContractOperations', spaceId, branchId, draft.contract],
    queryFn: () => api.listImportContractOperations(spaceId, branchId, draft.contract),
    enabled: draft.contract !== '',
    retry: false,
  })
  const ops = operations.data?.operations ?? []
  // Création d'un secret sur place, puis sélection (comme le serveur de mail, les forges).
  const [creating, setCreating] = useState(false)
  const pair = useLabelSlug()
  const [kind, setKind] = useState('api_token')
  const [username, setUsername] = useState('')
  const [value, setValue] = useState('')
  const basic = usable[kind] === 'basic'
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
      onDraft({ ...draft, secret: created.slug })
      setCreating(false)
      pair.reset()
      setUsername('')
      setValue('')
      await queryClient.invalidateQueries({ queryKey: ['secrets'] })
    },
  })
  const problem = parsed.ok
    ? null
    : parsed.problem.code === 'json_syntax'
      ? t('refImportRestJsonSyntax', { detail: parsed.problem.detail })
      : parsed.problem.field === ''
        ? t('refImportRestNotObject')
        : t(`errors.${parsed.problem.code}`, { field: parsed.problem.field })
  const curl = parsed.ok ? restCurl(parsed.request, auth) : ''
  return (
    <section className="stack import-rest" aria-label={t('refImportRestTitle')}>
      <div className="form-grid">
        <ImportContractPicker
          spaceId={spaceId}
          branchId={branchId}
          format="openapi"
          value={draft.contract}
          readOnly={readOnly}
          onChange={(key) => onDraft({ ...draft, contract: key, operation: key === draft.contract ? draft.operation : '' })}
        />
        <div className="field">
          <label className="field-label" htmlFor={`${id}-secret`}>
            {t('refImportRestSecret')}
          </label>
          <div className="field-inline">
            <select
              id={`${id}-secret`}
              className="select"
              value={draft.secret}
              disabled={readOnly}
              onChange={(e) => onDraft({ ...draft, secret: e.target.value })}
            >
              <option value="">{t('refImportRestSecretNone')}</option>
              {choices.map((s) => (
                <option key={s.slug} value={s.slug}>{`${s.label} (${s.slug})`}</option>
              ))}
              {draft.secret && !chosen ? (
                // Le secret désigné, hors de la liste : supprimé, ou secrets illisibles.
                <option value={draft.secret}>
                  {missing ? t('refImportRestSecretGone', { secret: draft.secret }) : draft.secret}
                </option>
              ) : null}
            </select>
            {!readOnly && canCreateSecret ? (
              <button
                type="button"
                className="btn"
                aria-label={t('newSecretTitle')}
                title={t('newSecretTitle')}
                onClick={() => setCreating((v) => !v)}
              >
                +
              </button>
            ) : null}
          </div>
          <span className="field-hint">{t('refImportRestSecretHint')}</span>
        </div>
      </div>
      {missing ? (
        <p className="text-warn" role="alert">
          {t('refImportRestSecretMissing', { secret: draft.secret })}
        </p>
      ) : null}
      {creating ? (
        <fieldset className="fieldset">
          <legend>{t('newSecretTitle')}</legend>
          <ErrorList messages={create.error ? errorMessages(t, create.error) : []} />
          <LabelSlugFields idPrefix={`${id}-ns`} state={pair} labelText={t('colLabel')} slugText={t('slugLabel')} />
          <div className="field">
            <label className="field-label" htmlFor={`${id}-ns-kind`}>
              {t('refImportRestSecretKind')}
            </label>
            <select id={`${id}-ns-kind`} className="select" value={kind} onChange={(e) => setKind(e.target.value)}>
              {Object.keys(usable).map((cat) => (
                <option key={cat} value={cat}>
                  {t(`refImportRestSecretKind_${cat}`, { defaultValue: secrets.data?.categories[cat] ?? cat })}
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
      {draft.contract ? (
        <div className="field">
          <label className="field-label" htmlFor={`${id}-operation`}>
            {t('refImportRestOperation')}
          </label>
          <select
            id={`${id}-operation`}
            className="select"
            value={draft.operation}
            disabled={readOnly || operations.isLoading}
            onChange={(e) => {
              const op = ops.find((o) => o.id === e.target.value)
              // Choisir une opération préremplit la requête (paramètres d'exemple du contrat).
              onDraft({ ...draft, operation: e.target.value, text: op ? JSON.stringify(op.request, null, 2) : draft.text })
            }}
          >
            <option value="">{t('refImportRestOperationNone')}</option>
            {ops.map((op) => (
              <option key={op.id} value={op.id}>
                {op.summary ? `${op.id} — ${op.summary}` : op.id}
              </option>
            ))}
            {draft.operation && !ops.some((op) => op.id === draft.operation) ? (
              <option value={draft.operation}>{draft.operation}</option>
            ) : null}
          </select>
          <span className="field-hint">{t('refImportRestOperationHint')}</span>
          <ErrorList messages={operations.error ? errorMessages(t, operations.error) : []} />
        </div>
      ) : null}
      <div className="field">
        <label className="field-label" htmlFor={`${id}-request`}>
          {t('refImportRestRequest')}
        </label>
        <textarea
          id={`${id}-request`}
          className="textarea mono"
          rows={12}
          spellCheck={false}
          value={draft.text}
          readOnly={readOnly}
          aria-invalid={problem !== null}
          aria-describedby={problem !== null ? `${id}-request-error` : `${id}-request-hint`}
          onChange={(e) => onDraft({ ...draft, text: e.target.value })}
        />
        {problem !== null ? (
          <span id={`${id}-request-error`} className="field-error text-danger" role="alert">
            {problem}
          </span>
        ) : null}
        <span id={`${id}-request-hint`} className="field-hint">
          {t('refImportRestRequestHint')}
        </span>
      </div>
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
      <div className="row">
        <BusyButton
          type="button"
          className="btn btn-primary"
          busy={testing}
          busyText={t('refImportRestTestBusy')}
          disabled={!parsed.ok || missing}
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
      </div>
      <ErrorList messages={testError ? errorMessages(t, testError) : []} />
    </section>
  )
}
