import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'

// Zone de dépôt du fichier d'un contrat (ticket ac698745, Gael : « il faudrait un
// glisser-déposer pour uploader le contrat »). Le fichier déposé ou choisi suit le même
// chemin : lu en texte, puis analysé par l'appelant. Un seul fichier à la fois ; un
// dossier ou un fichier vide est refusé avant toute analyse, avec un message.

export interface PickedFile {
  name: string
  content: string
}

/** Le refus d'une liste de fichiers déposés, ou null si elle est acceptable. */
export function refusal(files: readonly File[], items?: DataTransferItemList | null): string | null {
  if (files.length === 0) return 'contratDropNone'
  if (files.length > 1) return 'contratDropOne'
  const entry = items?.[0]?.webkitGetAsEntry?.()
  if (entry?.isDirectory) return 'contratDropFolder'
  if ((files[0] as File).size === 0) return 'contratDropEmpty'
  return null
}

export function ContractDropZone({ onFile }: { onFile: (file: PickedFile) => void }) {
  const { t } = useTranslation()
  const input = useRef<HTMLInputElement>(null)
  const [over, setOver] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const take = async (files: readonly File[], items?: DataTransferItemList | null) => {
    const refused = refusal(files, items)
    setError(refused)
    if (refused) return
    const file = files[0] as File
    try {
      onFile({ name: file.name, content: await file.text() })
    } catch {
      // Un dossier déposé sans entrée lisible échoue à la lecture.
      setError('contratDropFolder')
    }
  }

  return (
    <div className="stack stack-tight">
      <div
        role="button"
        tabIndex={0}
        aria-label={t('contratDropZone')}
        className={`contract-drop${over ? ' contract-drop-over' : ''}`}
        onClick={() => input.current?.click()}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault()
            input.current?.click()
          }
        }}
        onDragOver={(e) => {
          e.preventDefault()
          setOver(true)
        }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => {
          e.preventDefault()
          setOver(false)
          void take(Array.from(e.dataTransfer.files), e.dataTransfer.items)
        }}
      >
        {t('contratDropZone')}
      </div>
      <input
        ref={input}
        type="file"
        hidden
        aria-label={t('contratDepositFile')}
        onChange={(e) => {
          void take(Array.from(e.target.files ?? []))
          e.target.value = ''
        }}
      />
      {error ? (
        <p className="text-danger small" role="alert">
          {t(error)}
        </p>
      ) : null}
    </div>
  )
}
