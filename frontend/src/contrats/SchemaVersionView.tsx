import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import { errorMessages } from '../errors'
import { CodeViewer } from '../components/CodeViewer'
import { ErrorList } from '../components/ErrorList'
import { JsonSchemaTree } from './JsonSchemaTree'

// Affichage d'une version de schéma complémentaire (ticket 91d29a37) : JSON Schema en
// lecture facile (arbre), les autres formats en texte brut — comme GraphQL et WSDL pour
// une version de contrat.

export function SchemaVersionView({
  spaceId,
  branchId,
  contractKey,
  schemaKey,
  name,
}: {
  spaceId: string
  branchId: string
  contractKey: string
  schemaKey: string
  name: string
}) {
  const { t } = useTranslation()
  const [tab, setTab] = useState<'readable' | 'text'>('readable')
  const version = useQuery({
    queryKey: ['contrat-schema-version', spaceId, branchId, contractKey, schemaKey, name],
    queryFn: () => api.getContratSchemaVersion(spaceId, branchId, contractKey, schemaKey, name),
  })
  const data = version.data
  const readable = data !== undefined && data.document !== null && data.document !== undefined
  const showText = !readable || tab === 'text'
  return (
    <section className="panel stack stack-tight" aria-label={t('contratSchemaVersionView', { schema: schemaKey, name })}>
      <p className="panel-label">{t('contratSchemaVersionView', { schema: schemaKey, name })}</p>
      <ErrorList messages={version.error ? errorMessages(t, version.error) : []} />
      {data ? (
        <>
          {readable ? (
            <div className="tabs" role="tablist">
              <button type="button" role="tab" aria-selected={!showText} className={`tab${!showText ? ' active' : ''}`} onClick={() => setTab('readable')}>
                {t('rawContract.tabReadable')}
              </button>
              <button type="button" role="tab" aria-selected={showText} className={`tab${showText ? ' active' : ''}`} onClick={() => setTab('text')}>
                {t('contratRawText')}
              </button>
            </div>
          ) : null}
          {showText ? (
            <CodeViewer value={data.text} label={`${contractKey} ${schemaKey} ${name}`} maxHeight={520} />
          ) : (
            <JsonSchemaTree document={data.document} />
          )}
        </>
      ) : null}
    </section>
  )
}
