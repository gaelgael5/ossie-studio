import type { DocumentationContract, DocumentationDirectory, DocumentationDocument } from '../apiClient'

// Répertoires virtuels de l'arborescence (ticket cdebc9cc). Gael : « Les contrats qui
// contiennent des documents sont visibles en virtuel comme pour les thèmes. » La
// documentation d'un contrat reste dans l'espace Contrats : l'écran l'ajoute à
// l'arborescence, sous un répertoire « Contrats » — un sous-répertoire par contrat, ses
// documents dedans. Rien n'y est créé, déplacé ni supprimé ; rien n'est écrit sous
// `documentation/`.

/** L'identité du répertoire virtuel « Contrats ». Un vrai répertoire ne peut pas la porter :
 *  son nom n'a que des minuscules, des chiffres et des tirets. */
export const CONTRACTS_DIRECTORY = '@contrats'

/** Une identité (répertoire ou document) rangée dans un répertoire virtuel. */
export function isVirtualId(id: string): boolean {
  return id === CONTRACTS_DIRECTORY || id.startsWith(`${CONTRACTS_DIRECTORY}/`)
}

export function contractDirectoryId(contractKey: string): string {
  return `${CONTRACTS_DIRECTORY}/${contractKey}`
}

export function contractDocumentId(contractKey: string, documentKey: string): string {
  return `${contractDirectoryId(contractKey)}/${documentKey}`
}

/**
 * Les répertoires et les documents virtuels des contrats documentés, sous la forme de ceux
 * de l'arborescence : les filtres, le tri et la sélection s'y appliquent sans cas à part.
 * Aucun contrat documenté : rien, pas même le répertoire « Contrats ».
 */
export function contractEntries(
  contracts: DocumentationContract[],
  title: string,
): { directories: DocumentationDirectory[]; documents: DocumentationDocument[] } {
  const documented = contracts.filter((c) => c.documents.length > 0)
  if (documented.length === 0) return { directories: [], documents: [] }
  const directories: DocumentationDirectory[] = [
    { id: CONTRACTS_DIRECTORY, parent: '', slug: CONTRACTS_DIRECTORY, title, state: null, virtual: 'contracts' },
  ]
  const documents: DocumentationDocument[] = []
  for (const contract of documented) {
    const directory = contractDirectoryId(contract.key)
    directories.push({
      id: directory,
      parent: CONTRACTS_DIRECTORY,
      slug: contract.key,
      title: contract.name || contract.key,
      state: null,
      virtual: 'contract',
      contract: contract.key,
    })
    for (const document of contract.documents) {
      const written = document.nature === 'local'
      documents.push({
        id: contractDocumentId(contract.key, document.key),
        directory,
        slug: document.key,
        nature: document.nature,
        title: document.subject || document.key,
        // Où le document vit vraiment : dans le contrat, ou dans la source collectée.
        path: written
          ? `contrats/${contract.key.toLowerCase()}/documents/${document.key}.md`
          : `${document.source} · ${document.path}`,
        files: [],
        readonly: true,
        problems: [],
        state: null,
        contract: { key: contract.key, name: contract.name || contract.key, document: document.key },
      })
    }
  }
  return { directories, documents }
}
