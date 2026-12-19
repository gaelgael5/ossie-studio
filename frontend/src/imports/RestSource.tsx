import { useId, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { ImportContractOperation, ImportRestTest, ReferentielImportDetail } from '../apiClient'
import { errorMessages } from '../errors'
import { ErrorList } from '../components/ErrorList'
import { ImportContractPicker } from './ImportContractDialog'
import { ApiConnectionNotice, ApiConnectionSelect, ApiTestRow, CurlBlock, authNote, useApiConnection } from './ApiSourceParts'
import { ApiPaginationFields, paginationNote, withPaginationNote } from './ApiPagination'
import { checkPagination, firstPageRequest, paginationDocument } from './apiPagination'
import type { PaginationDraft } from './apiPagination'
import { legacyPathFor, pathUnder } from './apiTarget'
import { restCurl } from './restRequest'
import type { RestParse } from './restRequest'

// Zone « API REST » de l'onglet Imports (ticket cca4fc61, epic « Imports par API »).
// Gael : « le fichier d'exemple est remplacé par une liste de sélection dans laquelle on
// peut choisir un contrat […] En dessous apparaît un JSON de requêtage […] l'équivalent
// d'appel REST, un curl. » « Tester » demande l'appel au SERVEUR (jamais depuis le
// navigateur) ; sa réponse remplit l'aperçu. Connexion, curl et « Tester » :
// `ApiSourceParts`, partagés avec le format « GraphQL » (ticket 28032759) ; réglage de
// pagination : `ApiPagination` (ticket 1d19915c), le curl est alors celui de la première
// page. Depuis le ticket 06e4a2f2, l'import cite une connexion d'API de l'espace (adresse
// de base, authentification, secret) et sa requête n'en porte que le chemin (`path`).

/** Ce que l'écran tient en attente jusqu'à « Enregistrer ». */
export interface RestDraft {
  contract: string
  operation: string
  /** La requête JSON telle que tapée (peut être mal formée). */
  text: string
  /** Le slug de la connexion d'API de l'espace ; vide : aucune. */
  connection: string
  /** Le réglage de pagination (ticket 1d19915c). */
  pagination: PaginationDraft
}

/** La requête préremplie depuis une opération du contrat : son chemin rapporté à
 * l'adresse de base de la connexion quand l'adresse du contrat est sous elle ; sinon le
 * chemin du contrat tel quel, et `outside` le signale (à corriger à la main). */
function prefill(op: ImportContractOperation, base: string): { request: Record<string, unknown>; outside: boolean } {
  if (!op.url || !base) return { request: op.request, outside: false }
  const path = pathUnder(op.url, base)
  if (path === null) return { request: op.request, outside: /^https?:\/\//i.test(op.url) }
  return { request: { ...op.request, path }, outside: false }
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
  const connection = useApiConnection(spaceId, detail, draft.connection)
  // L'adresse du contrat n'est pas sous celle de la connexion : le chemin est à revoir.
  const [outsideUrl, setOutsideUrl] = useState('')
  const operations = useQuery({
    queryKey: ['importContractOperations', spaceId, branchId, draft.contract],
    queryFn: () => api.listImportContractOperations(spaceId, branchId, draft.contract),
    enabled: draft.contract !== '',
    retry: false,
  })
  const ops = operations.data?.operations ?? []
  // Ancien format (adresse complète, ticket 06e4a2f2) : le chemin proposé suit la connexion
  // choisie, tant qu'il n'a pas été changé à la main.
  const legacyUrl = typeof detail.request?.url === 'string' ? detail.request.url : ''
  const chooseConnection = (slug: string) => {
    const base = connection.choices.find((c) => c.slug === slug)?.base_url ?? ''
    const before = legacyUrl ? legacyPathFor(legacyUrl, connection.base) : null
    const after = legacyUrl ? legacyPathFor(legacyUrl, base) : null
    const text =
      parsed.ok && before !== null && after !== null && parsed.request.path === before
        ? JSON.stringify({ ...parsed.data, path: after }, null, 2)
        : draft.text
    onDraft({ ...draft, connection: slug, text })
  }
  const problem = parsed.ok
    ? null
    : parsed.problem.code === 'json_syntax'
      ? t('refImportRestJsonSyntax', { detail: parsed.problem.detail })
      : parsed.problem.field === ''
        ? t('refImportRestNotObject')
        : t(`errors.${parsed.problem.code}`, { field: parsed.problem.field })
  const paginationProblems = checkPagination(draft.pagination, 'rest')
  const paging = paginationProblems.length === 0 ? paginationDocument(draft.pagination) : null
  const curl =
    parsed.ok && connection.base
      ? withPaginationNote(
          withPaginationNote(
            restCurl(firstPageRequest(parsed.request, paging), connection.base, connection.auth, connection.settings),
            paginationNote(t, paging),
          ),
          authNote(t, connection.auth, connection.settings),
        )
      : ''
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
        <ApiConnectionSelect state={connection} readOnly={readOnly} onChange={chooseConnection} />
      </div>
      <ApiConnectionNotice state={connection} detail={detail} />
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
              // Choisir une opération préremplit la requête (paramètres d'exemple du contrat),
              // son chemin rapporté à l'adresse de base de la connexion.
              const filled = op ? prefill(op, connection.base) : null
              setOutsideUrl(filled?.outside && op?.url ? op.url : '')
              onDraft({ ...draft, operation: e.target.value, text: filled ? JSON.stringify(filled.request, null, 2) : draft.text })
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
          {outsideUrl ? (
            <span className="field-hint text-warn" role="status">
              {t('refImportApiPrefillOutside', { url: outsideUrl, base: connection.base })}
            </span>
          ) : null}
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
      <CurlBlock curl={curl} empty={parsed.ok && !connection.base ? t('refImportApiCurlNoConnection') : undefined} />
      <ApiTestRow
        onTest={onTest}
        testing={testing}
        disabled={!parsed.ok || draft.connection === '' || connection.missing || paginationProblems.length > 0}
        tested={tested}
        testError={testError}
      />
    </section>
  )
}
