import { useId } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { ImportRestTest, ReferentielImportDetail } from '../apiClient'
import { errorMessages } from '../errors'
import { ErrorList } from '../components/ErrorList'
import { ImportContractPicker } from './ImportContractDialog'
import { ApiAuthFields, ApiSecretPanel, ApiSecretSelect, ApiTestRow, CurlBlock, authNote, useApiSecret } from './ApiSourceParts'
import { authForKind, checkAuth } from './apiAuth'
import type { AuthDraft } from './apiAuth'
import { ApiPaginationFields, paginationNote, withPaginationNote } from './ApiPagination'
import { checkPagination, firstPageRequest, paginationDocument } from './apiPagination'
import type { PaginationDraft } from './apiPagination'
import { restCurl } from './restRequest'
import type { RestParse } from './restRequest'

// Zone « API REST » de l'onglet Imports (ticket cca4fc61, epic « Imports par API »).
// Gael : « le fichier d'exemple est remplacé par une liste de sélection dans laquelle on
// peut choisir un contrat […] À côté du choix du contrat, on choisit le secret […] En
// dessous apparaît un JSON de requêtage […] l'équivalent d'appel REST, un curl. »
// « Tester » demande l'appel au SERVEUR (jamais depuis le navigateur) ; sa réponse
// remplit l'aperçu. Secret, curl et « Tester » : `ApiSourceParts`, partagés avec le
// format « GraphQL » (ticket 28032759) ; réglage de pagination : `ApiPagination`
// (ticket 1d19915c), le curl est alors celui de la première page. Clé d'API et client
// OAuth2 (ticket 9f2bbf44) : leurs réglages non secrets sous le secret (`ApiAuthFields`).

/** Ce que l'écran tient en attente jusqu'à « Enregistrer ». */
export interface RestDraft {
  contract: string
  operation: string
  /** La requête JSON telle que tapée (peut être mal formée). */
  text: string
  secret: string
  /** Le réglage de pagination (ticket 1d19915c). */
  pagination: PaginationDraft
  /** Les réglages non secrets de l'authentification (ticket 9f2bbf44). */
  auth: AuthDraft
}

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
  const id = useId()
  const secret = useApiSecret(detail, draft.secret)
  const operations = useQuery({
    queryKey: ['importContractOperations', spaceId, branchId, draft.contract],
    queryFn: () => api.listImportContractOperations(spaceId, branchId, draft.contract),
    enabled: draft.contract !== '',
    retry: false,
  })
  const ops = operations.data?.operations ?? []
  const problem = parsed.ok
    ? null
    : parsed.problem.code === 'json_syntax'
      ? t('refImportRestJsonSyntax', { detail: parsed.problem.detail })
      : parsed.problem.field === ''
        ? t('refImportRestNotObject')
        : t(`errors.${parsed.problem.code}`, { field: parsed.problem.field })
  const paginationProblems = checkPagination(draft.pagination, 'rest')
  const paging = paginationProblems.length === 0 ? paginationDocument(draft.pagination) : null
  const authProblems = checkAuth(draft.auth, secret.auth)
  const curl = parsed.ok
    ? withPaginationNote(
        withPaginationNote(restCurl(firstPageRequest(parsed.request, paging), secret.auth, draft.auth), paginationNote(t, paging)),
        authNote(t, secret.auth, draft.auth),
      )
    : ''
  // Choisir un autre secret : seuls les réglages de sa catégorie restent.
  const choose = (slug: string, category?: string) =>
    onDraft({ ...draft, secret: slug, auth: authForKind(draft.auth, secret.kindOf(slug, category)) })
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
        <ApiSecretSelect state={secret} readOnly={readOnly} onChange={(slug) => choose(slug)} />
      </div>
      <ApiSecretPanel state={secret} onChange={choose} />
      <ApiAuthFields
        auth={secret.auth}
        draft={draft.auth}
        readOnly={readOnly}
        problems={authProblems}
        onChange={(auth) => onDraft({ ...draft, auth })}
      />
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
      <ApiPaginationFields
        format="rest"
        draft={draft.pagination}
        readOnly={readOnly}
        problems={paginationProblems}
        onChange={(pagination) => onDraft({ ...draft, pagination })}
      />
      <CurlBlock curl={curl} />
      <ApiTestRow
        onTest={onTest}
        testing={testing}
        disabled={!parsed.ok || secret.missing || paginationProblems.length > 0 || authProblems.length > 0}
        tested={tested}
        testError={testError}
      />
    </section>
  )
}
