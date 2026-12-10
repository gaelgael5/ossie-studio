import {
  type Dispatch,
  type DragEvent,
  type FormEvent,
  type KeyboardEvent,
  type SetStateAction,
  useEffect,
  useRef,
  useState,
} from 'react'
import { useTranslation } from 'react-i18next'
import type { CompanionAttachment } from '../apiClient'
import { isComposing } from '../keyboard'
import { useCompanion } from './CompanionProvider'

// Saisie du volet : le message, et les fichiers joints pour donner du contexte au
// compagnon (Gael, 07/12/2026). Le navigateur lit chaque fichier comme du texte : le
// serveur le refuse sinon, et un binaire décodé n'aurait aucun sens pour le compagnon.
// La taille cumulée maximale vient de la page Réglages › Paramètres.

/** Hauteur maximale de la zone de saisie qui grandit avec le texte, en px. */
const INPUT_MAX_HEIGHT = 220

type Picked = CompanionAttachment & { size: number }

/** Octets d'un texte en UTF-8 : ce que le serveur compte. */
export function utf8Size(text: string): number {
  return new Blob([text]).size
}

export function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} o`
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 102.4) / 10} Ko`
  return `${Math.round(bytes / (1024 * 102.4)) / 10} Mo`
}

/** Lit un fichier comme du texte. `File.text()` manque dans certains environnements
 * (jsdom des tests) : FileReader le remplace. */
function readText(file: File): Promise<string> {
  if (typeof file.text === 'function') return file.text()
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result ?? ''))
    reader.onerror = () => reject(reader.error)
    reader.readAsText(file)
  })
}

/** Fichiers binaires dont le serveur tire le texte (08/12/2026) ; l'ancien .ppt est
 * refusé (décision de Gael : pas de LibreOffice sur le serveur). */
const BINARY_EXTENSIONS = ['pptx']
// Un .pptx porte ses images : borné à part, le serveur borne ensuite son texte.
const BINARY_MAX_BYTES = 20 * 1024 * 1024

function extensionOf(name: string): string {
  const dot = name.lastIndexOf('.')
  return dot >= 0 ? name.slice(dot + 1).toLowerCase() : ''
}

function readBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => {
      const url = String(reader.result ?? '')
      resolve(url.slice(url.indexOf(',') + 1))
    }
    reader.onerror = () => reject(reader.error)
    reader.readAsDataURL(file)
  })
}

export function CompanionComposer({
  draft,
  setDraft,
}: {
  draft: string
  setDraft: Dispatch<SetStateAction<string>>
}) {
  const { t } = useTranslation()
  const companion = useCompanion()
  const [files, setFiles] = useState<Picked[]>([])
  const [fileError, setFileError] = useState('')
  const [dragging, setDragging] = useState(false)
  const input = useRef<HTMLTextAreaElement>(null)
  const picker = useRef<HTMLInputElement>(null)
  // La zone grandit avec le texte, jusqu'à une hauteur au-delà de laquelle elle défile.
  useEffect(() => {
    const area = input.current
    if (!area) return
    area.style.height = 'auto'
    area.style.height = `${Math.min(area.scrollHeight, INPUT_MAX_HEIGHT)}px`
    // Barre de défilement seulement au-delà de la hauteur maximale : sans cette règle, le
    // navigateur montrait ses flèches dans le champ vide (retour de Gael du 07/12/2026).
    area.style.overflowY = area.scrollHeight > INPUT_MAX_HEIGHT ? 'auto' : 'hidden'
  }, [draft])
  if (!companion?.companion) return null
  const { max_chars: max, max_attachment_bytes: maxBytes, max_attachments: maxFiles } = companion.companion
  const total = files.reduce((sum, f) => sum + f.size, 0)
  const tooLong = draft.length > max
  const hasContent = draft.trim().length > 0 || files.length > 0
  // Envoyer pendant que le compagnon répond est permis : le message attend son tour côté
  // serveur (ticket b44dd67c) ; au-delà de la limite de la file, le serveur refuse.
  const canSend = hasContent && !tooLong

  const addFiles = async (list: FileList | File[]) => {
    setFileError('')
    const next = [...files]
    for (const file of Array.from(list)) {
      const ext = extensionOf(file.name)
      if (ext === 'ppt') {
        setFileError(t('companionFilePptLegacy', { name: file.name }))
        continue
      }
      if (BINARY_EXTENSIONS.includes(ext)) {
        if (file.size > BINARY_MAX_BYTES) {
          setFileError(t('companionFileTooLarge', { name: file.name, max: formatSize(BINARY_MAX_BYTES) }))
          continue
        }
        // Son texte n'est connu qu'une fois lu par le serveur : il ne compte pas ici dans
        // la taille des fichiers texte (le serveur refuse un texte trop long).
        const binary = { name: file.name, content: await readBase64(file), encoding: 'base64' as const, size: 0 }
        const at = next.findIndex((f) => f.name === file.name)
        if (at >= 0) next.splice(at, 1)
        if (next.length >= maxFiles) {
          setFileError(t('companionFilesTooMany', { max: maxFiles }))
          break
        }
        next.push(binary)
        continue
      }
      const content = await readText(file)
      // Un caractère nul n'apparaît pas dans un fichier texte (même règle que le serveur).
      if (content.includes('\u0000')) {
        setFileError(t('companionFileNotText', { name: file.name }))
        continue
      }
      const picked = { name: file.name, content, size: utf8Size(content) }
      // Un fichier du même nom remplace le précédent : on joint sa dernière version.
      const same = next.findIndex((f) => f.name === file.name)
      if (same >= 0) next.splice(same, 1)
      if (next.length >= maxFiles) {
        setFileError(t('companionFilesTooMany', { max: maxFiles }))
        break
      }
      if (next.reduce((sum, f) => sum + f.size, 0) + picked.size > maxBytes) {
        setFileError(t('companionFileTooLarge', { name: file.name, max: formatSize(maxBytes) }))
        continue
      }
      next.push(picked)
    }
    setFiles(next)
  }

  const submit = async (e?: FormEvent) => {
    e?.preventDefault()
    if (!canSend) return
    const sentText = draft
    const sentFiles = files
    // La saisie se vide dès l'envoi (Gael, 07/12/2026 : le fil descend tout de suite).
    setDraft('')
    setFiles([])
    setFileError('')
    const received = await companion.send(
      sentText,
      sentFiles.map(({ name, content, encoding }) => ({ name, content, ...(encoding ? { encoding } : {}) })),
    )
    if (received) return
    // Ticket 86fb1727 : message pas arrivé, il n'existe nulle part ailleurs ; on le rend.
    // Un texte tapé pendant l'attente n'est pas écrasé : le message refusé se place devant.
    setDraft((current) => (current.trim() ? `${sentText}\n\n${current}` : sentText))
    setFiles((current) => [...sentFiles, ...current.filter((f) => !sentFiles.some((s) => s.name === f.name))])
  }
  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    // Entrée envoie, Maj+Entrée va à la ligne (comme dans une messagerie).
    // Sauf pendant une composition (japonais, chinois, coréen ; ticket 223f2395) : Entrée y
    // valide la proposition de caractères, on laisse son action par défaut. Règle commune
    // (`keyboard.ts`, ticket f54b76a5) plutôt qu'une copie de la condition.
    if (isComposing(e)) return
    if (e.key === 'Enter' && !e.shiftKey) void submit(e)
  }
  const onDrop = (e: DragEvent<HTMLFormElement>) => {
    e.preventDefault()
    setDragging(false)
    if (e.dataTransfer.files.length > 0) void addFiles(e.dataTransfer.files)
  }

  return (
    <form
      className={`companion-input${dragging ? ' companion-input-dragging' : ''}`}
      onSubmit={(e) => void submit(e)}
      onDragOver={(e) => {
        e.preventDefault()
        setDragging(true)
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={onDrop}
    >
      {dragging ? <div className="companion-drop-hint">{t('companionDropHint')}</div> : null}
      {files.length > 0 ? (
        <ul className="companion-files" aria-label={t('companionAttachedFiles')}>
          {files.map((f) => (
            <li key={f.name} className="companion-file">
              <span className="companion-file-name">{f.name}</span>
              <span className="muted">{f.encoding === 'base64' ? t('companionFilePresentation') : formatSize(f.size)}</span>
              <button
                type="button"
                className="companion-file-remove"
                aria-label={t('companionRemoveFile', { name: f.name })}
                title={t('companionRemoveFile', { name: f.name })}
                onClick={() => setFiles(files.filter((other) => other.name !== f.name))}
              >
                ×
              </button>
            </li>
          ))}
        </ul>
      ) : null}
      {fileError ? (
        <p className="text-danger small" role="alert">
          {fileError}
        </p>
      ) : null}
      <div className="companion-input-box">
        <button
          type="button"
          className="companion-attach"
          aria-label={t('companionAttach')}
          title={t('companionAttachHint', { max: formatSize(maxBytes) })}
          onClick={() => picker.current?.click()}
        >
          <PaperClip />
        </button>
        <input
          ref={picker}
          type="file"
          multiple
          hidden
          data-testid="companion-file-input"
          onChange={(e) => {
            if (e.target.files) void addFiles(e.target.files)
            e.target.value = ''
          }}
        />
        <textarea
          ref={input}
          className="companion-textarea"
          aria-label={t('companionInput')}
          placeholder={t('companionInputPlaceholder')}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={onKeyDown}
          rows={1}
        />
        {/* Bouton carré à icône (Gael, 07/12/2026 : « le bouton Envoyer est trop
            volumineux ») ; le libellé reste son nom pour les lecteurs d'écran. */}
        {/* Ticket b44dd67c : le bouton reste « Envoyer » pendant une réponse ; le message
            envoyé alors s'affiche « en attente » dans le fil. */}
        <button
          type="submit"
          className="companion-send"
          aria-label={t('companionSend')}
          title={t('companionSend')}
          disabled={!canSend}
        >
          <SendIcon />
        </button>
      </div>
      <div className="companion-input-row small">
        {/* Le rappel du clavier vit ici : dans le champ, il était coupé sur un volet étroit. */}
        <span className="muted">{t('companionInputHint')}</span>
        <span className={tooLong ? 'text-danger' : 'muted'}>
          {tooLong ? t('companionTooLong', { max }) : t('companionCount', { count: draft.length, max })}
        </span>
        {/* Les échanges sont conservés au journal (Gael, 08/12/2026 : mention voulue). */}
        {companion.companion.journal_days ? (
          <span className="muted">{t('companionJournalNotice', { count: companion.companion.journal_days })}</span>
        ) : null}
        {files.length > 0 ? (
          <span className="muted">{t('companionFilesTotal', { size: formatSize(total), max: formatSize(maxBytes) })}</span>
        ) : null}
      </div>
    </form>
  )
}

function SendIcon() {
  return (
    <svg
      viewBox="0 0 24 24"
      width="18"
      height="18"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      <path d="M12 19V5" />
      <path d="M5 12l7-7 7 7" />
    </svg>
  )
}

function PaperClip() {
  return (
    <svg
      viewBox="0 0 24 24"
      width="18"
      height="18"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      <path d="M21 11.5l-8.6 8.6a5 5 0 0 1-7.1-7.1l8.6-8.6a3.5 3.5 0 0 1 5 5l-8.6 8.6a2 2 0 0 1-2.8-2.8l7.9-7.9" />
    </svg>
  )
}
