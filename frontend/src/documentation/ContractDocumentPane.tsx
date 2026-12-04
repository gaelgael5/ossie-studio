import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { sessionCapabilities } from '../apiClient'
import type { DocumentationDirectory, DocumentationDocument } from '../apiClient'
import { ContratDocumentView } from '../contrats/ContratDocumentView'
import { contratDocumentPath } from '../contrats/paths'
import { useSession } from '../hooks'
import { DirectoryTrail } from './DocumentPane'
import { NatureIcon } from './NatureIcon'

// Un document d'un contrat, ouvert depuis le répertoire virtuel « Contrats » (ticket
// cdebc9cc). Il s'affiche comme dans l'espace Contrats — avec le même composant — et s'y
// rédige là où il s'y rédige : un document rédigé, avec le droit d'écrire les contrats ;
// un document marqué depuis raw se lit seulement. Il ne se déplace ni ne se supprime
// d'ici : il reste dans son contrat.

export function ContractDocumentPane({
  spaceId,
  branchId,
  document,
  directories,
  onOpenDirectory,
}: {
  spaceId: string
  branchId: string
  /** Un document virtuel : `contract` est renseigné. */
  document: DocumentationDocument
  directories: DocumentationDirectory[]
  onOpenDirectory: (id: string) => void
}) {
  const { t } = useTranslation()
  const editable = sessionCapabilities(useSession().data).includes('contrats:write')
  const contract = document.contract
  if (!contract) return null
  return (
    <section className="doc-pane" aria-label={document.title}>
      <DirectoryTrail directory={document.directory} directories={directories} onOpen={onOpenDirectory} />
      <div className="row doc-pane-head">
        <NatureIcon nature={document.nature} />
        <h2 className="doc-pane-title">{document.title}</h2>
        <div className="row doc-pane-actions">
          <Link className="btn" to={contratDocumentPath(contract.key, contract.document)}>
            {t('documentationOpenContract')}
          </Link>
        </div>
      </div>
      <p className="muted small doc-pane-meta">
        {t('documentationContractDocumentMeta', { contract: contract.name })} · <span className="mono">{document.path}</span>
      </p>
      <ContratDocumentView
        spaceId={spaceId}
        branchId={branchId}
        contractKey={contract.key}
        documentKey={contract.document}
        editable={editable}
      />
    </section>
  )
}
