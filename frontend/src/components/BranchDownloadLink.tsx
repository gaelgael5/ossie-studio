import { useState, type MouseEvent, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import { withDraftView } from '../draftView'
import { errorMessages } from '../errors'
import { downloadBlob } from './downloadText'

// Le téléchargement d'un fichier rendu par une route de branche (ticket E4) : un contrat, son
// PDF, un fichier joint. Le fichier est lu au clic dans la vue choisie pour la branche
// (« Publiée » ajoute `view=published`), même si la vue a changé depuis l'affichage de la
// page. Un refus du serveur est écrit à côté du lien : rien n'est téléchargé à la place.

interface Props {
  /** L'adresse brute de la route (`api.contratVersionPdfUrl(…)`…), sans la vue. */
  path: string
  /** Le nom du fichier ; à défaut, celui que donne le serveur. */
  filename?: string
  className?: string
  title?: string
  'aria-label'?: string
  children: ReactNode
}

export function BranchDownloadLink({ path, filename, children, ...rest }: Props) {
  const { t } = useTranslation()
  const [failure, setFailure] = useState<unknown>(null)
  const onClick = async (event: MouseEvent<HTMLAnchorElement>) => {
    event.preventDefault()
    setFailure(null)
    try {
      const file = await api.downloadBranchFile(path)
      downloadBlob(filename || file.filename, file.blob)
    } catch (error) {
      setFailure(error)
    }
  }
  return (
    <>
      {/* L'adresse affichée suit la vue du moment (copier le lien) ; le clic relit la vue. */}
      <a {...rest} href={withDraftView(path, 'GET')} download={filename ?? true} onClick={(e) => void onClick(e)}>
        {children}
      </a>
      {failure ? (
        <span role="alert" className="text-danger small">
          {errorMessages(t, failure).join(' ')}
        </span>
      ) : null}
    </>
  )
}
