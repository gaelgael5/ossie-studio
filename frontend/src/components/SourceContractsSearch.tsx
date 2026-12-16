import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { FoundContract, SourceItem } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from './BusyButton'
import { ErrorList } from './ErrorList'
import { useSpaceCapabilities } from '../spaceCapabilities'

// « Rechercher les contrats » d'une source Git (ticket docflow 56be38c6). Gael,
// 18/11/2026 : « dans la partie raw parsing de répertoire git il faut la
// possibilité de chercher et trouver les contrats openapi ». On voit, avant de
// collecter, ce que les parseurs de contrats prendraient ; rien n'est écrit.
// Les contrats GraphQL et WSDL s'y ajoutent (ticket e98c93a1), puis Avro (a4aa2865).

/** Les parseurs de contrats, par format (le format d'un contrat trouvé est l'id
 * de son parseur). */
const CONTRACT_PARSERS = ['openapi', 'graphql', 'wsdl', 'avro'] as const

/** Les parseurs qui tournent sur la source : ceux de son profil de parsing, résolus
 * par le serveur (08/12/2026), sinon la liste de son manifeste ; null : tous. */
export function sourceParsers(source: SourceItem | undefined): string[] | null {
  const value = source?.parsers !== undefined ? source.parsers : source?.parameters?.parsers
  return Array.isArray(value) ? value.filter((v): v is string => typeof v === 'string') : null
}

/** Le parseur de ce format tourne-t-il sur cette source ? Sans liste dans le
 * manifeste, tous les parseurs de code tournent (dont ceux des contrats) ; un profil
 * supprimé n'en fait tourner aucun. */
export function contractParserChosen(source: SourceItem, format: string): boolean {
  const parsers = sourceParsers(source)
  if (parsers === null) return true
  const profileFollowed = typeof source.parameters?.parsing_profile === 'string'
  return (parsers.length === 0 && !profileFollowed) || parsers.includes(format)
}

/** Au moins un parseur de contrats tourne-t-il sur cette source ? */
export function anyContractParserChosen(source: SourceItem): boolean {
  return CONTRACT_PARSERS.some((format) => contractParserChosen(source, format))
}

/** Le format dit en clair : la version pour OpenAPI, le nom pour les autres. */
function formatLabel(contract: FoundContract): string {
  if (contract.format === 'graphql') return 'GraphQL'
  if (contract.format === 'wsdl') return 'WSDL'
  if (contract.format === 'avro') return 'Avro'
  return contract.openapi ? `OpenAPI ${contract.openapi}` : 'OpenAPI'
}

function StatusCell({ contract, chosen }: { contract: FoundContract; chosen: boolean }) {
  const { t } = useTranslation()
  const notCollected = chosen ? null : (
    <div className="muted small">{t('contractsSearchNotCollected')}</div>
  )
  if (contract.status === 'supported') {
    return (
      <>
        <span>{t('contractsSearchSupported')}</span>
        {notCollected}
      </>
    )
  }
  if (contract.status === 'unsupported') {
    return <span className="muted">{t('contractsSearchUnsupported')}</span>
  }
  return (
    <span className="text-danger">
      {t('contractsSearchInvalid')} <code>{contract.error}</code>
    </span>
  )
}

export function SourceContractsSearch({
  spaceId,
  branchId,
  source,
}: {
  spaceId: string
  branchId: string
  source: SourceItem
}) {
  const { t } = useTranslation()
  const [messages, setMessages] = useState<string[]>([])
  // La recherche passe par la route `…-search` d'une source, sous `sources:collect`, lu
  // dans CET espace (ticket 86c29891).
  const canSearch = useSpaceCapabilities(spaceId).can('sources:collect')
  const search = useMutation({
    mutationFn: () => api.searchSourceContracts(spaceId, branchId, source.slug),
    onMutate: () => setMessages([]),
    onError: (err) => setMessages(errorMessages(t, err)),
  })
  const contracts = search.data?.contracts
  return (
    <section className="panel stack stack-tight" aria-label={t('contractsSearchTitle')}>
      <p className="panel-label">{t('contractsSearchTitle')}</p>
      <p className="muted small">{t('contractsSearchIntro')}</p>
      {!anyContractParserChosen(source) ? <p className="muted small">{t('contractsSearchNotChosen')}</p> : null}
      <ErrorList messages={messages} />
      {canSearch ? (
      <div>
        <BusyButton
          type="button"
          className="btn btn-sm"
          busy={search.isPending}
          busyText={t('contractsSearchBusy')}
          onClick={() => search.mutate()}
        >
          {t('contractsSearchRun')}
        </BusyButton>
      </div>
      ) : null}
      {contracts && contracts.length === 0 ? (
        <p className="muted">{t('contractsSearchNone')}</p>
      ) : null}
      {contracts && contracts.length > 0 ? (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>{t('contractsSearchPath')}</th>
                <th>{t('contractsSearchName')}</th>
                <th>{t('contractsSearchVersion')}</th>
                <th>{t('contractsSearchFormat')}</th>
                <th>{t('contractsSearchStatus')}</th>
              </tr>
            </thead>
            <tbody>
              {contracts.map((c) => (
                <tr key={c.path}>
                  <td className="mono">{c.path}</td>
                  <td>{c.title}</td>
                  <td className="mono">{c.version}</td>
                  <td className="mono">{formatLabel(c)}</td>
                  <td>
                    <StatusCell contract={c} chosen={contractParserChosen(source, c.format)} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </section>
  )
}
