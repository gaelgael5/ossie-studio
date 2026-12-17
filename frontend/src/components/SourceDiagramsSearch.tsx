import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { FoundDiagram, SourceItem } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from './BusyButton'
import { ErrorList } from './ErrorList'
import { contractParserChosen } from './SourceContractsSearch'
import { useSpaceCapabilities } from '../spaceCapabilities'

// « Rechercher les diagrammes » d'une source Git (ticket docflow ee2949c2), sur le
// modèle de « Rechercher les contrats » : on voit, avant de collecter, les diagrammes
// PlantUML et Mermaid que les parseurs prendraient (un par bloc @start…@end d'un
// fichier PlantUML) ; rien n'est écrit.

const DIAGRAM_PARSERS = ['plantuml', 'mermaid'] as const

/** Au moins un parseur de diagrammes tourne-t-il sur cette source ? (même règle que
 * les contrats : sans liste dans le manifeste, tous les parseurs de code tournent). */
export function anyDiagramParserChosen(source: SourceItem): boolean {
  return DIAGRAM_PARSERS.some((format) => contractParserChosen(source, format))
}

function StatusCell({ diagram, chosen }: { diagram: FoundDiagram; chosen: boolean }) {
  const { t } = useTranslation()
  if (diagram.status === 'invalid') {
    return (
      <span className="text-danger">
        {t('diagramsSearchInvalid')} <code>{diagram.error}</code>
        {diagram.detail ? <span className="mono small"> {diagram.detail}</span> : null}
      </span>
    )
  }
  return (
    <>
      <span>{t('diagramsSearchSupported')}</span>
      {chosen ? null : <div className="muted small">{t('diagramsSearchNotCollected')}</div>}
    </>
  )
}

export function SourceDiagramsSearch({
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
    mutationFn: () => api.searchSourceDiagrams(spaceId, branchId, source.slug),
    onMutate: () => setMessages([]),
    onError: (err) => setMessages(errorMessages(t, err)),
  })
  const diagrams = search.data?.diagrams
  return (
    <section className="panel stack stack-tight" aria-label={t('diagramsSearchTitle')}>
      <p className="panel-label">{t('diagramsSearchTitle')}</p>
      <p className="muted small">{t('diagramsSearchIntro')}</p>
      {!anyDiagramParserChosen(source) ? <p className="muted small">{t('diagramsSearchNotChosen')}</p> : null}
      <ErrorList messages={messages} />
      {canSearch ? (
      <div>
        <BusyButton
          type="button"
          className="btn btn-sm"
          busy={search.isPending}
          busyText={t('diagramsSearchBusy')}
          onClick={() => search.mutate()}
        >
          {t('diagramsSearchRun')}
        </BusyButton>
      </div>
      ) : null}
      {diagrams && diagrams.length === 0 ? <p className="muted">{t('diagramsSearchNone')}</p> : null}
      {diagrams && diagrams.length > 0 ? (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>{t('diagramsSearchPath')}</th>
                <th>{t('diagramsSearchName')}</th>
                <th>{t('diagramsSearchFormat')}</th>
                <th>{t('diagramsSearchKind')}</th>
                <th>{t('diagramsSearchElements')}</th>
                <th>{t('diagramsSearchStatus')}</th>
              </tr>
            </thead>
            <tbody>
              {diagrams.map((d) => (
                <tr key={`${d.path}#${d.block}`}>
                  <td>
                    <span className="mono">{d.path}</span>
                    <div className="muted small">
                      {t('diagramsSearchBlock', { block: d.block, line: d.line })}
                    </div>
                  </td>
                  <td>{d.title}</td>
                  <td>{t(`rawFamily.${d.format}`)}</td>
                  <td>{t(`rawDiagram.kind.${d.kind}`, { defaultValue: d.kind })}</td>
                  <td className="mono">{d.elements}</td>
                  <td>
                    <StatusCell diagram={d} chosen={contractParserChosen(source, d.format)} />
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
