import { useId } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { ImportGraphqlCheck, ImportRestTest, ReferentielImportDetail } from '../apiClient'
import { errorMessages } from '../errors'
import { ErrorList } from '../components/ErrorList'
import { ImportContractPicker } from './ImportContractDialog'
import { ApiAuthFields, ApiSecretPanel, ApiSecretSelect, ApiTestRow, CurlBlock, authNote, useApiSecret } from './ApiSourceParts'
import { EMPTY_AUTH, authForKind, checkAuth } from './apiAuth'
import { ApiPaginationFields, paginationNote, withPaginationNote } from './ApiPagination'
import { NO_PAGINATION, checkPagination, paginationDocument } from './apiPagination'
import { graphqlCurl } from './graphqlRequest'
import type { GraphqlDraft, GraphqlField, GraphqlParse } from './graphqlRequest'

// Zone « GraphQL » de l'onglet Imports (ticket 28032759, epic « Imports par API »).
// Gael : « Une fois qu'on a fait ça on implémente également pour faire un appel
// GraphQL. » Reprend la zone « API REST » (`RestSource`) : contrat (GraphQL : SDL ou
// introspection), secret, curl et « Tester » partagés (`ApiSourceParts`). Le contrat
// choisi propose ses champs racine de `Query`, qui préremplissent la requête ; la
// requête et ses variables sont vérifiées par rapport au contrat par le serveur, avant
// tout appel (`check`) : les erreurs s'affichent sous la requête et « Tester » attend.
// Pagination (ticket 1d19915c) : connexion Relay (`ApiPagination`, partagé avec REST).
// Clé d'API et client OAuth2 (ticket 9f2bbf44) : mêmes réglages que REST (`ApiAuthFields`).

export function GraphqlSource({
  spaceId,
  branchId,
  detail,
  readOnly,
  draft,
  onDraft,
  parsed,
  check,
  checkError,
  onTest,
  testing,
  tested,
  testError,
  blocked,
}: {
  spaceId: string
  branchId: string
  detail: ReferentielImportDetail
  readOnly: boolean
  draft: GraphqlDraft
  onDraft: (next: GraphqlDraft) => void
  parsed: GraphqlParse
  /** La vérification de la requête affichée par rapport au contrat (sans appel). */
  check: ImportGraphqlCheck | undefined
  /** Le refus de la vérification : requête illisible, contrat inutilisable… */
  checkError: unknown
  onTest: () => void
  testing: boolean
  tested: ImportRestTest | null
  testError: unknown
  /** Rien ne peut partir en l'état (requête à corriger). */
  blocked: boolean
}) {
  const { t } = useTranslation()
  const id = useId()
  const secret = useApiSecret(detail, draft.secret)
  const fields = useQuery({
    queryKey: ['importContractOperations', spaceId, branchId, draft.contract],
    queryFn: () => api.listImportContractOperations(spaceId, branchId, draft.contract),
    enabled: draft.contract !== '',
    retry: false,
  })
  const ops = fields.data?.operations ?? []
  // Un champ vide n'est pas une erreur à crier : « Tester » attend, l'aide le dit.
  const problem = (field: GraphqlField): string | null => {
    if (parsed.ok) return null
    const found = parsed.problems.find((p) => p.field === field && p.code !== 'required')
    if (!found) return null
    if (found.code === 'url') return t('refImportGraphqlUrlInvalid')
    if (found.code === 'json_syntax') return t('refImportRestJsonSyntax', { detail: found.detail })
    return t('refImportGraphqlVariablesNotObject')
  }
  const queryErrors = [
    ...(checkError ? errorMessages(t, checkError) : []),
    ...(check?.errors ?? []).map((e) =>
      e.line !== null ? t('refImportGraphqlCheckAt', { line: e.line, column: e.column, message: e.message }) : e.message,
    ),
  ]
  const pagination = draft.pagination ?? NO_PAGINATION
  const paginationProblems = checkPagination(pagination, 'graphql')
  const paging = paginationProblems.length === 0 ? paginationDocument(pagination) : null
  const auth = draft.auth ?? EMPTY_AUTH
  const authProblems = checkAuth(auth, secret.auth)
  const curl = parsed.ok
    ? withPaginationNote(
        withPaginationNote(graphqlCurl(parsed.request, secret.auth, auth), paginationNote(t, paging)),
        authNote(t, secret.auth, auth),
      )
    : ''
  // Choisir un autre secret : seuls les réglages de sa catégorie restent.
  const choose = (slug: string, category?: string) =>
    onDraft({ ...draft, secret: slug, auth: authForKind(auth, secret.kindOf(slug, category)) })
  const urlProblem = problem('url')
  const variablesProblem = problem('variables')
  return (
    <section className="stack import-rest" aria-label={t('refImportGraphqlTitle')}>
      <div className="form-grid">
        <ImportContractPicker
          spaceId={spaceId}
          branchId={branchId}
          format="graphql"
          value={draft.contract}
          readOnly={readOnly}
          onChange={(key) => onDraft({ ...draft, contract: key, operation: key === draft.contract ? draft.operation : '' })}
        />
        <ApiSecretSelect state={secret} readOnly={readOnly} onChange={(slug) => choose(slug)} />
      </div>
      <ApiSecretPanel state={secret} onChange={choose} />
      <ApiAuthFields
        auth={secret.auth}
        draft={auth}
        readOnly={readOnly}
        problems={authProblems}
        onChange={(next) => onDraft({ ...draft, auth: next })}
      />
      {draft.contract ? (
        <div className="field">
          <label className="field-label" htmlFor={`${id}-field`}>
            {t('refImportGraphqlField')}
          </label>
          <select
            id={`${id}-field`}
            className="select"
            value={draft.operation}
            disabled={readOnly || fields.isLoading}
            onChange={(e) => {
              const op = ops.find((o) => o.id === e.target.value)
              // Choisir un champ préremplit la requête et ses variables ; l'adresse reste.
              onDraft({
                ...draft,
                operation: e.target.value,
                ...(op
                  ? {
                      query: String(op.request.query ?? ''),
                      variables: JSON.stringify(op.request.variables ?? {}, null, 2),
                    }
                  : {}),
              })
            }}
          >
            <option value="">{t('refImportGraphqlFieldNone')}</option>
            {ops.map((op) => (
              <option key={op.id} value={op.id}>
                {`${op.id}: ${op.type ?? ''}${op.summary ? ` — ${op.summary}` : ''}`}
              </option>
            ))}
            {draft.operation && !ops.some((op) => op.id === draft.operation) ? (
              <option value={draft.operation}>{draft.operation}</option>
            ) : null}
          </select>
          <span className="field-hint">{t('refImportGraphqlFieldHint')}</span>
          <ErrorList messages={fields.error ? errorMessages(t, fields.error) : []} />
        </div>
      ) : null}
      <div className="field">
        <label className="field-label" htmlFor={`${id}-url`}>
          {t('refImportGraphqlUrl')}
        </label>
        <input
          id={`${id}-url`}
          className="input mono"
          value={draft.url}
          readOnly={readOnly}
          placeholder="https://api.exemple.fr/graphql"
          aria-invalid={urlProblem !== null}
          onChange={(e) => onDraft({ ...draft, url: e.target.value })}
        />
        {urlProblem !== null ? (
          <span className="field-error text-danger" role="alert">
            {urlProblem}
          </span>
        ) : null}
        <span className="field-hint">{t('refImportGraphqlUrlHint')}</span>
      </div>
      <div className="field">
        <label className="field-label" htmlFor={`${id}-query`}>
          {t('refImportGraphqlQuery')}
        </label>
        <textarea
          id={`${id}-query`}
          className="textarea mono"
          rows={10}
          spellCheck={false}
          value={draft.query}
          readOnly={readOnly}
          aria-invalid={queryErrors.length > 0}
          aria-describedby={queryErrors.length > 0 ? `${id}-query-error` : `${id}-query-hint`}
          onChange={(e) => onDraft({ ...draft, query: e.target.value })}
        />
        {queryErrors.length > 0 ? (
          <ul id={`${id}-query-error`} className="field-error text-danger" role="alert">
            {queryErrors.map((message, rank) => (
              <li key={rank}>{message}</li>
            ))}
          </ul>
        ) : check?.checked ? (
          <span className="text-ok small" role="status">
            {t('refImportGraphqlCheckOk')}
          </span>
        ) : null}
        <span id={`${id}-query-hint`} className="field-hint">
          {t('refImportGraphqlQueryHint')}
        </span>
      </div>
      <div className="field">
        <label className="field-label" htmlFor={`${id}-variables`}>
          {t('refImportGraphqlVariables')}
        </label>
        <textarea
          id={`${id}-variables`}
          className="textarea mono"
          rows={4}
          spellCheck={false}
          value={draft.variables}
          readOnly={readOnly}
          aria-invalid={variablesProblem !== null}
          onChange={(e) => onDraft({ ...draft, variables: e.target.value })}
        />
        {variablesProblem !== null ? (
          <span className="field-error text-danger" role="alert">
            {variablesProblem}
          </span>
        ) : null}
      </div>
      <ApiPaginationFields
        format="graphql"
        draft={pagination}
        readOnly={readOnly}
        problems={paginationProblems}
        onChange={(pagination) => onDraft({ ...draft, pagination })}
      />
      <CurlBlock curl={curl} />
      <ApiTestRow
        onTest={onTest}
        testing={testing}
        disabled={!parsed.ok || blocked || secret.missing || paginationProblems.length > 0 || authProblems.length > 0}
        tested={tested}
        testError={testError}
      />
    </section>
  )
}
