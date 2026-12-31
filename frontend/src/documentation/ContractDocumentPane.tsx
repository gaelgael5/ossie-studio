import { useTranslation } from 'react-i18next'
import type { DocumentationDirectory, DocumentationDocument } from '../apiClient'
import { ContratDocumentView } from '../contrats/ContratDocumentView'
import { contratDocumentPath } from '../contrats/paths'
import { OriginLink } from '../navigation/origin'
import { DirectoryTrail } from './DocumentPane'
import { NatureIcon } from './NatureIcon'
import { useSpaceCapabilities } from '../spaceCapabilities'
import { useOpenedDocument } from '../search/recents'

// Un document d'un contrat, ouvert depuis le répertoire virtuel « Contrats » (ticket
// cdebc9cc). Il s'affiche comme dans l'espace Contrats — avec le même composant — et s'y
// rédige là où il s'y rédige : un document rédigé, avec le droit d'écrire les contrats ;
// un document marqué depuis raw se lit seulement. Il ne se déplace ni ne se supprime
// d'ici : il reste dans son contrat. « Ouvrir le contrat » retient d'où l'on part : le
// retour ramène ici, filtres et sélection compris (ticket 0a5b6031).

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
  const editable = useSpaceCapabilities(spaceId).can('contrats:write')
  const contract = document.contract
  useOpenedDocument(
    spaceId,
    contract
      ? {
          documentType: 'contrat_document',
          name: document.title || contract.document,
          url: contratDocumentPath(contract.key, contract.document),
          context: contract.name,
        }
      : null,
  )
  if (!contract) return null
  return (
    <section className="doc-pane" aria-label={document.title}>
      <DirectoryTrail directory={document.directory} directories={directories} onOpen={onOpenDirectory} />
      <div className="row doc-pane-head">
        <NatureIcon nature={document.nature} />
        <h2 className="doc-pane-title">{document.title}</h2>
        <div className="row doc-pane-actions">
          <OriginLink className="btn" to={contratDocumentPath(contract.key, contract.document)}>
            {t('documentationOpenContract')}
          </OriginLink>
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
